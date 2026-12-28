import {
  Button,
  Field,
  InlineField,
  Input,
  Select,
  Switch,
} from '@webbpulse/ui';
import {
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from 'react';

import '../../maintenance/maintenance.css';
import {
  httpMethodSchema,
  monitorSchema,
  type Monitor,
} from '../../api/schemas';
import { describeInterval } from '../display';
import type { MonitorCreate } from '../schemas';
import { Assertions } from './Assertions';
import {
  checkDraft,
  leavesOrigin,
  MAX_NAME_LENGTH,
  type DraftErrors,
  type MonitorDraft,
} from './draft';
import './form.css';
import { Headers } from './Headers';
import { checkHeaders, type HeaderRowErrors } from './headerRows';
import type { SaveProblem } from './problems';

/** The methods a check can send, as the select lists them. */
const METHOD_OPTIONS = httpMethodSchema.options.map((method) => ({
  value: method,
  label: method,
}));

/** The intervals a monitor can run at, as the select lists them. */
const INTERVAL_OPTIONS = [...monitorSchema.shape.interval_s.values].map(
  (seconds) => ({
    value: String(seconds),
    label: describeInterval(seconds).replace(/^e/, 'E'),
  })
);

/** No header needs fixing. */
const NO_HEADER_ERRORS: ReadonlyMap<number, HeaderRowErrors> = new Map();

/** Props for {@link MonitorForm}. */
export interface MonitorFormProps {
  /** The form's values. */
  readonly draft: MonitorDraft;
  /** Called with the values after an edit. */
  readonly onDraftChange: (draft: MonitorDraft) => void;
  /** The monitor being edited, or null for a new one. */
  readonly stored: Monitor | null;
  /** The submit button's label. */
  readonly submitLabel: string;
  /** The submit button's label while the save is in flight. */
  readonly savingLabel: string;
  /** Whether the save is in flight. */
  readonly isSaving: boolean;
  /** Whether any request is in flight, which locks the form. */
  readonly isBusy: boolean;
  /** Why the last save was refused, or null. */
  readonly problem: SaveProblem | null;
  /** The control that resolves the problem, if there is one. */
  readonly problemAction?: ReactNode;
  /** Called with the checked monitor. */
  readonly onSubmit: (body: MonitorCreate) => void;
  /** Further controls beside the submit button. */
  readonly children?: ReactNode;
}

/**
 * The fields of a monitor. Errors appear once a submit is refused, here or by
 * the API, and focus moves to the first one. A submit that React passes up from
 * a dialog among the children is not the form's own, and is ignored.
 *
 * @param props - The values, the problem and the handlers.
 * @returns The form.
 */
export function MonitorForm({
  draft,
  onDraftChange,
  stored,
  submitLabel,
  savingLabel,
  isSaving,
  isBusy,
  problem,
  problemAction,
  onSubmit,
  children,
}: MonitorFormProps) {
  const form = useRef<HTMLFormElement>(null);
  const [refusals, setRefusals] = useState(0);
  const checked = checkDraft(draft, stored);
  const isNewOrigin = leavesOrigin(draft, stored);
  const errors: DraftErrors = {
    ...problem?.fields,
    ...(refusals > 0 && checked.errors !== null ? checked.errors : {}),
  };
  const refusedByApi =
    problem !== null && Object.keys(problem.fields).length > 0;

  useEffect(() => {
    if (refusals > 0 || refusedByApi) {
      form.current
        ?.querySelector<HTMLElement>('[aria-invalid="true"]')
        ?.focus();
    }
  }, [refusals, refusedByApi]);

  const edit = (change: Partial<MonitorDraft>) => {
    onDraftChange({ ...draft, ...change });
  };

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isBusy || event.target !== event.currentTarget) {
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
      className="wl-card wl-monitor-form"
      onSubmit={submit}
      noValidate
    >
      <fieldset className="wl-monitor-fields" disabled={isBusy}>
        {problem === null || problem.message === null ? null : (
          <div className="wl-problem" role="alert">
            <p>{problem.message}</p>
            {problemAction}
          </div>
        )}
        <Field label="Name" required error={errors.name}>
          {(control) => (
            <Input
              {...control}
              name="name"
              autoComplete="off"
              maxLength={MAX_NAME_LENGTH}
              value={draft.name}
              onChange={(event) => {
                edit({ name: event.target.value });
              }}
            />
          )}
        </Field>
        <div className="wl-monitor-pair" data-shape="request">
          <Field label="Method" error={errors.method}>
            {(control) => (
              <Select
                {...control}
                options={METHOD_OPTIONS}
                value={draft.method}
                onValueChange={(value) => {
                  edit({ method: httpMethodSchema.parse(value) });
                }}
              />
            )}
          </Field>
          <Field label="URL" required error={errors.url}>
            {(control) => (
              <Input
                {...control}
                name="url"
                type="url"
                inputMode="url"
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
                placeholder="https://"
                value={draft.url}
                onChange={(event) => {
                  edit({ url: event.target.value });
                }}
              />
            )}
          </Field>
        </div>
        <InlineField
          label="Follow redirects"
          hint="Off, a redirect is judged by its own status code."
          error={errors.followRedirects}
        >
          {(control) => (
            <Switch
              {...control}
              checked={draft.followRedirects}
              onCheckedChange={(followRedirects) => {
                edit({ followRedirects });
              }}
            />
          )}
        </InlineField>
        <div className="wl-monitor-pair">
          <Field label="Check" error={errors.interval}>
            {(control) => (
              <Select
                {...control}
                options={INTERVAL_OPTIONS}
                value={String(draft.interval)}
                onValueChange={(value) => {
                  edit({
                    interval: monitorSchema.shape.interval_s.parse(
                      Number(value)
                    ),
                  });
                }}
              />
            )}
          </Field>
          <Field
            label="Failures before down"
            hint="Failed checks in a row, 1 to 10."
            required
            error={errors.threshold}
          >
            {(control) => (
              <Input
                {...control}
                name="threshold"
                inputMode="numeric"
                autoComplete="off"
                value={draft.threshold}
                onChange={(event) => {
                  edit({ threshold: event.target.value });
                }}
              />
            )}
          </Field>
          <Field
            label="Timeout (ms)"
            hint="No answer in this time fails the check. At most 30,000."
            required
            error={errors.timeoutMs}
          >
            {(control) => (
              <Input
                {...control}
                name="timeout_ms"
                inputMode="numeric"
                autoComplete="off"
                value={draft.timeoutMs}
                onChange={(event) => {
                  edit({ timeoutMs: event.target.value });
                }}
              />
            )}
          </Field>
          <Field
            label="Slow above (ms)"
            hint="A slower answer marks it degraded. Empty for no limit."
            error={errors.maxLatencyMs}
          >
            {(control) => (
              <Input
                {...control}
                name="max_latency_ms"
                inputMode="numeric"
                autoComplete="off"
                value={draft.maxLatencyMs}
                onChange={(event) => {
                  edit({ maxLatencyMs: event.target.value });
                }}
              />
            )}
          </Field>
        </div>
        <Headers
          rows={draft.headers}
          errors={
            (refusals > 0
              ? checkHeaders(draft.headers, isNewOrigin).errors
              : null) ?? NO_HEADER_ERRORS
          }
          isNewOrigin={isNewOrigin}
          refusal={errors.headers}
          onChange={(headers) => {
            edit({ headers });
          }}
        />
        <Assertions draft={draft} errors={errors} onEdit={edit} />
        <div className="wl-monitor-form-actions">
          <Button type="submit" loading={isSaving}>
            {isSaving ? savingLabel : submitLabel}
          </Button>
          {children}
        </div>
      </fieldset>
    </form>
  );
}
