import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, CheckCircle2, FileText, Lock, ShieldAlert } from 'lucide-react';
import { api } from '@/lib/api';
import { cn, formatTimestamp } from '@/lib/utils';
import { EmptyState, ErrorState, LoadingSkeleton } from '@/components/shared/States';

export function AuditLogsPage() {
  const [tab, setTab] = useState<'journal' | 'dead-letters'>('journal');

  const auditQuery = useQuery({
    queryKey: ['audit-logs'],
    queryFn: () => api.getAuditLogs(150, 0),
    refetchInterval: 15000,
  });

  const deadLettersQuery = useQuery({
    queryKey: ['webhook-dead-letters'],
    queryFn: api.getWebhookDeadLetters,
    enabled: tab === 'dead-letters',
  });

  if (auditQuery.isLoading) return <LoadingSkeleton rows={6} />;
  if (auditQuery.error || !auditQuery.data) {
    return (
      <ErrorState
        title="Unable to load Audit Journal"
        error={auditQuery.error}
        onRetry={() => auditQuery.refetch()}
      />
    );
  }

  const { journal_enabled, verified, records, digest, entries } = auditQuery.data;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="font-display text-xl font-bold text-[#F1F5F9]">
            Cryptographic Audit Journal
          </h1>
          <p className="text-xs text-[#94A3B8]">
            Append-only SHA-256 hash-chained ledger of agent operations, HITL decisions, and trace IDs (secrets redacted).
          </p>
        </div>

        <div className="flex items-center gap-2">
          {journal_enabled && (
            <div
              className={cn(
                'inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 font-mono-tech text-[11px]',
                verified
                  ? 'border-[#22C55E]/35 bg-[#22C55E]/10 text-[#22C55E]'
                  : 'border-[#EF4444]/40 bg-[#EF4444]/10 text-[#EF4444]'
              )}
            >
              {verified ? <CheckCircle2 className="h-3.5 w-3.5" /> : <ShieldAlert className="h-3.5 w-3.5" />}
              {verified ? `Chain Verified (${records} records)` : 'Chain Verification Failed'}
            </div>
          )}
        </div>
      </div>

      {digest && (
        <div className="flex items-center gap-2 rounded-lg border border-[#202C39] bg-[#111923] px-3.5 py-2 font-mono-tech text-[11px]">
          <Lock className="h-3.5 w-3.5 text-[#00C8F5]" />
          <span className="text-[#64748B]">HEAD DIGEST:</span>
          <span className="truncate text-[#F1F5F9]">{digest}</span>
        </div>
      )}

      <div className="inline-flex rounded-lg border border-[#202C39] bg-[#111923] p-0.5 text-xs">
        <button
          type="button"
          onClick={() => setTab('journal')}
          className={cn(
            'rounded-md px-3 py-1.5 font-medium',
            tab === 'journal' ? 'bg-[#3975FF] text-white' : 'text-[#94A3B8]'
          )}
        >
          Audit Journal ({entries.length})
        </button>
        <button
          type="button"
          onClick={() => setTab('dead-letters')}
          className={cn(
            'rounded-md px-3 py-1.5 font-medium',
            tab === 'dead-letters' ? 'bg-[#3975FF] text-white' : 'text-[#94A3B8]'
          )}
        >
          Webhook Dead Letters
        </button>
      </div>

      {tab === 'journal' ? (
        !journal_enabled ? (
          <EmptyState
            title="Phase 5 Audit Journal not attached"
            description="Launch the runtime with haulowl.phase5.serve to enable the append-only cryptographic audit journal."
          />
        ) : entries.length === 0 ? (
          <EmptyState
            title="No audit records yet"
            description="Operations, bus events, and dispatcher approvals will appear here."
          />
        ) : (
          <div className="overflow-x-auto rounded-[10px] border border-[#202C39] bg-[#111923]">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-[#202C39] bg-[#0B111B] font-mono-tech text-[10px] uppercase text-[#64748B]">
                  <th className="px-3.5 py-2.5">Seq</th>
                  <th className="px-3.5 py-2.5">Timestamp</th>
                  <th className="px-3.5 py-2.5">Operation</th>
                  <th className="px-3.5 py-2.5">Kind</th>
                  <th className="px-3.5 py-2.5">Outcome</th>
                  <th className="px-3.5 py-2.5">Duration</th>
                  <th className="px-3.5 py-2.5">Trace / Digest</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#202C39] font-mono-tech text-[11px]">
                {entries.map((row) => {
                  const e = row.entry;
                  const ok = e.outcome === 'ok';
                  return (
                    <tr key={row.sequence} className="hover:bg-[#16212D]/60">
                      <td className="px-3.5 py-2.5 text-[#64748B]">#{row.sequence}</td>
                      <td className="px-3.5 py-2.5 text-[#94A3B8]">
                        {formatTimestamp(String(e.at ?? ''))}
                      </td>
                      <td className="px-3.5 py-2.5 font-semibold text-[#00C8F5]">
                        {String(e.operation ?? '')}
                      </td>
                      <td className="px-3.5 py-2.5 text-[#A78BFA]">{String(e.kind ?? '')}</td>
                      <td className="px-3.5 py-2.5">
                        <span className={ok ? 'text-[#22C55E]' : 'text-[#EF4444]'}>
                          {String(e.outcome ?? '')}
                        </span>
                      </td>
                      <td className="px-3.5 py-2.5 text-[#F1F5F9]">
                        {e.duration_ms != null ? `${e.duration_ms} ms` : '—'}
                      </td>
                      <td className="px-3.5 py-2.5 text-[#64748B]">
                        <span>{String(e.trace_id ?? '').slice(0, 12)}</span>
                        <span className="ml-2 text-[10px] text-[#475569]">
                          sha:{row.digest.slice(0, 8)}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )
      ) : deadLettersQuery.isLoading ? (
        <LoadingSkeleton rows={4} />
      ) : (deadLettersQuery.data ?? []).length === 0 ? (
        <EmptyState
          title="No pending webhook dead letters"
          description="All provider booking and cancellation webhooks settled cleanly."
        />
      ) : (
        <div className="space-y-2">
          {(deadLettersQuery.data ?? []).map((dl, idx) => (
            <div
              key={idx}
              className="flex items-center justify-between rounded-[10px] border border-[#F59E0B]/40 bg-[#111923] p-3 font-mono-tech text-xs"
            >
              <div className="flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 text-[#F59E0B]" />
                <span>
                  {String(dl.booking_id)} · {String(dl.operation)} ({String(dl.resource_id)})
                </span>
              </div>
              <span className="text-[#EF4444]">
                {String(dl.state)} · {String(dl.attempts)} attempt(s)
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
