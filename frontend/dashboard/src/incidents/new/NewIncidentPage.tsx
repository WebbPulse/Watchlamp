import { errorMessage } from '@webbpulse/api-client';
import { Button, Field, Input, Select, Textarea } from '@webbpulse/ui';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';

import { useWatchlampApi } from '../../api/context';
import { PageHeader } from '../../components/PageHeader';
import { ComponentPicker } from '../../maintenance/form/ComponentPicker';
import { useIsMounted } from '../../maintenance/form/useIsMounted';
import '../../maintenance/maintenance.css';
import './new.css';
import { publishIncident } from '../detail/useIncident';
import { SEVERITY_LABELS, STATUS_LABELS } from '../display';
import { incidentPath, INCIDENTS_PATH } from '../paths';
import { incidentCreateSchema } from '../schemas';
import {
  bodyFrom,
  EMPTY_DRAFT,
  errorsIn,
  MAX_BODY_LENGTH,
  MAX_TITLE_LENGTH,
  type DeclareDraft,
  type DeclareErrors,
} from './declareDraft';

/** Every severity an incident may have, worst first. */
const SEVERITIES = incidentCreateSchema.shape.severity.unwrap();

/** Every status an incident may start in. */
const STATUSES = incidentCreateSchema.shape.status.unwrap();

/** The choices of the severity select. */
const SEVERITY_OPTIONS = SEVERITIES.options.map((severity) => ({
  value: severity,
  label: SEVERITY_LABELS[severity],
}));

/** The choices of the status select. */
const STATUS_OPTIONS = STATUSES.options.map((status) => ({
  value: status,
  label: STATUS_LABELS[status],
}));

/**
 * The page that declares an incident by hand, then opens it. Errors appear
 * once a submit is refused and then follow the edits, and focus moves to the
 * first one.
 *
 * @returns The page.
 */
export function NewIncidentPage() {
  const api = useWatchlampApi();
  const navigate = useNavigate();
  const isMounted = useIsMounted();
  const form = useRef<HTMLFormElement>(null);
  const [draft, setDraft] = useState(EMPTY_DRAFT);
  const [refusals, setRefusals] = useState(0);
  const [isBusy, setIsBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const found = errorsIn(draft);
  const errors: DeclareErrors = refusals > 0 ? found : {};

  useEffect(() => {
    if (refusals > 0) {
      form.current
        ?.querySelector<HTMLElement>('[aria-invalid="true"]')
        ?.focus();
    }
  }, [refusals]);

  const edit = (change: Partial<DeclareDraft>) => {
    setDraft({ ...draft, ...change });
    setProblem(null);
  };

  const declare = async () => {
    setIsBusy(true);
    setProblem(null);
    try {
      const { incident } = await api.incidents.declare(bodyFrom(draft));
      publishIncident(api.source, incident);
      if (isMounted()) {
        await navigate(incidentPath(incident.incident_id), { replace: true });
      }
    } catch (error) {
      setProblem(errorMessage(error, 'The incident could not be declared.'));
      setIsBusy(false);
    }
  };

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isBusy) {
      return;
    }
    if (Object.keys(found).length > 0) {
      setRefusals((count) => count + 1);
      return;
    }
    setRefusals(0);
    void declare();
  };

  return (
    <section className="wl-page" data-testid="page-incident-new">
      <PageHeader
        eyebrow={<Link to={INCIDENTS_PATH}>Incidents</Link>}
        title="Declare an incident"
      />
      <form
        ref={form}
        className="wl-card wl-maintenance-form wl-declare"
        onSubmit={submit}
        noValidate
      >
        <fieldset className="wl-maintenance-fields" disabled={isBusy}>
          {problem === null ? null : (
            <div className="wl-problem" role="alert">
              <p>{problem}</p>
            </div>
          )}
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
          <div className="wl-maintenance-times">
            <Field label="Severity">
              {(control) => (
                <Select
                  {...control}
                  options={SEVERITY_OPTIONS}
                  value={draft.severity}
                  disabled={isBusy}
                  onValueChange={(value) => {
                    edit({ severity: SEVERITIES.parse(value) });
                  }}
                />
              )}
            </Field>
            <Field label="Status">
              {(control) => (
                <Select
                  {...control}
                  options={STATUS_OPTIONS}
                  value={draft.status}
                  disabled={isBusy}
                  onValueChange={(value) => {
                    edit({ status: STATUSES.parse(value) });
                  }}
                />
              )}
            </Field>
          </div>
          <Field
            label="First update"
            required
            hint="You can use Markdown."
            error={errors.body}
          >
            {(control) => (
              <Textarea
                {...control}
                name="body"
                rows={5}
                maxLength={MAX_BODY_LENGTH}
                value={draft.body}
                onChange={(event) => {
                  edit({ body: event.target.value });
                }}
              />
            )}
          </Field>
          <ComponentPicker
            selected={draft.components}
            onChange={(components) => {
              edit({ components });
            }}
            error={errors.components}
          />
          <p className="wl-picker-line">
            The title and update are public. They appear on every status page
            that shows a chosen component, or on every status page if you choose
            none.
          </p>
          <div className="wl-maintenance-actions">
            <Button type="submit" loading={isBusy}>
              Declare incident
            </Button>
          </div>
        </fieldset>
      </form>
    </section>
  );
}
