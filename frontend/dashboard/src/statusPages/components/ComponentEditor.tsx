import { errorMessage } from '@webbpulse/api-client';
import { Button, Combobox } from '@webbpulse/ui';
import { useId, useRef, useState, type SyntheticEvent } from 'react';

import type { StatusPageDetail } from '../../api/schemas';
import { ErrorState } from '../../components/states';
import { shortTarget } from '../../monitors/display';
import { ComponentPreview } from './ComponentPreview';
import { ComponentRow, type DropEdge } from './ComponentRow';
import {
  addComponent,
  editComponent,
  fromDraft,
  groupNames,
  MAX_COMPONENTS,
  moveComponent,
  removeComponent,
} from './draft';
import { useComponentEditor } from './useComponentEditor';
import { useDragReorder, type Drag } from './useDragReorder';
import { useMonitorChoices } from './useMonitorChoices';

/**
 * Where a dragged row would land beside the row at one index.
 *
 * @param drag - The drag in progress, or null.
 * @param index - The row's index.
 * @returns The edge to mark, or undefined when the drop is elsewhere.
 */
function dropEdgeAt(drag: Drag | null, index: number): DropEdge | undefined {
  if (drag === null || drag.to === drag.from || drag.to !== index) {
    return undefined;
  }
  return drag.to < drag.from ? 'before' : 'after';
}

/** Props for {@link ComponentEditor}. */
export interface ComponentEditorProps {
  /** The status page whose components are edited. */
  readonly page: StatusPageDetail;
}

/**
 * Edits which monitors a status page shows, under which public names, in
 * which groups and in what order. Nothing changes for visitors until Save.
 *
 * @param props - The status page.
 * @returns The editor beside its preview.
 */
export function ComponentEditor({ page }: ComponentEditorProps) {
  const editor = useComponentEditor(page);
  const choices = useMonitorChoices();
  const { draft, outcome } = editor;
  const [showsProblems, setShowsProblems] = useState(false);
  const [announcement, setAnnouncement] = useState('');
  const formRef = useRef<HTMLFormElement>(null);
  const groupListId = useId();
  const isSaving = outcome.kind === 'saving';
  const isLocked = isSaving || outcome.kind === 'conflict';
  const isFull = draft.length >= MAX_COMPONENTS;
  const used = new Set(draft.map(({ monitorId }) => monitorId));
  const monitorsById = new Map(
    choices.monitors?.map((monitor) => [monitor.monitor_id, monitor])
  );

  /**
   * The name a component's monitor goes by in the dashboard.
   *
   * @param monitorId - The monitor.
   * @returns Its name, or its ID while the name is unknown.
   */
  function monitorNameOf(monitorId: string): string {
    return monitorsById.get(monitorId)?.name ?? monitorId;
  }

  /**
   * Moves a component and says where it went.
   *
   * @param monitorId - The component's monitor.
   * @param to - The index it should end up at.
   */
  function move(monitorId: string, to: number) {
    editor.change((current) => moveComponent(current, monitorId, to));
    setAnnouncement(
      `${monitorNameOf(monitorId)} is now ${String(to + 1)} of ${String(draft.length)}.`
    );
  }

  const { listRef, drag, start } = useDragReorder(move);

  /**
   * Saves when every component has a public name, and otherwise shows which
   * ones do not and goes to the first.
   *
   * @param event - The form's submission.
   */
  function submit(event: SyntheticEvent) {
    event.preventDefault();
    if (isLocked || !editor.isDirty) {
      return;
    }
    const unnamed = draft.findIndex(({ name }) => name.trim() === '');
    if (unnamed !== -1) {
      setShowsProblems(true);
      listRef.current?.children[unnamed]?.querySelector('input')?.focus();
      return;
    }
    setShowsProblems(false);
    void editor.save();
  }

  return (
    <div className="wl-detail-grid">
      <form
        ref={formRef}
        className="wl-card wl-detail-card"
        aria-labelledby="page-components"
        noValidate
        onSubmit={submit}
      >
        <h2 id="page-components" className="wl-section-title">
          Components
        </h2>
        <p className="wl-page-description">
          Choose the monitors this page shows and the name visitors see for
          each. The monitor&apos;s own name and URL stay private.
        </p>

        {choices.error !== null && choices.monitors === null ? (
          <ErrorState
            error={choices.error}
            fallback="The monitors could not be loaded."
            onRetry={choices.refetch}
          />
        ) : (
          <Combobox
            label="Search monitors"
            aria-label="Add a monitor"
            placeholder="Add a monitor"
            searchPlaceholder="Search by name or URL"
            emptyMessage="No other monitors match."
            loadingMessage="Loading monitors"
            loading={choices.monitors === null}
            disabled={isLocked || isFull}
            value={null}
            options={(choices.monitors ?? [])
              .filter((monitor) => !used.has(monitor.monitor_id))
              .map((monitor) => ({
                value: monitor.monitor_id,
                label: monitor.name,
                detail: shortTarget(monitor.check.url),
              }))}
            onValueChange={(monitorId) => {
              if (monitorId !== null) {
                editor.change((current) => addComponent(current, monitorId));
                setAnnouncement(`${monitorNameOf(monitorId)} added.`);
              }
            }}
          />
        )}
        {isFull ? (
          <p className="wl-page-description">
            A page can show up to {MAX_COMPONENTS} components.
          </p>
        ) : null}

        {draft.length === 0 ? (
          <p className="wl-page-description">
            This page shows no components yet.
          </p>
        ) : (
          <ol
            ref={listRef}
            className="wl-components"
            aria-labelledby="page-components"
          >
            {draft.map((component, index) => {
              const { monitorId } = component;
              return (
                <ComponentRow
                  key={monitorId}
                  component={component}
                  monitorName={monitorNameOf(monitorId)}
                  index={index}
                  count={draft.length}
                  groupListId={groupListId}
                  nameError={
                    showsProblems && component.name.trim() === ''
                      ? 'Enter the name visitors will see.'
                      : undefined
                  }
                  isDragged={drag?.key === monitorId}
                  dropEdge={dropEdgeAt(drag, index)}
                  disabled={isLocked}
                  onEdit={(change) => {
                    editor.change((current) =>
                      editComponent(current, monitorId, change)
                    );
                  }}
                  onMove={(to) => {
                    move(monitorId, to);
                  }}
                  onRemove={() => {
                    editor.change((current) =>
                      removeComponent(current, monitorId)
                    );
                    setAnnouncement(`${monitorNameOf(monitorId)} removed.`);
                    formRef.current?.querySelector('button')?.focus();
                  }}
                  onDragStart={(event) => {
                    start(event, monitorId, index);
                  }}
                />
              );
            })}
          </ol>
        )}
        <datalist id={groupListId}>
          {groupNames(draft).map((name) => (
            <option key={name} value={name} />
          ))}
        </datalist>

        {outcome.kind === 'conflict' ? (
          <div className="wl-conflict" role="alert">
            <p>
              This status page changed while you were editing, so your changes
              are not saved. You can load the current page and lose your
              changes, or replace its components with yours.
            </p>
            <div className="wl-editor-actions">
              <Button variant="secondary" onClick={editor.takeLatest}>
                Load the current page
              </Button>
              <Button
                variant="destructive-outline"
                onClick={() => void editor.overwriteLatest()}
              >
                Replace with my changes
              </Button>
            </div>
          </div>
        ) : null}
        {outcome.kind === 'failed' ? (
          <p className="wl-conflict" role="alert">
            {errorMessage(
              outcome.error,
              'The components could not be saved. Try again.'
            )}
          </p>
        ) : null}

        <div className="wl-editor-actions">
          <Button
            type="submit"
            loading={isSaving}
            disabled={isLocked || !editor.isDirty}
          >
            Save components
          </Button>
          <Button
            variant="secondary"
            disabled={isLocked || !editor.isDirty}
            onClick={() => {
              setShowsProblems(false);
              editor.discard();
            }}
          >
            Discard changes
          </Button>
          <span role="status" className="wl-page-description">
            {outcome.kind === 'saved' ? 'Saved.' : ''}
          </span>
        </div>
        <p className="wl-visually-hidden" aria-live="polite">
          {announcement}
        </p>
      </form>
      <ComponentPreview components={fromDraft(draft)} />
    </div>
  );
}
