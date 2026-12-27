import { Spinner } from '@webbpulse/ui';

/**
 * What every route shows until the first session check settles, so neither the
 * dashboard nor the sign-in form flashes at the wrong visitor.
 *
 * @returns The spinner.
 */
export function SessionPending() {
  return (
    <div className="wl-session-pending" data-testid="session-pending">
      <Spinner size="lg" label="Checking your session" />
    </div>
  );
}
