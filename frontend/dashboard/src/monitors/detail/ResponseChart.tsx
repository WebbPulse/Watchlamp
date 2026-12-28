import type { DailyUptime } from '../checks/schemas';
import { formatMs } from '../config';
import { DayScrubber } from './DayScrubber';
import { DayTable, type DayColumn } from './DayTable';
import { axisTop, latestValue, linePath, VIEW_HEIGHT } from './plot';
import { formatDay, formatResponse } from './uptime';

/** One line of the chart. */
interface Series {
  /** The short name that labels the line's end. */
  readonly id: 'p50' | 'p95';
  /** The name in the key, the bubble and the table. */
  readonly name: string;
  /** Reads the line's value for a day. */
  readonly value: (day: DailyUptime) => number | null;
}

const SERIES: readonly Series[] = [
  {
    id: 'p95',
    name: '95th percentile',
    value: (day) => day.response_p95_ms,
  },
  { id: 'p50', name: 'Median', value: (day) => day.response_p50_ms },
];

const COLUMNS: readonly DayColumn[] = [...SERIES]
  .reverse()
  .map(({ name, value }) => ({
    heading: name,
    cell: (day) => formatResponse(value(day)),
  }));

/** Props for {@link ResponseChart}. */
export interface ResponseChartProps {
  /** The days, oldest first. */
  readonly days: readonly DailyUptime[];
}

/**
 * Median and 95th percentile response time by day, on one axis from zero.
 * Days without a response leave a gap in both lines.
 *
 * @param props - The days.
 * @returns The chart with its key and table, or a sentence when no check got
 * a response.
 */
export function ResponseChart({ days }: ResponseChartProps) {
  const values = days
    .flatMap((day) => SERIES.map(({ value }) => value(day)))
    .filter((value) => value !== null);
  const first = days[0];
  if (values.length === 0 || first === undefined) {
    return <p className="wl-quiet wl-chart-empty">No response times yet.</p>;
  }
  const top = axisTop(Math.max(...values));
  return (
    <figure className="wl-day-chart" aria-label="Response time by day">
      <ul className="wl-chart-key">
        {SERIES.map(({ id, name }) => (
          <li key={id}>
            <span className="wl-key-line" data-series={id} />
            {name} ({id})
          </li>
        ))}
      </ul>
      <div className="wl-response-frame">
        <div className="wl-response-scale wl-num" aria-hidden="true">
          <span>{formatMs(top)}</span>
          <span>{formatMs(top / 2)}</span>
          <span>0</span>
        </div>
        <DayScrubber
          label="Response time by day"
          days={days}
          describe={(day) =>
            day.response_samples === 0
              ? ['No responses']
              : SERIES.map(
                  ({ name, value }) => `${name} ${formatResponse(value(day))}`
                )
          }
        >
          {(active) => (
            <svg
              className="wl-response-plot"
              viewBox={`0 0 ${String(days.length)} ${String(VIEW_HEIGHT)}`}
              preserveAspectRatio="none"
              aria-hidden="true"
              focusable="false"
            >
              {[0, VIEW_HEIGHT / 2, VIEW_HEIGHT].map((y) => (
                <path
                  key={y}
                  className="wl-response-grid"
                  d={`M0,${String(y)}H${String(days.length)}`}
                />
              ))}
              {active === null ? null : (
                <path
                  className="wl-response-cursor"
                  d={`M${String(active + 0.5)},0V${String(VIEW_HEIGHT)}`}
                />
              )}
              {SERIES.map(({ id, value }) => (
                <path
                  key={id}
                  className="wl-response-line"
                  data-series={id}
                  d={linePath(days.map(value), top)}
                />
              ))}
            </svg>
          )}
        </DayScrubber>
        <div className="wl-response-ends" aria-hidden="true">
          {SERIES.map(({ id, value }) => {
            const last = latestValue(days.map(value));
            return (
              <span
                key={id}
                data-series={id}
                style={{ top: `${String(100 * (1 - last / top))}%` }}
              >
                {id}
              </span>
            );
          })}
        </div>
      </div>
      <div className="wl-day-axis wl-response-axis wl-num" aria-hidden="true">
        <span>{formatDay(first)}</span>
        <span>Today</span>
      </div>
      <DayTable caption="Response time by day" days={days} columns={COLUMNS} />
    </figure>
  );
}
