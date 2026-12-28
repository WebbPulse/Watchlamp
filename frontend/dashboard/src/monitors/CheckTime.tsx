import {
  formatDateTime,
  formatRelative,
  useNow,
} from '@webbpulse/app-shell/time';
import { Tooltip } from '@webbpulse/ui';

/** How often the relative time is worded again, in milliseconds. */
const TICK_MS = 30_000;

/** Props for {@link CheckTime}. */
export interface CheckTimeProps {
  /** When the check ran, as an ISO timestamp. */
  readonly value: string;
}

/**
 * When a check ran, as a relative time that keeps itself current. The exact
 * time shows on hover and, because the element takes keyboard focus, on focus.
 *
 * @param props - The check's time.
 * @returns The time element with its tooltip.
 */
export function CheckTime({ value }: CheckTimeProps) {
  const now = useNow(TICK_MS);
  return (
    <Tooltip text={formatDateTime(value)}>
      <time dateTime={value} tabIndex={0} className="wl-num">
        {formatRelative(value, { now })}
      </time>
    </Tooltip>
  );
}
