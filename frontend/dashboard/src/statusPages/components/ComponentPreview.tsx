import type { PageComponent } from '../../api/schemas';
import { previewSections } from './draft';

/** Props for {@link ComponentPreview}. */
export interface ComponentPreviewProps {
  /** The components as they would be stored. */
  readonly components: readonly PageComponent[];
}

/**
 * How the components will be named, ordered and grouped on the public page.
 *
 * @param props - The components.
 * @returns The preview card.
 */
export function ComponentPreview({ components }: ComponentPreviewProps) {
  return (
    <section
      className="wl-card wl-detail-card"
      aria-labelledby="component-preview"
      data-testid="component-preview"
    >
      <h2 id="component-preview" className="wl-section-title">
        What visitors see
      </h2>
      {components.length === 0 ? (
        <p className="wl-page-description">Nothing yet.</p>
      ) : (
        <ul className="wl-preview">
          {previewSections(components).map((section) => (
            <li
              key={section.components[0]?.monitor_id}
              className="wl-preview-section"
            >
              {section.name === null ? null : (
                <p className="wl-preview-group wl-break">{section.name}</p>
              )}
              <ul className="wl-preview-items">
                {section.components.map((component) => (
                  <li key={component.monitor_id} className="wl-break">
                    {component.name === '' ? (
                      <span className="wl-preview-unnamed">
                        Needs a public name
                      </span>
                    ) : (
                      component.name
                    )}
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
