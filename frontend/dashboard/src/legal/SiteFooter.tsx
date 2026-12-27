import { ContactLink, LegalFooter } from '@webbpulse/app-shell/legal';

import { CONTACT_EMAIL, PUBLIC_LINKS } from './facts';

/**
 * The footer of every signed-out page: who runs Watchlamp, the contact address
 * and the privacy, terms and contact pages.
 *
 * @returns The footer.
 */
export function SiteFooter() {
  return (
    <LegalFooter
      links={PUBLIC_LINKS}
      classNames={{ footer: 'wl-footer', nav: 'wl-footer-nav' }}
    >
      <p className="wl-footer-line">
        Watchlamp is a WebbPulse product. <ContactLink email={CONTACT_EMAIL} />
      </p>
    </LegalFooter>
  );
}
