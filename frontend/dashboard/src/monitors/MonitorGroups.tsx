import { useId } from 'react';
import { Link } from 'react-router-dom';

import type { Monitor } from '../api/schemas';
import { ProductMark } from '../components/ProductMark';
import { StatusGlyph } from '../../../brand/StatusGlyph';
import { StreetScene } from '../components/StreetScene';
import { MonitorActions } from './actions/MonitorActions';
import { CheckTime } from './CheckTime';
import { formatMs } from './config';
import {
  describeGroupCount,
  describeInterval,
  displayState,
  formatInterval,
  groupMonitors,
  hasBeenChecked,
  lastCheckedAt,
  lastResponseMs,
  NOT_CHECKED_YET,
  reportsLastCheck,
  shortTarget,
  STATE_LABELS,
  type MonitorGroup,
  type MonitorGroupKey,
  type QuietClaim,
} from './display';

/** The groups drawn in the first column; the others go in the second. */
const FIRST_COLUMN: ReadonlySet<MonitorGroupKey> = new Set([
  'attention',
  'waiting',
]);

/** Props for {@link MonitorCard}. */
interface MonitorCardProps {
  /** The monitor. */
  readonly monitor: Monitor;
  /** Whether the API reports check times for this list. */
  readonly showLastCheck: boolean;
}

/**
 * One monitor as a paper card: its state as a shape and a word, its name and
 * target, when it was last checked and how long that took, and its interval.
 *
 * @param props - The monitor and whether last checks are reported.
 * @returns The card as a list item.
 */
function MonitorCard({ monitor, showLastCheck }: MonitorCardProps) {
  const state = displayState(monitor);
  const checked = hasBeenChecked(monitor);
  const checkedAt = lastCheckedAt(monitor);
  const responseMs = lastResponseMs(monitor);
  return (
    <li className="wl-monitor" data-state={state}>
      <span className="wl-monitor-tile">
        <StatusGlyph status={state} size={16} />
      </span>
      <div className="wl-monitor-text">
        <Link
          className="wl-monitor-name"
          to={`/monitors/${encodeURIComponent(monitor.monitor_id)}`}
        >
          {monitor.name}
        </Link>
        <span className="wl-monitor-target wl-mono" title={monitor.check.url}>
          <span className="wl-method">{monitor.check.method}</span>{' '}
          {shortTarget(monitor.check.url)}
        </span>
      </div>
      <div className="wl-monitor-facts">
        <span className="wl-monitor-state">
          {state === 'unknown' && !checked
            ? NOT_CHECKED_YET
            : STATE_LABELS[state]}
        </span>
        {showLastCheck && checkedAt !== null ? (
          <CheckTime value={checkedAt} />
        ) : null}
        {responseMs === null ? null : (
          <span className="wl-num">
            <span className="wl-visually-hidden">Response time </span>
            {formatMs(responseMs)}
          </span>
        )}
        {showLastCheck && checkedAt === null && checked ? (
          <span>Last check not reported</span>
        ) : null}
        <span className="wl-num">
          <span aria-hidden="true">
            every {formatInterval(monitor.interval_s)}
          </span>
          <span className="wl-visually-hidden">
            {describeInterval(monitor.interval_s)}
          </span>
        </span>
      </div>
      <MonitorActions monitor={monitor} />
    </li>
  );
}

/** Props for {@link GroupSection}. */
interface GroupSectionProps {
  /** The group. */
  readonly group: MonitorGroup;
  /** Whether more pages remain, so the group's count is not a total. */
  readonly hasMore: boolean;
  /** Whether the API reports check times for this list. */
  readonly showLastCheck: boolean;
}

/**
 * One state group under its heading. The group that needs a look carries the
 * lit window beside its title.
 *
 * @param props - The group, whether pages remain and whether last checks are
 * reported.
 * @returns The section.
 */
function GroupSection({ group, hasMore, showLastCheck }: GroupSectionProps) {
  const headingId = useId();
  return (
    <section
      className="wl-group"
      data-group={group.key}
      aria-labelledby={headingId}
    >
      <div className="wl-group-header">
        {group.key === 'attention' ? <ProductMark size={28} /> : null}
        <h2 id={headingId} className="wl-section-title">
          {group.title}
        </h2>
        <span className="wl-group-count">
          {describeGroupCount(group.monitors.length, hasMore)}
        </span>
      </div>
      <ul className="wl-group-list">
        {group.monitors.map((monitor) => (
          <MonitorCard
            key={monitor.monitor_id}
            monitor={monitor}
            showLastCheck={showLastCheck}
          />
        ))}
      </ul>
    </section>
  );
}

/**
 * The night street with its one lit window, shown only when every monitor is
 * loaded and nothing needs a look.
 *
 * @returns The panel.
 */
function QuietNight() {
  return (
    <div className="wl-quiet-night" data-testid="quiet-night">
      <StreetScene />
      <p className="wl-quiet-night-title">All quiet.</p>
      <p className="wl-quiet-night-message">Nothing is down or degraded.</p>
    </div>
  );
}

/** Props for {@link MonitorGroups}. */
export interface MonitorGroupsProps {
  /** The monitors loaded so far. */
  readonly monitors: readonly Monitor[];
  /** Whether more pages remain. */
  readonly hasMore: boolean;
  /** What the list may say about nothing being down. */
  readonly claim: QuietClaim;
}

/**
 * The monitors grouped by state, what needs a look first. When the list may
 * claim all is quiet, the night street takes that place; when it may speak
 * only for the monitors shown, a plain line does.
 *
 * @param props - The monitors, whether pages remain and what may be claimed.
 * @returns The groups, in up to two columns.
 */
export function MonitorGroups({
  monitors,
  hasMore,
  claim,
}: MonitorGroupsProps) {
  const groups = groupMonitors(monitors);
  const showLastCheck = reportsLastCheck(monitors);
  const first = groups.filter((group) => FIRST_COLUMN.has(group.key));
  const second = groups.filter((group) => !FIRST_COLUMN.has(group.key));
  const hasFirst = claim === 'all' || first.length > 0;
  const hasSecond = second.length > 0;
  return (
    <>
      {claim === 'shown' ? (
        <p className="wl-list-count" data-testid="quiet-shown">
          Nothing down or degraded in the {monitors.length} shown
        </p>
      ) : null}
      <div className="wl-groups" data-columns={hasFirst && hasSecond ? 2 : 1}>
        {hasFirst ? (
          <div className="wl-groups-column">
            {claim === 'all' ? <QuietNight /> : null}
            {first.map((group) => (
              <GroupSection
                key={group.key}
                group={group}
                hasMore={hasMore}
                showLastCheck={showLastCheck}
              />
            ))}
          </div>
        ) : null}
        {hasSecond ? (
          <div className="wl-groups-column">
            {second.map((group) => (
              <GroupSection
                key={group.key}
                group={group}
                hasMore={hasMore}
                showLastCheck={showLastCheck}
              />
            ))}
          </div>
        ) : null}
      </div>
    </>
  );
}
