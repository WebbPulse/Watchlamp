import { errorMessage } from '@webbpulse/api-client';
import { ConfirmDialog } from '@webbpulse/ui';
import { useState, type ReactElement } from 'react';

import { useWatchlampApi } from '../../api/context';
import type { Monitor } from '../../api/schemas';
import { uncacheMonitor } from '../cache';
import { isMissing } from '../form/problems';

/** Props for {@link DeleteMonitor}. */
export interface DeleteMonitorProps {
  /** The monitor to delete. */
  readonly monitor: Pick<Monitor, 'monitor_id' | 'name'>;
  /** The control that opens the dialog, when it is not opened with `open`. */
  readonly trigger?: ReactElement;
  /** Whether the dialog is open, when the caller holds that. */
  readonly open?: boolean;
  /** Called with the next open state. */
  readonly onOpenChange?: (open: boolean) => void;
  /** Runs once the monitor is gone. */
  readonly onDeleted?: () => void | Promise<void>;
}

/**
 * The confirmation that deletes a monitor. One that is already gone counts as
 * deleted, and a failure keeps the dialog open with the reason.
 *
 * @param props - The monitor and how the dialog opens.
 * @returns The dialog, with its trigger if one was given.
 */
export function DeleteMonitor({
  monitor,
  trigger,
  open,
  onOpenChange,
  onDeleted,
}: DeleteMonitorProps) {
  const { monitorChanges, source } = useWatchlampApi();
  const [error, setError] = useState<string | null>(null);

  const remove = async () => {
    setError(null);
    try {
      await monitorChanges.remove(monitor.monitor_id);
    } catch (reason) {
      if (!isMissing(reason)) {
        setError(
          errorMessage(reason, 'The monitor could not be deleted. Try again.')
        );
        throw reason;
      }
    }
    uncacheMonitor(source, monitor.monitor_id);
    await onDeleted?.();
  };

  return (
    <ConfirmDialog
      {...(trigger === undefined ? {} : { trigger })}
      {...(open === undefined ? {} : { open })}
      title={<span className="wl-break">Delete {monitor.name}?</span>}
      variant="destructive"
      confirmLabel="Delete monitor"
      loadingLabel="Deleting"
      error={error}
      onOpenChange={(next) => {
        setError(null);
        onOpenChange?.(next);
      }}
      onConfirm={remove}
    >
      Watchlamp stops checking it right away. This cannot be undone.
    </ConfirmDialog>
  );
}
