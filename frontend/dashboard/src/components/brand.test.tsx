import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import type { Monitor } from '../api/schemas';
import { StateBadge } from '../monitors/StateBadge';
import { NotFoundPage } from '../pages/NotFoundPage';
import { ProductMark } from './ProductMark';
import { StatusGlyph, type StatusShape } from './StatusGlyph';
import { StreetScene } from './StreetScene';

const SHAPES: readonly StatusShape[] = [
  'up',
  'down',
  'degraded',
  'unknown',
  'paused',
];

describe('StatusGlyph', () => {
  it('draws a different shape for every state', () => {
    const drawings = SHAPES.map((status) => {
      const { container } = render(<StatusGlyph status={status} />);
      return container.querySelector('svg')?.innerHTML;
    });
    expect(new Set(drawings).size).toBe(SHAPES.length);
  });
});

describe('StateBadge', () => {
  it.each<[Monitor['state'], boolean, StatusShape, string]>([
    ['up', false, 'up', 'Up'],
    ['down', false, 'down', 'Down'],
    ['degraded', false, 'degraded', 'Degraded'],
    ['pending', false, 'unknown', 'No checks yet'],
    ['up', true, 'paused', 'Paused'],
  ])(
    'pairs a %s monitor (paused: %s) with the %s shape and the word %s',
    (state, paused, shape, word) => {
      const { container } = render(<StateBadge monitor={{ state, paused }} />);
      expect(container).toHaveTextContent(word);
      expect(container.querySelector('svg')).toHaveAttribute(
        'data-glyph',
        shape
      );
    }
  );
});

describe('the brand art', () => {
  it.each([
    ['mark', <ProductMark key="mark" />],
    ['street', <StreetScene key="street" />],
  ])('hides the %s from assistive technology', (_name, art) => {
    const { container } = render(art);
    expect(container.querySelector('svg')).toHaveAttribute(
      'aria-hidden',
      'true'
    );
  });

  it('gives each mark on a page its own glow', () => {
    const { container } = render(
      <>
        <ProductMark />
        <ProductMark />
      </>
    );
    const ids = [...container.querySelectorAll('radialGradient')].map(
      (gradient) => gradient.id
    );
    expect(new Set(ids).size).toBe(2);
  });

  it('puts one lit window over an empty state', () => {
    const { getByTestId } = render(
      <MemoryRouter>
        <NotFoundPage />
      </MemoryRouter>
    );
    expect(
      getByTestId('state-empty').querySelectorAll('svg.wl-mark')
    ).toHaveLength(1);
  });
});
