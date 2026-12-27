import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { ResponseTimeChart } from './ResponseTimeChart';
import {
  summariseResponseTimes,
  type ResponseTimePoint,
} from './responseTimes';

const POINTS: readonly ResponseTimePoint[] = [
  { at: '2026-12-27T08:00:00Z', latencyMs: 120, passed: true },
  { at: '2026-12-27T08:01:00Z', latencyMs: 480, passed: true },
  { at: '2026-12-27T08:02:00Z', latencyMs: 2_400, passed: false },
  { at: '2026-12-27T08:03:00Z', latencyMs: 200, passed: true },
];

describe('summariseResponseTimes', () => {
  it('finds the fastest, median and slowest', () => {
    expect(summariseResponseTimes(POINTS)).toEqual({
      min: 120,
      median: 340,
      max: 2_400,
    });
    expect(summariseResponseTimes(POINTS.slice(0, 3))?.median).toBe(480);
  });

  it('has nothing to summarise without checks', () => {
    expect(summariseResponseTimes([])).toBeNull();
  });
});

describe('ResponseTimeChart', () => {
  it('labels the figure with a summary a screen reader can read', () => {
    render(<ResponseTimeChart points={POINTS} />);

    const figure = screen.getByRole('figure', { name: /Response time/ });
    expect(figure).toHaveAccessibleName(
      /4 checks\. Fastest 120 ms, median 340 ms, slowest 2\.4 s\./
    );
  });

  it('lists every check in a table as the fallback', () => {
    render(<ResponseTimeChart points={POINTS} />);

    const rows = within(
      screen.getByRole('table', { hidden: true })
    ).getAllByRole('row', { hidden: true });
    expect(rows).toHaveLength(POINTS.length + 1);
    expect(rows[3]).toHaveTextContent('2.4 s');
    expect(rows[3]).toHaveTextContent('Failed');
  });

  it('marks failed checks by shape, not colour alone', () => {
    const { container } = render(<ResponseTimeChart points={POINTS} />);

    expect(container.querySelectorAll('rect.wl-chart-fail')).toHaveLength(1);
  });

  it('draws nothing without checks', () => {
    render(<ResponseTimeChart points={[]} />);

    expect(screen.getByText('No checks to chart yet.')).toBeInTheDocument();
    expect(screen.queryByRole('figure')).not.toBeInTheDocument();
  });
});
