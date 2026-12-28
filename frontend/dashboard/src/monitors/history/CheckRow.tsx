import { formatDateTime } from '@webbpulse/app-shell/time';

import { CheckFacts } from '../checks/CheckFacts';
import type { CheckResult, CheckTimings } from '../checks/schemas';
import { formatMs } from '../config';

/** The phases of a request in the order they happen. */
const PHASES: readonly (readonly [keyof CheckTimings, string])[] = [
  ['dns_ms', 'DNS lookup'],
  ['connect_ms', 'Connect'],
  ['tls_ms', 'TLS handshake'],
  ['ttfb_ms', 'First byte'],
];

/** Props for {@link CheckRow}. */
export interface CheckRowProps {
  /** The check. */
  readonly check: CheckResult;
}

/**
 * One check of the history. It opens to the exact time, why the check ran and
 * how long each phase of the request took.
 *
 * @param props - The check.
 * @returns The row.
 */
export function CheckRow({ check }: CheckRowProps) {
  return (
    <details className="wl-check-row">
      <summary>
        <CheckFacts check={check} />
      </summary>
      <dl className="wl-check-detail wl-num">
        <div>
          <dt>Checked at</dt>
          <dd>
            {formatDateTime(check.checked_at, {
              dateStyle: 'medium',
              timeStyle: 'long',
              timeZone: 'UTC',
            })}
          </dd>
        </div>
        <div>
          <dt>Kind</dt>
          <dd>
            {check.role === 'primary'
              ? 'Scheduled check'
              : 'Confirmation of a failed check'}
          </dd>
        </div>
        {PHASES.map(([phase, label]) => {
          const ms = check.timings[phase] ?? null;
          return (
            <div key={phase}>
              <dt>{label}</dt>
              <dd>{ms === null ? 'Not measured' : formatMs(ms)}</dd>
            </div>
          );
        })}
      </dl>
    </details>
  );
}
