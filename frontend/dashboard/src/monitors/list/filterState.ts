/** The monitor list's filters, kept in the page's query string. */

import type { MonitorListFilter } from '../../api/client';
import type { Monitor } from '../../api/schemas';

/** The states the list offers a chip for, the ones needing a look first. */
export const FILTER_STATES = [
  'down',
  'degraded',
  'up',
  'paused',
] as const satisfies readonly Monitor['state'][];

/** A state with a chip. */
export type FilterState = (typeof FILTER_STATES)[number];

/** The longest search the API accepts. */
export const MAX_SEARCH_LENGTH = 200;

/** How long typing pauses before the list searches, in milliseconds. */
export const SEARCH_DELAY_MS = 300;

/** What the page's query string asks the list for. */
export interface MonitorFilter extends MonitorListFilter {
  readonly states: readonly FilterState[];
  readonly search: string;
}

/**
 * Trims a search the way the API does and cuts it to the longest it accepts.
 *
 * @param text - The text as typed.
 * @returns The search, empty when there is nothing to search for.
 */
export function normalizeSearch(text: string): string {
  return text.trim().slice(0, MAX_SEARCH_LENGTH).trim();
}

/**
 * Reads the filters from the query string. A state that is not on offer is
 * ignored, so an edited link still opens.
 *
 * @param params - The query string.
 * @returns The filters.
 */
export function readFilter(params: URLSearchParams): MonitorFilter {
  const asked = (params.get('state') ?? '').split(',');
  return {
    states: FILTER_STATES.filter((state) => asked.includes(state)),
    search: normalizeSearch(params.get('q') ?? ''),
  };
}

/**
 * Writes the filters to the query string, leaving everything else in it.
 *
 * @param params - The query string.
 * @param change - The filters to replace; one left out is kept.
 * @returns The new query string.
 */
export function withFilter(
  params: URLSearchParams,
  change: Partial<MonitorFilter>
): URLSearchParams {
  const { states, search } = { ...readFilter(params), ...change };
  const next = new URLSearchParams(params);
  next.delete('state');
  next.delete('q');
  if (states.length > 0) {
    next.set('state', states.join(','));
  }
  if (search !== '') {
    next.set('q', search);
  }
  return next;
}

/**
 * Turns one state on or off.
 *
 * @param states - The states chosen.
 * @param state - The state to flip.
 * @returns The states chosen after it, in the order the chips are drawn.
 */
export function toggleState(
  states: readonly FilterState[],
  state: FilterState
): readonly FilterState[] {
  return FILTER_STATES.filter(
    (offered) => states.includes(offered) !== (offered === state)
  );
}

/**
 * Names the list a filter reads, so each keeps its own rows and total.
 *
 * @param filter - The filters.
 * @returns The name, empty for the unfiltered list.
 */
export function filterKey(filter: MonitorFilter): string {
  return withFilter(new URLSearchParams(), filter).toString();
}
