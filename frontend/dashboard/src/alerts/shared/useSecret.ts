import { useRef, useState, type RefObject } from 'react';

import type { AlertChannel } from '../schemas';
import type { CollectedConfig } from './ChannelForm';

/** What {@link useSecret} is told about a write-only setting. */
export interface SecretOptions {
  /** The channel being edited, or null for a new one. */
  readonly channel: AlertChannel | null;
  /** The setting's name in the channel's configuration. */
  readonly name: string;
  /** Says what is wrong with a typed value, or null when it is fine. */
  readonly check: (value: string) => string | null;
}

/** What `SecretField` needs to draw a write-only setting. */
export interface SecretFieldState {
  /** Whether the API holds a value, which it never returns. */
  readonly isSet: boolean;
  /** What was typed, or null while the stored value is kept. */
  readonly value: string | null;
  /** What is wrong with the typed value, or null. */
  readonly problem: string | null;
  /** The input, while there is one. */
  readonly inputRef: RefObject<HTMLInputElement | null>;
  /** Changes what was typed; null keeps the stored value. */
  readonly onChange: (value: string | null) => void;
}

/** A write-only setting in a form. */
export interface Secret {
  /** The setting's name in the channel's configuration. */
  readonly name: string;
  /** What draws it. */
  readonly field: SecretFieldState;
  /** Checks what was typed and shows what is wrong with it. */
  readonly validate: () => boolean;
}

/**
 * Holds one write-only setting while a form is open. A stored value is known
 * only as set: it stays as it is unless a new one is typed.
 *
 * @param options - The channel, the setting's name and its check.
 * @returns The setting.
 */
export function useSecret({ channel, name, check }: SecretOptions): Secret {
  const inputRef = useRef<HTMLInputElement>(null);
  const [value, setValue] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const isSet = channel?.secrets_set.includes(name) ?? false;
  return {
    name,
    field: {
      isSet,
      value,
      problem,
      inputRef,
      onChange(next) {
        setValue(next);
        setProblem(null);
      },
    },
    validate() {
      const found = isSet && value === null ? null : check(value ?? '');
      setProblem(found);
      if (found !== null) {
        inputRef.current?.focus();
      }
      return found === null;
    },
  };
}

/**
 * Checks a form's write-only settings and reads only the ones that were typed,
 * so a stored one is never sent again. Focus lands on the first with a problem.
 *
 * @param secrets - The settings, in the order the form shows them.
 * @returns The typed settings, or that one has a problem.
 */
export function collectSecrets(secrets: readonly Secret[]): CollectedConfig {
  const isValid = secrets
    .slice()
    .reverse()
    .map((secret) => secret.validate())
    .every(Boolean);
  if (!isValid) {
    return { isValid: false };
  }
  const typed = secrets.flatMap(({ name, field }) =>
    field.value === null ? [] : [[name, field.value.trim()] as const]
  );
  return {
    isValid: true,
    config: typed.length === 0 ? undefined : Object.fromEntries(typed),
  };
}

/**
 * Drops what was typed once it is stored, so the form no longer holds it.
 *
 * @param secrets - The settings that were saved.
 */
export function forgetSecrets(secrets: readonly Secret[]): void {
  for (const { field } of secrets) {
    field.onChange(null);
  }
}
