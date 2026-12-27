/** The overall or per-component state shown on a status page. */
export type ComponentStatus =
  'operational' | 'degraded' | 'outage' | 'maintenance' | 'unknown';

/** The state of one day's uptime bar. */
export type BarStatus = 'operational' | 'degraded' | 'outage' | 'no_data';

/** The lifecycle stage of an incident or of one of its updates. */
export type IncidentStatus =
  'investigating' | 'identified' | 'monitoring' | 'resolved';

/** Where a maintenance window stands relative to the render time. */
export type MaintenancePhase = 'scheduled' | 'in_progress' | 'completed';

/** The page's colour scheme preference. */
export type ThemeMode = 'light' | 'dark' | 'auto';

/** One day of a component's uptime history. */
export interface DailyBar {
  day: string;
  uptime: number | null;
  status: BarStatus;
}

/** One monitored component on the page. */
export interface Component {
  id: string;
  name: string;
  group: string | null;
  status: ComponentStatus;
  uptime_90d: number | null;
  bars: DailyBar[];
}

/** One posted update on an incident. */
export interface IncidentUpdate {
  status: IncidentStatus;
  body: string;
  posted_at: string;
}

/** An open or recently resolved incident. */
export interface Incident {
  id: string;
  title: string;
  status: IncidentStatus;
  started_at: string;
  resolved_at: string | null;
  components: string[];
  updates: IncidentUpdate[];
}

/** A scheduled or in-progress maintenance window. */
export interface Maintenance {
  id: string;
  title: string;
  description: string;
  starts_at: string;
  ends_at: string;
  phase: MaintenancePhase;
  components: string[];
}

/** The page's own presentation settings. */
export interface PageSettings {
  title: string;
  slug: string;
  theme: { mode: ThemeMode; accent_color: string };
}

/** The `status.json` document the renderer publishes for one page. */
export interface StatusDocument {
  schema_version: number;
  generated_at: string;
  page: PageSettings;
  status: ComponentStatus;
  components: Component[];
  incidents: { open: Incident[]; recent: Incident[] };
  maintenance: Maintenance[];
}

/** The only `status.json` schema version this bundle understands. */
export const SCHEMA_VERSION = 1;

/** Raised when a fetched document is not a status document this bundle can render. */
export class InvalidStatusDocumentError extends Error {
  /**
   * @param path - Where in the document the problem was found.
   */
  constructor(path: string) {
    super(`Invalid status document at ${path}.`);
    this.name = 'InvalidStatusDocumentError';
  }
}

/** HTTP statuses that mean no status page is published at this address. */
const NOT_FOUND_STATUSES: ReadonlySet<number> = new Set([403, 404]);

/** Raised when `status.json` is absent, so this address has no status page. */
export class StatusPageNotFoundError extends Error {
  /** The HTTP status the request answered. */
  readonly status: number;

  /**
   * @param status - The HTTP status the request answered.
   */
  constructor(status: number) {
    super(`status.json returned ${status}.`);
    this.name = 'StatusPageNotFoundError';
    this.status = status;
  }
}

/** How often the renderer guarantees a fresh document: the nightly re-render. */
export const RENDER_INTERVAL_MS = 24 * 60 * 60 * 1000;

/** Grace past a missed nightly render before a document is called stale. */
export const STALE_GRACE_MS = 2 * 60 * 60 * 1000;

/** Age of `generated_at` past which the page warns that its status is stale. */
export const STALE_AFTER_MS = RENDER_INTERVAL_MS + STALE_GRACE_MS;

/**
 * Measures how long ago a document was rendered.
 *
 * @param document - The status document.
 * @param now - The current time, in epoch milliseconds.
 * @returns The age in milliseconds, never negative, or null when `generated_at` is not a time.
 */
export function documentAge(
  document: Pick<StatusDocument, 'generated_at'>,
  now: number
): number | null {
  const generated = Date.parse(document.generated_at);
  if (Number.isNaN(generated)) {
    return null;
  }
  return Math.max(0, now - generated);
}

/**
 * Whether a document is older than the renderer's guaranteed cadence allows.
 *
 * @param document - The status document.
 * @param now - The current time, in epoch milliseconds.
 * @returns True when `generated_at` is more than {@link STALE_AFTER_MS} old or unreadable.
 */
export function isStale(
  document: Pick<StatusDocument, 'generated_at'>,
  now: number
): boolean {
  const age = documentAge(document, now);
  return age === null || age > STALE_AFTER_MS;
}

type Fields = ReadonlyMap<string, unknown>;

const COMPONENT_STATUSES: readonly ComponentStatus[] = [
  'operational',
  'degraded',
  'outage',
  'maintenance',
  'unknown',
];
const BAR_STATUSES: readonly BarStatus[] = [
  'operational',
  'degraded',
  'outage',
  'no_data',
];
const INCIDENT_STATUSES: readonly IncidentStatus[] = [
  'investigating',
  'identified',
  'monitoring',
  'resolved',
];
const MAINTENANCE_PHASES: readonly MaintenancePhase[] = [
  'scheduled',
  'in_progress',
  'completed',
];
const THEME_MODES: readonly ThemeMode[] = ['light', 'dark', 'auto'];
const ACCENT_COLOR = /^#[0-9a-f]{6}$/;

/**
 * Narrows a value to a plain object and exposes its own fields.
 *
 * @param value - The value to check.
 * @param path - Its location, for the error.
 * @returns The object's own fields by name.
 * @throws {InvalidStatusDocumentError} When it is not an object.
 */
function object(value: unknown, path: string): Fields {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new InvalidStatusDocumentError(path);
  }
  return new Map<string, unknown>(Object.entries(value));
}

/**
 * Narrows a value to a string.
 *
 * @param value - The value to check.
 * @param path - Its location, for the error.
 * @returns The string.
 * @throws {InvalidStatusDocumentError} When it is not a string.
 */
function string(value: unknown, path: string): string {
  if (typeof value !== 'string') {
    throw new InvalidStatusDocumentError(path);
  }
  return value;
}

/**
 * Narrows a value to a string or null.
 *
 * @param value - The value to check.
 * @param path - Its location, for the error.
 * @returns The string, or null.
 * @throws {InvalidStatusDocumentError} When it is neither.
 */
function nullableString(value: unknown, path: string): string | null {
  return value === null ? null : string(value, path);
}

/**
 * Narrows a value to a percentage or null.
 *
 * @param value - The value to check.
 * @param path - Its location, for the error.
 * @returns The percentage, or null.
 * @throws {InvalidStatusDocumentError} When it is neither.
 */
function percentage(value: unknown, path: string): number | null {
  if (value === null) {
    return null;
  }
  if (typeof value !== 'number' || !(value >= 0 && value <= 100)) {
    throw new InvalidStatusDocumentError(path);
  }
  return value;
}

/**
 * Narrows a value to one of a fixed set of strings.
 *
 * @param value - The value to check.
 * @param allowed - The accepted values.
 * @param path - Its location, for the error.
 * @returns The value.
 * @throws {InvalidStatusDocumentError} When it is not one of them.
 */
function oneOf<T extends string>(
  value: unknown,
  allowed: readonly T[],
  path: string
): T {
  const found = allowed.find((candidate) => candidate === value);
  if (found === undefined) {
    throw new InvalidStatusDocumentError(path);
  }
  return found;
}

/**
 * Narrows a value to an array and parses each element.
 *
 * @param value - The value to check.
 * @param path - Its location, for the error.
 * @param parse - Parses one element given it and its path.
 * @returns The parsed elements.
 * @throws {InvalidStatusDocumentError} When it is not an array or an element is invalid.
 */
function list<T>(
  value: unknown,
  path: string,
  parse: (item: unknown, path: string) => T
): T[] {
  if (!Array.isArray(value)) {
    throw new InvalidStatusDocumentError(path);
  }
  return value.map((item: unknown, index) => parse(item, `${path}[${index}]`));
}

/**
 * Parses one day's bar.
 *
 * @param value - The raw bar.
 * @param path - Its location.
 * @returns The bar.
 */
function parseBar(value: unknown, path: string): DailyBar {
  const raw = object(value, path);
  return {
    day: string(raw.get('day'), `${path}.day`),
    uptime: percentage(raw.get('uptime'), `${path}.uptime`),
    status: oneOf(raw.get('status'), BAR_STATUSES, `${path}.status`),
  };
}

/**
 * Parses one component.
 *
 * @param value - The raw component.
 * @param path - Its location.
 * @returns The component.
 */
function parseComponent(value: unknown, path: string): Component {
  const raw = object(value, path);
  return {
    id: string(raw.get('id'), `${path}.id`),
    name: string(raw.get('name'), `${path}.name`),
    group: nullableString(raw.get('group'), `${path}.group`),
    status: oneOf(raw.get('status'), COMPONENT_STATUSES, `${path}.status`),
    uptime_90d: percentage(raw.get('uptime_90d'), `${path}.uptime_90d`),
    bars: list(raw.get('bars'), `${path}.bars`, parseBar),
  };
}

/**
 * Parses one incident update.
 *
 * @param value - The raw update.
 * @param path - Its location.
 * @returns The update.
 */
function parseUpdate(value: unknown, path: string): IncidentUpdate {
  const raw = object(value, path);
  return {
    status: oneOf(raw.get('status'), INCIDENT_STATUSES, `${path}.status`),
    body: string(raw.get('body'), `${path}.body`),
    posted_at: string(raw.get('posted_at'), `${path}.posted_at`),
  };
}

/**
 * Parses one incident.
 *
 * @param value - The raw incident.
 * @param path - Its location.
 * @returns The incident.
 */
function parseIncident(value: unknown, path: string): Incident {
  const raw = object(value, path);
  return {
    id: string(raw.get('id'), `${path}.id`),
    title: string(raw.get('title'), `${path}.title`),
    status: oneOf(raw.get('status'), INCIDENT_STATUSES, `${path}.status`),
    started_at: string(raw.get('started_at'), `${path}.started_at`),
    resolved_at: nullableString(raw.get('resolved_at'), `${path}.resolved_at`),
    components: list(raw.get('components'), `${path}.components`, string),
    updates: list(raw.get('updates'), `${path}.updates`, parseUpdate),
  };
}

/**
 * Parses one maintenance window.
 *
 * @param value - The raw window.
 * @param path - Its location.
 * @returns The window.
 */
function parseMaintenance(value: unknown, path: string): Maintenance {
  const raw = object(value, path);
  return {
    id: string(raw.get('id'), `${path}.id`),
    title: string(raw.get('title'), `${path}.title`),
    description: string(raw.get('description'), `${path}.description`),
    starts_at: string(raw.get('starts_at'), `${path}.starts_at`),
    ends_at: string(raw.get('ends_at'), `${path}.ends_at`),
    phase: oneOf(raw.get('phase'), MAINTENANCE_PHASES, `${path}.phase`),
    components: list(raw.get('components'), `${path}.components`, string),
  };
}

/**
 * Parses the page's settings, refusing an accent colour that is not a plain hex colour.
 *
 * @param value - The raw settings.
 * @returns The settings.
 * @throws {InvalidStatusDocumentError} When the accent colour is not a plain hex colour.
 */
function parsePage(value: unknown): PageSettings {
  const raw = object(value, 'page');
  const theme = object(raw.get('theme'), 'page.theme');
  const accent = string(theme.get('accent_color'), 'page.theme.accent_color');
  if (!ACCENT_COLOR.test(accent)) {
    throw new InvalidStatusDocumentError('page.theme.accent_color');
  }
  return {
    title: string(raw.get('title'), 'page.title'),
    slug: string(raw.get('slug'), 'page.slug'),
    theme: {
      mode: oneOf(theme.get('mode'), THEME_MODES, 'page.theme.mode'),
      accent_color: accent,
    },
  };
}

/**
 * Validates an untrusted value as a `status.json` document.
 *
 * @param value - The parsed JSON.
 * @returns The document, holding only the fields this bundle knows.
 * @throws {InvalidStatusDocumentError} When the value is not a supported document.
 */
export function parseStatusDocument(value: unknown): StatusDocument {
  const raw = object(value, '$');
  if (raw.get('schema_version') !== SCHEMA_VERSION) {
    throw new InvalidStatusDocumentError('schema_version');
  }
  const incidents = object(raw.get('incidents'), 'incidents');
  return {
    schema_version: SCHEMA_VERSION,
    generated_at: string(raw.get('generated_at'), 'generated_at'),
    page: parsePage(raw.get('page')),
    status: oneOf(raw.get('status'), COMPONENT_STATUSES, 'status'),
    components: list(raw.get('components'), 'components', parseComponent),
    incidents: {
      open: list(incidents.get('open'), 'incidents.open', parseIncident),
      recent: list(incidents.get('recent'), 'incidents.recent', parseIncident),
    },
    maintenance: list(raw.get('maintenance'), 'maintenance', parseMaintenance),
  };
}

/**
 * Fetches and validates the page's `status.json`, relative to the page's own origin.
 *
 * @param signal - Aborts the request when the caller no longer needs it.
 * @param fetcher - The fetch implementation.
 * @returns The document.
 * @throws {StatusPageNotFoundError} When the page has no `status.json`.
 * @throws {Error} When the request fails or the document is invalid.
 */
export async function fetchStatusDocument(
  signal?: AbortSignal,
  fetcher: typeof fetch = fetch
): Promise<StatusDocument> {
  const response = await fetcher('status.json', {
    cache: 'no-cache',
    ...(signal === undefined ? {} : { signal }),
  });
  if (NOT_FOUND_STATUSES.has(response.status)) {
    throw new StatusPageNotFoundError(response.status);
  }
  if (!response.ok) {
    throw new Error(`status.json returned ${response.status}.`);
  }
  return parseStatusDocument(await response.json());
}
