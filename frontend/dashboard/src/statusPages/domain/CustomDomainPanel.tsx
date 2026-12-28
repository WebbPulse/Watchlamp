import { errorMessage } from '@webbpulse/api-client';
import { Button, ConfirmDialog } from '@webbpulse/ui';
import { useEffect, useRef, useState } from 'react';

import { StatusGlyph } from '../../../../brand/StatusGlyph';
import type { StatusPageDetail } from '../../api/schemas';
import { CustomDomainForm } from './CustomDomainForm';
import { describeDomain, needsPageRecord } from './describe';
import { DnsRecordCard } from './DnsRecordCard';
import { isVersionConflict, useCustomDomain } from './useCustomDomain';

/** Props for {@link CustomDomainPanel}. */
export interface CustomDomainPanelProps {
  /** The status page as last read. */
  readonly page: StatusPageDetail;
  /** Whether the last read failed, leaving an older state on screen. */
  readonly checkFailed: boolean;
  /** Reads the page again, which checks the domain. */
  readonly onCheck: () => Promise<void>;
}

/** Props for {@link AttachedDomain}. */
interface AttachedDomainProps extends CustomDomainPanelProps {
  /** The custom domain. */
  readonly domain: string;
  /** Removes the domain, and rejects with the API's error when refused. */
  readonly onRemove: () => Promise<void>;
}

/**
 * A custom domain that is set: its state, the records to publish, and the
 * controls that check or remove it.
 *
 * @param props - The page, the domain and what the controls do.
 * @returns The domain's details.
 */
function AttachedDomain({
  page,
  domain,
  checkFailed,
  onCheck,
  onRemove,
}: AttachedDomainProps) {
  const [removeProblem, setRemoveProblem] = useState<string | null>(null);
  const [isChecking, setIsChecking] = useState(false);
  const status = page.custom_domain_status;
  const { glyph, label, detail } = describeDomain(status);

  /** Checks the domain now, rather than at the next poll. */
  async function check(): Promise<void> {
    setIsChecking(true);
    try {
      await onCheck();
    } finally {
      setIsChecking(false);
    }
  }

  /**
   * Removes the domain.
   *
   * @throws The API's error, which keeps the confirmation open.
   */
  async function remove(): Promise<void> {
    setRemoveProblem(null);
    try {
      await onRemove();
    } catch (error) {
      setRemoveProblem(
        isVersionConflict(error)
          ? 'This status page changed since it was read, so the domain was not removed. Try again.'
          : errorMessage(error, 'The domain could not be removed. Try again.')
      );
      throw error;
    }
  }

  return (
    <>
      <div className="wl-domain-head">
        <p className="wl-domain-name wl-mono wl-break">
          {status?.state === 'active' ? (
            <a href={`https://${domain}`} target="_blank" rel="noreferrer">
              {domain}
            </a>
          ) : (
            domain
          )}
        </p>
        <span
          className="wl-state"
          data-state={glyph}
          data-testid="domain-state"
        >
          <StatusGlyph status={glyph} />
          {label}
        </span>
      </div>
      <p className="wl-page-description" role="status">
        {detail}
      </p>
      {checkFailed ? (
        <p className="wl-page-description" role="alert">
          The last check did not go through, so this may be out of date.
        </p>
      ) : null}

      {status === null ? null : (
        <>
          <DnsRecordCard title="Page record" record={status.target} />
          {needsPageRecord(status) ? (
            <p className="wl-page-description">
              The record has to be a plain CNAME. A root domain such as
              example.com cannot have one, so use a subdomain. If your DNS
              provider proxies the record, turn the proxy off.
            </p>
          ) : null}
          {status.validation_record === null ? null : (
            <DnsRecordCard
              title="Certificate record"
              record={status.validation_record}
            />
          )}
        </>
      )}

      <div className="wl-editor-actions">
        <Button
          variant="secondary"
          loading={isChecking}
          onClick={() => void check()}
        >
          Check again
        </Button>
        <ConfirmDialog
          trigger={<Button variant="ghost">Remove domain</Button>}
          title={`Remove ${domain}?`}
          variant="destructive"
          confirmLabel="Remove domain"
          loadingLabel="Removing"
          error={removeProblem}
          onOpenChange={() => {
            setRemoveProblem(null);
          }}
          onConfirm={remove}
        >
          Visitors will no longer be able to open this status page at the
          domain.
        </ConfirmDialog>
      </div>
    </>
  );
}

/**
 * Sets, follows and removes a status page's custom domain.
 *
 * @param props - The page and how to check it again.
 * @returns The custom domain card.
 */
export function CustomDomainPanel(props: CustomDomainPanelProps) {
  const { page } = props;
  const change = useCustomDomain(page);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const movesFocus = useRef(false);
  const domain = page.custom_domain;

  useEffect(() => {
    if (movesFocus.current) {
      movesFocus.current = false;
      headingRef.current?.focus();
    }
  }, [domain]);

  /**
   * Changes the domain, then moves focus to the heading, because the control
   * that was used is gone.
   *
   * @param next - The new domain, or null to remove it.
   * @throws The API's error when the change is refused.
   */
  async function changeTo(next: string | null): Promise<void> {
    movesFocus.current = true;
    try {
      await change(next);
    } catch (error) {
      movesFocus.current = false;
      throw error;
    }
  }

  return (
    <section
      className="wl-card wl-detail-card"
      aria-labelledby="custom-domain"
      data-testid="custom-domain"
    >
      <h2
        id="custom-domain"
        ref={headingRef}
        tabIndex={-1}
        className="wl-section-title"
      >
        Custom domain
      </h2>
      {domain === null ? (
        <>
          <p className="wl-page-description">
            Serve this status page at a domain of your own. You will get the DNS
            records to add once it is set.
          </p>
          <CustomDomainForm onSet={changeTo} />
        </>
      ) : (
        <AttachedDomain
          {...props}
          domain={domain}
          onRemove={() => changeTo(null)}
        />
      )}
    </section>
  );
}
