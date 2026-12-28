import { Button, Field, Input } from '@webbpulse/ui';
import type { PointerEvent as ReactPointerEvent } from 'react';

import { MAX_NAME_LENGTH, type DraftComponent } from './draft';

/** Which side of a row a dragged one would land on. */
export type DropEdge = 'before' | 'after';

/** Props for {@link ComponentRow}. */
export interface ComponentRowProps {
  /** The component as edited so far. */
  readonly component: DraftComponent;
  /** The monitor's own name, shown only here in the dashboard. */
  readonly monitorName: string;
  /** The row's place, from zero. */
  readonly index: number;
  /** How many rows there are. */
  readonly count: number;
  /** The ID of the list of group names to suggest. */
  readonly groupListId: string;
  /** What is wrong with the public name, once saving was tried. */
  readonly nameError: string | undefined;
  /** Whether this row is being dragged. */
  readonly isDragged: boolean;
  /** Where a dragged row would land beside this one, if here. */
  readonly dropEdge: DropEdge | undefined;
  /** Whether the row can be changed. */
  readonly disabled: boolean;
  /** Changes the public name or group. */
  readonly onEdit: (
    change: Partial<Pick<DraftComponent, 'name' | 'group'>>
  ) => void;
  /** Moves the row to another place. */
  readonly onMove: (to: number) => void;
  /** Takes the component off the page. */
  readonly onRemove: () => void;
  /** Starts dragging the row. */
  readonly onDragStart: (event: ReactPointerEvent) => void;
}

/**
 * One component in the editor: its monitor, public name, group and the
 * controls that move or remove it.
 *
 * @param props - The component and what its controls do.
 * @returns The row.
 */
export function ComponentRow({
  component,
  monitorName,
  index,
  count,
  groupListId,
  nameError,
  isDragged,
  dropEdge,
  disabled,
  onEdit,
  onMove,
  onRemove,
  onDragStart,
}: ComponentRowProps) {
  const isFirst = index === 0;
  const isLast = index === count - 1;
  return (
    <li
      className="wl-component"
      data-dragged={isDragged}
      data-drop={dropEdge}
      aria-label={monitorName}
    >
      <span
        className="wl-component-handle"
        aria-hidden="true"
        data-testid="component-handle"
        onPointerDown={disabled ? undefined : onDragStart}
      >
        ⠿
      </span>
      <p className="wl-component-monitor wl-break">{monitorName}</p>
      <div className="wl-component-actions">
        <Button
          variant="ghost"
          size="icon"
          aria-label={`Move ${monitorName} up`}
          aria-disabled={isFirst}
          disabled={disabled}
          onClick={() => {
            if (!isFirst) {
              onMove(index - 1);
            }
          }}
        >
          <span aria-hidden="true">↑</span>
        </Button>
        <Button
          variant="ghost"
          size="icon"
          aria-label={`Move ${monitorName} down`}
          aria-disabled={isLast}
          disabled={disabled}
          onClick={() => {
            if (!isLast) {
              onMove(index + 1);
            }
          }}
        >
          <span aria-hidden="true">↓</span>
        </Button>
        <Button
          variant="ghost"
          size="sm"
          aria-label={`Remove ${monitorName}`}
          disabled={disabled}
          onClick={onRemove}
        >
          Remove
        </Button>
      </div>
      <div className="wl-component-fields">
        <Field label="Public name" required error={nameError}>
          {(control) => (
            <Input
              {...control}
              value={component.name}
              maxLength={MAX_NAME_LENGTH}
              autoComplete="off"
              disabled={disabled}
              onChange={(event) => {
                onEdit({ name: event.target.value });
              }}
            />
          )}
        </Field>
        <Field label="Group">
          {(control) => (
            <Input
              {...control}
              value={component.group}
              maxLength={MAX_NAME_LENGTH}
              placeholder="Ungrouped"
              autoComplete="off"
              list={groupListId}
              disabled={disabled}
              onChange={(event) => {
                onEdit({ group: event.target.value });
              }}
            />
          )}
        </Field>
      </div>
    </li>
  );
}
