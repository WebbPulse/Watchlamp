/** Which kinds of channel the dashboard can add and edit, and with which form. */

import type { ComponentType } from 'react';

import { EmailChannelForm } from '../email/EmailChannelForm';
import { channelTypeSchema, type ChannelType } from '../schemas';
import type { ChannelFormProps } from '../shared/ChannelForm';
import { StanduplessChannelForm } from '../standupless/StanduplessChannelForm';
import { WebhookChannelForm } from '../webhook/WebhookChannelForm';

/** The form that adds and edits each kind of channel that has one. */
export const CHANNEL_FORMS: Readonly<
  Partial<Record<ChannelType, ComponentType<ChannelFormProps>>>
> = {
  email: EmailChannelForm,
  webhook: WebhookChannelForm,
  standupless: StanduplessChannelForm,
};

/** The kinds of channel that have a form, in the order they are offered. */
export const FORM_TYPES: readonly ChannelType[] =
  channelTypeSchema.options.filter((type) => CHANNEL_FORMS[type] !== undefined);
