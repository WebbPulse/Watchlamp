import { Link, useParams } from 'react-router-dom';

import { PageHeader } from '../../components/PageHeader';
import { NotFoundPage } from '../../pages/NotFoundPage';
import { ALERTS_PATH, CHANNEL_LABELS } from '../channels';
import { channelTypeSchema } from '../schemas';
import { CHANNEL_FORMS } from './forms';

/**
 * The page that adds a channel of the kind its path names.
 *
 * @returns The page, or the not found page for a kind that has no form.
 */
export function NewChannelPage() {
  const params = useParams();
  const type = channelTypeSchema.safeParse(params['type']);
  const Form = type.success ? CHANNEL_FORMS[type.data] : undefined;
  if (!type.success || Form === undefined) {
    return <NotFoundPage />;
  }
  return (
    <section className="wl-page" data-testid="page-new-channel">
      <PageHeader
        eyebrow={<Link to={ALERTS_PATH}>Alerts</Link>}
        title={`Add ${CHANNEL_LABELS[type.data]} channel`}
        description="Every channel that is on receives every alert, from every monitor."
      />
      <div className="wl-card wl-detail-card wl-channel-card">
        <Form key={type.data} channel={null} />
      </div>
    </section>
  );
}
