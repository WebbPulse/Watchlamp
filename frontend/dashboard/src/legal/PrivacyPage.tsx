import {
  ContactLink,
  LegalList,
  LegalSection,
} from '@webbpulse/app-shell/legal';

import { LEGAL_PARTY, TERMS_PATH } from './facts';
import { PublicPage } from './PublicPage';

/**
 * The privacy policy: what Watchlamp stores, where, for how long, who else
 * receives it and how to have it deleted.
 *
 * @returns The page.
 */
export function PrivacyPage() {
  return (
    <PublicPage
      title="Privacy Policy"
      summary="What Watchlamp collects, why, where it is kept, and how to get it deleted."
    >
      <LegalSection heading="1. Who runs Watchlamp">
        <p>
          Watchlamp is an uptime monitoring service run by {LEGAL_PARTY} (“we”).
          Questions about this policy go to <ContactLink />.
        </p>
      </LegalSection>

      <LegalSection heading="2. What we collect">
        <LegalList>
          <li>
            <strong>Account details:</strong> your email address, a hash of your
            password, and the organization your account belongs to.
          </li>
          <li>
            <strong>Sign-in records:</strong> for each session, the IP address
            and the browser and platform it came from. For each sign-in attempt,
            the email address, IP address, browser user agent and whether it
            worked. We use these to keep accounts secure.
          </li>
          <li>
            <strong>Monitors:</strong> the name, URL, request method, headers,
            body and rules of each check you set up. Header values are encrypted
            before they are stored and are never shown again.
          </li>
          <li>
            <strong>Check results:</strong> when a check ran and from which
            region, whether it passed, the status code, timings, the final URL
            and any error. The content of the response is read to test your
            rules and is not stored.
          </li>
          <li>
            <strong>Incidents, maintenance windows and status pages:</strong>{' '}
            what Watchlamp records when a monitor fails, and what you write.
            Status pages you create are public.
          </li>
          <li>
            <strong>Alert destinations:</strong> the email addresses, webhook
            URLs and Linear or Standupless connections you add, and whether each
            alert was delivered. Webhook URLs, signing secrets, integration keys
            and access tokens are encrypted before they are stored.
          </li>
          <li>
            <strong>Operational logs:</strong> request logs, error reports and
            traces, which include IP addresses and account identifiers.
          </li>
        </LegalList>
        <p>
          We use this data only to run, secure and support Watchlamp. We do not
          use analytics, advertising or tracking tools, and we do not sell your
          data or share it for marketing.
        </p>
      </LegalSection>

      <LegalSection heading="3. Email we send">
        <p>
          Watchlamp sends service email only: a request to confirm an address,
          and alerts when an incident opens or resolves. If someone adds your
          address to an alert, we email you a confirmation link, and you get no
          alerts unless you confirm. To stop alerts you confirmed, ask the
          person who set them up or write to <ContactLink />. We send no
          marketing email.
        </p>
      </LegalSection>

      <LegalSection heading="4. Where it lives and who else receives it">
        <p>
          Watchlamp runs on Amazon Web Services in the United States. Data is
          stored in the US West (Oregon) region and encrypted in transit and at
          rest. A failing check may be run again from the US East (N. Virginia)
          region to confirm it.
        </p>
        <LegalList>
          <li>
            <strong>Amazon Web Services</strong> is our only subprocessor. It
            provides hosting, the database, content delivery, and email through
            Amazon SES.
          </li>
          <li>
            <strong>Destinations you choose:</strong> Linear, Standupless and
            your own webhook endpoints receive incident details only when you
            connect them. Standupless is also run by WebbPulse.
          </li>
          <li>
            <strong>The sites you monitor</strong> receive the requests you
            configure, including their headers and body.
          </li>
        </LegalList>
        <p>
          We may also disclose data when the law requires it. No other third
          party receives your data.
        </p>
      </LegalSection>

      <LegalSection heading="5. Cookies and browser storage">
        <p>
          Watchlamp shows no cookie banner because it stores only what the
          service needs or a choice you made:
        </p>
        <LegalList>
          <li>
            One cookie, <code>wp_refresh</code>, keeps you signed in. It is
            HttpOnly and Secure, and is removed when you sign out. A session
            ends after 30 days without use, and after 90 days at most.
          </li>
          <li>Local storage remembers your light or dark theme.</li>
        </LegalList>
        <p>There are no analytics, advertising or third-party cookies.</p>
      </LegalSection>

      <LegalSection heading="6. How long we keep it">
        <LegalList>
          <li>Check results: 30 days after the check ran.</li>
          <li>Daily uptime totals for status pages: about 97 days.</li>
          <li>Sign-in attempts: 30 days.</li>
          <li>Operational logs: 7 days. Request traces: 30 days.</li>
          <li>Alerts that could not be delivered: up to 14 days in a queue.</li>
          <li>
            Monitors, maintenance windows, status pages and alert destinations:
            until you delete them.
          </li>
          <li>
            Your account, incidents, alert delivery records and email
            confirmations: until you ask us to delete them.
          </li>
          <li>Database backups: up to 35 days.</li>
        </LegalList>
        <p>
          Expired records are removed automatically, usually within a few days
          of the times above.
        </p>
      </LegalSection>

      <LegalSection heading="7. Your choices and rights">
        <p>
          Wherever you live, you can ask for a copy of your data, a correction,
          or the deletion of your account and everything in it. Email{' '}
          <ContactLink /> from the address on the account and expect a reply
          within 30 days. If you only receive alerts, you can ask us to delete
          your address the same way. Deleted data leaves the backups as they age
          out.
        </p>
      </LegalSection>

      <LegalSection heading="8. Children">
        <p>
          Watchlamp is not meant for anyone under 16, and we do not knowingly
          collect data from them.
        </p>
      </LegalSection>

      <LegalSection heading="9. Security">
        <p>
          If you find a security issue, please report it privately to{' '}
          <ContactLink /> with enough detail to reproduce it, and give us a
          reasonable chance to fix it before sharing it. Please do not access
          other people’s data or disrupt the service while testing.
        </p>
      </LegalSection>

      <LegalSection heading="10. Changes">
        <p>
          When this policy changes, the effective date above changes with it.
          See also the <a href={TERMS_PATH}>Terms of Service</a>.
        </p>
      </LegalSection>
    </PublicPage>
  );
}
