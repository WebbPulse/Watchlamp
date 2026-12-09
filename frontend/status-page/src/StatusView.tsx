import type { CSSProperties } from 'react';
import {
  COMPONENT_LABELS,
  INCIDENT_LABELS,
  OVERALL_LABELS,
  describeBar,
  formatTime,
  formatUptime,
} from './format';
import { groupComponents } from './grouping';
import { Markdown } from './markdown';
import type {
  Component,
  Incident,
  Maintenance,
  StatusDocument,
} from './status';

/**
 * Renders one component with its 90-day uptime bars.
 *
 * @param props - The component's props.
 * @param props.component - The component.
 * @returns The rendered component.
 */
function ComponentRow({ component }: { component: Component }) {
  return (
    <li className="component" data-testid={`component-${component.id}`}>
      <div className="component-header">
        <span className="component-name">{component.name}</span>
        <span className={`badge status-${component.status}`}>
          {COMPONENT_LABELS[component.status]}
        </span>
      </div>
      <ol className="bars" aria-label={`${component.name} uptime history`}>
        {component.bars.map((bar) => {
          const label = describeBar(bar.day, bar.uptime, bar.status);
          return (
            <li
              key={bar.day}
              className={`bar bar-${bar.status}`}
              title={label}
              aria-label={label}
            />
          );
        })}
      </ol>
      <div className="component-uptime">
        {formatUptime(component.uptime_90d)} uptime over 90 days
      </div>
    </li>
  );
}

/**
 * Renders the names of the components an incident or window affects.
 *
 * @param props - The component's props.
 * @param props.ids - The affected component ids.
 * @param props.names - Component names by id.
 * @returns The list, or nothing when it affects the whole page.
 */
function Affected({
  ids,
  names,
}: {
  ids: string[];
  names: ReadonlyMap<string, string>;
}) {
  const shown = ids.flatMap((id) => {
    const name = names.get(id);
    return name === undefined ? [] : [name];
  });
  if (shown.length === 0) {
    return null;
  }
  return <p className="affected">Affects {shown.join(', ')}</p>;
}

/**
 * Renders one incident with its updates, newest first.
 *
 * @param props - The component's props.
 * @param props.incident - The incident.
 * @param props.names - Component names by id.
 * @returns The rendered incident.
 */
function IncidentCard({
  incident,
  names,
}: {
  incident: Incident;
  names: ReadonlyMap<string, string>;
}) {
  return (
    <article className="incident" data-testid={`incident-${incident.id}`}>
      <h3>
        {incident.title}{' '}
        <span className={`badge incident-${incident.status}`}>
          {INCIDENT_LABELS[incident.status]}
        </span>
      </h3>
      <Affected ids={incident.components} names={names} />
      <ol className="updates">
        {incident.updates.map((update) => (
          <li key={`${update.posted_at}-${update.status}`}>
            <strong>{INCIDENT_LABELS[update.status]}</strong>{' '}
            <time dateTime={update.posted_at}>
              {formatTime(update.posted_at)}
            </time>
            <Markdown source={update.body} />
          </li>
        ))}
      </ol>
    </article>
  );
}

/**
 * Renders one maintenance window.
 *
 * @param props - The component's props.
 * @param props.window - The window.
 * @param props.names - Component names by id.
 * @returns The rendered window.
 */
function MaintenanceCard({
  window,
  names,
}: {
  window: Maintenance;
  names: ReadonlyMap<string, string>;
}) {
  return (
    <article className="maintenance" data-testid={`maintenance-${window.id}`}>
      <h3>
        {window.title}{' '}
        <span className="badge status-maintenance">
          {window.phase === 'in_progress' ? 'In progress' : 'Scheduled'}
        </span>
      </h3>
      <p className="window">
        <time dateTime={window.starts_at}>{formatTime(window.starts_at)}</time>
        {' to '}
        <time dateTime={window.ends_at}>{formatTime(window.ends_at)}</time>
      </p>
      <Affected ids={window.components} names={names} />
      <Markdown source={window.description} />
    </article>
  );
}

/**
 * Renders a fetched status document: overall status, maintenance, open incidents, components
 * with their uptime bars, and recently resolved incidents.
 *
 * @param props - The component's props.
 * @param props.document - The validated status document.
 * @returns The rendered page body.
 */
export function StatusView({ document }: { document: StatusDocument }) {
  const names = new Map(
    document.components.map((component) => [component.id, component.name])
  );
  const style: CSSProperties & Record<'--accent', string> = {
    '--accent': document.page.theme.accent_color,
  };
  return (
    <div
      className={`status-page theme-${document.page.theme.mode}`}
      style={style}
    >
      <header>
        <p className="page-title">{document.page.title}</p>
        <p
          className={`overall status-${document.status}`}
          data-testid="overall-status"
        >
          {OVERALL_LABELS[document.status]}
        </p>
      </header>
      {document.maintenance.length > 0 && (
        <section aria-labelledby="maintenance-heading">
          <h2 id="maintenance-heading">Maintenance</h2>
          {document.maintenance.map((window) => (
            <MaintenanceCard key={window.id} window={window} names={names} />
          ))}
        </section>
      )}
      {document.incidents.open.length > 0 && (
        <section aria-labelledby="open-heading">
          <h2 id="open-heading">Active incidents</h2>
          {document.incidents.open.map((incident) => (
            <IncidentCard key={incident.id} incident={incident} names={names} />
          ))}
        </section>
      )}
      <section aria-labelledby="components-heading">
        <h2 id="components-heading">Components</h2>
        {groupComponents(document.components).map((section, index) => (
          <div className="group" key={section.name ?? `ungrouped-${index}`}>
            {section.name !== null && <h3>{section.name}</h3>}
            <ul className="components">
              {section.components.map((component) => (
                <ComponentRow key={component.id} component={component} />
              ))}
            </ul>
          </div>
        ))}
      </section>
      <section aria-labelledby="recent-heading">
        <h2 id="recent-heading">Past incidents</h2>
        {document.incidents.recent.length === 0 ? (
          <p>No incidents in the last 14 days.</p>
        ) : (
          document.incidents.recent.map((incident) => (
            <IncidentCard key={incident.id} incident={incident} names={names} />
          ))
        )}
      </section>
      <footer>
        Updated{' '}
        <time dateTime={document.generated_at}>
          {formatTime(document.generated_at)}
        </time>
      </footer>
    </div>
  );
}
