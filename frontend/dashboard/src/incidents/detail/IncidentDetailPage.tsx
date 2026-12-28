import { ApiError } from '@webbpulse/api-client';
import { RelativeTime } from '@webbpulse/app-shell/time';
import type { ReactNode } from 'react';
import { Link, useParams } from 'react-router-dom';

import { PageHeader } from '../../components/PageHeader';
import {
  EmptyMessage,
  ErrorState,
  LoadingState,
} from '../../components/states';
import type { MonitorNames } from '../display';
import { IncidentBadges } from '../IncidentBadges';
import '../incidents.css';
import { INCIDENTS_PATH } from '../paths';
import type { Incident } from '../schemas';
import { useMonitorNames } from '../useMonitorNames';
import './detail.css';
import { Timeline } from './Timeline';
import { UpdateForm } from './UpdateForm';
import { useIncident } from './useIncident';

/** Props for {@link Fact}. */
interface FactProps {
  /** What the fact is. */
  readonly term: string;
  /** Its value. */
  readonly children: ReactNode;
}

/**
 * One fact about the incident.
 *
 * @param props - The term and its value.
 * @returns The row.
 */
function Fact({ term, children }: FactProps) {
  return (
    <div className="wl-config-row">
      <dt>{term}</dt>
      <dd className="wl-break">{children}</dd>
    </div>
  );
}

/** Props for {@link MonitorLink}. */
interface MonitorLinkProps {
  /** The monitor's ID. */
  readonly monitorId: string;
  /** The monitors' names. */
  readonly names: MonitorNames;
}

/**
 * Links to a monitor by name. While the names are unknown it is called just a
 * monitor, and one the org no longer lists is not linked.
 *
 * @param props - The monitor's ID and the names.
 * @returns The link, or the words for a monitor that is gone.
 */
function MonitorLink({ monitorId, names }: MonitorLinkProps) {
  const name = names?.get(monitorId);
  if (names !== null && name === undefined) {
    return <>Monitor no longer listed</>;
  }
  return (
    <Link to={`/monitors/${encodeURIComponent(monitorId)}`}>
      {name ?? 'Monitor'}
    </Link>
  );
}

/** Props for {@link IncidentFacts}. */
interface IncidentFactsProps {
  /** The incident. */
  readonly incident: Incident;
}

/**
 * Where the incident came from, what it affects and when it ran.
 *
 * @param props - The incident.
 * @returns The facts section.
 */
function IncidentFacts({ incident }: IncidentFactsProps) {
  const names = useMonitorNames();
  return (
    <section
      className="wl-card wl-detail-card"
      aria-labelledby="incident-facts"
    >
      <h2 id="incident-facts" className="wl-section-title">
        Details
      </h2>
      <dl className="wl-config">
        <Fact term="Source">
          {incident.monitor_id === null ? (
            'Declared manually'
          ) : (
            <MonitorLink monitorId={incident.monitor_id} names={names} />
          )}
        </Fact>
        <Fact term="Components">
          {incident.components.length === 0 ? (
            'None'
          ) : (
            <ul className="wl-incident-components">
              {incident.components.map((id) => (
                <li key={id}>
                  <MonitorLink monitorId={id} names={names} />
                </li>
              ))}
            </ul>
          )}
        </Fact>
        <Fact term="Started">
          <RelativeTime value={incident.started_at} />
        </Fact>
        {incident.resolved_at === null ? null : (
          <Fact term="Resolved">
            <RelativeTime value={incident.resolved_at} />
          </Fact>
        )}
      </dl>
    </section>
  );
}

/** Props for {@link IncidentDetail}. */
interface IncidentDetailProps {
  /** The incident's ID, from the route. */
  readonly incidentId: string;
}

/**
 * Reads one incident and shows its facts, its timeline and the update form.
 *
 * @param props - The incident's ID.
 * @returns The incident, or its loading, missing or error state.
 */
function IncidentDetail({ incidentId }: IncidentDetailProps) {
  const { data: incident, error, refetch } = useIncident(incidentId);

  if (incident === null) {
    if (error instanceof ApiError && error.status === 404) {
      return (
        <EmptyMessage
          title="Incident not found"
          message="The link may be wrong."
          action={<Link to={INCIDENTS_PATH}>All incidents</Link>}
        />
      );
    }
    if (error !== null && error !== undefined) {
      return (
        <ErrorState
          error={error}
          fallback="This incident could not be loaded."
          onRetry={() => void refetch()}
        />
      );
    }
    return <LoadingState label="Loading incident" rows={4} />;
  }

  return (
    <>
      <PageHeader
        eyebrow={<Link to={INCIDENTS_PATH}>Incidents</Link>}
        title={<span className="wl-break">{incident.title}</span>}
        aside={<IncidentBadges incident={incident} />}
      />
      <div className="wl-detail-grid">
        <div className="wl-incident-column">
          <UpdateForm incident={incident} />
          <Timeline incidentId={incidentId} />
        </div>
        <IncidentFacts incident={incident} />
      </div>
    </>
  );
}

/**
 * The incident detail screen: what happened, every update posted about it,
 * and the form that posts the next one.
 *
 * @returns The screen.
 */
export function IncidentDetailPage() {
  const { incidentId = '' } = useParams();
  return (
    <section className="wl-page" data-testid="page-incident-detail">
      <IncidentDetail key={incidentId} incidentId={incidentId} />
    </section>
  );
}
