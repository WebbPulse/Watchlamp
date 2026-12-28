/**
 * What a custom domain's state means and what to do about it.
 */

import type { CustomDomainStatus } from '../../api/schemas';
import type { StatusGlyphProps } from '../../../../brand/StatusGlyph';

/** A custom domain's state in words. */
export interface DomainDescription {
  /** The glyph and colour the state is drawn with. */
  readonly glyph: StatusGlyphProps['status'];
  /** The state's name. */
  readonly label: string;
  /** What it means and whose turn it is. */
  readonly detail: string;
}

/** Why a domain waits on its owner, by the API's reason. */
const PENDING_DETAILS: Readonly<Record<string, string>> = {
  cname_missing:
    'The page record below was not found. Add it at your DNS provider.',
  cname_mismatch:
    'The domain points somewhere else. Change its record to the page record below.',
  validation_record_missing:
    'The page record is in place. Add the certificate record below as well.',
};

/** Why a domain waits on Watchlamp, by the API's reason. */
const VALIDATING_DETAILS: Readonly<Record<string, string>> = {
  certificate_not_requested:
    'The page record is in place. Watchlamp still has to request a certificate for the domain. You may then need to add a certificate record, which will appear here.',
  certificate_not_attached:
    'Your DNS records are in place. Watchlamp still has to put the certificate into use.',
  route_pending:
    'Your DNS records are in place. Watchlamp is connecting the domain to this page.',
};

/**
 * Describes a custom domain's state. A reason this build does not know still
 * says whose turn it is.
 *
 * @param status - The state, or null when it could not be checked.
 * @returns The description.
 */
export function describeDomain(
  status: CustomDomainStatus | null
): DomainDescription {
  if (status === null) {
    return {
      glyph: 'unknown',
      label: 'Could not check',
      detail:
        'The domain’s DNS or certificate could not be checked just now. This does not mean anything is wrong with it.',
    };
  }
  const reason = status.reason ?? '';
  switch (status.state) {
    case 'pending_dns':
      return {
        glyph: 'degraded',
        label: 'Waiting for DNS',
        detail:
          PENDING_DETAILS[reason] ??
          'Add the records below at your DNS provider.',
      };
    case 'validating':
      return {
        glyph: 'paused',
        label: 'Setting up',
        detail:
          VALIDATING_DETAILS[reason] ??
          'Your DNS records are in place. Watchlamp is finishing the setup.',
      };
    case 'active':
      return {
        glyph: 'up',
        label: 'Live',
        detail: 'Visitors can open this status page at the domain.',
      };
    case 'failed':
      return {
        glyph: 'down',
        label: 'Failed',
        detail:
          reason === ''
            ? 'The certificate for the domain could not be issued.'
            : `The certificate for the domain could not be issued. Reason: ${reason}.`,
      };
  }
}

/**
 * Whether the page record is what is missing, so that hints about records
 * that never resolve as a CNAME are worth showing.
 *
 * @param status - The state, or null when it could not be checked.
 * @returns True while the page record is missing or points elsewhere.
 */
export function needsPageRecord(status: CustomDomainStatus | null): boolean {
  return (
    status?.state === 'pending_dns' &&
    status.reason !== 'validation_record_missing'
  );
}
