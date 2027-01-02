/**
 * The identity issuer's password policy, checked before a password is sent. A
 * password reset link is spent before the issuer reads the password, so a
 * password refused there costs the visitor the link.
 */

/** The fewest characters a password may have. */
export const MIN_PASSWORD_CHARACTERS = 8;

/** The most UTF-8 bytes a password may take. */
export const MAX_PASSWORD_BYTES = 72;

/** The rule as the password field states it. */
export const PASSWORD_HINT = `At least ${String(MIN_PASSWORD_CHARACTERS)} characters.`;

/**
 * Says why the issuer would refuse a password. It measures the NFKC form, as
 * the issuer does.
 *
 * @param password - The password as typed.
 * @returns The sentence to show, or null when the password is acceptable.
 */
export function describePasswordProblem(password: string): string | null {
  const normalised = password.normalize('NFKC');
  if (Array.from(normalised).length < MIN_PASSWORD_CHARACTERS) {
    return `Use at least ${String(MIN_PASSWORD_CHARACTERS)} characters.`;
  }
  return new TextEncoder().encode(normalised).length > MAX_PASSWORD_BYTES
    ? 'That password is too long. Use a shorter one.'
    : null;
}
