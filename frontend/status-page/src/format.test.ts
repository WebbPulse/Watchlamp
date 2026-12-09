import { describe, expect, it } from 'vitest';
import { describeBar, formatTime, formatUptime } from './format';

describe('format', () => {
  it('formats uptime to two decimals', () => {
    expect(formatUptime(99.5)).toBe('99.50%');
    expect(formatUptime(null)).toBe('No data');
  });

  it('describes bars with and without data', () => {
    expect(describeBar('2026-12-09', 100, 'operational')).toBe(
      '2026-12-09: 100.00%'
    );
    expect(describeBar('2026-12-09', null, 'no_data')).toBe(
      '2026-12-09: no data'
    );
  });

  it('formats times in UTC and passes through unparseable ones', () => {
    expect(formatTime('2026-12-09T23:30:00Z')).toMatch(/UTC$/);
    expect(formatTime('2026-12-09T23:30:00Z')).toMatch(/2026/);
    expect(formatTime('not a time')).toBe('not a time');
  });
});
