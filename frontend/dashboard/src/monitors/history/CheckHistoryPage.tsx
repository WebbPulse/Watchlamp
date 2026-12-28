import { usePolledQuery } from '@webbpulse/api-client/react';
import { Select } from '@webbpulse/ui';
import { Link, useParams, useSearchParams } from 'react-router-dom';

import { useWatchlampApi } from '../../api/context';
import { PageHeader } from '../../components/PageHeader';
import { CHECK_RETENTION_DAYS, type CheckFilter } from '../checks/api';
import { monitorPath } from '../paths';
import { CheckHistoryList } from './CheckHistoryList';
import {
  ANY,
  OUTCOME_OPTIONS,
  readFilters,
  REGION_OPTIONS,
  withFilter,
} from './filters';
import './history.css';

/**
 * The full check history of one monitor, filtered by outcome and region. The
 * filters live in the URL, so a filtered view can be linked and reloaded.
 *
 * @returns The screen.
 */
export function CheckHistoryPage() {
  const { monitorId = '' } = useParams();
  const [params, setParams] = useSearchParams();
  const api = useWatchlampApi();
  const monitor = usePolledQuery(
    ({ signal }) => api.getMonitor(monitorId, { signal }),
    { queryKey: ['monitor', api.source, monitorId] }
  );
  const filter = readFilters(params);
  const choose = (name: keyof CheckFilter) => (value: string) => {
    setParams((current) => withFilter(current, name, value), { replace: true });
  };

  return (
    <section className="wl-page" data-testid="page-check-history">
      <PageHeader
        eyebrow={
          <Link to={monitorPath(monitorId)}>
            {monitor.data?.name ?? 'Monitor'}
          </Link>
        }
        title="Check history"
        description={`Every check of the last ${String(CHECK_RETENTION_DAYS)} days, newest first.`}
      />
      <div className="wl-check-filters" role="group" aria-label="Filters">
        <Select
          aria-label="Outcome"
          options={OUTCOME_OPTIONS}
          value={filter.outcome ?? ANY}
          onValueChange={choose('outcome')}
        />
        <Select
          aria-label="Region"
          options={REGION_OPTIONS}
          value={filter.region ?? ANY}
          onValueChange={choose('region')}
        />
      </div>
      <CheckHistoryList monitorId={monitorId} filter={filter} />
    </section>
  );
}
