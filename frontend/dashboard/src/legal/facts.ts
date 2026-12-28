/** The address for support, privacy, legal and security questions. */
export const CONTACT_EMAIL = 'tyler@webbpulse.com';

/** Who runs Watchlamp and is the other party to its terms. */
export const LEGAL_PARTY = 'Tyler Webb, doing business as WebbPulse';

/** The state whose law governs the terms. */
export const GOVERNING_STATE = 'California';

/** The day the current privacy policy and terms took effect. */
export const EFFECTIVE_DATE = 'December 27, 2026';

/** {@link EFFECTIVE_DATE} as `YYYY-MM-DD`. */
export const EFFECTIVE_DATE_ISO = '2026-12-27';

/** The route of the privacy policy. */
export const PRIVACY_PATH = '/privacy';

/** The route of the terms of service. */
export const TERMS_PATH = '/terms';

/** The route of the contact page. */
export const CONTACT_PATH = '/contact';

/** A link to one of the public pages. */
export interface PublicLink {
  /** The page's route. */
  readonly href: string;
  /** The link text. */
  readonly label: string;
}

/** The public pages every signed-out page links to, in order. */
export const PUBLIC_LINKS: readonly PublicLink[] = [
  { href: PRIVACY_PATH, label: 'Privacy' },
  { href: TERMS_PATH, label: 'Terms' },
  { href: CONTACT_PATH, label: 'Contact' },
];
