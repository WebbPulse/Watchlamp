/** The check history's filters, kept in the page's query string. */

import type { SelectOption } from '@webbpulse/ui';

import type { CheckFilter } from '../checks/api';
import { checkOutcomeSchema } from '../checks/schemas';
import { STATE_LABELS } from '../display';

/** The option that filters nothing. It is never written to the URL. */
export const ANY = 'any';

/** The regions Watchlamp checks from: the first checks, the second confirms. */
const CHECK_REGIONS: readonly string[] = ['us-west-2', 'us-east-1'];

/** The outcomes to choose from. */
export const OUTCOME_OPTIONS: readonly SelectOption[] = [
  { value: ANY, label: 'Any outcome' },
  ...checkOutcomeSchema.options.map((outcome) => ({
    value: outcome,
    label: STATE_LABELS[outcome],
  })),
];

/** The regions to choose from. */
export const REGION_OPTIONS: readonly SelectOption[] = [
  { value: ANY, label: 'Any region' },
  ...CHECK_REGIONS.map((region) => ({ value: region, label: region })),
];

/**
 * Reads the filters from the query string. A value that is not on offer is
 * ignored, so an edited link still opens.
 *
 * @param params - The query string.
 * @returns The filters.
 */
export function readFilters(params: URLSearchParams): CheckFilter {
  const outcome = checkOutcomeSchema.safeParse(params.get('outcome'));
  const region = params.get('region');
  return {
    ...(outcome.success ? { outcome: outcome.data } : {}),
    ...(region !== null && CHECK_REGIONS.includes(region) ? { region } : {}),
  };
}

/**
 * Writes one filter to the query string, leaving everything else in it.
 *
 * @param params - The query string.
 * @param name - The filter.
 * @param value - The option chosen.
 * @returns The new query string.
 */
export function withFilter(
  params: URLSearchParams,
  name: keyof CheckFilter,
  value: string
): URLSearchParams {
  const next = new URLSearchParams(params);
  if (value === ANY) {
    next.delete(name);
  } else {
    next.set(name, value);
  }
  return next;
}
