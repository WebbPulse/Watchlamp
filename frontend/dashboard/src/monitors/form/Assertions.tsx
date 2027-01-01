import { Field, Input, Select } from '@webbpulse/ui';
import { useId } from 'react';

import {
  BODY_CHECKS,
  bodyCheckSchema,
  type BodyCheck,
  type ExpectationDraft,
  type ExpectationErrors,
} from './expectations';

/** How the select names each kind of body check. */
const BODY_CHECK_LABELS: Record<BodyCheck, string> = {
  none: 'Not checked',
  contains: 'Contains text',
  not_contains: 'Does not contain text',
  json_exists: 'JSON path exists',
  json_equals: 'JSON path equals',
};

/** The kinds of body check, as the select lists them. */
const BODY_CHECK_OPTIONS = BODY_CHECKS.map((value) => ({
  value,
  label: BODY_CHECK_LABELS[value],
}));

/** Props for {@link Assertions}. */
export interface AssertionsProps {
  /** The inputs' values. */
  readonly draft: ExpectationDraft;
  /** The message under each input that needs fixing. */
  readonly errors: ExpectationErrors;
  /** Called with the values an edit changed. */
  readonly onEdit: (change: Partial<ExpectationDraft>) => void;
}

/**
 * The part of the monitor form that says what counts as up: the accepted
 * status codes and an optional check of the body.
 *
 * @param props - The values, their errors and the edit handler.
 * @returns The section.
 */
export function Assertions({ draft, errors, onEdit }: AssertionsProps) {
  const headingId = useId();
  const { bodyCheck } = draft;
  const isText = bodyCheck === 'contains' || bodyCheck === 'not_contains';
  const isJson = bodyCheck === 'json_exists' || bodyCheck === 'json_equals';

  return (
    <div
      role="group"
      aria-labelledby={headingId}
      className="wl-monitor-section"
    >
      <h2 id={headingId} className="wl-section-title">
        What counts as up
      </h2>
      <div className="wl-monitor-pair">
        <Field
          label="Status codes"
          hint="Codes and ranges, separated by commas."
          required
          error={errors.expectedStatus}
        >
          {(control) => (
            <Input
              {...control}
              name="expected_status"
              autoComplete="off"
              value={draft.expectedStatus}
              onChange={(event) => {
                onEdit({ expectedStatus: event.target.value });
              }}
            />
          )}
        </Field>
        <Field label="Response body" error={errors.bodyCheck}>
          {(control) => (
            <Select
              {...control}
              options={BODY_CHECK_OPTIONS}
              value={bodyCheck}
              onValueChange={(value) => {
                onEdit({ bodyCheck: bodyCheckSchema.parse(value) });
              }}
            />
          )}
        </Field>
        {isText ? (
          <Field
            label="Text"
            hint="Upper and lower case matter."
            required
            error={errors.keyword}
          >
            {(control) => (
              <Input
                {...control}
                name="keyword"
                autoComplete="off"
                spellCheck={false}
                value={draft.keyword}
                onChange={(event) => {
                  onEdit({ keyword: event.target.value });
                }}
              />
            )}
          </Field>
        ) : null}
        {isJson ? (
          <Field
            label="JSON path"
            hint="Such as $.checks[0].status."
            required
            error={errors.jsonPath}
          >
            {(control) => (
              <Input
                {...control}
                name="json_path"
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
                value={draft.jsonPath}
                onChange={(event) => {
                  onEdit({ jsonPath: event.target.value });
                }}
              />
            )}
          </Field>
        ) : null}
        {bodyCheck === 'json_equals' ? (
          <Field
            label="Expected value"
            hint={
              '42, true and null are read as JSON. Quote them to match text.'
            }
            required
            error={errors.jsonEquals}
          >
            {(control) => (
              <Input
                {...control}
                name="json_equals"
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
                value={draft.jsonEquals}
                onChange={(event) => {
                  onEdit({ jsonEquals: event.target.value });
                }}
              />
            )}
          </Field>
        ) : null}
      </div>
    </div>
  );
}
