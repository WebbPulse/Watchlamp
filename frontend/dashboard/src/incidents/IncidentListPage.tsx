import { Count, type InfiniteListResult } from '@webbpulse/api-client/react';
import { RelativeTime } from '@webbpulse/app-shell/time';
import { Button, Tabs } from '@webbpulse/ui';
import { Link, useSearchParams } from 'react-router-dom';

import { PageHeader } from '../components/PageHeader';
import { EmptyMessage, ErrorState, LoadingState } from '../components/states';
import type { IncidentState } from './api';
import {
  describeComponents,
  describeSource,
  type MonitorNames,
} from './display';
import { IncidentBadges } from './IncidentBadges';
import './incidents.css';
import { incidentPath, NEW_INCIDENT_PATH } from './paths';
import type { Incident } from './schemas';
import { useIncidents } from './useIncidents';
import { useMonitorNames } from './useMonitorNames';

/** The query parameter that picks the tab, as in `/incidents?state=resolved`. */
const STATE_PARAM = 'state';

/** What each tab says when it holds nothing. */
const EMPTY_COPY: Readonly<
  Record<IncidentState, { readonly title: string; readonly message: string }>
> = {
  open: {
    title: 'No open incidents',
    message: 'An incident opens here when a monitor goes down.',
  },
  resolved: {
    title: 'No incidents yet',
    message: 'Once an incident is resolved, its history stays here.',
  },
};

/** Props for {@link IncidentRow}. */
interface IncidentRowProps {
  /** The incident the row is for. */
  readonly incident: Incident;
  /** The monitors' names. */
  readonly names: MonitorNames;
}

/**
 * One incident in a list.
 *
 * @param props - The incident and the monitors' names.
 * @returns The row.
 */
function IncidentRow({ incident, names }: IncidentRowProps) {
  return (
    <li className="wl-incident">
      <div className="wl-monitor-text">
        <Link
          to={incidentPath(incident.incident_id)}
          className="wl-monitor-name wl-break"
        >
          {incident.title}
        </Link>
        <span className="wl-incident-line wl-break">
          {describeSource(incident, names)}
        </span>
        <span className="wl-incident-line wl-break">
          {describeComponents(incident.components, names)}
        </span>
      </div>
      <div className="wl-incident-facts">
        <IncidentBadges incident={incident} />
        <span>
          Started <RelativeTime value={incident.started_at} />
        </span>
        {incident.resolved_at === null ? null : (
          <span>
            Resolved <RelativeTime value={incident.resolved_at} />
          </span>
        )}
      </div>
    </li>
  );
}

/** Props for {@link IncidentList}. */
interface IncidentListProps {
  /** Which incidents the list holds. */
  readonly state: IncidentState;
  /** The list as read so far. */
  readonly list: InfiniteListResult<Incident>;
  /** The monitors' names. */
  readonly names: MonitorNames;
}

/**
 * One tab's body: loading, error, empty, or the rows, which read on as their
 * end comes into view.
 *
 * @param props - The state, its list and the monitors' names.
 * @returns The list.
 */
function IncidentList({ state, list, names }: IncidentListProps) {
  const { items } = list;
  if (items === null) {
    return list.error === null ? (
      <LoadingState label={`Loading ${state} incidents`} />
    ) : (
      <ErrorState
        error={list.error}
        fallback="The incidents could not be loaded."
        onRetry={list.retry}
      />
    );
  }
  if (items.length === 0) {
    return <EmptyMessage {...EMPTY_COPY[state]} />;
  }
  return (
    <div className="wl-list">
      <ul
        className="wl-group-list"
        aria-label={state === 'open' ? 'Open incidents' : 'Resolved incidents'}
      >
        {items.map((incident) => (
          <IncidentRow
            key={incident.incident_id}
            incident={incident}
            names={names}
          />
        ))}
      </ul>
      {list.isFetchingNext ? (
        <LoadingState label="Loading more incidents" rows={2} />
      ) : null}
      {list.error === null ? null : (
        <ErrorState
          error={list.error}
          fallback="The next incidents could not be loaded."
          onRetry={list.retry}
        />
      )}
      {list.hasMore ? <div ref={list.sentinelRef} /> : null}
    </div>
  );
}

/** Props for {@link TabLabel}. */
interface TabLabelProps {
  /** The tab's name. */
  readonly name: string;
  /** The list the tab counts. */
  readonly list: InfiniteListResult<Incident>;
}

/**
 * A tab's name with how many incidents it holds, once that is known.
 *
 * @param props - The name and the list.
 * @returns The label.
 */
function TabLabel({ name, list }: TabLabelProps) {
  return (
    <>
      {name}
      {list.items === null ? null : (
        <>
          {' '}
          <span className="wp-tabs-count wl-num">
            <Count {...list} />
          </span>
        </>
      )}
    </>
  );
}

/**
 * The incidents screen: the org's open incidents and its resolved ones, each
 * under a tab with its real count. The tab is in the URL, so going back from
 * an incident returns to the same list.
 *
 * @returns The screen.
 */
export function IncidentListPage() {
  const [params, setParams] = useSearchParams();
  const selected: IncidentState =
    params.get(STATE_PARAM) === 'resolved' ? 'resolved' : 'open';
  const open = useIncidents('open');
  const resolved = useIncidents('resolved');
  const names = useMonitorNames();

  /**
   * Shows a tab, keeping the URL's other parameters.
   *
   * @param state - The tab to show.
   */
  function select(state: IncidentState): void {
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        if (state === 'open') {
          next.delete(STATE_PARAM);
        } else {
          next.set(STATE_PARAM, state);
        }
        return next;
      },
      { replace: true }
    );
  }

  return (
    <section className="wl-page" data-testid="page-incidents">
      <PageHeader
        title="Incidents"
        description="What went wrong, what is affected and what has been fixed."
        aside={
          <Button asChild>
            <Link to={NEW_INCIDENT_PATH}>Declare incident</Link>
          </Button>
        }
      />
      <Tabs<IncidentState>
        label="Incidents by state"
        value={selected}
        onValueChange={select}
        tabs={[
          {
            value: 'open',
            label: <TabLabel name="Open" list={open} />,
            content: <IncidentList state="open" list={open} names={names} />,
          },
          {
            value: 'resolved',
            label: <TabLabel name="Resolved" list={resolved} />,
            content: (
              <IncidentList state="resolved" list={resolved} names={names} />
            ),
          },
        ]}
      />
    </section>
  );
}
