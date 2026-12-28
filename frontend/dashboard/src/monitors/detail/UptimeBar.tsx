import type { CSSProperties } from 'react';

import type { DailyUptime } from '../checks/schemas';
import { DayScrubber } from './DayScrubber';
import { DayTable, type DayColumn } from './DayTable';
import { describeFailures, formatDay, formatUptime } from './uptime';

/** The least of a bar a day's failures take, so one failure can be seen. */
const MIN_FAILED_SHARE = 0.18;

const COLUMNS: readonly DayColumn[] = [
  { heading: 'Uptime', cell: (day) => formatUptime(day.uptime) },
  { heading: 'Checks', cell: (day) => day.checks.toLocaleString() },
  { heading: 'Failed', cell: (day) => day.failures.toLocaleString() },
];

/** The four ways a day is drawn. */
type DayKind = 'none' | 'passed' | 'mixed' | 'failed';

/**
 * Decides how a day is drawn.
 *
 * @param day - The day.
 * @returns `none` without checks, `passed` or `failed` when all did, and
 * `mixed` otherwise.
 */
function kindOf(day: DailyUptime): DayKind {
  if (day.checks === 0) {
    return 'none';
  }
  if (day.failures === 0) {
    return 'passed';
  }
  return day.failures >= day.checks ? 'failed' : 'mixed';
}

/**
 * Sizes the failed part of a day's bar.
 *
 * @param day - The day, with at least one check.
 * @returns The style carrying the share.
 */
function failedStyle(day: DailyUptime): CSSProperties {
  const share = Math.max(MIN_FAILED_SHARE, day.failures / day.checks);
  return { flexGrow: Math.min(share, 1 - MIN_FAILED_SHARE) };
}

/** Props for {@link UptimeBar}. */
export interface UptimeBarProps {
  /** The days, oldest first and at least one. */
  readonly days: readonly DailyUptime[];
}

/**
 * One bar per day. A day whose checks all passed is whole, one with failures
 * is split with the failed part on top, and one without checks is a low mark
 * on the baseline, so no day is told apart by colour alone.
 *
 * @param props - The days.
 * @returns The bars, their key and their table.
 */
export function UptimeBar({ days }: UptimeBarProps) {
  const first = days[0];
  return (
    <figure className="wl-day-chart" aria-label="Uptime by day">
      <DayScrubber
        label="Uptime by day"
        days={days}
        describe={(day) =>
          day.checks === 0
            ? ['No checks ran']
            : [`${formatUptime(day.uptime)} uptime`, describeFailures(day)]
        }
      >
        {(active) => (
          <div className="wl-uptime-bars">
            {days.map((day, index) => {
              const kind = kindOf(day);
              return (
                <span
                  key={day.day}
                  className="wl-uptime-day"
                  data-kind={kind}
                  data-active={index === active}
                >
                  {kind === 'mixed' ? (
                    <>
                      <span
                        className="wl-uptime-failed"
                        style={failedStyle(day)}
                      />
                      <span
                        className="wl-uptime-passed"
                        style={{ flexGrow: 1 }}
                      />
                    </>
                  ) : (
                    <span className={`wl-uptime-${kind}`} />
                  )}
                </span>
              );
            })}
          </div>
        )}
      </DayScrubber>
      <div className="wl-day-axis wl-num" aria-hidden="true">
        <span>{first === undefined ? '' : formatDay(first)}</span>
        <span>Today</span>
      </div>
      <ul className="wl-chart-key">
        <li>
          <span className="wl-key-bar wl-uptime-passed" />
          All passed
        </li>
        <li>
          <span className="wl-key-bar wl-key-split">
            <span className="wl-uptime-failed" />
            <span className="wl-uptime-passed" />
          </span>
          Some failed
        </li>
        <li>
          <span className="wl-key-bar wl-uptime-failed" />
          All failed
        </li>
        <li>
          <span className="wl-key-bar wl-uptime-none" />
          No checks
        </li>
      </ul>
      <DayTable caption="Uptime by day" days={days} columns={COLUMNS} />
    </figure>
  );
}
