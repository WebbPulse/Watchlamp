/**
 * The state of the component editor: the draft, what it is based on, and
 * saving it against that version.
 */

import { getErrorCode } from '@webbpulse/api-client';
import {
  invalidateQueries,
  setPolledQueryData,
} from '@webbpulse/api-client/react';
import { useState } from 'react';

import { useWatchlampApi } from '../../api/context';
import type { StatusPage, StatusPageDetail } from '../../api/schemas';
import { statusPageKey, statusPagesKey } from '../queryKeys';
import {
  fromDraft,
  sameComponents,
  toDraft,
  type DraftComponent,
} from './draft';

/** The code the API answers with when the page changed since it was read. */
const VERSION_CONFLICT = 'VERSION_CONFLICT';

/** How the last save went. */
export type SaveOutcome =
  | { readonly kind: 'none' }
  | { readonly kind: 'saving' }
  | { readonly kind: 'saved' }
  | { readonly kind: 'conflict'; readonly latest: StatusPage }
  | { readonly kind: 'failed'; readonly error: unknown };

/** What {@link useComponentEditor} returns. */
export interface ComponentEditorState {
  /** The components as edited so far. */
  readonly draft: readonly DraftComponent[];
  /** Whether the draft differs from the stored page. */
  readonly isDirty: boolean;
  /** How the last save went. */
  readonly outcome: SaveOutcome;
  /** Changes the draft. */
  readonly change: (
    edit: (draft: readonly DraftComponent[]) => readonly DraftComponent[]
  ) => void;
  /** Stores the draft over the version it is based on. */
  readonly save: () => Promise<void>;
  /** Drops every unsaved change. */
  readonly discard: () => void;
  /** After a conflict, drops the draft for the page as now stored. */
  readonly takeLatest: () => void;
  /** After a conflict, stores the draft over the page as now stored. */
  readonly overwriteLatest: () => Promise<void>;
}

/**
 * Edits one status page's components. A newer version read in the background
 * replaces the editor's only while nothing is unsaved, so typing is never
 * lost and a stale save is refused by the API instead of undoing someone
 * else's change. A newer version with the same components, such as one that
 * only set a custom domain, leaves unsaved changes free to save.
 *
 * @param page - The status page as last read.
 * @returns The editor's state and controls.
 */
export function useComponentEditor(
  page: StatusPageDetail
): ComponentEditorState {
  const api = useWatchlampApi();
  const [base, setBase] = useState<StatusPage>(page);
  const [draft, setDraft] = useState(() => toDraft(page.components));
  const [outcome, setOutcome] = useState<SaveOutcome>({ kind: 'none' });
  const isDirty = !sameComponents(fromDraft(draft), base.components);

  /**
   * Starts editing again from a stored page.
   *
   * @param stored - The page to start from.
   * @param next - The outcome to show.
   */
  function restartFrom(stored: StatusPage, next: SaveOutcome) {
    setBase(stored);
    setDraft(toDraft(stored.components));
    setOutcome(next);
  }

  if (page.version > base.version && outcome.kind !== 'saving') {
    if (!isDirty) {
      restartFrom(page, { kind: 'none' });
    } else if (sameComponents(page.components, base.components)) {
      setBase(page);
    }
  }

  /**
   * Stores the draft over one version and shows how it went.
   *
   * @param version - The version the draft replaces.
   */
  async function saveOver(version: number) {
    const pageId = base.page_id;
    setOutcome({ kind: 'saving' });
    try {
      const stored = await api.statusPages.update(pageId, {
        version,
        components: fromDraft(draft),
      });
      restartFrom(stored, { kind: 'saved' });
      setPolledQueryData(statusPageKey(api.source, pageId), {
        ...stored,
        custom_domain_status:
          stored.custom_domain === page.custom_domain
            ? page.custom_domain_status
            : null,
      });
      invalidateQueries(statusPagesKey(api.source));
    } catch (error) {
      if (getErrorCode(error) !== VERSION_CONFLICT) {
        setOutcome({ kind: 'failed', error });
        return;
      }
      try {
        const latest = await api.statusPages.get(pageId);
        setOutcome({ kind: 'conflict', latest });
      } catch (readError) {
        setOutcome({ kind: 'failed', error: readError });
      }
    }
  }

  return {
    draft,
    isDirty,
    outcome,
    change: (edit) => {
      setDraft(edit);
      if (outcome.kind === 'saved' || outcome.kind === 'failed') {
        setOutcome({ kind: 'none' });
      }
    },
    save: () => saveOver(base.version),
    discard: () => {
      restartFrom(base, { kind: 'none' });
    },
    takeLatest: () => {
      if (outcome.kind === 'conflict') {
        restartFrom(outcome.latest, { kind: 'none' });
      }
    },
    overwriteLatest: () =>
      outcome.kind === 'conflict'
        ? saveOver(outcome.latest.version)
        : Promise.resolve(),
  };
}
