import { ChannelForm, type ChannelFormProps } from '../shared/ChannelForm';
import { SecretField } from '../shared/SecretField';
import { collectSecrets, forgetSecrets, useSecret } from '../shared/useSecret';
import { checkIntegrationKey } from './rules';

/**
 * The form that adds or edits a Standupless channel. Its integration key is
 * write-only.
 *
 * @param props - The channel, or null to add one, and how to reload it.
 * @returns The form.
 */
export function StanduplessChannelForm({
  channel,
  onReload,
}: ChannelFormProps) {
  const key = useSecret({
    channel,
    name: 'integration_key',
    check: checkIntegrationKey,
  });
  return (
    <ChannelForm
      type="standupless"
      channel={channel}
      collect={() => collectSecrets([key])}
      onSaved={() => {
        forgetSecrets([key]);
      }}
      {...(onReload === undefined ? {} : { onReload })}
    >
      <SecretField
        label="Integration key"
        inputType="password"
        hint="Paste the key exactly as Standupless showed it. It is not shown again once saved."
        field={key.field}
      />
      <p className="wl-channel-note">
        The key comes from an alert integration on the Standupless team you want
        to alert. Standupless shows it once, when the integration is created or
        its key is rotated. If the key is revoked there, Watchlamp turns this
        channel off.
      </p>
    </ChannelForm>
  );
}
