import { ChannelForm, type ChannelFormProps } from '../shared/ChannelForm';
import { SecretField } from '../shared/SecretField';
import { collectSecrets, forgetSecrets, useSecret } from '../shared/useSecret';
import {
  checkSigningSecret,
  checkWebhookUrl,
  MAX_SECRET_LENGTH,
  MIN_SECRET_LENGTH,
} from './rules';

/** Where checking a delivery's signature is explained, with code. */
const SIGNATURE_DOCS_URL =
  'https://github.com/WebbPulse/Watchlamp#verifying-webhook-signatures';

/**
 * The form that adds or edits a webhook channel. Its URL and signing secret
 * are write-only, since a webhook URL often carries a token of its own.
 *
 * @param props - The channel, or null to add one, and how to reload it.
 * @returns The form.
 */
export function WebhookChannelForm({ channel, onReload }: ChannelFormProps) {
  const url = useSecret({ channel, name: 'url', check: checkWebhookUrl });
  const secret = useSecret({
    channel,
    name: 'secret',
    check: checkSigningSecret,
  });
  const secrets = [url, secret];
  return (
    <ChannelForm
      type="webhook"
      channel={channel}
      collect={() => collectSecrets(secrets)}
      onSaved={() => {
        forgetSecrets(secrets);
      }}
      {...(onReload === undefined ? {} : { onReload })}
    >
      <SecretField
        label="URL"
        inputType="url"
        hint="A public https address. Watchlamp sends each alert to it as a JSON POST. It is not shown again once saved."
        field={url.field}
      />
      <SecretField
        label="Signing secret"
        inputType="password"
        hint={`${String(MIN_SECRET_LENGTH)} to ${String(MAX_SECRET_LENGTH)} characters that you choose. Keep a copy for your receiver, because it is not shown again once saved.`}
        field={secret.field}
      />
      <p className="wl-channel-note">
        Watchlamp signs every delivery with the secret, in the{' '}
        <code className="wl-mono">Watchlamp-Signature</code> header. Check it
        before you trust a delivery:{' '}
        <a href={SIGNATURE_DOCS_URL} target="_blank" rel="noreferrer">
          how to verify a signature
        </a>
        .
      </p>
    </ChannelForm>
  );
}
