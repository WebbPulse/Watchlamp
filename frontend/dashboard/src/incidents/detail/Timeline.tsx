import { RelativeTime } from '@webbpulse/app-shell/time';

import {
  EmptyMessage,
  ErrorState,
  LoadingState,
} from '../../components/states';
import { unescapeStored } from '../../maintenance/form/draft';
import { STATUS_LABELS } from '../display';
import './detail.css';
import { useIncidentUpdates } from './useIncident';

/** Props for {@link Timeline}. */
export interface TimelineProps {
  /** The incident whose updates are listed. */
  readonly incidentId: string;
}

/**
 * An incident's updates, newest first, reading on as the end comes into view.
 *
 * @param props - The incident's ID.
 * @returns The timeline section.
 */
export function Timeline({ incidentId }: TimelineProps) {
  return (
    <section
      className="wl-card wl-detail-card"
      aria-labelledby="incident-timeline"
    >
      <h2 id="incident-timeline" className="wl-section-title">
        Timeline
      </h2>
      <TimelineEntries incidentId={incidentId} />
    </section>
  );
}

/**
 * The updates themselves. Each body is shown as the plain text its author
 * wrote, Markdown marks included, so no markup or link in it is live here.
 *
 * @param props - The incident's ID.
 * @returns The updates, or their loading, error or empty state.
 */
function TimelineEntries({ incidentId }: TimelineProps) {
  const list = useIncidentUpdates(incidentId);
  if (list.items === null) {
    return list.error === null ? (
      <LoadingState label="Loading updates" rows={2} />
    ) : (
      <ErrorState
        error={list.error}
        fallback="The updates could not be loaded."
        onRetry={list.retry}
      />
    );
  }
  if (list.items.length === 0) {
    return (
      <EmptyMessage
        title="No updates yet"
        message="Updates show here once they are posted."
      />
    );
  }
  return (
    <>
      <ol className="wl-timeline" aria-label="Updates">
        {list.items.map((update) => (
          <li key={update.update_id} className="wl-timeline-entry">
            <div className="wl-timeline-head">
              <strong>{STATUS_LABELS[update.status]}</strong>
              <span className="wl-update-note">
                <RelativeTime value={update.posted_at} />
              </span>
            </div>
            <p className="wl-timeline-body">{unescapeStored(update.body)}</p>
          </li>
        ))}
      </ol>
      {list.isFetchingNext ? (
        <LoadingState label="Loading more updates" rows={2} />
      ) : null}
      {list.error === null ? null : (
        <ErrorState
          error={list.error}
          fallback="The next updates could not be loaded."
          onRetry={list.retry}
        />
      )}
      {list.hasMore ? <div ref={list.sentinelRef} /> : null}
    </>
  );
}
