import { ContactLink, LegalSection } from '@webbpulse/app-shell/legal';

import { LEGAL_PARTY, PRIVACY_PATH } from './facts';
import { PublicPage } from './PublicPage';

/**
 * The contact page: what Watchlamp is, who runs it and the one address for
 * every question.
 *
 * @returns The page.
 */
export function ContactPage() {
  return (
    <PublicPage
      title="Contact"
      dateLabel="Updated"
      summary="One address for support, privacy, security and everything else."
    >
      <LegalSection heading="Email">
        <p className="wl-contact-address">
          <ContactLink />
        </p>
      </LegalSection>

      <LegalSection heading="Who you are writing to">
        <p>
          Watchlamp checks websites and APIs on a schedule, alerts the people
          who run them when one fails, and publishes status pages. It is run by{' '}
          {LEGAL_PARTY}.
        </p>
      </LegalSection>

      <LegalSection heading="Alert email">
        <p>
          Watchlamp sends alerts only to addresses that confirmed they want
          them. If you got a confirmation you did not expect, ignore it and you
          will get no alerts. To stop alerts or report unwanted email, write to
          the address above.
        </p>
      </LegalSection>

      <LegalSection heading="Privacy and security">
        <p>
          Send data requests, deletion requests and vulnerability reports to the
          same address. The <a href={PRIVACY_PATH}>Privacy Policy</a> says what
          is collected and how long it is kept.
        </p>
      </LegalSection>
    </PublicPage>
  );
}
