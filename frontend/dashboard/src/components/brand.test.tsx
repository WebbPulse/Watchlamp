import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import { StatusGlyph, type StatusShape } from '../../../brand/StatusGlyph';
import type { Monitor } from '../api/schemas';
import { StateBadge } from '../monitors/StateBadge';
import { NotFoundPage } from '../pages/NotFoundPage';
import { ProductMark } from './ProductMark';
import { StreetScene } from './StreetScene';

const SHAPES: readonly StatusShape[] = [
  'up',
  'down',
  'degraded',
  'unknown',
  'paused',
  'maintenance',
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
    ['pending', false, 'unknown', 'Not checked yet'],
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

  it('covers its parent with the tall street unless told otherwise', () => {
    const { container } = render(<StreetScene />);
    const street = container.querySelector('svg');
    expect(street).toHaveAttribute('viewBox', '0 -140 760 700');
    expect(street).not.toHaveClass('wl-street-wide');
  });

  it('keeps the lit window in the middle of both framings', () => {
    const { container } = render(
      <>
        <StreetScene framing="tall" />
        <StreetScene framing="wide" />
      </>
    );
    const middles = [...container.querySelectorAll('svg')].map((street) => {
      const [left = NaN, , width = NaN] = (street.getAttribute('viewBox') ?? '')
        .split(' ')
        .map(Number);
      return left + width / 2;
    });
    expect(middles).toEqual([380, 380]);
  });

  it('puts the wide street with one lit window over an empty state', () => {
    const { getByTestId } = render(
      <MemoryRouter>
        <NotFoundPage />
      </MemoryRouter>
    );
    const empty = getByTestId('state-empty');
    expect(empty.querySelectorAll('svg.wl-street-wide')).toHaveLength(1);
    expect(empty.querySelectorAll('.wl-street-lit')).toHaveLength(1);
    expect(empty).toHaveTextContent('Nothing lives here');
  });
});
