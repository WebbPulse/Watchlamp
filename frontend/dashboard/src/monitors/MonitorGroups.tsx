import { RelativeTime } from '@webbpulse/app-shell/time';
import { useId } from 'react';
import { Link } from 'react-router-dom';

import type { Monitor } from '../api/schemas';
import { ProductMark } from '../components/ProductMark';
import { StatusGlyph } from '../components/StatusGlyph';
import { StreetScene } from '../components/StreetScene';
import {
  describeGroupCount,
  describeInterval,
  displayState,
  formatInterval,
  groupMonitors,
  hasBeenChecked,
  lastCheckedAt,
  quietNotice,
  reportsLastCheck,
  shortTarget,
  STATE_LABELS,
  type MonitorGroup,
  type MonitorGroupKey,
  type QuietNotice,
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
 * target, its last check when the API reports check times, and its interval.
 *
 * @param props - The monitor and whether last checks are reported.
 * @returns The card as a list item.
 */
function MonitorCard({ monitor, showLastCheck }: MonitorCardProps) {
  const state = displayState(monitor);
  const checked = hasBeenChecked(monitor);
  const checkedAt = lastCheckedAt(monitor);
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
            ? 'No checks yet'
            : STATE_LABELS[state]}
        </span>
        {showLastCheck && checkedAt !== null ? (
          <RelativeTime value={checkedAt} className="wl-num" />
        ) : null}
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
 * The night street with its one lit window, shown when nothing needs a look.
 *
 * @param props - The words over the street.
 * @returns The panel.
 */
function QuietNight({ title, message }: QuietNotice) {
  return (
    <div className="wl-quiet-night" data-testid="quiet-night">
      <StreetScene />
      <p className="wl-quiet-night-title">{title}</p>
      <p className="wl-quiet-night-message">{message}</p>
    </div>
  );
}

/** Props for {@link MonitorGroups}. */
export interface MonitorGroupsProps {
  /** The monitors loaded so far. */
  readonly monitors: readonly Monitor[];
  /** Whether more pages remain. */
  readonly hasMore: boolean;
}

/**
 * The monitors grouped by state, what needs a look first. When nothing does,
 * the night street takes that place.
 *
 * @param props - The monitors and whether pages remain.
 * @returns The groups, in up to two columns.
 */
export function MonitorGroups({ monitors, hasMore }: MonitorGroupsProps) {
  const groups = groupMonitors(monitors);
  const notice = quietNotice(monitors, hasMore);
  const showLastCheck = reportsLastCheck(monitors);
  const first = groups.filter((group) => FIRST_COLUMN.has(group.key));
  const second = groups.filter((group) => !FIRST_COLUMN.has(group.key));
  const hasFirst = notice !== null || first.length > 0;
  const hasSecond = second.length > 0;
  return (
    <div className="wl-groups" data-columns={hasFirst && hasSecond ? 2 : 1}>
      {hasFirst ? (
        <div className="wl-groups-column">
          {notice === null ? null : <QuietNight {...notice} />}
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
  );
}
