import { LINK_TOKEN_PARAM } from '@webbpulse/auth';
import { useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';

/**
 * Holds the URL a mailed link opened and takes its token out of the address
 * bar, so the token stays out of the browser's history and of anything copied
 * from it. The other parameters stay. A page keeps working from the URL it is
 * given here, but a reload has no token left to read.
 *
 * @returns The path and query the page was opened at, token included.
 */
export function useMailedLink(): string {
  const { pathname, search } = useLocation();
  const navigate = useNavigate();
  const [openedAt] = useState(`${pathname}${search}`);

  useEffect(() => {
    const parameters = new URLSearchParams(search);
    if (!parameters.has(LINK_TOKEN_PARAM)) {
      return;
    }
    parameters.delete(LINK_TOKEN_PARAM);
    void navigate(
      { pathname, search: parameters.toString() },
      { replace: true }
    );
  }, [navigate, pathname, search]);

  return openedAt;
}
