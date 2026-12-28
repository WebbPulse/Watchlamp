import { Badge } from '@webbpulse/ui';
import type { ComponentProps } from 'react';

import { SEVERITY_LABELS, STATUS_LABELS } from './display';
import type { Incident, IncidentSeverity } from './schemas';

/** The badge each severity is drawn with; its word carries the meaning. */
const SEVERITY_VARIANTS: Readonly<
  Record<IncidentSeverity, ComponentProps<typeof Badge>['variant']>
> = {
  critical: 'destructive',
  error: 'destructive',
  warning: 'warning',
  info: 'info',
};

/** Props for {@link IncidentBadges}. */
export interface IncidentBadgesProps {
  /** The incident whose severity and status are drawn. */
  readonly incident: Pick<Incident, 'severity' | 'status'>;
}

/**
 * An incident's severity and status, each as a word in a badge.
 *
 * @param props - The incident.
 * @returns The two badges.
 */
export function IncidentBadges({ incident }: IncidentBadgesProps) {
  return (
    <span className="wl-incident-badges">
      <Badge variant={SEVERITY_VARIANTS[incident.severity]}>
        {SEVERITY_LABELS[incident.severity]}
      </Badge>
      <Badge variant={incident.status === 'resolved' ? 'success' : 'outline'}>
        {STATUS_LABELS[incident.status]}
      </Badge>
    </span>
  );
}
