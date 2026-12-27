"""Build the API function's domains on the first request that needs each one.

Importing every domain and constructing its routes was most of the API function's cold
start. The application here is built from domain shells instead: the same middleware,
repository scope, lifespan, root routes and instrumentation that `build_app` gives the
full application, with no domain routers. A wrapper outside the tracing middleware reads the
request path, looks it up in `ROUTE_TEMPLATES`, and includes the domain that serves it before
the request's server span is named and before it is routed. A path no domain claims, and the
OpenAPI document and its viewers, include every domain still pending, so a 404, a 405, a
trailing slash miss and the schema answer exactly as the full application would.

Routes are kept in the full application's order after every inclusion, so matching never
depends on which domain a sandbox happened to load first. The pattern is the one
Standupless proved in STUP-981.
"""

from __future__ import annotations

import contextlib
import dataclasses
from typing import TYPE_CHECKING, Final

from starlette.routing import compile_path

from app.route_manifest import ROUTE_TEMPLATES
from app.wiring import build_app

if TYPE_CHECKING:
    import re
    from collections.abc import Mapping, Sequence

    from fastapi import APIRouter, FastAPI
    from starlette.routing import BaseRoute
    from starlette.types import ASGIApp, Receive, Scope, Send
    from webbpulse import composition

    from app.settings import Settings

DOCS_RANK: Final = 0
"""Sort rank of the OpenAPI and docs routes, which come first in the full application."""

PROBE_RANK: Final = 1
"""Sort rank of the shared health router's routes, which `create_app` adds before any domain."""

PREFIXED_RANK: Final = 2
"""Sort rank of every domain's prefixed routers, included before any unprefixed one."""

UNPREFIXED_RANK: Final = 3
"""Sort rank of the unprefixed routers, the identity issuer's, after every prefixed one."""

SHELL_RANK: Final = 4
"""Sort rank of the shell's own routes added after the domains, which no domain owns."""

PROBE_PATHS: Final = frozenset({"/", "/health", "/ready"})
"""The paths of the shared health router, served by the shell ahead of every domain."""

type Rank = tuple[int, int, int]
"""A route's sort key: its rank, its domain's registration position, its router's position."""


def _no_routers() -> Sequence[composition.RouterSpec]:
    """Load no routers, a shell domain's loader.

    Returns:
        An empty sequence.
    """
    return ()


def _unpack(spec: composition.RouterSpec, domain: composition.Domain) -> tuple[APIRouter, str, tuple[str, ...]]:
    """Read one loader result as `(router, prefix, tags)`, the way `build_domain_app` does.

    Args:
        spec: A bare router, or a `(router, prefix suffix, tags)` triple.
        domain: The domain that loaded it.

    Returns:
        The router, the full prefix it mounts under, and its tags.
    """
    if isinstance(spec, tuple):
        router, suffix, tags = spec
        return router, f"{domain.router_prefix}{suffix}", tuple(tags) or domain.router_tags
    return spec, domain.router_prefix, domain.router_tags


def served_paths(route: BaseRoute, prefix: str = "") -> frozenset[str]:
    """Return every path template a route serves, through the routers FastAPI includes lazily.

    Args:
        route: A route of an application, which may be an included router.
        prefix: The prefix the route is mounted under.

    Returns:
        The full path template of each route it serves.
    """
    included: APIRouter | None = getattr(route, "original_router", None)
    if included is not None:
        inner: str = getattr(getattr(route, "include_context", None), "prefix", "")
        return frozenset(path for child in included.routes for path in served_paths(child, f"{prefix}{inner}"))
    path = getattr(route, "path", None)
    return frozenset({f"{prefix}{path}"}) if isinstance(path, str) else frozenset()


def route_path(scope: Scope) -> str:
    """Return the request path the router matches, with any root path taken off.

    Args:
        scope: The ASGI connection scope.

    Returns:
        The path as the application's router sees it.
    """
    path: str = scope["path"]
    root_path: str = scope.get("root_path", "")
    if root_path and path.startswith(root_path):
        return path[len(root_path) :] or "/"
    return path


def _with_and_without_slash(path: str) -> tuple[str, ...]:
    """Return the path and the path with its trailing slash toggled, as the slash middleware tries.

    Args:
        path: The request path.

    Returns:
        Both spellings, the request's own first.
    """
    if path == "/":
        return (path,)
    if path.endswith("/"):
        return (path, path[:-1])
    return (path, f"{path}/")


class DomainLoader:
    """Includes each domain's routers into one application, once, when a path first needs them.

    Attributes:
        app: The application the routers are included into.
    """

    def __init__(
        self,
        app: FastAPI,
        domains: Sequence[composition.Domain],
        settings: Settings,
        templates: Mapping[str, tuple[str, ...]] = ROUTE_TEMPLATES,
    ) -> None:
        """Index the domains' path templates and rank the shell's own routes.

        Args:
            app: The shell application, built with no domain routers.
            domains: Every domain it serves, in the full application's order.
            settings: The settings an unprefixed router loader takes.
            templates: Each domain's route path templates, by domain name.
        """
        self.app: FastAPI = app
        self._settings: Settings = settings
        self._domains: dict[str, composition.Domain] = {domain.name: domain for domain in domains}
        self._order: dict[str, int] = {domain.name: index for index, domain in enumerate(domains)}
        self._pending: set[str] = set(self._domains)
        self._patterns: list[tuple[re.Pattern[str], str]] = [
            (compile_path(template)[0], name)
            for name, domain_templates in templates.items()
            if name in self._domains
            for template in domain_templates
        ]
        self._load_all_paths: frozenset[str] = frozenset(
            path for path in (app.openapi_url, app.docs_url, app.redoc_url, app.swagger_ui_oauth2_redirect_url) if path
        )
        self._shell_paths: frozenset[str] = frozenset(
            path for route in app.router.routes for path in served_paths(route)
        )
        self._rank: dict[int, Rank] = {
            id(route): (self._shell_rank(served_paths(route)), 0, index)
            for index, route in enumerate(app.router.routes)
        }

    def _shell_rank(self, paths: frozenset[str]) -> int:
        """Return the rank of a route the shell was built with, by the paths it serves.

        Args:
            paths: Every path the route serves, through any router it includes.

        Returns:
            The docs rank for the schema and its viewers, the probe rank for the shared health
            router, and the shell rank for anything else.
        """
        if paths & self._load_all_paths:
            return DOCS_RANK
        if paths and paths <= PROBE_PATHS:
            return PROBE_RANK
        return SHELL_RANK

    @property
    def pending(self) -> frozenset[str]:
        """The names of the domains not yet included."""
        return frozenset(self._pending)

    def domains_for(self, path: str) -> tuple[str, ...]:
        """Return the pending domains a request for this path needs included first.

        Args:
            path: The request path, as the router matches it.

        Returns:
            Pending domain names in the full application's order: the ones whose templates
            match the path, none for a shell route, and all of them for the OpenAPI
            document, its viewers and any path no domain claims.
        """
        if path in self._load_all_paths:
            return self._ordered(self._pending)
        candidates = _with_and_without_slash(path)
        claimed = {name for pattern, name in self._patterns if any(pattern.match(each) for each in candidates)}
        if claimed:
            return self._ordered(claimed & self._pending)
        if path in self._shell_paths:
            return ()
        return self._ordered(self._pending)

    def load(self, names: Sequence[str]) -> None:
        """Include the named domains' routers, then restore the full application's route order.

        A domain's loaders all run before any of its routers is included, so a loader that
        raises leaves the domain pending and the route table untouched.

        Args:
            names: Domain names; ones already included are skipped.
        """
        loaded = False
        for name in self._ordered(set(names) & self._pending):
            self._include(self._domains[name])
            self._pending.discard(name)
            loaded = True
        if loaded:
            self.app.router.routes.sort(key=self._rank_of)

    def load_all(self) -> None:
        """Include every pending domain, which leaves the full application."""
        self.load(tuple(self._pending))

    def _rank_of(self, route: BaseRoute) -> Rank:
        """Return a route's sort key in the full application's order.

        Args:
            route: A route of the application.

        Returns:
            The rank recorded when the route was added.
        """
        return self._rank[id(route)]

    def _include(self, domain: composition.Domain) -> None:
        """Include one domain's prefixed and unprefixed routers and rank what they add.

        Args:
            domain: The domain to include.
        """
        prefixed = [_unpack(spec, domain) for spec in domain.load_routers()]
        unprefixed: list[APIRouter] = (
            [] if domain.load_unprefixed_routers is None else list(domain.load_unprefixed_routers(self._settings))
        )
        position = self._order[domain.name]
        routes = self.app.router.routes
        for sequence, (router, prefix, tags) in enumerate(prefixed):
            start = len(routes)
            self.app.include_router(router, prefix=prefix, tags=list(tags))
            for route in routes[start:]:
                self._rank[id(route)] = (PREFIXED_RANK, position, sequence)
        for sequence, router in enumerate(unprefixed):
            start = len(routes)
            self.app.include_router(router)
            for route in routes[start:]:
                self._rank[id(route)] = (UNPREFIXED_RANK, position, sequence)

    def _ordered(self, names: set[str] | frozenset[str]) -> tuple[str, ...]:
        """Sort domain names into the full application's order.

        Args:
            names: Domain names.

        Returns:
            The same names, sorted by registration order.
        """
        return tuple(sorted(names, key=self._order.__getitem__))


class LazyDomainRoutes:
    """Middleware that includes the domains a request needs before it is routed.

    `LazyDomainPreload` has normally included them already. This one runs inside tracing and
    error handling, so a domain that fails to build is raised where it becomes a traced 500.
    """

    def __init__(self, app: ASGIApp, loader: DomainLoader) -> None:
        """Wrap the application's middleware stack.

        Args:
            app: The next ASGI application.
            loader: The loader that owns the application's pending domains.
        """
        self.app: ASGIApp = app
        self.loader: DomainLoader = loader

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Include what an HTTP or WebSocket request needs, then pass it on.

        Args:
            scope: The ASGI connection scope.
            receive: The ASGI receive channel.
            send: The ASGI send channel.
        """
        if scope["type"] in {"http", "websocket"} and self.loader.pending:
            self.loader.load(self.loader.domains_for(route_path(scope)))
        await self.app(scope, receive, send)


class LazyDomainPreload:
    """Includes the domains a request needs before its server span starts.

    The tracing middleware resolves `http.route` as it opens the span, so a domain included any
    later leaves the first request to it with no route.
    """

    def __init__(self, app: ASGIApp, loader: DomainLoader) -> None:
        """Wrap an application.

        Args:
            app: The next ASGI application, tracing included.
            loader: The loader that owns the application's pending domains.
        """
        self.app: ASGIApp = app
        self.loader: DomainLoader = loader

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Include what an HTTP or WebSocket request needs, then pass it on.

        A failure is left for `LazyDomainRoutes`, which retries the domain and raises inside
        the application's own error handling.

        Args:
            scope: The ASGI connection scope.
            receive: The ASGI receive channel.
            send: The ASGI send channel.
        """
        if scope["type"] in {"http", "websocket"} and self.loader.pending:
            with contextlib.suppress(Exception):
                self.loader.load(self.loader.domains_for(route_path(scope)))
        await self.app(scope, receive, send)


def _preload_outside_tracing(app: FastAPI, loader: DomainLoader) -> None:
    """Put the preload outside everything in the application, its server span included.

    `add_middleware` would land inside the tracing middleware, so this wraps the built stack.

    Args:
        app: The instrumented application, before its first request.
        loader: The loader that owns the application's pending domains.
    """
    built = app.build_middleware_stack

    def build_middleware_stack() -> ASGIApp:
        """Build the application's stack and wrap it in the preload.

        Returns:
            The wrapped stack.
        """
        return LazyDomainPreload(built(), loader)

    app.build_middleware_stack = build_middleware_stack


def build_lazy_app(domains: Sequence[composition.Domain], settings: Settings) -> FastAPI:
    """Build the full application for these domains, with each domain's routers built on first use.

    The loader is on `app.state.domain_loader`, so a caller that needs the whole route table
    up front, such as a test or a schema export, calls its `load_all`.

    Args:
        domains: The domains to serve, in registration order.
        settings: The settings the shell and the unprefixed router loaders take.

    Returns:
        The application, with no domain router included yet.
    """
    shells = [dataclasses.replace(domain, load_routers=_no_routers, load_unprefixed_routers=None) for domain in domains]
    app = build_app(shells, settings=settings)
    loader = DomainLoader(app, domains, settings)
    app.state.domain_loader = loader
    app.add_middleware(LazyDomainRoutes, loader=loader)
    _preload_outside_tracing(app, loader)
    return app
