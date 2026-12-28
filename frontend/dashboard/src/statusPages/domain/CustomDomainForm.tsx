import { errorMessage } from '@webbpulse/api-client';
import { Button, Field, Input } from '@webbpulse/ui';
import { useState, type SyntheticEvent } from 'react';

import { parseHostname } from './hostname';
import { isVersionConflict } from './useCustomDomain';

/** Props for {@link CustomDomainForm}. */
export interface CustomDomainFormProps {
  /** Stores the domain, and rejects with the API's error when refused. */
  readonly onSet: (domain: string) => Promise<void>;
}

/**
 * Asks for the domain to serve a status page at. A refusal, such as a plan
 * without custom domains or a domain already in use, is shown in the API's
 * own words.
 *
 * @param props - What setting the domain does.
 * @returns The form.
 */
export function CustomDomainForm({ onSet }: CustomDomainFormProps) {
  const [typed, setTyped] = useState('');
  const [problem, setProblem] = useState<string | undefined>(undefined);
  const [isSaving, setIsSaving] = useState(false);

  /**
   * Checks the domain and stores it.
   *
   * @param event - The form's submission.
   */
  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    if (isSaving) {
      return;
    }
    const domain = parseHostname(typed);
    if (domain === null) {
      setProblem(
        'Enter a full domain name such as status.example.com, without https:// or a path.'
      );
      return;
    }
    setProblem(undefined);
    setIsSaving(true);
    try {
      await onSet(domain);
    } catch (error) {
      setProblem(
        isVersionConflict(error)
          ? 'This status page changed since it was read, so the domain was not set. Try again.'
          : errorMessage(error, 'The domain could not be set. Try again.')
      );
    } finally {
      setIsSaving(false);
    }
  }

  return (
    <form
      className="wl-domain-form"
      noValidate
      onSubmit={(event) => void submit(event)}
    >
      <Field
        label="Domain"
        hint="Use a subdomain, such as status.example.com."
        error={problem}
      >
        {(control) => (
          <Input
            {...control}
            value={typed}
            inputMode="url"
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            disabled={isSaving}
            onChange={(event) => {
              setTyped(event.target.value);
              setProblem(undefined);
            }}
          />
        )}
      </Field>
      <Button type="submit" loading={isSaving}>
        Set domain
      </Button>
    </form>
  );
}
