import {
  useEffect,
  useId,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type FocusEvent,
} from 'react';
import { StatusGlyph } from '../../brand/StatusGlyph';
import { incidentsOnDay } from './dayDetail';
import {
  COMPONENT_LABELS,
  INCIDENT_LABELS,
  OVERALL_LABELS,
  describeBar,
  formatDay,
  formatTime,
  formatUptime,
} from './format';
import { groupComponents } from './grouping';
import { Markdown } from './markdown';
import { STATUS_SHAPES } from './shapes';
import type {
  Component,
  DailyBar,
  Incident,
  Maintenance,
  StatusDocument,
} from './status';

/** The keys that move between days, and where each one goes. */
const DAY_KEYS: Readonly<
  Record<string, (index: number, last: number) => number>
> = {
  ArrowLeft: (index) => Math.max(0, index - 1),
  ArrowRight: (index, last) => Math.min(last, index + 1),
  Home: () => 0,
  End: (_index, last) => last,
};

/**
 * The detail of one day: its date, uptime, and the incidents that touched the
 * component that day, or why they are not listed.
 *
 * @param props - The component's props.
 * @param props.bar - The day.
 * @param props.componentId - The component the day belongs to.
 * @param props.document - The status document the incidents come from.
 * @returns The day's detail.
 */
function DayDetail({
  bar,
  componentId,
  document,
}: {
  bar: DailyBar;
  componentId: string;
  document: StatusDocument;
}) {
  const incidents = incidentsOnDay(document, componentId, bar.day);
  return (
    <>
      <p className="day-date">
        <time dateTime={bar.day}>{formatDay(bar.day)}</time>
      </p>
      <p className={`day-uptime status-${bar.status}`}>
        <StatusGlyph status={STATUS_SHAPES[bar.status]} />
        {bar.status === 'no_data'
          ? 'No data recorded'
          : `${formatUptime(bar.uptime)} uptime`}
      </p>
      {incidents.kind === 'unpublished' ? (
        <p className="day-incidents-none">
          {incidents.since === null
            ? 'Incidents for this day are not published on this page.'
            : `Incidents before ${formatDay(incidents.since)} are not published on this page.`}
        </p>
      ) : incidents.incidents.length === 0 ? (
        <p className="day-incidents-none">No incidents</p>
      ) : (
        <ul className="day-incidents">
          {incidents.incidents.map((incident) => (
            <li key={incident.id}>{incident.title}</li>
          ))}
        </ul>
      )}
    </>
  );
}

/**
 * Renders one component with its 90-day uptime bars. Each day is a button:
 * hovering, focusing or tapping it opens that day's detail, the arrow keys,
 * Home and End move between days, and Escape or a tap elsewhere closes it.
 *
 * @param props - The component's props.
 * @param props.component - The component.
 * @param props.document - The status document, for the incidents on each day.
 * @returns The rendered component.
 */
function ComponentRow({
  component,
  document,
}: {
  component: Component;
  document: StatusDocument;
}) {
  const last = component.bars.length - 1;
  const [focusIndex, setFocusIndex] = useState(last);
  const [active, setActive] = useState<number | null>(null);
  const days = useRef<(HTMLButtonElement | null)[]>([]);
  const row = useRef<HTMLDivElement>(null);
  const detailId = useId();
  const activeBar = active === null ? undefined : component.bars[active];

  useEffect(() => {
    if (active === null) {
      return undefined;
    }
    const close = (event: PointerEvent) => {
      if (
        event.target instanceof Node &&
        row.current?.contains(event.target) !== true
      ) {
        setActive(null);
      }
    };
    window.document.addEventListener('pointerdown', close);
    return () => {
      window.document.removeEventListener('pointerdown', close);
    };
  }, [active]);

  const open = (index: number) => {
    setFocusIndex(index);
    setActive(index);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLOListElement>) => {
    if (event.key === 'Escape') {
      setActive(null);
      return;
    }
    const move = DAY_KEYS[event.key];
    if (move === undefined || last < 0) {
      return;
    }
    event.preventDefault();
    const next = move(focusIndex, last);
    open(next);
    days.current[next]?.focus();
  };

  const onBlur = (event: FocusEvent<HTMLOListElement>) => {
    if (
      !(event.relatedTarget instanceof Node) ||
      !event.currentTarget.contains(event.relatedTarget)
    ) {
      setActive(null);
    }
  };

  const position = active === null || last <= 0 ? 0 : (active / last) * 100;
  const detailStyle: CSSProperties & Record<'--day-position', string> = {
    '--day-position': `${position}%`,
  };

  return (
    <li className="component" data-testid={`component-${component.id}`}>
      <div className="component-header">
        <span className="component-name">{component.name}</span>
        <span className={`badge status-${component.status}`}>
          <StatusGlyph status={STATUS_SHAPES[component.status]} />
          {COMPONENT_LABELS[component.status]}
        </span>
      </div>
      <div className="bars-row" ref={row}>
        <ol
          className="bars"
          aria-label={`${component.name} uptime history`}
          onKeyDown={onKeyDown}
          onBlur={onBlur}
          onMouseLeave={() => {
            if (!(
              row.current?.contains(window.document.activeElement) ?? false
            )) {
              setActive(null);
            }
          }}
        >
          {component.bars.map((bar, index) => (
            <li key={bar.day}>
              <button
                type="button"
                ref={(element) => {
                  days.current[index] = element;
                }}
                className={`bar bar-${bar.status}`}
                aria-label={describeBar(bar.day, bar.uptime, bar.status)}
                aria-describedby={active === index ? detailId : undefined}
                tabIndex={index === focusIndex ? 0 : -1}
                onMouseEnter={() => {
                  setActive(index);
                }}
                onFocus={() => {
                  open(index);
                }}
                onClick={() => {
                  open(index);
                }}
              />
            </li>
          ))}
        </ol>
        {activeBar !== undefined && (
          <div
            id={detailId}
            role="tooltip"
            className="day-detail"
            data-testid={`day-detail-${component.id}`}
            style={detailStyle}
          >
            <DayDetail
              bar={activeBar}
              componentId={component.id}
              document={document}
            />
          </div>
        )}
      </div>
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
          <StatusGlyph status={STATUS_SHAPES.maintenance} />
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
    <div className="status-page" style={style}>
      <header>
        <p className="page-title">{document.page.title}</p>
        <p
          className={`overall status-${document.status}`}
          data-testid="overall-status"
        >
          <StatusGlyph status={STATUS_SHAPES[document.status]} size={20} />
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
                <ComponentRow
                  key={component.id}
                  component={component}
                  document={document}
                />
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
