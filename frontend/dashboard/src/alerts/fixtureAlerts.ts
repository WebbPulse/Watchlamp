/**
 * The fixture alert channels: one of each kind, held in memory so a change
 * shows until the page reloads. It sends nothing to anyone.
 */

import { fixtureError, settle } from '../fixtures/answers';
import type { FixtureScenario } from '../fixtures/fixtureApi';
import type { AlertsApi } from './api';
import { alertChannelSchema, type AlertChannel } from './schemas';

/** What {@link createFixtureAlertsApi} plays. */
export interface FixtureAlertsOptions {
  /** The canned situation. */
  readonly scenario: FixtureScenario;
  /** How long each call waits before answering, in milliseconds. */
  readonly delayMs: number;
}

/** What every fixture channel shares. */
const SHARED_FIELDS = {
  org_id: 'org_fixture',
  enabled: true,
  config: {},
  secrets_set: [],
  disabled_reason: null,
  version: 1,
  created_at: '2026-11-02T09:00:00.000Z',
  updated_at: '2026-11-05T09:00:00.000Z',
};

/**
 * Builds the default scenario's channels, through the same schema the live
 * client parses with.
 *
 * @returns The channels, oldest first.
 */
export function fixtureChannels(): AlertChannel[] {
  return [
    {
      ...SHARED_FIELDS,
      sink_id: 'snk_oncall_email',
      name: 'On-call email',
      type: 'email',
      config: { recipients: ['oncall@example.com', 'ops@example.com'] },
      recipient_status: [
        { address: 'oncall@example.com', status: 'confirmed' },
        {
          address: 'ops@example.com',
          status: 'pending',
          last_sent_at: '2026-11-05T09:00:00.000Z',
        },
      ],
    },
    {
      ...SHARED_FIELDS,
      sink_id: 'snk_incident_webhook',
      name: 'Incident webhook',
      type: 'webhook',
      enabled: false,
      secrets_set: ['url', 'secret'],
      disabled_reason: 'the receiver refused the delivery with 410',
      version: 4,
    },
    {
      ...SHARED_FIELDS,
      sink_id: 'snk_standupless',
      name: 'Platform team',
      type: 'standupless',
      secrets_set: ['integration_key'],
    },
    {
      ...SHARED_FIELDS,
      sink_id: 'snk_linear',
      name: 'Linear triage',
      type: 'linear',
      enabled: false,
    },
  ].map((channel) => alertChannelSchema.parse(channel));
}

/**
 * Builds the fixture alerts client.
 *
 * @param options - The scenario and the answer delay.
 * @returns A client shaped like the live one.
 */
export function createFixtureAlertsApi({
  scenario,
  delayMs,
}: FixtureAlertsOptions): AlertsApi {
  let channels = scenario === 'empty' ? [] : fixtureChannels();

  /**
   * Waits, then fails in the error scenario.
   *
   * @param method - The call's HTTP method.
   * @param path - The call's path.
   * @param signal - Aborts the wait.
   */
  async function answer(
    method: string,
    path: string,
    signal?: AbortSignal
  ): Promise<void> {
    await settle(delayMs, signal);
    if (scenario === 'error') {
      throw fixtureError({
        status: 503,
        code: 'SERVICE_UNAVAILABLE',
        message: 'Alert channels are unavailable right now.',
        path,
        method,
      });
    }
  }

  /**
   * Finds a stored channel.
   *
   * @param sinkId - The channel's id.
   * @param method - The call's HTTP method.
   * @returns The channel.
   * @throws The API's 404 when there is none.
   */
  function stored(sinkId: string, method: string): AlertChannel {
    const found = channels.find((channel) => channel.sink_id === sinkId);
    if (found === undefined) {
      throw fixtureError({
        status: 404,
        code: 'NOT_FOUND',
        message: 'Alert sink not found.',
        path: `/v1/alert-sinks/${sinkId}`,
        method,
      });
    }
    return found;
  }

  return {
    async listChannels({ signal } = {}) {
      await answer('GET', '/v1/alert-sinks', signal);
      return { items: channels };
    },
    async updateChannel(sinkId, change) {
      await answer('PATCH', `/v1/alert-sinks/${sinkId}`);
      const current = stored(sinkId, 'PATCH');
      if (current.version !== change.version) {
        throw fixtureError({
          status: 409,
          code: 'VERSION_CONFLICT',
          message: 'The alert sink changed since it was read.',
          path: `/v1/alert-sinks/${sinkId}`,
          method: 'PATCH',
        });
      }
      const next: AlertChannel = {
        ...current,
        enabled: change.enabled ?? current.enabled,
        disabled_reason:
          change.enabled === true ? null : (current.disabled_reason ?? null),
        version: current.version + 1,
      };
      channels = channels.map((channel) =>
        channel.sink_id === sinkId ? next : channel
      );
      return next;
    },
    async deleteChannel(sinkId) {
      await answer('DELETE', `/v1/alert-sinks/${sinkId}`);
      stored(sinkId, 'DELETE');
      channels = channels.filter((channel) => channel.sink_id !== sinkId);
    },
  };
}
