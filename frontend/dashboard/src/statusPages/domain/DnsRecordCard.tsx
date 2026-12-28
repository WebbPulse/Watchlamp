import { CopyButton } from '@webbpulse/ui';
import { useId } from 'react';

import type { DnsRecord } from '../../api/schemas';

/** Props for {@link DnsRecordCard}. */
export interface DnsRecordCardProps {
  /** What the record is for, such as `Page record`. */
  readonly title: string;
  /** The record to publish. */
  readonly record: DnsRecord;
}

/**
 * One DNS record to publish, with its name and value ready to copy.
 *
 * @param props - The record and what it is for.
 * @returns The record.
 */
export function DnsRecordCard({ title, record }: DnsRecordCardProps) {
  const titleId = useId();
  const subject = title.toLowerCase();
  return (
    <section className="wl-dns-record" aria-labelledby={titleId}>
      <h3 id={titleId}>{title}</h3>
      <dl>
        <div className="wl-dns-field">
          <dt>Type</dt>
          <dd className="wl-mono">{record.type}</dd>
        </div>
        <div className="wl-dns-field">
          <dt>Name</dt>
          <dd className="wl-mono wl-break">{record.name}</dd>
          <CopyButton
            size="sm"
            variant="secondary"
            value={record.name}
            subject={`${subject} name`}
          />
        </div>
        <div className="wl-dns-field">
          <dt>Value</dt>
          <dd className="wl-mono wl-break">{record.value}</dd>
          <CopyButton
            size="sm"
            variant="secondary"
            value={record.value}
            subject={`${subject} value`}
          />
        </div>
      </dl>
    </section>
  );
}
