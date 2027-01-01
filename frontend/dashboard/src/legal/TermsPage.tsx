import {
  ContactLink,
  LegalList,
  LegalSection,
} from '@webbpulse/app-shell/legal';

import { GOVERNING_STATE, LEGAL_PARTY, PRIVACY_PATH } from './facts';
import { PublicPage } from './PublicPage';

/**
 * The terms of service: who the agreement is with, what an account may be used
 * for and the limits on what the service promises.
 *
 * @returns The page.
 */
export function TermsPage() {
  return (
    <PublicPage
      title="Terms of Service"
      summary="The rules for using Watchlamp, written to be read."
    >
      <LegalSection heading="1. Who we are">
        <p>
          These terms are an agreement between you and {LEGAL_PARTY} (“we”),
          which runs Watchlamp. By using Watchlamp you agree to them. If you use
          it for an organization, you agree on its behalf. Questions go to{' '}
          <ContactLink />.
        </p>
      </LegalSection>

      <LegalSection heading="2. The service">
        <p>
          Watchlamp checks the URLs you give it on a schedule, records the
          results, opens an incident when a check fails, sends alerts to the
          destinations you choose, and publishes status pages. It is under
          active development, so features change and the service may be
          unavailable at times.
        </p>
        <p>
          Checks and alerts can be late, wrong or missing. Do not rely on
          Watchlamp as the only safeguard where a missed alert could cause
          injury or serious loss.
        </p>
      </LegalSection>

      <LegalSection heading="3. Your account">
        <LegalList>
          <li>You must be at least 16 to use Watchlamp.</li>
          <li>
            Accounts are not open to public registration yet, and paid plans are
            not on sale. We will not charge you without your agreement.
          </li>
          <li>
            Keep your password to yourself. You are responsible for what happens
            under your account. Tell us at <ContactLink /> if you think someone
            else has access to it.
          </li>
        </LegalList>
      </LegalSection>

      <LegalSection heading="4. Acceptable use">
        <p>Do not use Watchlamp to:</p>
        <LegalList>
          <li>
            monitor a site or service you do not own or have permission to
            check;
          </li>
          <li>overload, attack or probe the security of any system;</li>
          <li>
            send alerts to people who have not agreed to receive them, or send
            spam or advertising;
          </li>
          <li>
            break the law, infringe someone else’s rights, or publish misleading
            or harmful content on a status page;
          </li>
          <li>
            access data that is not yours or get around the limits of the
            service.
          </li>
        </LegalList>
        <p>
          We may suspend or close an account that does, and we will tell you why
          when we can.
        </p>
      </LegalSection>

      <LegalSection heading="5. Your content">
        <p>
          You own what you put into Watchlamp. You give us permission only to
          store, process and show it as running the service requires, which
          includes publishing the status pages you create and sending alerts to
          the destinations you choose. The{' '}
          <a href={PRIVACY_PATH}>Privacy Policy</a> explains how we handle it.
        </p>
      </LegalSection>

      <LegalSection heading="6. Other services">
        <p>
          Connecting Linear, Standupless or a webhook is optional. Your use of
          those services stays under their own terms.
        </p>
      </LegalSection>

      <LegalSection heading="7. Ending your use">
        <p>
          You can stop using Watchlamp at any time and ask us to delete your
          account. We may wind the service down; if we do, we will give
          reasonable notice before it closes.
        </p>
      </LegalSection>

      <LegalSection heading="8. No warranty">
        <p>
          To the extent the law allows, Watchlamp is offered as is and as
          available, without any warranty, and there is no service level
          commitment.
        </p>
      </LegalSection>

      <LegalSection heading="9. Limits on liability">
        <p>
          To the extent the law allows, we are not liable for indirect or
          consequential losses, or for lost data, profits or business, arising
          from your use of Watchlamp, including a late, wrong or missing alert.
        </p>
      </LegalSection>

      <LegalSection heading="10. Governing law">
        <p>
          These terms are governed by the laws of the State of {GOVERNING_STATE}
          , United States, without regard to its conflict-of-laws rules. Please
          write to us first so we can try to resolve a dispute informally. Any
          dispute that remains will be resolved in the state or federal courts
          located in {GOVERNING_STATE}.
        </p>
      </LegalSection>

      <LegalSection heading="11. Changes">
        <p>
          When these terms change, the effective date above changes with them.
          Using Watchlamp after a change means you accept the new terms.
        </p>
      </LegalSection>
    </PublicPage>
  );
}
