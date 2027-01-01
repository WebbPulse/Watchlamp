import { ApiError } from '@webbpulse/api-client';
import { describe, expect, it } from 'vitest';

import { EMPTY_DRAFT } from './draft';
import { describeSaveError, problemAfterEdit } from './problems';

/**
 * An error as the API's envelope carries it.
 *
 * @param status - The HTTP status.
 * @param code - The error code.
 * @param details - The refused fields of a 422.
 * @returns The error.
 */
function refusal(status: number, code: string, details?: unknown): ApiError {
  return new ApiError({
    status,
    statusText: code,
    method: 'POST',
    url: '/v1/monitors',
    body: {
      success: false,
      message: `Refused with ${code}.`,
      error_code: code,
      details,
    },
  });
}

describe('describeSaveError', () => {
  it('puts each refused field under its input', () => {
    const details = [
      ['name', 'name'],
      ['interval_s', 'interval'],
      ['threshold', 'threshold'],
      ['check.method', 'method'],
      ['check.timeout_ms', 'timeoutMs'],
      ['check.follow_redirects', 'followRedirects'],
      ['check.max_latency_ms', 'maxLatencyMs'],
      ['check.expected_status.0.constrained-int', 'expectedStatus'],
      ['check.assertion.keyword.keyword', 'keyword'],
      ['check.assertion.json_path.path', 'jsonPath'],
    ] as const;

    expect(
      describeSaveError(
        refusal(
          422,
          'VALIDATION_ERROR',
          details.map(([field]) => ({ field, message: 'bad', type: 'x' }))
        )
      )
    ).toEqual({
      message: null,
      isStale: false,
      fields: Object.fromEntries(details.map(([, input]) => [input, 'Bad.'])),
    });
  });

  it('reads an error on the check as one about the URL', () => {
    const details = [
      { field: 'check', message: 'Value error, port 22 is not allowed' },
    ];

    expect(
      describeSaveError(refusal(422, 'VALIDATION_ERROR', details)).fields
    ).toEqual({ url: 'Port 22 is not allowed.' });
  });

  it('words a refused field no input shows above the form', () => {
    const details = [{ field: 'check.body', message: 'too long' }];

    expect(
      describeSaveError(refusal(422, 'VALIDATION_ERROR', details))
    ).toEqual({
      message: 'check.body: Too long.',
      fields: {},
      isStale: false,
    });
  });

  it('marks a version conflict as stale', () => {
    const problem = describeSaveError(refusal(409, 'VERSION_CONFLICT'));

    expect(problem.isStale).toBe(true);
    expect(problem.message).toContain('changed elsewhere');
  });

  it('passes on the API’s reason for a plan limit', () => {
    expect(
      describeSaveError(refusal(403, 'PLAN_LIMIT_EXCEEDED')).message
    ).toContain('Refused with PLAN_LIMIT_EXCEEDED.');
  });
});

describe('problemAfterEdit', () => {
  it('drops only the error of the field that changed', () => {
    const problem = {
      message: null,
      fields: { name: 'Taken.', url: 'Blocked.' },
      isStale: false,
    };

    expect(
      problemAfterEdit(problem, EMPTY_DRAFT, { ...EMPTY_DRAFT, name: 'New' })
    ).toEqual({ message: null, fields: { url: 'Blocked.' }, isStale: false });
  });

  it('keeps a stale version until it is reloaded', () => {
    const problem = { message: 'Changed.', fields: {}, isStale: true };

    expect(
      problemAfterEdit(problem, EMPTY_DRAFT, { ...EMPTY_DRAFT, name: 'New' })
    ).toBe(problem);
  });
});
