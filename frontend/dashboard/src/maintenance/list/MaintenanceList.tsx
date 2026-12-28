import { useListEndTrigger } from '@webbpulse/api-client/react';
import { RelativeTime, useNow } from '@webbpulse/app-shell/time';
import { Button } from '@webbpulse/ui';
import { useId, useMemo } from 'react';
import { Link } from 'react-router-dom';

import { StatusGlyph } from '../../../../brand/StatusGlyph';
import { useWatchlampApi } from '../../api/context';
import {
  EmptyMessage,
  ErrorState,
  LoadingState,
} from '../../components/states';
import { viewerTimeZone } from '../form/times';
import { editMaintenancePath } from '../paths';
import type { MaintenanceWindow } from '../schemas';
import { useAllMonitors } from '../useAllMonitors';
import {
  describeComponents,
  describePhaseCount,
  describeWindowCount,
  formatWindowTimes,
} from './display';
import { groupByPhase, type MaintenancePhase, type PhaseGroup } from './phase';
import {
  useMaintenanceWindows,
  type MaintenanceWindows,
} from './useMaintenanceWindows';

/** How often windows are placed against the clock again. */
const PHASE_INTERVAL_MS = 10_000;

/** The names of monitors by ID, or null while they are unknown. */
type ComponentNames = ReadonlyMap<string, string> | null;

/** Props for {@link NextChange}. */
interface NextChangeProps {
  /** The window. */
  readonly window: MaintenanceWindow;
  /** Where it stands. */
  readonly phase: MaintenancePhase;
}

/**
 * How far off a window's start is, or its end once it has started.
 *
 * @param props - The window and its phase.
 * @returns The text.
 */
function NextChange({ window, phase }: NextChangeProps) {
  if (phase === 'scheduled') {
    return (
      <span>
        Starts <RelativeTime value={window.starts_at} />
      </span>
    );
  }
  return (
    <span>
      {phase === 'in_progress' ? 'Ends' : 'Ended'}{' '}
      <RelativeTime value={window.ends_at} />
    </span>
  );
}

/** Props for {@link PhaseSection}. */
interface PhaseSectionProps {
  /** The group. */
  readonly group: PhaseGroup;
  /** Whether more pages remain, so the group's count is not a total. */
  readonly hasMore: boolean;
  /** The monitors' names. */
  readonly names: ComponentNames;
}

/**
 * The windows of one phase under its heading. The one in progress carries the
 * maintenance glyph.
 *
 * @param props - The group, whether pages remain and the monitors' names.
 * @returns The section.
 */
function PhaseSection({ group, hasMore, names }: PhaseSectionProps) {
  const headingId = useId();
  return (
    <section
      className="wl-group"
      data-phase={group.phase}
      aria-labelledby={headingId}
    >
      <div className="wl-group-header">
        {group.phase === 'in_progress' ? (
          <span className="wl-maintenance-live">
            <StatusGlyph status="maintenance" size={16} />
          </span>
        ) : null}
        <h2 id={headingId} className="wl-section-title">
          {group.title}
        </h2>
        <span className="wl-group-count">
          {describePhaseCount(group.windows.length, hasMore)}
        </span>
      </div>
      <ul className="wl-group-list">
        {group.windows.map((window) => (
          <li key={window.maintenance_id} className="wl-status-page">
            <div className="wl-monitor-text">
              <Link
                to={editMaintenancePath(window.maintenance_id)}
                className="wl-monitor-name wl-break"
              >
                {window.title}
              </Link>
              <span className="wl-maintenance-line wl-num">
                {formatWindowTimes(window)}
              </span>
              <span className="wl-maintenance-line">
                {describeComponents(window.components, names)}
              </span>
            </div>
            <div className="wl-monitor-facts">
              <NextChange window={window} phase={group.phase} />
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Props for {@link LoadedWindows}. */
interface LoadedWindowsProps {
  /** The list. */
  readonly list: MaintenanceWindows;
  /** The windows loaded so far, at least one. */
  readonly windows: readonly MaintenanceWindow[];
}

/**
 * The loaded windows by phase. The next page loads as the end comes into
 * view, and stops after a failure until it is retried.
 *
 * @param props - The list and its windows.
 * @returns The groups with their count and pager.
 */
function LoadedWindows({ list, windows }: LoadedWindowsProps) {
  const now = useNow(PHASE_INTERVAL_MS);
  const { items: monitors } = useAllMonitors();
  const names = useMemo<ComponentNames>(
    () =>
      monitors === null
        ? null
        : new Map(monitors.map(({ monitor_id, name }) => [monitor_id, name])),
    [monitors]
  );
  const { ref } = useListEndTrigger({
    hasMore: list.hasMore && list.error === null,
    loading: list.isFetchingNext,
    onLoadMore: list.fetchNext,
  });

  return (
    <div className="wl-list">
      <p className="wl-list-count">
        <span data-testid="maintenance-count" aria-live="polite">
          {describeWindowCount(windows.length, list.hasMore, list.total)}
        </span>
        {`. Times are in ${viewerTimeZone()}.`}
      </p>
      <div className="wl-groups">
        {groupByPhase(windows, now).map((group) => (
          <PhaseSection
            key={group.phase}
            group={group}
            hasMore={list.hasMore}
            names={names}
          />
        ))}
      </div>
      {list.error !== null ? (
        <ErrorState
          error={list.error}
          fallback="The next maintenance windows could not be loaded."
          onRetry={list.fetchNext}
        />
      ) : null}
      {list.hasMore && list.error === null ? (
        <div className="wl-pager" ref={ref}>
          <Button
            variant="secondary"
            onClick={list.fetchNext}
            loading={list.isFetchingNext}
          >
            Load more maintenance
          </Button>
        </div>
      ) : null}
    </div>
  );
}

/**
 * The org's maintenance windows: loading, error, empty, or grouped by phase.
 *
 * @returns The list.
 */
export function MaintenanceList() {
  const list = useMaintenanceWindows(useWatchlampApi());
  if (list.windows === null) {
    return list.error === null ? (
      <LoadingState label="Loading maintenance" rows={3} />
    ) : (
      <ErrorState
        error={list.error}
        fallback="The maintenance windows could not be loaded."
        onRetry={list.refetch}
      />
    );
  }
  if (list.windows.length === 0) {
    return (
      <EmptyMessage
        title="No maintenance yet"
        message="Maintenance windows you schedule will be listed here."
      />
    );
  }
  return <LoadedWindows list={list} windows={list.windows} />;
}
