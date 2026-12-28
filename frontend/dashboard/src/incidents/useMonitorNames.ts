import { useMemo } from 'react';

import { useMonitorChoices } from '../statusPages/components/useMonitorChoices';
import type { MonitorNames } from './display';

/**
 * Reads the name of every monitor, since incidents name theirs by ID only.
 * A failed read leaves the names unknown; the incidents still show.
 *
 * @returns The names by monitor ID, or null until they are read.
 */
export function useMonitorNames(): MonitorNames {
  const { monitors } = useMonitorChoices();
  return useMemo(
    () =>
      monitors === null
        ? null
        : new Map(
            monitors.map(({ monitor_id: id, name }) => [id, name] as const)
          ),
    [monitors]
  );
}
