import { describe, expect, it } from 'vitest';

import { checkSigningSecret, checkWebhookUrl } from './rules';

describe('checkWebhookUrl', () => {
  it.each([
    'https://hooks.example.com/in',
    ' https://hooks.example.com/in?token=abc ',
  ])('accepts %j', (typed) => {
    expect(checkWebhookUrl(typed)).toBeNull();
  });

  it.each([
    ['', /Enter the URL/],
    ['hooks.example.com', /starts with https/],
    ['http://hooks.example.com', /starts with https/],
    ['https://user:pass@hooks.example.com', /user name and password/],
    [`https://hooks.example.com/${'a'.repeat(2048)}`, /2048 characters/],
  ])('refuses %j', (typed, problem) => {
    expect(checkWebhookUrl(typed)).toMatch(problem);
  });
});

describe('checkSigningSecret', () => {
  it.each([16, 256])('accepts %i characters', (length) => {
    expect(checkSigningSecret('s'.repeat(length))).toBeNull();
  });

  it.each([0, 15, 257])('refuses %i characters', (length) => {
    expect(checkSigningSecret('s'.repeat(length))).toMatch(/16 to 256/);
  });

  it('refuses spaces at either end, which a receiver would not see', () => {
    expect(checkSigningSecret(`${'s'.repeat(16)} `)).toMatch(/spaces/);
  });
});
