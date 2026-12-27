/**
 * The component list being edited: every change returns a new list, and the
 * API's own limits are checked before anything is sent.
 */

import type { PageComponent } from '../../api/schemas';

/** The most components the API stores on one status page. */
export const MAX_COMPONENTS = 100;

/** The longest public name or group the API stores. */
export const MAX_NAME_LENGTH = 100;

/** One component as typed so far. An empty group means ungrouped. */
export interface DraftComponent {
  /** The monitor whose health the component shows, unique on the page. */
  readonly monitorId: string;
  /** The public name as typed. */
  readonly name: string;
  /** The group as typed. */
  readonly group: string;
}

/** Components that share a group, or one ungrouped component. */
export interface PreviewSection {
  /** The group's name, or null for an ungrouped component. */
  readonly name: string | null;
  /** The section's components, in page order. */
  readonly components: readonly PageComponent[];
}

/**
 * Starts a draft from the stored components.
 *
 * @param components - The components as the API returned them.
 * @returns The draft.
 */
export function toDraft(
  components: readonly PageComponent[]
): readonly DraftComponent[] {
  return components.map((component) => ({
    monitorId: component.monitor_id,
    name: component.name,
    group: component.group ?? '',
  }));
}

/**
 * Turns a draft into what the API stores, trimmed as the API trims it.
 *
 * @param draft - The draft.
 * @returns The components.
 */
export function fromDraft(draft: readonly DraftComponent[]): PageComponent[] {
  return draft.map(({ monitorId, name, group }) => ({
    monitor_id: monitorId,
    name: name.trim(),
    group: group.trim() === '' ? null : group.trim(),
  }));
}

/**
 * Whether two component lists would be stored alike.
 *
 * @param a - One list.
 * @param b - The other.
 * @returns True when nothing differs.
 */
export function sameComponents(
  a: readonly PageComponent[],
  b: readonly PageComponent[]
): boolean {
  return (
    a.length === b.length &&
    a.every((component, index) => {
      const other = b[index];
      return (
        component.monitor_id === other?.monitor_id &&
        component.name === other.name &&
        component.group === other.group
      );
    })
  );
}

/**
 * Adds a monitor at the end, once. Its public name starts empty, so the
 * monitor's internal name is never published by accident.
 *
 * @param draft - The draft.
 * @param monitorId - The monitor to add.
 * @returns The new draft.
 */
export function addComponent(
  draft: readonly DraftComponent[],
  monitorId: string
): readonly DraftComponent[] {
  if (
    draft.length >= MAX_COMPONENTS ||
    draft.some((component) => component.monitorId === monitorId)
  ) {
    return draft;
  }
  return [...draft, { monitorId, name: '', group: '' }];
}

/**
 * Takes a monitor's component off the page.
 *
 * @param draft - The draft.
 * @param monitorId - The monitor to remove.
 * @returns The new draft.
 */
export function removeComponent(
  draft: readonly DraftComponent[],
  monitorId: string
): readonly DraftComponent[] {
  return draft.filter((component) => component.monitorId !== monitorId);
}

/**
 * Changes a component's public name or group.
 *
 * @param draft - The draft.
 * @param monitorId - The component's monitor.
 * @param change - The fields to change.
 * @returns The new draft.
 */
export function editComponent(
  draft: readonly DraftComponent[],
  monitorId: string,
  change: Partial<Pick<DraftComponent, 'name' | 'group'>>
): readonly DraftComponent[] {
  return draft.map((component) =>
    component.monitorId === monitorId ? { ...component, ...change } : component
  );
}

/**
 * Moves a component to another place, held within the list.
 *
 * @param draft - The draft.
 * @param monitorId - The component's monitor.
 * @param to - The index it should end up at.
 * @returns The new draft, or the same one when nothing moves.
 */
export function moveComponent(
  draft: readonly DraftComponent[],
  monitorId: string,
  to: number
): readonly DraftComponent[] {
  const from = draft.findIndex(
    (component) => component.monitorId === monitorId
  );
  const moved = draft[from];
  const target = Math.min(Math.max(to, 0), draft.length - 1);
  if (moved === undefined || target === from) {
    return draft;
  }
  const rest = draft.filter((component) => component !== moved);
  return [...rest.slice(0, target), moved, ...rest.slice(target)];
}

/**
 * Lists the group names in use, in the order they first appear.
 *
 * @param draft - The draft.
 * @returns The names, trimmed and without repeats.
 */
export function groupNames(
  draft: readonly DraftComponent[]
): readonly string[] {
  return [
    ...new Set(
      draft.map(({ group }) => group.trim()).filter((group) => group !== '')
    ),
  ];
}

/**
 * Groups components as the public status page does: a group sits where its
 * first component does, and each ungrouped component stands alone.
 *
 * @param components - The components in page order.
 * @returns The sections in the order visitors see them.
 */
export function previewSections(
  components: readonly PageComponent[]
): readonly PreviewSection[] {
  const byGroup = new Map<string, PageComponent[]>();
  const sections: PreviewSection[] = [];
  for (const component of components) {
    const members =
      component.group === null ? undefined : byGroup.get(component.group);
    if (members !== undefined) {
      members.push(component);
      continue;
    }
    const started = [component];
    if (component.group !== null) {
      byGroup.set(component.group, started);
    }
    sections.push({ name: component.group, components: started });
  }
  return sections;
}
