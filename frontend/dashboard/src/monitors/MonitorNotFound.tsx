import { Link } from 'react-router-dom';

import { EmptyMessage } from '../components/states';

/**
 * Says that the monitor a page was opened for does not exist.
 *
 * @returns The message with a way back to the list.
 */
export function MonitorNotFound() {
  return (
    <EmptyMessage
      title="Monitor not found"
      message="It may have been deleted, or the link may be wrong."
      action={<Link to="/monitors">All monitors</Link>}
    />
  );
}
