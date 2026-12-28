import type { DailyUptime } from '../checks/schemas';
import { formatDay } from './uptime';

/** One figure of a {@link DayTable}. */
export interface DayColumn {
  /** The column's heading. */
  readonly heading: string;
  /** Writes the figure for a day. */
  readonly cell: (day: DailyUptime) => string;
}

/** Props for {@link DayTable}. */
export interface DayTableProps {
  /** What the table holds. */
  readonly caption: string;
  /** The days, oldest first. */
  readonly days: readonly DailyUptime[];
  /** The figures beside each day. */
  readonly columns: readonly DayColumn[];
}

/**
 * A daily chart's figures as a table that opens on request, newest day first.
 *
 * @param props - The caption, the days and the columns.
 * @returns The table inside a disclosure.
 */
export function DayTable({ caption, days, columns }: DayTableProps) {
  return (
    <details className="wl-day-table">
      <summary>Show as a table</summary>
      <table>
        <caption className="wl-visually-hidden">{caption}</caption>
        <thead>
          <tr>
            <th scope="col">Day (UTC)</th>
            {columns.map(({ heading }) => (
              <th key={heading} scope="col">
                {heading}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {[...days].reverse().map((day) => (
            <tr key={day.day}>
              <th scope="row">{formatDay(day)}</th>
              {columns.map(({ heading, cell }) => (
                <td key={heading} className="wl-num">
                  {cell(day)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}
