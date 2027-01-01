import { Checkbox, InlineField, Input } from '@webbpulse/ui';
import { useId, useState } from 'react';

import type { Monitor } from '../../api/schemas';
import { ErrorState, LoadingState } from '../../components/states';
import { useAllMonitors } from '../useAllMonitors';

/** One component the picker offers. */
interface ComponentOption {
  /** The monitor's ID. */
  readonly id: string;
  /** The monitor's name. */
  readonly name: string;
  /** What tells it from others of the same name. */
  readonly detail: string;
}

/**
 * Turns monitors into options, ordered by name.
 *
 * @param monitors - The monitors.
 * @returns The options.
 */
function optionsFrom(monitors: readonly Monitor[]): readonly ComponentOption[] {
  return monitors
    .map((monitor) => ({
      id: monitor.monitor_id,
      name: monitor.name,
      detail: monitor.check.url,
    }))
    .sort((a, b) => a.name.localeCompare(b.name));
}

/** Props for {@link ComponentPicker}. */
export interface ComponentPickerProps {
  /** The IDs of the chosen monitors. */
  readonly selected: readonly string[];
  /** Called with the IDs after a change. */
  readonly onChange: (selected: readonly string[]) => void;
  /** What is wrong with the choice, if anything. */
  readonly error?: string | undefined;
  /** The line shown while nothing is chosen. */
  readonly prompt?: string | undefined;
}

/**
 * Picks the monitors a window or an incident affects from a filterable list of
 * checkboxes. A chosen monitor the org no longer lists stays in view, so it can
 * be removed.
 *
 * @param props - The choice, its change handler, its error and its prompt.
 * @returns The picker.
 */
export function ComponentPicker({
  selected,
  onChange,
  error,
  prompt = 'Choose the affected monitors.',
}: ComponentPickerProps) {
  const { items, error: loadError, refetch } = useAllMonitors();
  const [filter, setFilter] = useState('');
  const errorId = useId();
  const isInvalid = error !== undefined;

  return (
    <fieldset
      className="wl-picker"
      aria-describedby={isInvalid ? errorId : undefined}
    >
      <legend className="wp-label">Affected components</legend>
      <div className="wl-picker-body">
        <p className="wl-picker-line" aria-live="polite">
          {selected.length === 0 ? prompt : `${selected.length} selected`}
        </p>
        {items === null ? (
          loadError === null ? (
            <LoadingState label="Loading components" rows={3} />
          ) : (
            <ErrorState
              error={loadError}
              fallback="The components could not be loaded."
              onRetry={refetch}
            />
          )
        ) : (
          <>
            <Input
              type="search"
              aria-label="Filter components"
              aria-invalid={isInvalid}
              placeholder="Filter by name or address"
              value={filter}
              onChange={(event) => {
                setFilter(event.target.value);
              }}
            />
            <OptionList
              options={optionsFrom(items)}
              filter={filter}
              selected={selected}
              onChange={onChange}
            />
          </>
        )}
        {isInvalid ? (
          <p id={errorId} className="wp-field-error" role="alert">
            {error}
          </p>
        ) : null}
      </div>
    </fieldset>
  );
}

/** Props for {@link OptionList}. */
interface OptionListProps {
  /** Every component the org has. */
  readonly options: readonly ComponentOption[];
  /** What the names and addresses are narrowed to. */
  readonly filter: string;
  /** The IDs of the chosen monitors. */
  readonly selected: readonly string[];
  /** Called with the IDs after a change. */
  readonly onChange: (selected: readonly string[]) => void;
}

/**
 * The checkboxes the filter leaves, or why there are none.
 *
 * @param props - The options, the filter and the choice.
 * @returns The list.
 */
function OptionList({ options, filter, selected, onChange }: OptionListProps) {
  const listed = new Set(options.map(({ id }) => id));
  const unlisted = selected
    .filter((id) => !listed.has(id))
    .map((id) => ({ id, name: 'Monitor no longer listed', detail: id }));
  const needle = filter.trim().toLowerCase();
  const shown = [...unlisted, ...options].filter(({ name, detail }) =>
    `${name}\n${detail}`.toLowerCase().includes(needle)
  );

  if (shown.length === 0) {
    return (
      <p className="wl-picker-line" role="status">
        {options.length === 0
          ? 'There are no monitors to choose from yet.'
          : 'No components match.'}
      </p>
    );
  }
  return (
    <ul className="wl-picker-list">
      {shown.map(({ id, name, detail }) => (
        <li key={id}>
          <InlineField label={name} hint={detail}>
            {(control) => (
              <Checkbox
                {...control}
                checked={selected.includes(id)}
                onCheckedChange={(checked) => {
                  onChange(
                    checked === true
                      ? [...selected, id]
                      : selected.filter((held) => held !== id)
                  );
                }}
              />
            )}
          </InlineField>
        </li>
      ))}
    </ul>
  );
}
