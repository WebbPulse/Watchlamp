import { errorMessage } from '@webbpulse/api-client';
import { Button, Menu, MenuItem } from '@webbpulse/ui';
import { useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { useWatchlampApi } from '../../api/context';
import type { Monitor } from '../../api/schemas';
import { cacheMonitor, refreshMonitorList } from '../cache';
import {
  CHANGED_ELSEWHERE,
  isMissing,
  isVersionConflict,
} from '../form/problems';
import { editMonitorPath } from '../paths';
import './actions.css';
import { DeleteMonitor } from './DeleteMonitor';

/** Props for {@link MonitorActions}. */
export interface MonitorActionsProps {
  /** The monitor the actions change. */
  readonly monitor: Monitor;
}

/** Why the last pause or resume failed. */
interface ChangeProblem {
  /** What to show under the card. */
  readonly message: string;
  /** Whether the list is out of date and has to be read again. */
  readonly isStale: boolean;
}

/**
 * What can be done to a listed monitor: edit it, pause or resume it, and
 * delete it behind a confirmation. A failed pause says why under the card,
 * and offers to reload the list when it is out of date.
 *
 * @param props - The monitor.
 * @returns The menu and the reason the last change failed, if it did.
 */
export function MonitorActions({ monitor }: MonitorActionsProps) {
  const { monitorChanges, source } = useWatchlampApi();
  const navigate = useNavigate();
  const [isChanging, setIsChanging] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);
  const [problem, setProblem] = useState<ChangeProblem | null>(null);
  const verb = monitor.paused ? 'resume' : 'pause';

  const togglePaused = async () => {
    setIsChanging(true);
    setProblem(null);
    try {
      cacheMonitor(
        source,
        await monitorChanges.update(monitor.monitor_id, {
          version: monitor.version,
          paused: !monitor.paused,
        })
      );
    } catch (error) {
      setProblem({
        message: isVersionConflict(error)
          ? `${CHANGED_ELSEWHERE}.`
          : errorMessage(error, `The monitor did not ${verb}. Try again.`),
        isStale: isVersionConflict(error) || isMissing(error),
      });
    } finally {
      setIsChanging(false);
    }
  };

  return (
    <>
      <div className="wl-monitor-actions">
        <Menu
          align="end"
          label={`Actions for ${monitor.name}`}
          trigger={
            <Button
              variant="ghost"
              size="sm"
              aria-label={`Actions for ${monitor.name}`}
              loading={isChanging}
            >
              <span aria-hidden="true">⋯</span>
            </Button>
          }
        >
          <MenuItem
            onSelect={() => void navigate(editMonitorPath(monitor.monitor_id))}
          >
            Edit
          </MenuItem>
          <MenuItem onSelect={() => void togglePaused()}>
            {monitor.paused ? 'Resume' : 'Pause'}
          </MenuItem>
          <MenuItem
            destructive
            onSelect={() => {
              setIsDeleting(true);
            }}
          >
            Delete
          </MenuItem>
        </Menu>
        <DeleteMonitor
          monitor={monitor}
          open={isDeleting}
          onOpenChange={setIsDeleting}
        />
      </div>
      {problem === null ? null : (
        <div role="alert" className="wl-monitor-problem">
          <span className="wl-break">{problem.message}</span>
          {problem.isStale ? (
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                setProblem(null);
                refreshMonitorList(source);
              }}
            >
              Reload
            </Button>
          ) : null}
        </div>
      )}
    </>
  );
}
