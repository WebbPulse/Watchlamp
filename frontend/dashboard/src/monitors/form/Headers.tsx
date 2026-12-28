import { Button, Field, Input } from '@webbpulse/ui';
import { useId, useRef } from 'react';
import { flushSync } from 'react-dom';

import {
  addHeaderRow,
  type HeaderRow,
  type HeaderRowErrors,
} from './headerRows';

/** Props for {@link Headers}. */
export interface HeadersProps {
  /** The headers. */
  readonly rows: readonly HeaderRow[];
  /** The messages to show, by row id. */
  readonly errors: ReadonlyMap<number, HeaderRowErrors>;
  /** Why the API refused the headers, if it did. */
  readonly refusal: string | undefined;
  /** Called with the rows after an edit. */
  readonly onChange: (rows: readonly HeaderRow[]) => void;
}

/** Props for {@link HeaderRowFields}. */
interface HeaderRowFieldsProps {
  /** The header. */
  readonly row: HeaderRow;
  /** What needs fixing in it. */
  readonly errors: HeaderRowErrors | undefined;
  /** Called with the header after an edit. */
  readonly onChange: (row: HeaderRow) => void;
  /** Called to take the header off the monitor. */
  readonly onRemove: () => void;
}

/**
 * One header. A stored one shows its name and that a value is set, never the
 * value, with buttons to replace or remove it.
 *
 * @param props - The header, its errors and the handlers.
 * @returns The list item.
 */
function HeaderRowFields({
  row,
  errors,
  onChange,
  onRemove,
}: HeaderRowFieldsProps) {
  const valueInput = useRef<HTMLInputElement>(null);
  const replaceButton = useRef<HTMLButtonElement>(null);
  const label = row.name.trim() === '' ? 'new header' : row.name.trim();

  /**
   * Types a new value, or goes back to the stored one, and moves focus to
   * the control that took the place of the one pressed.
   *
   * @param value - The new value, or null for the stored one.
   */
  const switchTo = (value: string | null) => {
    flushSync(() => {
      onChange({ ...row, value });
    });
    (value === null ? replaceButton : valueInput).current?.focus();
  };

  const remove = (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      aria-label={`Remove ${label}`}
      onClick={onRemove}
    >
      Remove
    </Button>
  );

  if (row.value === null) {
    return (
      <li className="wl-monitor-header" data-stored>
        <span className="wl-monitor-header-name wl-break">{row.name}</span>
        <span className="wl-channel-note">Value set</span>
        <span className="wl-monitor-header-actions">
          <Button
            ref={replaceButton}
            type="button"
            variant="secondary"
            size="sm"
            aria-label={`Replace ${label}`}
            onClick={() => {
              switchTo('');
            }}
          >
            Replace
          </Button>
          {remove}
        </span>
      </li>
    );
  }

  return (
    <li className="wl-monitor-header">
      {row.isStored ? null : (
        <Field label="Header" required error={errors?.name}>
          {(control) => (
            <Input
              {...control}
              autoComplete="off"
              autoCapitalize="none"
              spellCheck={false}
              value={row.name}
              onChange={(event) => {
                onChange({ ...row, name: event.target.value });
              }}
            />
          )}
        </Field>
      )}
      <Field
        label={row.isStored ? `New value for ${row.name}` : 'Value'}
        required
        error={errors?.value}
      >
        {(control) => (
          <Input
            {...control}
            ref={valueInput}
            type="password"
            autoComplete="off"
            spellCheck={false}
            data-1p-ignore
            data-lpignore="true"
            value={row.value ?? ''}
            onChange={(event) => {
              onChange({ ...row, value: event.target.value });
            }}
          />
        )}
      </Field>
      <span className="wl-monitor-header-actions">
        {row.isStored ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-label={`Keep the current value of ${label}`}
            onClick={() => {
              switchTo(null);
            }}
          >
            Keep current
          </Button>
        ) : null}
        {remove}
      </span>
    </li>
  );
}

/**
 * The headers a check sends. Values can be written but never read back.
 *
 * @param props - The headers, what needs fixing and the change handler.
 * @returns The section.
 */
export function Headers({ rows, errors, refusal, onChange }: HeadersProps) {
  const headingId = useId();
  const list = useRef<HTMLUListElement>(null);
  const addButton = useRef<HTMLButtonElement>(null);

  return (
    <div
      role="group"
      aria-labelledby={headingId}
      className="wl-monitor-section"
    >
      <h2 id={headingId} className="wl-section-title">
        Request headers
      </h2>
      <p className="wl-channel-note">
        Sent with every check. A saved value is never shown again.
      </p>
      {refusal === undefined ? null : (
        <p className="wl-problem" role="alert">
          {refusal}
        </p>
      )}
      {rows.length === 0 ? null : (
        <ul ref={list} className="wl-monitor-headers">
          {rows.map((row) => (
            <HeaderRowFields
              key={row.id}
              row={row}
              errors={errors.get(row.id)}
              onChange={(changed) => {
                onChange(
                  rows.map((item) => (item.id === row.id ? changed : item))
                );
              }}
              onRemove={() => {
                onChange(rows.filter((item) => item.id !== row.id));
                addButton.current?.focus();
              }}
            />
          ))}
        </ul>
      )}
      <Button
        ref={addButton}
        type="button"
        variant="secondary"
        size="sm"
        className="wl-monitor-header-add"
        onClick={() => {
          flushSync(() => {
            onChange(addHeaderRow(rows));
          });
          list.current?.lastElementChild?.querySelector('input')?.focus();
        }}
      >
        Add header
      </Button>
    </div>
  );
}
