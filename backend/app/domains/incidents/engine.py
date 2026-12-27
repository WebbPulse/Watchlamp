"""The incident engine: check results in, stored incidents and dispatched alerts out.

For each check result the engine stamps maintenance, applies the result to the monitor's
stored state through the state machine with the monitor's threshold, then writes the next
state together with the incident it opens or resolves in one transaction. A writer that read
a stale state loses that transaction and retries from a fresh read, where the state machine
drops a redelivered result as a duplicate, so a monitor never holds two open incidents.

Only once the write lands does the engine dispatch the opening or resolution and publish it
to the product bus as `incident.opened` or `incident.resolved`. Every check pipeline builds its
engine through `incident_engine`, which hands those changes to the alert dispatcher, so a
detected outage alerts every enabled sink as a declared one does, and to the bus, so the
status pages showing the monitor re-render. A confirmation
request goes to the injected `Confirmer`; a confirmer that answers at once has its result
applied as the confirmation, and one that answers later hands it to `observe` with
`is_confirmation=True`.

Every result, primary or confirming, is first stored for its monitor with a TTL; the first
time a result is stored it is published as `check.completed`. A transition that moves the
monitor's health or degraded flag is published as `check.state_changed` once its
version-conditioned write lands, so a lost race or a redelivered duplicate publishes nothing.

A steady-state result that changes nothing but the observation stamps is not written to the
monitor's state. Each primary-region result outside maintenance is instead counted on the
monitor's daily rollup, a single counter update, as a failure only when it failed and no
second-region confirmation contradicted it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Protocol

from webbpulse.dynamodb import new_ulid

from app.domains.alerts.dispatcher import alert_dispatcher
from app.domains.checks.events import CheckEvents, StateChange, check_events
from app.domains.checks.results import StoredCheckResult, result_repository
from app.domains.incidents.dispatch import IncidentDispatch, IncidentDispatcher, NoopDispatcher
from app.domains.incidents.events import IncidentEvents, incident_events
from app.domains.incidents.models import (
    IncidentPolicy,
    MonitorState,
    Observation,
    OpenIncident,
    RequestConfirmation,
    ResolveIncident,
    TransitionResult,
)
from app.domains.incidents.records import Incident, IncidentUpdate
from app.domains.incidents.repository import (
    IncidentConflictError,
    IncidentRepository,
    StoredMonitorState,
    incident_repository,
)
from app.domains.incidents.state_machine import transition
from app.domains.maintenance.repository import maintenance_repository
from app.domains.maintenance.suppression import stamp_maintenance
from app.domains.monitors.repository import monitor_repository
from app.domains.statuspages.rollups import rollup_repository

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime
    from typing import Any

    from app.domains.checks.models import CheckConfig, CheckResult
    from app.domains.incidents.events import IncidentEventType
    from app.domains.maintenance.models import MaintenanceWindow
    from app.settings import Settings

logger = logging.getLogger(__name__)

MAX_ATTEMPTS: Final = 3
MAX_TITLE_LENGTH: Final = 200


class EngineConflictError(Exception):
    """The monitor's state kept changing under the engine through every attempt."""


@dataclass(frozen=True, slots=True)
class MonitoredCheck:
    """One monitor's check as a shard runs it.

    Attributes:
        org_id: The owning org.
        monitor_id: The monitor.
        threshold: Consecutive confirmed failures before an incident opens.
        check: The check to run, its header values already opened.
    """

    org_id: str
    monitor_id: str
    threshold: int
    check: CheckConfig


@dataclass(frozen=True, slots=True)
class StoredChange:
    """An opening or resolution the engine stored, ready to dispatch and publish.

    Attributes:
        dispatch: The change for the alert dispatcher.
        event_type: The bus event it publishes.
        incident: The incident as stored.
    """

    dispatch: IncidentDispatch
    event_type: IncidentEventType
    incident: Incident


class MaintenanceWindows(Protocol):
    """Reads the maintenance windows an org has scheduled."""

    def all_for(self, org_id: str) -> list[MaintenanceWindow]:
        """Read every window the org holds.

        Args:
            org_id: The org.

        Returns:
            The windows.
        """
        ...


class RollupRecorder(Protocol):
    """Counts each check on its monitor's daily rollup."""

    def record(
        self,
        org_id: str,
        monitor_id: str,
        checked_at: datetime,
        *,
        failed: bool,
        latency_ms: float | None = None,
    ) -> None:
        """Count one check.

        Args:
            org_id: The monitor's org.
            monitor_id: The monitor.
            checked_at: When the check ran.
            failed: Whether it counts as a failure.
            latency_ms: Its response time, or None when no response came back.
        """
        ...


class ResultRecorder(Protocol):
    """Stores each check result for its monitor."""

    def record(self, org_id: str, stored: StoredCheckResult) -> bool:
        """Store one result unless it is already stored.

        Args:
            org_id: The monitor's org.
            stored: The result.

        Returns:
            True when this call stored it, False when it was already stored.
        """
        ...


class LastCheckRecorder(Protocol):
    """Records each monitor's latest primary check on the monitor itself."""

    def record_last_check(self, org_id: str, monitor_id: str, result: CheckResult) -> bool:
        """Record a check as the monitor's latest unless a later one is recorded.

        Args:
            org_id: The monitor's org.
            monitor_id: The monitor.
            result: The check that ran.

        Returns:
            True when it was recorded.
        """
        ...


class ShardRunner(Protocol):
    """Runs a shard of checks from the primary region, as `Prober` does."""

    async def run_shard(self, configs: Sequence[CheckConfig]) -> list[CheckResult]:
        """Run the checks.

        Args:
            configs: The shard's checks.

        Returns:
            One result per check, in the order given.
        """
        ...


class CheckRunner(Protocol):
    """Runs one check, as `Prober` does."""

    async def check(self, config: CheckConfig) -> CheckResult:
        """Run the check.

        Args:
            config: The check.

        Returns:
            Its result.
        """
        ...


class Confirmer(Protocol):
    """Re-runs a failing check from a second region."""

    async def confirm(self, target: MonitoredCheck, request: RequestConfirmation) -> CheckResult | None:
        """Confirm a primary-region failure.

        Args:
            target: The monitor whose check failed.
            request: The state machine's confirmation request.

        Returns:
            The second region's result to apply now, or None when it arrives later through
            `IncidentEngine.observe` with `is_confirmation=True`.
        """
        ...


@dataclass(frozen=True, slots=True)
class ProberConfirmer:
    """Confirms in process by re-running the check on a prober in another region.

    Attributes:
        prober: The second region's prober.
    """

    prober: CheckRunner

    async def confirm(self, target: MonitoredCheck, request: RequestConfirmation) -> CheckResult | None:
        """Re-run the failing check now.

        Args:
            target: The monitor whose check failed.
            request: The confirmation request.

        Returns:
            The second region's result.
        """
        del request
        return await self.prober.check(target.check)


def _title(summary: str) -> str:
    """Fit an effect's summary into an incident title.

    Args:
        summary: The effect's summary.

    Returns:
        The summary, cut to the longest title an incident holds.
    """
    return summary[:MAX_TITLE_LENGTH]


def _opened(target: MonitoredCheck, effect: OpenIncident, now: datetime) -> tuple[Incident, IncidentUpdate]:
    """Build the incident and first update an `OpenIncident` stores.

    Args:
        target: The monitor the incident is for.
        effect: The opening.
        now: When the opening check ran.

    Returns:
        The incident and its first update.
    """
    incident = Incident(
        incident_id=effect.incident_id,
        org_id=target.org_id,
        source="monitor",
        monitor_id=target.monitor_id,
        dedup_key=effect.dedup_key,
        title=_title(effect.summary),
        severity=effect.severity,
        status="investigating",
        components=(target.monitor_id,),
        started_at=effect.started_at,
        resolved_at=None,
        version=1,
        created_at=now,
        updated_at=now,
    )
    update = IncidentUpdate(
        update_id=new_ulid(now),
        incident_id=incident.incident_id,
        org_id=target.org_id,
        status="investigating",
        body=effect.summary,
        posted_at=now,
    )
    return incident, update


def _resolved(incident: Incident, effect: ResolveIncident) -> tuple[Incident, IncidentUpdate]:
    """Build the incident's resolved state and the update a `ResolveIncident` stores.

    Args:
        incident: The incident as stored.
        effect: The resolution.

    Returns:
        The incident's next state and the resolving update.
    """
    resolved = incident.model_copy(
        update={
            "status": "resolved",
            "resolved_at": effect.resolved_at,
            "version": incident.version + 1,
            "updated_at": effect.resolved_at,
        },
    )
    update = IncidentUpdate(
        update_id=new_ulid(effect.resolved_at),
        incident_id=incident.incident_id,
        org_id=incident.org_id,
        status="resolved",
        body=effect.summary,
        posted_at=effect.resolved_at,
    )
    return resolved, update


def _only_stamps_changed(before: MonitorState, after: MonitorState) -> bool:
    """Report whether a transition changed nothing but the observation stamps.

    Args:
        before: The stored state.
        after: The state after the transition.

    Returns:
        True when the two differ only in `last_observed_at` and `last_observation`.
    """
    unstamped = {"last_observed_at": None, "last_observation": None}
    return before.model_copy(update=unstamped) == after.model_copy(update=unstamped)


def release_open_incident(state: MonitorState, incident_id: str) -> MonitorState | None:
    """Clear a monitor's open incident after a person resolved it by hand.

    The monitor restarts from `up`, so if it is still down it needs a fresh confirmation and
    its full threshold before a new incident opens, instead of reopening on the next check.

    Args:
        state: The monitor's stored state.
        incident_id: The incident that was resolved.

    Returns:
        The released state, or None when the monitor does not hold that incident open.
    """
    if state.open_incident is None or state.open_incident.incident_id != incident_id:
        return None
    return state.model_copy(
        update={"health": "up", "confirmed_down": 0, "failing_since": None, "open_incident": None},
    )


class IncidentEngine:
    """Applies check results to monitors and opens, resolves and dispatches their incidents."""

    def __init__(  # noqa: PLR0913
        self,
        repository: IncidentRepository,
        windows: MaintenanceWindows,
        confirmer: Confirmer,
        dispatcher: IncidentDispatcher | None = None,
        rollups: RollupRecorder | None = None,
        *,
        events: IncidentEvents | None = None,
        results: ResultRecorder | None = None,
        checks: CheckEvents | None = None,
        last_checks: LastCheckRecorder | None = None,
    ) -> None:
        """Bind the engine to its storage, windows, confirmer, dispatcher, rollups, results and bus.

        Args:
            repository: Where incidents and monitor states are stored.
            windows: The orgs' maintenance windows.
            confirmer: Re-runs failing checks from a second region.
            dispatcher: Where openings and resolutions go; the no-op dispatcher when None.
            rollups: Where each primary check is counted; nothing is counted when None.
            events: Where openings and resolutions are published; nothing is published when None.
            results: Where each result is stored; nothing is stored when None.
            checks: Where results and state changes are published; nothing is published when None.
            last_checks: Where each primary check is recorded as its monitor's latest;
                nothing is recorded when None.
        """
        self._repository = repository
        self._windows = windows
        self._confirmer = confirmer
        self._dispatcher: IncidentDispatcher = dispatcher if dispatcher is not None else NoopDispatcher()
        self._rollups = rollups
        self._events = events
        self._results = results
        self._checks = checks
        self._last_checks = last_checks

    async def run_shard(self, prober: ShardRunner, targets: Sequence[MonitoredCheck]) -> list[TransitionResult]:
        """Run one shard of checks and apply each result.

        Args:
            prober: The primary region's prober.
            targets: The shard's monitors.

        Returns:
            Each monitor's transition, in the order given.
        """
        results = await prober.run_shard([target.check for target in targets])
        windows: dict[str, list[MaintenanceWindow]] = {}
        transitions: list[TransitionResult] = []
        for target, result in zip(targets, results, strict=True):
            if target.org_id not in windows:
                windows[target.org_id] = self._windows.all_for(target.org_id)
            transitions.append(await self._apply(target, result, windows[target.org_id], is_confirmation=False))
        return transitions

    async def observe(self, target: MonitoredCheck, result: CheckResult, *, is_confirmation: bool) -> TransitionResult:
        """Apply one check result to its monitor.

        Args:
            target: The monitor the result belongs to.
            result: The check result.
            is_confirmation: True for the second region's confirming result.

        Returns:
            The monitor's transition.
        """
        return await self._apply(target, result, self._windows.all_for(target.org_id), is_confirmation=is_confirmation)

    async def _apply(
        self,
        target: MonitoredCheck,
        result: CheckResult,
        windows: Sequence[MaintenanceWindow],
        *,
        is_confirmation: bool,
    ) -> TransitionResult:
        """Stamp, transition, store and dispatch one check result.

        Args:
            target: The monitor the result belongs to.
            result: The check result.
            windows: The org's maintenance windows.
            is_confirmation: True for the second region's confirming result.

        Returns:
            The monitor's transition.
        """
        observation = stamp_maintenance(
            Observation(
                monitor_id=target.monitor_id,
                outcome=result.outcome,
                region=result.region,
                is_confirmation=is_confirmation,
                observed_at=result.checked_at,
            ),
            windows,
        )
        stored_result = StoredCheckResult(
            monitor_id=target.monitor_id,
            result=result,
            is_confirmation=is_confirmation,
            in_maintenance=observation.in_maintenance,
        )
        fresh = self._store(target, stored_result)
        self._record_last_check(target, result, is_confirmation=is_confirmation)
        applied, changes, state_change = self._commit(target, observation)
        if self._checks is not None:
            if fresh:
                self._checks.completed(target.org_id, stored_result)
            if state_change is not None:
                self._checks.state_changed(state_change)
        for change in changes:
            if self._events is not None:
                self._events.publish(change.event_type, change.incident)
            self._dispatcher.dispatch(change.dispatch)
        failed = result.outcome == "down"
        for effect in applied.effects:
            if isinstance(effect, RequestConfirmation):
                confirmation = await self._confirmer.confirm(target, effect)
                if confirmation is not None:
                    await self._apply(target, confirmation, windows, is_confirmation=True)
                    failed = failed and confirmation.outcome == "down"
        if not is_confirmation and not observation.in_maintenance:
            self._count(target, result, failed=failed)
        return applied

    def _store(self, target: MonitoredCheck, stored: StoredCheckResult) -> bool:
        """Store a result, logging rather than raising a failure.

        A result that could not be stored is still applied and published: losing its row
        must not lose the outage it reports.

        Args:
            target: The monitor.
            stored: The result.

        Returns:
            False only when the result was already stored, so a redelivery is not republished.
        """
        if self._results is None:
            return True
        try:
            return self._results.record(target.org_id, stored)
        except Exception:
            logger.exception("cannot store a check result of monitor %s", target.monitor_id)
            return True

    def _record_last_check(self, target: MonitoredCheck, result: CheckResult, *, is_confirmation: bool) -> None:
        """Record a primary check on its monitor, logging rather than raising a failure.

        Only the monitor's own scheduled check is its latest; a second region's confirmation
        is not. A lost stamp only leaves the last-check time one check stale, so it never
        stops the result from being applied.

        Args:
            target: The monitor.
            result: The result.
            is_confirmation: True for the second region's confirming result, which is skipped.
        """
        if self._last_checks is None or is_confirmation:
            return
        try:
            self._last_checks.record_last_check(target.org_id, target.monitor_id, result)
        except Exception:
            logger.exception("cannot record the last check of monitor %s", target.monitor_id)

    def _count(self, target: MonitoredCheck, result: CheckResult, *, failed: bool) -> None:
        """Count a primary check on its monitor's rollup, logging rather than raising a failure.

        A lost count only dents one day's uptime, so it never stops the rest of the shard.
        A check that got no response has no response time to count.

        Args:
            target: The monitor.
            result: The primary result.
            failed: Whether it counts as a failure.
        """
        if self._rollups is None:
            return
        try:
            self._rollups.record(
                target.org_id,
                target.monitor_id,
                result.checked_at,
                failed=failed,
                latency_ms=result.latency_ms if result.status_code is not None else None,
            )
        except Exception:
            logger.exception("cannot count a check on the rollup of monitor %s", target.monitor_id)

    def _commit(
        self, target: MonitoredCheck, observation: Observation
    ) -> tuple[TransitionResult, list[StoredChange], StateChange | None]:
        """Transition the stored state and write it with its incident, retrying a lost race.

        Args:
            target: The monitor.
            observation: The stamped observation.

        Returns:
            The transition, the changes to dispatch and publish once it is stored, and the
            health or degraded change it stored, None when it stored none.

        Raises:
            EngineConflictError: When every attempt lost its race.
        """
        policy = IncidentPolicy(threshold=target.threshold)
        for _ in range(MAX_ATTEMPTS):
            stored = self._repository.monitor_state(target.org_id, target.monitor_id)
            applied = transition(stored.state, observation, policy)
            actions, changes = self._writes(target, stored, applied, observation.observed_at)
            if not actions:
                return applied, changes, None
            try:
                self._repository.commit(actions)
            except IncidentConflictError:
                continue
            return applied, changes, StateChange.between(stored.state, applied.state, observation.observed_at)
        msg = f"monitor {target.monitor_id} changed through {MAX_ATTEMPTS} attempts"
        raise EngineConflictError(msg)

    def _writes(
        self,
        target: MonitoredCheck,
        stored: StoredMonitorState,
        applied: TransitionResult,
        now: datetime,
    ) -> tuple[list[dict[str, Any]], list[StoredChange]]:
        """Build the transaction a transition needs and the changes it will dispatch and publish.

        Args:
            target: The monitor.
            stored: The state the transition started from.
            applied: The transition.
            now: When the observation ran.

        Returns:
            The actions to write, empty when nothing needs storing, and the changes to
            dispatch and publish once they are written.
        """
        actions: list[dict[str, Any]] = []
        changes: list[StoredChange] = []
        for effect in applied.effects:
            if isinstance(effect, OpenIncident):
                incident, update = _opened(target, effect, now)
                actions.extend(self._repository.create_actions(incident, update))
                dispatch = IncidentDispatch(org_id=target.org_id, monitor_id=target.monitor_id, effect=effect)
                changes.append(StoredChange(dispatch=dispatch, event_type="incident.opened", incident=incident))
            elif isinstance(effect, ResolveIncident):
                current = self._repository.find(target.org_id, effect.incident_id)
                if current is None or current.is_resolved:
                    continue
                incident, update = _resolved(current, effect)
                actions.extend(self._repository.post_actions(incident, update, expected_version=current.version))
                dispatch = IncidentDispatch(org_id=target.org_id, monitor_id=target.monitor_id, effect=effect)
                changes.append(StoredChange(dispatch=dispatch, event_type="incident.resolved", incident=incident))
        if actions or not _only_stamps_changed(stored.state, applied.state):
            actions.append(self._repository.state_action(applied.state, expected_version=stored.version))
        return actions, changes


def incident_engine(settings: Settings, confirmer: Confirmer) -> IncidentEngine:
    """Return the engine a check pipeline runs, wired to the stored state, sinks and rollups.

    Openings and resolutions go to `alert_dispatcher`, the same dispatcher manual incidents
    use, so each one is enqueued once per enabled sink. Maintenance holds an opening back
    twice: the state machine opens nothing from an observation a window covers, and the
    dispatcher drops an opening while a window covers its monitor. Each change is also published
    to the product bus for the status renderer, and every result is stored and published as
    `check.completed`.

    Args:
        settings: The settings naming the table and the sink queues.
        confirmer: Re-runs failing checks from a second region.

    Returns:
        The engine over the single table, the org's maintenance windows, the alert
        dispatcher, the daily rollups, the stored results, the product bus and the
        monitors' last-check stamps.
    """
    return IncidentEngine(
        incident_repository(settings),
        maintenance_repository(settings),
        confirmer,
        alert_dispatcher(settings),
        rollup_repository(settings),
        events=incident_events(settings),
        results=result_repository(settings),
        checks=check_events(settings),
        last_checks=monitor_repository(settings),
    )
