import { Button, Field, Input } from '@webbpulse/ui';
import { useId, useRef, type ReactNode } from 'react';
import { flushSync } from 'react-dom';

import type { SecretFieldState } from './useSecret';

/** Props for {@link SecretField}. */
export interface SecretFieldProps {
  /** The setting's label. */
  readonly label: string;
  /** A sentence under the input. */
  readonly hint: ReactNode;
  /** Whether what is typed is hidden or readable while typing. */
  readonly inputType: 'password' | 'url';
  /** The setting. */
  readonly field: SecretFieldState;
}

/**
 * A setting that can be written but never read back. A stored one shows only
 * that it is set, with a button to replace it.
 *
 * @param props - The label, hint, input type and setting.
 * @returns The field.
 */
export function SecretField({
  label,
  hint,
  inputType,
  field: { isSet, value, problem, inputRef, onChange },
}: SecretFieldProps) {
  const labelId = useId();
  const replaceRef = useRef<HTMLButtonElement>(null);

  if (isSet && value === null) {
    return (
      <div className="wl-secret" role="group" aria-labelledby={labelId}>
        <span id={labelId} className="wl-secret-label">
          {label}
        </span>
        <span className="wl-channel-note">
          Set. It cannot be shown, only replaced.
        </span>
        <Button
          ref={replaceRef}
          type="button"
          variant="secondary"
          size="sm"
          aria-label={`Replace ${label}`}
          onClick={() => {
            flushSync(() => {
              onChange('');
            });
            inputRef.current?.focus();
          }}
        >
          Replace
        </Button>
      </div>
    );
  }

  return (
    <Field label={label} required error={problem} hint={hint}>
      {(control) => (
        <div className={isSet ? 'wl-recipient-add' : undefined}>
          <Input
            {...control}
            ref={inputRef}
            type={inputType}
            value={value ?? ''}
            autoComplete="off"
            spellCheck={false}
            data-1p-ignore
            data-lpignore="true"
            onChange={(event) => {
              onChange(event.target.value);
            }}
          />
          {isSet ? (
            <Button
              type="button"
              variant="ghost"
              aria-label={`Keep the current ${label}`}
              onClick={() => {
                flushSync(() => {
                  onChange(null);
                });
                replaceRef.current?.focus();
              }}
            >
              Keep current
            </Button>
          ) : null}
        </div>
      )}
    </Field>
  );
}
