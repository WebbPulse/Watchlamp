import { formatDateTime } from '@webbpulse/app-shell/time';
import { useId } from 'react';

import { formatMs } from './config';
import {
  summariseResponseTimes,
  type ResponseTimePoint,
} from './responseTimes';

/** Props for {@link ResponseTimeChart}. */
export interface ResponseTimeChartProps {
  /** The checks to plot, oldest first. */
  readonly points: readonly ResponseTimePoint[];
  /** The chart's title. */
  readonly title?: string;
}

/** The plot's drawing box, in SVG user units. */
const VIEW = { width: 640, height: 160, pad: 8 } as const;

/**
 * Plots each point's position in the drawing box.
 *
 * @param points - The checks, oldest first.
 * @param max - The slowest response, which sets the vertical scale.
 * @returns The x and y of each point.
 */
function plot(
  points: readonly ResponseTimePoint[],
  max: number
): { x: number; y: number }[] {
  const innerWidth = VIEW.width - VIEW.pad * 2;
  const innerHeight = VIEW.height - VIEW.pad * 2;
  const step = points.length > 1 ? innerWidth / (points.length - 1) : 0;
  const scale = max > 0 ? innerHeight / max : 0;
  return points.map((point, index) => ({
    x: VIEW.pad + (points.length > 1 ? index * step : innerWidth / 2),
    y: VIEW.pad + innerHeight - point.latencyMs * scale,
  }));
}

/**
 * Response times as a line, with every check in a table beneath it for
 * readers who cannot see the chart. The line is drawn from the theme's
 * tokens; failed checks are marked by shape as well as colour.
 *
 * @param props - The checks and the title.
 * @returns The chart, or a sentence when there are no checks.
 */
export function ResponseTimeChart({
  points,
  title = 'Response time',
}: ResponseTimeChartProps) {
  const titleId = useId();
  const summary = summariseResponseTimes(points);
  if (summary === null) {
    return <p className="wl-quiet">No checks to chart yet.</p>;
  }
  const positions = plot(points, summary.max);
  const path = positions
    .map(
      (pos, index) =>
        `${index === 0 ? 'M' : 'L'}${pos.x.toFixed(1)},${pos.y.toFixed(1)}`
    )
    .join(' ');
  const description = `${points.length.toString()} checks. Fastest ${formatMs(summary.min)}, median ${formatMs(summary.median)}, slowest ${formatMs(summary.max)}.`;
  return (
    <figure className="wl-chart" aria-labelledby={titleId}>
      <figcaption id={titleId} className="wl-chart-title">
        {title}
        <span className="wl-chart-summary">{description}</span>
      </figcaption>
      <svg
        className="wl-chart-plot"
        viewBox={`0 0 ${VIEW.width.toString()} ${VIEW.height.toString()}`}
        preserveAspectRatio="none"
        aria-hidden="true"
        focusable="false"
      >
        <path className="wl-chart-line" d={path} />
        {positions.map((pos, index) =>
          points[index]?.passed === false ? (
            <rect
              key={points[index].at}
              className="wl-chart-fail"
              x={pos.x - 3}
              y={pos.y - 3}
              width={6}
              height={6}
            />
          ) : null
        )}
      </svg>
      <details className="wl-chart-table">
        <summary>Show as a table</summary>
        <table>
          <caption className="wl-visually-hidden">{title}, every check</caption>
          <thead>
            <tr>
              <th scope="col">Checked</th>
              <th scope="col">Response time</th>
              <th scope="col">Result</th>
            </tr>
          </thead>
          <tbody>
            {points.map((point) => (
              <tr key={point.at}>
                <td>{formatDateTime(point.at)}</td>
                <td className="wl-num">{formatMs(point.latencyMs)}</td>
                <td>{point.passed ? 'Passed' : 'Failed'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}
