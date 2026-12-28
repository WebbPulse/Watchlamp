"""The state of a status page's custom domain, and the proof that lets it be routed.

A tenant claims a hostname by naming it, which proves nothing. It proves the hostname is its
own by pointing a CNAME at the page's own target, `<page id>.<status domain>`: page ids are
never reused, so a record left behind by a deleted page cannot vouch for another one. Only
then is the hostname routed to the page.

Certificates are added by Terraform. This module only reads ACM and DNS, on each read of a
page, and reports what is still missing; neither is polled.
"""

from __future__ import annotations

import logging
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Final, Protocol, cast

from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.domains.statuspages.models import (
    CustomDomainState,
    CustomDomainStatus,
    DnsRecord,
    StatusPage,
    StatusPageDetail,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime

    from app.domains.statuspages.hosts import HostRouter
    from app.domains.statuspages.repository import StatusPageRepository
    from app.settings import Settings

_log: Final = logging.getLogger(__name__)

ACM_REGION: Final = "us-east-1"
ACM_TIMEOUT_S: Final = 2.0
CERTIFICATE_TTL_S: Final = 60.0
DNS_TIMEOUT_S: Final = 2.0
DNS_WORKERS: Final = 16
FAILED_CERTIFICATE_STATUSES: Final = frozenset({"FAILED", "VALIDATION_TIMED_OUT"})
_NO_ADDRESS: Final = frozenset({socket.EAI_NONAME, getattr(socket, "EAI_NODATA", socket.EAI_NONAME)})


class DnsUnavailableError(Exception):
    """DNS gave no usable answer, so nothing can be said about the hostname."""


class CertificateUnavailableError(Exception):
    """ACM gave no usable answer, so nothing can be said about the certificate."""


class _AcmModel(BaseModel):
    """A part of an ACM answer, read by its own field names and ignoring the rest."""

    model_config = ConfigDict(frozen=True, extra="ignore")


class ValidationRecord(_AcmModel):
    """The DNS record that proves a name to ACM.

    Attributes:
        name: The record's name.
        value: The record's value.
    """

    name: str = Field(alias="Name")
    value: str = Field(alias="Value")


class DomainValidation(_AcmModel):
    """How far ACM is with proving one name on a certificate.

    Attributes:
        domain: The name.
        status: ACM's validation status for it, or None before it has one.
        record: The record to publish, or None before ACM has issued it.
    """

    domain: str = Field(alias="DomainName")
    status: str | None = Field(default=None, alias="ValidationStatus")
    record: ValidationRecord | None = Field(default=None, alias="ResourceRecord")


class Certificate(_AcmModel):
    """What the state of a custom domain needs to know about a certificate.

    Attributes:
        status: ACM's certificate status.
        failure_reason: Why it failed, or None.
        in_use_by: The resources it is attached to.
        validations: The validation of each name on it.
    """

    status: str = Field(alias="Status")
    failure_reason: str | None = Field(default=None, alias="FailureReason")
    in_use_by: tuple[str, ...] = Field(default=(), alias="InUseBy")
    validations: tuple[DomainValidation, ...] = Field(default=(), alias="DomainValidationOptions")

    def validation(self, hostname: str) -> DomainValidation | None:
        """Return the validation of one name.

        Args:
            hostname: The normalized hostname.

        Returns:
            Its validation, or None when the certificate does not name it.
        """
        return next((entry for entry in self.validations if entry.domain == hostname), None)


class CertificateDescriber(Protocol):
    """The one ACM call this module makes."""

    def describe_certificate(self, *, CertificateArn: str) -> Mapping[str, Any]:  # noqa: N803
        """Describe a certificate.

        Args:
            CertificateArn: The certificate.

        Returns:
            ACM's answer.
        """
        ...


class CertificateReader(Protocol):
    """Reads the certificates status pages are served with."""

    def read(self, arn: str) -> Certificate:
        """Read one certificate.

        Args:
            arn: The certificate.

        Returns:
            Its current state.

        Raises:
            CertificateUnavailableError: When it cannot be read.
        """
        ...


class CanonicalNameResolver(Protocol):
    """Finds the name a hostname's CNAME chain ends at."""

    def canonical_name(self, hostname: str) -> str | None:
        """Return the canonical name of a hostname.

        Args:
            hostname: The normalized hostname.

        Returns:
            The name its CNAME chain ends at, the hostname itself when it has no CNAME, or
            None when it does not resolve.

        Raises:
            DnsUnavailableError: When DNS gave no usable answer.
        """
        ...


class AcmCertificates:
    """Reads certificates from ACM, keeping each answer for a minute.

    ACM allows ten of these calls a second across the account, and every read of a page with
    a custom domain asks about the same two certificates.
    """

    def __init__(self, client: CertificateDescriber | None = None, clock: Callable[[], float] = time.monotonic) -> None:
        """Bind the reader.

        Args:
            client: An ACM client, or None to create one on first read.
            clock: A monotonic clock in seconds.
        """
        self._client = client
        self._clock = clock
        self._cache: dict[str, tuple[float, Certificate]] = {}
        self._lock = threading.Lock()

    def _acm(self) -> CertificateDescriber:
        """Return the injected client, or a default one created on first use.

        Returns:
            The client.
        """
        if self._client is None:
            import boto3  # noqa: PLC0415
            from botocore.config import Config  # noqa: PLC0415

            config = Config(
                connect_timeout=ACM_TIMEOUT_S, read_timeout=ACM_TIMEOUT_S, retries={"total_max_attempts": 2}
            )
            self._client = cast("CertificateDescriber", boto3.client("acm", region_name=ACM_REGION, config=config))
        return self._client

    def read(self, arn: str) -> Certificate:
        """Read one certificate, from the last minute's answer when there is one.

        Args:
            arn: The certificate.

        Returns:
            Its current state.

        Raises:
            CertificateUnavailableError: When ACM refuses, fails or answers something else.
        """
        with self._lock:
            now = self._clock()
            cached = self._cache.get(arn)
            if cached is not None and now - cached[0] < CERTIFICATE_TTL_S:
                return cached[1]
            try:
                answer = self._acm().describe_certificate(CertificateArn=arn)
                certificate = Certificate.model_validate(answer.get("Certificate"))
            except (BotoCoreError, ClientError, ValidationError) as error:
                raise CertificateUnavailableError from error
            self._cache[arn] = (now, certificate)
            return certificate


class SystemResolver:
    """Resolves canonical names through the system resolver, giving up after a deadline."""

    def __init__(self, timeout_s: float = DNS_TIMEOUT_S) -> None:
        """Bind the resolver.

        Args:
            timeout_s: The most seconds a lookup may take.
        """
        self.timeout_s = timeout_s
        self._pool = ThreadPoolExecutor(max_workers=DNS_WORKERS, thread_name_prefix="custom-domain-dns")

    def canonical_name(self, hostname: str) -> str | None:
        """Return the canonical name of a hostname.

        The lookup is absolute, so no search domain is tried, and the addresses are ignored:
        nothing ever connects to them.

        Args:
            hostname: The normalized hostname.

        Returns:
            The name its CNAME chain ends at, the hostname itself when it has no CNAME, or
            None when it does not resolve.

        Raises:
            DnsUnavailableError: When the lookup failed or outlasted the deadline.
        """
        lookup = self._pool.submit(
            socket.getaddrinfo,
            f"{hostname}.",
            None,
            family=socket.AF_INET,
            type=socket.SOCK_STREAM,
            flags=socket.AI_CANONNAME,
        )
        try:
            answers = lookup.result(timeout=self.timeout_s)
        except TimeoutError as error:
            lookup.cancel()
            raise DnsUnavailableError from error
        except socket.gaierror as error:
            if error.errno in _NO_ADDRESS:
                return None
            raise DnsUnavailableError from error
        except (OSError, UnicodeError) as error:
            raise DnsUnavailableError from error
        canonical = next((answer[3] for answer in answers if answer[3]), hostname)
        return canonical.lower().removesuffix(".")


def domain_target(page: StatusPage, status_domain: str) -> str:
    """Return the hostname a page's custom domain must point at.

    Args:
        page: The page.
        status_domain: The shared status domain.

    Returns:
        The page's own name under the status domain, which its wildcard record resolves.
    """
    return f"{page.page_id.lower()}.{status_domain}"


@dataclass(frozen=True, slots=True)
class DomainEvidence:
    """Everything the state of a custom domain is decided from.

    Attributes:
        hostname: The custom domain.
        target: The hostname its CNAME must point at.
        canonical: The name its CNAME chain ends at, or None when it does not resolve.
        routed: Whether the hostname is routed to the page.
        served: The certificate the status page distribution serves, or None.
        pending: The certificate of domains awaiting validation, or None.
    """

    hostname: str
    target: str
    canonical: str | None
    routed: bool
    served: Certificate | None
    pending: Certificate | None


def _failure(certificate: Certificate, validation: DomainValidation) -> str | None:
    """Return why ACM gave up on a name, if it did.

    Args:
        certificate: The certificate naming it.
        validation: The name's validation.

    Returns:
        ACM's reason, or None while it has not failed.
    """
    if certificate.status in FAILED_CERTIFICATE_STATUSES:
        return certificate.failure_reason or certificate.status
    return validation.status if validation.status == "FAILED" else None


def _tenant_step(evidence: DomainEvidence, validation: DomainValidation | None, *, issued: bool) -> str | None:
    """Return what the tenant still has to publish.

    Args:
        evidence: What DNS, ACM and the page say.
        validation: ACM's validation of the domain, or None when no certificate names it.
        issued: Whether the domain is on the issued certificate the distribution serves.

    Returns:
        The reason the domain waits on the tenant, or None when it does not.
    """
    if evidence.canonical is None or evidence.canonical == evidence.hostname:
        return "cname_missing"
    if evidence.canonical != evidence.target:
        return "cname_mismatch"
    if validation is not None and not issued and validation.status != "SUCCESS":
        return "validation_record_missing"
    return None


def _our_step(evidence: DomainEvidence, holder: Certificate | None, *, issued: bool) -> str | None:
    """Return what Watchlamp still has to do.

    Args:
        evidence: What DNS, ACM and the page say.
        holder: The certificate naming the domain, or None.
        issued: Whether the domain is on the issued certificate the distribution serves.

    Returns:
        The reason the domain waits on Watchlamp, or None when it does not.
    """
    if holder is None:
        return "certificate_not_requested"
    if not issued or not holder.in_use_by:
        return "certificate_not_attached"
    return None if evidence.routed else "route_pending"


def domain_status(evidence: DomainEvidence) -> CustomDomainStatus:
    """Decide the state of a custom domain: first a failure, then the tenant's steps, then ours.

    Args:
        evidence: What DNS, ACM and the page say.

    Returns:
        The state, why it is not active, and the records the tenant publishes.
    """
    holder = next(
        (cert for cert in (evidence.served, evidence.pending) if cert and cert.validation(evidence.hostname)), None
    )
    validation = holder.validation(evidence.hostname) if holder is not None else None
    issued = holder is not None and holder is evidence.served and holder.status == "ISSUED"

    state: CustomDomainState = "active"
    reason: str | None = None
    if holder is not None and validation is not None and not issued and (failure := _failure(holder, validation)):
        state, reason = "failed", failure
    elif step := _tenant_step(evidence, validation, issued=issued):
        state, reason = "pending_dns", step
    elif step := _our_step(evidence, holder, issued=issued):
        state, reason = "validating", step

    record = validation.record if validation is not None else None
    return CustomDomainStatus(
        state=state,
        reason=reason,
        target=DnsRecord(name=evidence.hostname, type="CNAME", value=evidence.target),
        validation_record=DnsRecord(
            name=record.name.removesuffix("."), type="CNAME", value=record.value.removesuffix(".")
        )
        if record is not None
        else None,
    )


@dataclass(frozen=True, slots=True)
class CustomDomains:
    """Reports each page's custom domain and routes it once DNS proves it is the tenant's.

    Attributes:
        hosts: Routes hostnames, and knows the status domain.
        resolver: Looks up canonical names.
        certificates: Reads ACM.
        served_arn: The certificate the distribution serves, or empty for none.
        pending_arn: The certificate of domains awaiting validation, or empty for none.
    """

    hosts: HostRouter
    resolver: CanonicalNameResolver
    certificates: CertificateReader = field(default_factory=AcmCertificates)
    served_arn: str = ""
    pending_arn: str = ""

    def describe(self, page: StatusPage, repository: StatusPageRepository, now: datetime) -> StatusPageDetail | None:
        """Return a page with its custom domain's state, routing the domain when newly proven.

        Args:
            page: The page as stored.
            repository: Where the proof is recorded.
            now: The current time.

        Returns:
            The page, whose `custom_domain_status` is None when it has no custom domain or
            when DNS or ACM could not be read. None when the page was deleted meanwhile.
        """
        hostname = page.custom_domain
        if hostname is None or not self.hosts.status_domain:
            return StatusPageDetail.of(page, None)
        target = domain_target(page, self.hosts.status_domain)
        try:
            canonical = self.resolver.canonical_name(hostname)
        except DnsUnavailableError:
            _log.warning("status_page_custom_domain_dns_unavailable", extra={"page_id": page.page_id}, exc_info=True)
            return StatusPageDetail.of(page, None)
        if canonical == target and page.custom_domain_verified_at is None:
            current = self._verify(page, hostname, repository, now)
            if current is None:
                return None
            if current.custom_domain != hostname:
                return StatusPageDetail.of(current, None)
            page = current
        try:
            served = self.certificates.read(self.served_arn) if self.served_arn else None
            pending = self.certificates.read(self.pending_arn) if self.pending_arn else None
        except CertificateUnavailableError:
            _log.warning("status_page_custom_domain_acm_unavailable", extra={"page_id": page.page_id}, exc_info=True)
            return StatusPageDetail.of(page, None)
        evidence = DomainEvidence(
            hostname=hostname,
            target=target,
            canonical=canonical,
            routed=page.custom_domain_verified_at is not None,
            served=served,
            pending=pending,
        )
        return StatusPageDetail.of(page, domain_status(evidence))

    def _verify(
        self, page: StatusPage, hostname: str, repository: StatusPageRepository, now: datetime
    ) -> StatusPage | None:
        """Route a proven domain to its page and record the proof.

        The record is conditional on the page still holding the domain. When it no longer
        does, the route just written is taken back.

        Args:
            page: The page as read.
            hostname: The domain its CNAME proved.
            repository: Where the proof is recorded.
            now: The current time.

        Returns:
            The page as it now stands, unverified when the route could not be written, or
            None when it was deleted meanwhile.
        """
        if not self.hosts.route_domain(hostname, page.page_id):
            return page
        verified = repository.mark_domain_verified(page, hostname, now)
        if verified is not None:
            _log.info(
                "status_page_custom_domain_verified",
                extra={"org_id": page.org_id, "page_id": page.page_id, "custom_domain": hostname},
            )
            return verified
        self.hosts.unroute_domain(hostname)
        return repository.find(page.org_id, page.page_id)


@lru_cache(maxsize=1)
def _system_resolver() -> SystemResolver:
    """Return the process-wide resolver, so its threads are reused.

    Returns:
        The resolver.
    """
    return SystemResolver()


@lru_cache(maxsize=1)
def _acm_certificates() -> AcmCertificates:
    """Return the process-wide certificate reader, so its answers are shared.

    Returns:
        The reader.
    """
    return AcmCertificates()


def custom_domains(settings: Settings, hosts: HostRouter) -> CustomDomains:
    """Build the custom domain reporter for the process settings.

    Args:
        settings: The settings naming the two certificates.
        hosts: The host router.

    Returns:
        The reporter.
    """
    return CustomDomains(
        hosts=hosts,
        resolver=_system_resolver(),
        certificates=_acm_certificates(),
        served_arn=settings.status_certificate_arn,
        pending_arn=settings.status_pending_certificate_arn,
    )
