/**
 * The fixture alert channels: one of each kind, held in memory so a change
 * shows until the page reloads. It sends nothing to anyone.
 */

import { fixtureError, settle } from '../fixtures/answers';
import type { FixtureScenario } from '../fixtures/fixtureApi';
import type { AlertsApi, ChannelConfig } from './api';
import { isSameAddress } from './channels';
import {
  alertChannelSchema,
  type AlertChannel,
  type RecipientState,
} from './schemas';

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
 * Works out what a saved channel stores for its settings, as the API would:
 * every setting of the kinds other than email is a secret, known only by name.
 *
 * @param channel - The channel, with whether it is on already applied.
 * @param config - The settings as sent.
 * @returns The channel with those settings.
 */
function withConfig(
  channel: AlertChannel,
  config: ChannelConfig
): AlertChannel {
  if (channel.type !== 'email') {
    return {
      ...channel,
      secrets_set: [
        ...new Set([...channel.secrets_set, ...Object.keys(config)]),
      ].sort(),
    };
  }
  const recipients = [config['recipients'] ?? []].flat();
  const known = 'recipient_status' in channel ? channel.recipient_status : [];
  const mailedAt = channel.enabled ? new Date().toISOString() : null;
  return {
    ...channel,
    config: { recipients },
    recipient_status: recipients.map(
      (address): RecipientState =>
        known.find((state) => isSameAddress(state.address, address)) ?? {
          address,
          status: 'pending',
          last_sent_at: mailedAt,
        }
    ),
  };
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
  let created = 0;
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
    async getChannel(sinkId, { signal } = {}) {
      await answer('GET', `/v1/alert-sinks/${sinkId}`, signal);
      return stored(sinkId, 'GET');
    },
    async createChannel({ name, type, config }) {
      await answer('POST', '/v1/alert-sinks');
      created += 1;
      const now = new Date().toISOString();
      const channel = withConfig(
        {
          ...SHARED_FIELDS,
          sink_id: `snk_new_${String(created)}`,
          name,
          type,
          created_at: now,
          updated_at: now,
        },
        config
      );
      channels = [...channels, channel];
      return channel;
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
      const changed: AlertChannel = {
        ...current,
        name: change.name ?? current.name,
        enabled: change.enabled ?? current.enabled,
        disabled_reason:
          change.enabled === true ? null : (current.disabled_reason ?? null),
        version: current.version + 1,
      };
      const next =
        change.config === undefined
          ? changed
          : withConfig(changed, change.config);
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
    async resendConfirmation(sinkId, address) {
      const path = `/v1/alert-sinks/${sinkId}/recipients/resend`;
      await answer('POST', path);
      const channel = stored(sinkId, 'POST');
      const known =
        'recipient_status' in channel ? channel.recipient_status : [];
      const recipient = known.find((state) =>
        isSameAddress(state.address, address)
      );
      if (recipient === undefined) {
        throw fixtureError({
          status: 404,
          code: 'NOT_FOUND',
          message: 'Alert sink not found.',
          path,
          method: 'POST',
        });
      }
      const mailed: RecipientState = {
        ...recipient,
        last_sent_at: new Date().toISOString(),
      };
      channels = channels.map((item) =>
        item.sink_id === sinkId
          ? {
              ...item,
              recipient_status: known.map((state) =>
                state === recipient ? mailed : state
              ),
            }
          : item
      );
      return mailed;
    },
  };
}
