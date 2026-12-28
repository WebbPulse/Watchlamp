import { Button, Field, Input, Textarea } from '@webbpulse/ui';
import {
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from 'react';

import '../maintenance.css';
import type { MaintenanceCreate, MaintenanceWindow } from '../schemas';
import { ComponentPicker } from './ComponentPicker';
import {
  checkDraft,
  MAX_DESCRIPTION_LENGTH,
  MAX_TITLE_LENGTH,
  type DraftErrors,
  type MaintenanceDraft,
} from './draft';
import type { SaveProblem } from './problems';
import { viewerTimeZone } from './times';

/** The last wall-clock time a `datetime-local` input offers. */
const LAST_INPUT_TIME = '9999-12-31T23:59';

/** Props for {@link MaintenanceForm}. */
export interface MaintenanceFormProps {
  /** The form's values. */
  readonly draft: MaintenanceDraft;
  /** Called with the values after an edit. */
  readonly onDraftChange: (draft: MaintenanceDraft) => void;
  /** The window being edited, or null for a new one. */
  readonly stored: MaintenanceWindow | null;
  /** The submit button's label. */
  readonly submitLabel: string;
  /** Whether a request is in flight, which locks the form. */
  readonly isBusy: boolean;
  /** Why the last save was refused, or null. */
  readonly problem: SaveProblem | null;
  /** The control that resolves the problem, if there is one. */
  readonly problemAction?: ReactNode;
  /** Called with the checked window. */
  readonly onSubmit: (body: MaintenanceCreate) => void;
  /** Further controls beside the submit button. */
  readonly children?: ReactNode;
}

/**
 * The fields of a maintenance window. Errors appear once a submit is refused
 * and then follow the edits, and focus moves to the first one.
 *
 * @param props - The values, the problem and the handlers.
 * @returns The form.
 */
export function MaintenanceForm({
  draft,
  onDraftChange,
  stored,
  submitLabel,
  isBusy,
  problem,
  problemAction,
  onSubmit,
  children,
}: MaintenanceFormProps) {
  const form = useRef<HTMLFormElement>(null);
  const [refusals, setRefusals] = useState(0);
  const checked = checkDraft(draft, stored);
  const errors: DraftErrors =
    refusals > 0 && checked.errors !== null ? checked.errors : {};
  const endError =
    errors.endsAt ?? (problem?.place === 'endsAt' ? problem.message : null);

  useEffect(() => {
    if (refusals > 0) {
      form.current
        ?.querySelector<HTMLElement>('[aria-invalid="true"]')
        ?.focus();
    }
  }, [refusals]);

  const edit = (change: Partial<MaintenanceDraft>) => {
    onDraftChange({ ...draft, ...change });
  };

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isBusy) {
      return;
    }
    if (checked.body === null) {
      setRefusals((count) => count + 1);
      return;
    }
    setRefusals(0);
    onSubmit(checked.body);
  };

  return (
    <form
      ref={form}
      className="wl-card wl-maintenance-form"
      onSubmit={submit}
      noValidate
    >
      <fieldset className="wl-maintenance-fields" disabled={isBusy}>
        {problem?.place === 'form' ? (
          <div className="wl-problem" role="alert">
            <p>{problem.message}</p>
            {problemAction}
          </div>
        ) : null}
        <Field label="Title" required error={errors.title}>
          {(control) => (
            <Input
              {...control}
              name="title"
              autoComplete="off"
              maxLength={MAX_TITLE_LENGTH}
              value={draft.title}
              onChange={(event) => {
                edit({ title: event.target.value });
              }}
            />
          )}
        </Field>
        <Field
          label="Description"
          hint="Optional. You can use Markdown."
          error={errors.description}
        >
          {(control) => (
            <Textarea
              {...control}
              name="description"
              rows={5}
              maxLength={MAX_DESCRIPTION_LENGTH}
              value={draft.description}
              onChange={(event) => {
                edit({ description: event.target.value });
              }}
            />
          )}
        </Field>
        <div className="wl-maintenance-times">
          <Field label="Starts" required error={errors.startsAt}>
            {(control) => (
              <Input
                {...control}
                name="starts-at"
                type="datetime-local"
                max={LAST_INPUT_TIME}
                value={draft.startsAt}
                onChange={(event) => {
                  edit({ startsAt: event.target.value });
                }}
              />
            )}
          </Field>
          <Field label="Ends" required error={endError}>
            {(control) => (
              <Input
                {...control}
                name="ends-at"
                type="datetime-local"
                max={LAST_INPUT_TIME}
                value={draft.endsAt}
                onChange={(event) => {
                  edit({ endsAt: event.target.value });
                }}
              />
            )}
          </Field>
          <p className="wl-maintenance-zone">
            Times are in your timezone, {viewerTimeZone()}.
          </p>
        </div>
        <ComponentPicker
          selected={draft.components}
          onChange={(components) => {
            edit({ components });
          }}
          error={errors.components}
          prompt="Choose the monitors this work affects."
        />
        <div className="wl-maintenance-actions">
          <Button type="submit" loading={isBusy}>
            {submitLabel}
          </Button>
          {children}
        </div>
      </fieldset>
    </form>
  );
}
