import type { Component } from './status';

/** Components that share a group, or one ungrouped component, in page order. */
export interface ComponentSection {
  name: string | null;
  components: Component[];
}

/**
 * Groups components by their `group`, keeping the order in which each group first appears.
 *
 * @param components - The page's components, in page order.
 * @returns One section per group, and one per ungrouped component.
 */
export function groupComponents(components: Component[]): ComponentSection[] {
  const sections: ComponentSection[] = [];
  const byName = new Map<string, ComponentSection>();
  for (const component of components) {
    if (component.group === null) {
      sections.push({ name: null, components: [component] });
      continue;
    }
    const existing = byName.get(component.group);
    if (existing === undefined) {
      const section = { name: component.group, components: [component] };
      byName.set(component.group, section);
      sections.push(section);
    } else {
      existing.components.push(component);
    }
  }
  return sections;
}
