/** The one query key `status.json` is read under. */
export const STATUS_QUERY_KEY = ['status-document'] as const;

/** How often an open page re-reads `status.json`, in milliseconds. */
export const STATUS_POLL_INTERVAL_MS = 60_000;
