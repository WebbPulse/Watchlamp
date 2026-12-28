/** One entry in the dashboard's primary navigation. */
export interface NavItem {
  /** The link's label. */
  readonly label: string;
  /** The route it opens. */
  readonly path: string;
}

/** The dashboard's sections, in navigation order. */
export const NAV_ITEMS: readonly NavItem[] = [
  { label: 'Monitors', path: '/monitors' },
  { label: 'Incidents', path: '/incidents' },
  { label: 'Alerts', path: '/alerts' },
  { label: 'Maintenance', path: '/maintenance' },
  { label: 'Status page', path: '/status-pages' },
  { label: 'Settings', path: '/settings' },
];
