import { describe, expect, it } from 'vitest';

import type { DailyUptime } from '../checks/schemas';
import { axisTop, latestValue, linePath } from './plot';
import {
  describeFailures,
  formatDay,
  formatResponse,
  formatUptime,
  totalsOver,
} from './uptime';

/**
 * Builds a day with the given counts.
 *
 * @param checks - How many checks ran.
 * @param failures - How many failed.
 * @returns The day.
 */
function day(checks: number, failures: number): DailyUptime {
  return {
    day: '2026-12-26',
    partial: false,
    checks,
    failures,
    uptime: checks === 0 ? null : 100 - (failures / checks) * 100,
    response_samples: checks - failures,
    response_p50_ms: null,
    response_p95_ms: null,
  };
}

describe('totalsOver', () => {
  it('weighs every check alike rather than every day', () => {
    expect(totalsOver([day(10, 10), day(990, 0)], 7).uptime).toBe(99);
  });

  it('adds up only the last days asked for', () => {
    expect(totalsOver([day(100, 100), day(100, 0)], 1)).toEqual({
      checks: 100,
      failures: 0,
      uptime: 100,
    });
  });

  it('never rounds a failure up to 100%', () => {
    expect(totalsOver([day(100_000, 1)], 1).uptime).toBe(99.99);
  });

  it('has no percentage when no check ran', () => {
    const totals = totalsOver([day(0, 0), day(0, 0)], 30);

    expect(totals.uptime).toBeNull();
    expect(formatUptime(totals.uptime)).toBe('No data');
    expect(describeFailures(totals)).toBe('No checks ran');
  });
});

describe('wording', () => {
  it('counts the failed checks', () => {
    expect(describeFailures({ checks: 2880, failures: 3 })).toBe(
      '3 of 2,880 checks failed'
    );
    expect(describeFailures({ checks: 1, failures: 0 })).toBe(
      '0 of 1 check failed'
    );
  });

  it('names a day by its UTC date and marks today as running', () => {
    expect(formatDay({ day: '2026-12-26', partial: false })).toBe('Dec 26');
    expect(formatDay({ day: '2026-12-27', partial: true })).toBe(
      'Dec 27, so far'
    );
  });

  it('writes a missing response time as no data', () => {
    expect(formatResponse(null)).toBe('No data');
    expect(formatResponse(181)).toBe('181 ms');
  });
});

describe('the plot', () => {
  it('rounds the top of the axis up to 1, 2 or 5', () => {
    expect([7, 100, 101, 480, 501, 1200].map(axisTop)).toEqual([
      10, 100, 200, 500, 1000, 2000,
    ]);
  });

  it('breaks the line at a day without a value', () => {
    expect(linePath([50, 100, null, 0], 100)).toBe(
      'M0.5,50.00h0L1.5,0.00M3.5,100.00h0'
    );
  });

  it('labels a line at its newest value', () => {
    expect(latestValue([10, 20, null])).toBe(20);
    expect(latestValue([null])).toBe(0);
  });
});
