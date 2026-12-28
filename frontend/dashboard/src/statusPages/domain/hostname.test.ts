import { describe, expect, it } from 'vitest';

import { parseHostname } from './hostname';

describe('parseHostname', () => {
  it.each([
    [' Status.Example.com ', 'status.example.com'],
    ['status.example.com.', 'status.example.com'],
    ['a.xn--p1ai', 'a.xn--p1ai'],
  ])('reads %j as %s', (typed, host) => {
    expect(parseHostname(typed)).toBe(host);
  });

  it.each([
    '',
    'localhost',
    'https://status.example.com',
    'status.example.com/path',
    '-status.example.com',
    'status..com',
    '192.0.2.1',
    `${'a.'.repeat(130)}com`,
  ])('refuses %j', (typed) => {
    expect(parseHostname(typed)).toBeNull();
  });
});
