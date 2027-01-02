import { Input } from '@webbpulse/ui';
import { useCallback, useEffect, useState } from 'react';

import { StatusGlyph } from '../../../../brand/StatusGlyph';
import { STATE_LABELS } from '../display';
import {
  FILTER_STATES,
  MAX_SEARCH_LENGTH,
  normalizeSearch,
  SEARCH_DELAY_MS,
  toggleState,
  type MonitorFilter,
} from './filterState';
import './filters.css';

/** Props for {@link SearchBox}. */
interface SearchBoxProps {
  /** The search the list shows. */
  readonly search: string;
  /** Searches for something else. */
  readonly onSearch: (search: string) => void;
}

/**
 * The search box. It searches once typing pauses, and takes on a search that
 * changed elsewhere, such as by going back, without losing what is being
 * typed when its own search arrives.
 *
 * @param props - The search shown and how to change it.
 * @returns The box.
 */
function SearchBox({ search, onSearch }: SearchBoxProps) {
  const [draft, setDraft] = useState(search);
  const [shown, setShown] = useState(search);
  const [sent, setSent] = useState(search);
  if (search !== shown) {
    setShown(search);
    if (search !== sent) {
      setSent(search);
      setDraft(search);
    }
  }

  const wanted = normalizeSearch(draft);
  useEffect(() => {
    if (wanted === sent) {
      return;
    }
    const timer = setTimeout(() => {
      setSent(wanted);
      onSearch(wanted);
    }, SEARCH_DELAY_MS);
    return () => {
      clearTimeout(timer);
    };
  }, [wanted, sent, onSearch]);

  return (
    <Input
      type="search"
      className="wl-monitor-search"
      aria-label="Search monitors"
      placeholder="Search by name or address"
      maxLength={MAX_SEARCH_LENGTH}
      value={draft}
      onChange={(event) => {
        setDraft(event.target.value);
      }}
    />
  );
}

/** Props for {@link Filters}. */
export interface FiltersProps {
  /** The filters the list shows. */
  readonly filter: MonitorFilter;
  /** Changes some of the filters and keeps the rest. */
  readonly onChange: (change: Partial<MonitorFilter>) => void;
}

/**
 * The monitor list's search box and a chip for each state. Several chips can
 * be on at once; with none on, every state is listed.
 *
 * @param props - The filters and how to change them.
 * @returns The controls.
 */
export function Filters({ filter, onChange }: FiltersProps) {
  const onSearch = useCallback(
    (search: string) => {
      onChange({ search });
    },
    [onChange]
  );
  return (
    <div className="wl-monitor-filters" role="group" aria-label="Filters">
      <SearchBox search={filter.search} onSearch={onSearch} />
      <div className="wl-filter-chips">
        {FILTER_STATES.map((state) => (
          <button
            key={state}
            type="button"
            className="wl-filter-chip"
            data-state={state}
            aria-pressed={filter.states.includes(state)}
            onClick={() => {
              onChange({ states: toggleState(filter.states, state) });
            }}
          >
            <StatusGlyph status={state} />
            {STATE_LABELS[state]}
          </button>
        ))}
      </div>
    </div>
  );
}
