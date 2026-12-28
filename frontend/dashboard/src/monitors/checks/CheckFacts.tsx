import { StatusGlyph } from '../../../../brand/StatusGlyph';
import { formatMs } from '../config';
import { STATE_LABELS } from '../display';
import './checks.css';
import type { CheckResult } from './schemas';
import { describeFailure, formatCheckedAt } from './words';

/** Props for {@link CheckFacts}. */
export interface CheckFactsProps {
  /** The check. */
  readonly check: CheckResult;
}

/**
 * One check on a line: what it found, when it ran, the status code, the
 * response time and the region, then why it failed when it did. The outcome
 * is a shape and a word as well as a colour.
 *
 * @param props - The check.
 * @returns The facts, as phrasing content.
 */
export function CheckFacts({ check }: CheckFactsProps) {
  const failure = describeFailure(check);
  return (
    <span className="wl-check">
      <span className="wl-state" data-state={check.outcome}>
        <StatusGlyph status={check.outcome} />
        {STATE_LABELS[check.outcome]}
      </span>
      <time className="wl-check-when wl-num" dateTime={check.checked_at}>
        {formatCheckedAt(check)}
      </time>
      <span className="wl-check-code wl-num">
        <span className="wl-visually-hidden">Status code </span>
        {check.status_code ?? 'No response'}
      </span>
      <span className="wl-check-latency wl-num">
        <span className="wl-visually-hidden">Response time </span>
        {formatMs(check.latency_ms)}
      </span>
      <span className="wl-check-region wl-mono">
        <span className="wl-visually-hidden">Region </span>
        {check.region}
      </span>
      {failure === null && !check.in_maintenance ? null : (
        <span className="wl-check-note">
          {[failure, check.in_maintenance ? 'During maintenance' : null]
            .filter((note) => note !== null)
            .join(' · ')}
        </span>
      )}
    </span>
  );
}
