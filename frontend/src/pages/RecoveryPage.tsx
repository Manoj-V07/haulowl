import { useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Info,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  XCircle,
} from 'lucide-react';
import { toast } from 'sonner';
import { api, openWebSocket } from '@/lib/api';
import {
  cn,
  domainLabel,
  formatCurrencyINR,
  formatTimestamp,
} from '@/lib/utils';
import { useAuthStore } from '@/store/authStore';
import {
  IncidentStatusBadge,
  SeverityBadge,
} from '@/components/shared/StatusBadges';
import {
  ConfirmDialog,
  EmptyState,
  ErrorState,
  LoadingSkeleton,
} from '@/components/shared/States';
import type { RecoveryOption, RescueExecution } from '@/types/haulowl';

export function RecoveryPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const { token, role } = useAuthStore();
  const queryClient = useQueryClient();

  const [selectedIncidentId, setSelectedIncidentId] = useState<string>(
    searchParams.get('incident') ?? ''
  );
  const [selectedPlanId, setSelectedPlanId] = useState<string>('');
  const [selectedBackupIds, setSelectedBackupIds] = useState<string[]>([]);
  const [approveModalOpen, setApproveModalOpen] = useState(false);
  const [approving, setApproving] = useState(false);
  const [resolving, setResolving] = useState(false);

  const overviewQuery = useQuery({
    queryKey: ['dispatcher-overview'],
    queryFn: api.getDispatcherOverview,
    refetchInterval: 8000,
  });

  const incidentsQuery = useQuery({
    queryKey: ['incidents'],
    queryFn: () => api.getIncidents({ include_closed: false }),
    refetchInterval: 8000,
  });

  const openItems = incidentsQuery.data ?? [];

  useEffect(() => {
    if (!selectedIncidentId && openItems.length > 0) {
      const first = openItems[0].incident.incident_id;
      setSelectedIncidentId(first);
    }
  }, [openItems, selectedIncidentId]);

  const detailQuery = useQuery({
    queryKey: ['incident-detail', selectedIncidentId],
    queryFn: () => api.getIncidentDetail(selectedIncidentId),
    enabled: Boolean(selectedIncidentId),
    refetchInterval: 5000,
  });

  // Live incident plan WebSocket
  useEffect(() => {
    if (!selectedIncidentId || !token) return;
    const ws = openWebSocket(`/incidents/${encodeURIComponent(selectedIncidentId)}/plans/ws`, token);
    ws.onmessage = () => {
      queryClient.invalidateQueries({ queryKey: ['incident-detail', selectedIncidentId] });
      queryClient.invalidateQueries({ queryKey: ['incidents'] });
    };
    return () => ws.close();
  }, [selectedIncidentId, token, queryClient]);

  const transfers = useQuery({
    queryKey: ['transfer-helpers', selectedIncidentId],
    queryFn: () => api.getTransfer(selectedIncidentId),
    enabled: Boolean(selectedIncidentId) && role === 'dispatcher',
    refetchInterval: 5000,
  });

  const detail = detailQuery.data;
  const bookingConfigured = overviewQuery.data?.capabilities.booking_gateway_configured ?? false;

  const allOptions: RecoveryOption[] = useMemo(() => {
    if (!detail) return [];
    const list: RecoveryOption[] = [];
    if (detail.planning.recommendation) list.push(detail.planning.recommendation);
    list.push(...detail.planning.alternatives);
    return list;
  }, [detail]);

  useEffect(() => {
    if (allOptions.length === 0) {
      setSelectedPlanId('');
      return;
    }
    if (!allOptions.some((o) => o.plan_id === selectedPlanId)) {
      setSelectedPlanId(detail?.planning.recommendation?.plan_id ?? allOptions[0].plan_id);
    }
  }, [allOptions, detail?.planning.recommendation?.plan_id, selectedPlanId]);

  const selectedPlan = useMemo(
    () => allOptions.find((o) => o.plan_id === selectedPlanId) ?? detail?.planning.recommendation ?? null,
    [allOptions, detail?.planning.recommendation, selectedPlanId]
  );

  const selectPrimaryPlan = (planId: string) => {
    setSelectedPlanId(planId);
    setSelectedBackupIds((prev) => prev.filter((id) => id !== planId));
  };

  const toggleBackup = (planId: string) => {
    if (planId === selectedPlan?.plan_id) return;
    setSelectedBackupIds((prev) =>
      prev.includes(planId) ? prev.filter((id) => id !== planId) : [...prev, planId]
    );
  };

  const handleApprove = async () => {
    if (!detail || !selectedPlan) return;
    setApproving(true);
    try {
      await api.approveRecoveryPlan(
        detail.incident.incident_id,
        selectedPlan.plan_id,
        selectedBackupIds
      );
      toast.success(`Approved ${selectedPlan.workflow_type.replace(/_/g, ' ')}. Bookings are in progress.`);
      setApproveModalOpen(false);
      queryClient.invalidateQueries({ queryKey: ['incident-detail', selectedIncidentId] });
      queryClient.invalidateQueries({ queryKey: ['dispatcher-overview'] });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Approval rejected by server');
    } finally {
      setApproving(false);
    }
  };

  const handleResolveIncident = async () => {
    if (!detail) return;
    setResolving(true);
    try {
      const res = await api.resolveIncident(detail.incident.incident_id, 'Resolved by dispatcher');
      toast.success(res.resumed ? 'Incident resolved — truck resumed on route.' : 'Incident resolved.');
      queryClient.invalidateQueries({ queryKey: ['incident-detail', selectedIncidentId] });
      queryClient.invalidateQueries({ queryKey: ['incidents'] });
      queryClient.invalidateQueries({ queryKey: ['vehicles'] });
      queryClient.invalidateQueries({ queryKey: ['dispatcher-overview'] });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Unable to resolve incident');
    } finally {
      setResolving(false);
    }
  };

  if (incidentsQuery.isLoading) return <LoadingSkeleton rows={6} />;
  if (incidentsQuery.error) {
    return (
      <ErrorState
        title="Unable to load Recovery Operations Centre"
        error={incidentsQuery.error}
        onRetry={() => incidentsQuery.refetch()}
      />
    );
  }

  return (
    <div className="space-y-4">
      {transfers.data && (
        <section className="space-y-2 rounded-lg border border-[#202C39] p-4">
          <h2 className="font-semibold">Shared transfer request</h2>
          {transfers.data.notes.map((note, index) => <p key={index}>{note}</p>)}
          <form key={selectedIncidentId} className="flex gap-2" onSubmit={async event => {
            event.preventDefault();
            const form = event.currentTarget;
            const message = String(new FormData(form).get('message') ?? '').trim();
            if (!message) return;
            try {
              await api.shareTransferNote(selectedIncidentId, message);
              form.reset();
              void transfers.refetch();
            } catch (err) {
              toast.error(err instanceof Error ? err.message : 'Unable to share note');
            }
          }}>
            <input name="message" required maxLength={500} className="rounded bg-slate-800 px-2" aria-label="Message other dispatchers" placeholder="Message other dispatchers" />
            <button type="submit">Share note</button>
          </form>
          {transfers.data.assignment ? (
            <p>{transfers.data.assignment.name} ? {transfers.data.assignment.vehicle_id} ? {transfers.data.assignment.status}</p>
          ) : transfers.data.helpers.length === 0 ? <p>No idle drivers within 50 km.</p> :
            transfers.data.helpers.map(helper => (
              <button key={helper.username} className="block text-cyan-400" onClick={async () => {
                try {
                  await api.dispatchTransfer(selectedIncidentId, helper.username);
                  toast.success('Pickup offer sent');
                } catch (err) {
                  toast.error(err instanceof Error ? err.message : 'Unable to send pickup offer');
                } finally {
                  void transfers.refetch();
                }
              }}>Offer pickup to {helper.name} ? {helper.vehicle_id} ? {helper.distance_km} km</button>
            ))}
        </section>
      )}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="font-display text-xl font-bold text-[#F1F5F9]">
            Recovery Operations Centre
          </h1>
          <p className="text-xs text-[#94A3B8]">
            Review recovery options, approve plans, and track bookings.
          </p>
        </div>

        {openItems.length > 0 && (
          <select
            value={selectedIncidentId}
            onChange={(e) => {
              setSelectedIncidentId(e.target.value);
              setSearchParams({ incident: e.target.value });
              setSelectedBackupIds([]);
            }}
            className="rounded-lg border border-[#202C39] bg-[#111923] px-3 py-1.5 font-mono-tech text-xs text-[#F1F5F9]"
          >
            {openItems.map((item) => (
              <option key={item.incident.incident_id} value={item.incident.incident_id}>
                {item.incident.incident_id} · {item.incident.vehicle_id} ({item.incident.incident_domain})
              </option>
            ))}
          </select>
        )}
      </div>

      {!bookingConfigured && (
        <div className="flex items-center gap-2 rounded-lg border border-[#F59E0B]/35 bg-[#F59E0B]/10 px-3.5 py-2 text-xs text-[#F59E0B]">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>
            You can review recovery plans and resolve incidents. Automated provider booking is unavailable because{' '}
            <code className="font-mono-tech">HAULOWL_BOOKING_GATEWAY_URL</code> is not configured on the backend.
          </span>
        </div>
      )}

      {openItems.length === 0 ? (
        <EmptyState
          title="No active incidents requiring recovery"
          description="Recovery plans will appear here when an incident needs assistance."
        />
      ) : detailQuery.isLoading || !detail ? (
        <LoadingSkeleton rows={5} />
      ) : (
        <div className="space-y-4">
          {/* Affected Vehicle & Incident Header */}
          <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4 flex flex-wrap items-center justify-between gap-3">
            <div>
              <div className="flex items-center gap-2">
                <span className="font-mono-tech text-sm font-bold text-[#00C8F5]">
                  {detail.incident.incident_id}
                </span>
                <span className="font-mono-tech text-sm font-semibold text-[#F1F5F9]">
                  {detail.incident.vehicle_id}
                </span>
                <SeverityBadge tier={detail.risk?.urgency_tier} />
                <IncidentStatusBadge status={detail.incident.status} />
              </div>
              <p className="mt-1 text-xs text-[#94A3B8]">
                {domainLabel(detail.incident.incident_domain)} — {detail.incident.summary}
              </p>
            </div>
            <div className="text-right font-mono-tech text-[11px] text-[#94A3B8]">
              <p>
                Location:{' '}
                {detail.incident.latitude != null
                  ? `${detail.incident.latitude.toFixed(4)}, ${detail.incident.longitude?.toFixed(4)}`
                  : 'Unknown'}
              </p>
              {detail.risk?.time_to_breach_min != null && (
                <p className="text-[#F59E0B]">
                  Cargo at risk in {detail.risk.time_to_breach_min.toFixed(1)} min
                </p>
              )}
            </div>
          </div>

          {/* Escalation / Informational Dispatch Guidance */}
          {detail.planning.escalation && (() => {
            const isInfo = detail.planning.escalation.violated_constraints.some(
              (c) => c === 'MANUAL_RECOVERY_DOMAIN' || c === 'ROUTE_RISK_REQUIRES_DISPATCH_REVIEW'
            );
            return (
              <div
                className={
                  isInfo
                    ? 'rounded-[10px] border border-[#00C8F5]/40 bg-[#00C8F5]/10 p-4'
                    : 'rounded-[10px] border border-[#EF4444]/45 bg-[#EF4444]/10 p-4'
                }
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div
                    className={
                      isInfo
                        ? 'flex items-center gap-2 font-display text-sm font-bold text-[#00C8F5]'
                        : 'flex items-center gap-2 font-display text-sm font-bold text-[#EF4444]'
                    }
                  >
                    {isInfo ? <Info className="h-5 w-5" /> : <XCircle className="h-5 w-5" />}
                    {isInfo
                      ? 'Manual Dispatch Guidance — Informational Alert'
                      : 'NO FEASIBLE PLAN — Manual Dispatcher Intervention Required'}
                  </div>
                  {detail.incident.status !== 'CLOSED' && (
                    <button
                      type="button"
                      disabled={resolving}
                      onClick={handleResolveIncident}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-[#C6F64E] px-3 py-1.5 text-xs font-semibold text-[#080D14] hover:bg-[#C6F64E]/90 disabled:opacity-50"
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      {resolving ? 'Resolving…' : 'Mark Issue Resolved'}
                    </button>
                  )}
                </div>
                <p className="mt-1.5 text-xs text-[#F1F5F9]">
                  {isInfo
                    ? 'Route safety delays and security alerts are coordinated directly by dispatch rather than automated tow or mechanic booking. Review the details and mark resolved once the truck can proceed.'
                    : detail.planning.escalation.bottleneck_summary}
                </p>
                {!isInfo && (
                  <div className="mt-3 flex flex-wrap gap-1.5">
                    {detail.planning.escalation.violated_constraints.map((c) => (
                      <span
                        key={c}
                        className="rounded border border-[#EF4444]/40 bg-[#0B111B] px-2 py-0.5 font-mono-tech text-[10px] text-[#EF4444]"
                      >
                        {c}
                      </span>
                    ))}
                  </div>
                )}
                {detail.planning.escalation.mitigation_options.length > 0 && (
                  <ul className="mt-2 list-disc list-inside text-xs text-[#94A3B8]">
                    {detail.planning.escalation.mitigation_options.map((opt, idx) => (
                      <li key={idx}>{opt}</li>
                    ))}
                  </ul>
                )}
              </div>
            );
          })()}

          {/* Plan Comparison Grid (Recommended vs Alternatives) */}
          {allOptions.length > 0 && (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
                  Proposed Recovery Alternatives ({allOptions.length})
                </h2>
                {selectedPlan && !detail.execution && (
                  <button
                    type="button"
                    disabled={!bookingConfigured}
                    onClick={() => setApproveModalOpen(true)}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-[#C6F64E] px-4 py-2 text-xs font-semibold text-[#080D14] hover:bg-[#C6F64E]/90 disabled:opacity-45"
                  >
                    <ShieldCheck className="h-4 w-4" />
                    {selectedPlan.plan_id === detail.planning.recommendation?.plan_id
                      ? 'Approve Recommended Plan'
                      : 'Approve Selected Plan'}
                  </button>
                )}
              </div>

              <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
                {allOptions.map((opt, idx) => {
                  const isRecommended =
                    detail.planning.recommendation?.plan_id === opt.plan_id;
                  const isSelected = selectedPlan?.plan_id === opt.plan_id;
                  const isBackupChecked = selectedBackupIds.includes(opt.plan_id);
                  return (
                    <div
                      key={opt.plan_id}
                      className={cn(
                        'flex flex-col justify-between rounded-[10px] border p-4 transition',
                        isSelected
                          ? 'border-[#C6F64E]/75 bg-[#111923] shadow-[0_0_20px_rgba(198,246,78,0.1)]'
                          : 'border-[#202C39] bg-[#111923]'
                      )}
                    >
                      <div>
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5">
                            <span
                              className={cn(
                                'rounded px-2 py-0.5 font-mono-tech text-[10px] font-bold uppercase',
                                isRecommended
                                  ? 'bg-[#C6F64E]/20 text-[#C6F64E]'
                                  : 'bg-[#16212D] text-[#94A3B8]'
                              )}
                            >
                              {isRecommended ? 'RECOMMENDED' : `ALTERNATIVE #${idx}`}
                            </span>
                            {isSelected && (
                              <span className="rounded bg-[#00C8F5]/20 px-2 py-0.5 font-mono-tech text-[10px] font-bold uppercase text-[#00C8F5]">
                                SELECTED
                              </span>
                            )}
                          </div>
                          <span className="font-mono-tech text-xs font-semibold text-[#F1F5F9]">
                            {formatCurrencyINR(opt.total_estimated_cost_inr)}
                          </span>
                        </div>

                        <h3 className="mt-2 font-display text-sm font-bold text-[#F1F5F9]">
                          {opt.workflow_type.replace(/_/g, ' ')}
                        </h3>
                        <p className="mt-1 text-xs text-[#94A3B8]">{opt.rationale}</p>

                        <div className="mt-3 grid grid-cols-3 gap-2 rounded-lg border border-[#202C39] bg-[#0B111B] p-2.5 font-mono-tech text-[11px]">
                          <div>
                            <p className="text-[9px] text-[#64748B]">ETA</p>
                            <p className="text-[#00C8F5]">{opt.estimated_arrival_min}m</p>
                          </div>
                          <div>
                            <p className="text-[9px] text-[#64748B]">TOTAL TIME</p>
                            <p className="text-[#F1F5F9]">{opt.commitment_minutes}m</p>
                          </div>
                          <div>
                            <p className="text-[9px] text-[#64748B]">RELIABILITY</p>
                            <p className="text-[#22C55E]">{opt.reliability}%</p>
                          </div>
                        </div>

                        <div className="mt-3 space-y-1">
                          <p className="font-mono-tech text-[10px] uppercase text-[#64748B]">
                            Work Orders
                          </p>
                          {opt.work_orders.map((wo) => (
                            <div
                              key={wo.resource_id}
                              className="flex items-center justify-between rounded border border-[#202C39] bg-[#0B111B] px-2 py-1 font-mono-tech text-[11px]"
                            >
                              <span className="text-[#F1F5F9]">{wo.resource_id}</span>
                              <span className="text-[#94A3B8]">
                                {wo.category} · ETA {wo.eta_minutes}m
                              </span>
                            </div>
                          ))}
                        </div>
                      </div>

                      {!detail.execution && (
                        <div className="mt-3 space-y-2 border-t border-[#202C39] pt-2.5">
                          <button
                            type="button"
                            onClick={() => selectPrimaryPlan(opt.plan_id)}
                            className={cn(
                              'w-full rounded-lg border py-1.5 text-xs font-semibold transition',
                              isSelected
                                ? 'border-[#00C8F5]/50 bg-[#00C8F5]/15 text-[#00C8F5]'
                                : 'border-[#202C39] bg-[#16212D] text-[#F1F5F9] hover:border-[#00C8F5]/50'
                            )}
                          >
                            {isSelected ? 'Selected as Primary Plan' : 'Choose This Plan'}
                          </button>
                          {!isSelected && (
                            <label className="flex cursor-pointer items-center gap-2 text-xs text-[#94A3B8]">
                              <input
                                type="checkbox"
                                checked={isBackupChecked}
                                onChange={() => toggleBackup(opt.plan_id)}
                                className="accent-[#00C8F5]"
                              />
                              <span>Pre-approve as automated failover backup</span>
                            </label>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* Recovery execution and closure timeline */}
          {detail.execution && (
            <ExecutionSagaPanel execution={detail.execution} />
          )}

          {/* Resource Discovery Catalog (Compatible vs Filtered) */}
          {detail.catalog && (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
                <h3 className="mb-2 font-display text-sm font-semibold text-[#F1F5F9]">
                  Compatible Recovery Resources ({detail.catalog.providers.length})
                </h3>
                <div className="space-y-1.5 max-h-56 overflow-y-auto">
                  {detail.catalog.providers.map((p) => (
                    <div
                      key={p.resource_id}
                      className="flex items-center justify-between rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 font-mono-tech text-[11px]"
                    >
                      <div>
                        <p className="font-semibold text-[#F1F5F9]">{p.resource_id}</p>
                        <p className="text-[10px] text-[#64748B]">
                          {p.category} · Reliability {p.reliability}%
                        </p>
                      </div>
                      <div className="text-right">
                        <p className="text-[#00C8F5]">ETA {p.eta_minutes}m</p>
                        <p className="text-[#94A3B8]">{formatCurrencyINR(p.estimated_cost_inr)}</p>
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
                <h3 className="mb-2 font-display text-sm font-semibold text-[#F1F5F9]">
                  Unavailable resources (
                  {Object.keys(detail.catalog.rejected).length})
                </h3>
                <div className="space-y-1.5 max-h-56 overflow-y-auto">
                  {Object.entries(detail.catalog.rejected).map(([rid, reasons]) => (
                    <div
                      key={rid}
                      className="flex items-center justify-between rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 font-mono-tech text-[11px]"
                    >
                      <span className="text-[#94A3B8]">{rid}</span>
                      <span className="text-[#EF4444]">{reasons.join(', ')}</span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      <ConfirmDialog
        open={approveModalOpen}
        title="Approve Autonomous Rescue Plan"
        description={`Confirm to book ${selectedPlan ? selectedPlan.workflow_type.replace(/_/g, ' ') : 'this plan'} (${selectedPlan ? formatCurrencyINR(selectedPlan.total_estimated_cost_inr) : ''}) and allow automatic use of ${selectedBackupIds.length} selected backup plan(s) if needed.`}
        confirmLabel="Approve and book"
        tone="lime"
        loading={approving}
        onConfirm={handleApprove}
        onCancel={() => setApproveModalOpen(false)}
      />
    </div>
  );
}

function ExecutionSagaPanel({ execution }: { execution: RescueExecution }) {
  const m = execution.milestones;
  const milestones =
    execution.workflow_type === 'TOW_AND_TRANSFER'
      ? [
          { label: 'Cargo Handover / Delivery', done: m.cargo_handed_over_or_delivered },
          { label: 'Disabled Vehicle Recovered', done: m.disabled_vehicle_recovered },
        ]
      : execution.workflow_type === 'TOW_ONLY'
      ? [
          { label: 'Tow Pickup Confirmed', done: m.tow_pickup_confirmed },
          { label: 'Drop-off Confirmed', done: m.disabled_vehicle_recovered },
          { label: 'Load Handoff Confirmed', done: m.load_handoff_confirmed },
        ]
      : [
          { label: 'Repair / Charge Completed', done: m.repair_or_charge_completed },
          { label: 'Trip Resumption Verified (GPS)', done: m.trip_resumed_confirmed },
        ];

  return (
    <div className="rounded-[10px] border border-[#00C8F5]/40 bg-[#111923] p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <span className="font-mono-tech text-[10px] uppercase tracking-wider text-[#00C8F5]">
            Recovery progress
          </span>
          <h3 className="font-display text-sm font-bold text-[#F1F5F9]">
            Status {execution.state}
          </h3>
        </div>
        <span className="font-mono-tech text-[11px] text-[#94A3B8]">
          Updated {formatTimestamp(execution.updated_at)}
        </span>
      </div>

      {execution.failure_reason && (
        <div className="flex items-center gap-2 rounded-lg border border-[#EF4444]/40 bg-[#EF4444]/10 px-3 py-2 text-xs text-[#EF4444]">
          <ShieldAlert className="h-4 w-4 shrink-0" />
          <span>Failure / Reconciliation Reason: {execution.failure_reason}</span>
        </div>
      )}

      {/* Bookings & Retries */}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-3">
          <p className="mb-2 font-mono-tech text-[10px] uppercase text-[#64748B]">
            Atomic Bookings
          </p>
          <div className="space-y-1.5">
            {execution.bookings.map((b) => (
              <div
                key={b.booking_id}
                className="flex items-center justify-between font-mono-tech text-xs"
              >
                <span className="text-[#F1F5F9]">{b.resource_id}</span>
                <span
                  className={cn(
                    'rounded px-1.5 py-0.5 text-[10px]',
                    b.state === 'ACCEPTED'
                      ? 'bg-[#22C55E]/15 text-[#22C55E]'
                      : b.state === 'CANCELLED'
                      ? 'bg-[#EF4444]/15 text-[#EF4444]'
                      : 'bg-[#00C8F5]/15 text-[#00C8F5]'
                  )}
                >
                  {b.state}
                </span>
              </div>
            ))}
          </div>
          {execution.excluded_resources.length > 0 && (
            <p className="mt-2 font-mono-tech text-[10px] text-[#F59E0B]">
              Excluded / Failed: {execution.excluded_resources.join(', ')}
            </p>
          )}
        </div>

        {/* Workflow-Specific Closure Milestones */}
        <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-3">
          <p className="mb-2 font-mono-tech text-[10px] uppercase text-[#64748B]">
            Required Closure Workstreams ({execution.workflow_type})
          </p>
          <div className="space-y-2">
            {milestones.map((ms) => (
              <div key={ms.label} className="flex items-center justify-between text-xs">
                <span className="text-[#F1F5F9]">{ms.label}</span>
                {ms.done ? (
                  <span className="inline-flex items-center gap-1 font-mono-tech text-[10px] text-[#22C55E]">
                    <CheckCircle2 className="h-3.5 w-3.5" /> VERIFIED
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1 font-mono-tech text-[10px] text-[#64748B]">
                    <Clock className="h-3.5 w-3.5" /> PENDING
                  </span>
                )}
              </div>
            ))}
          </div>
        </div>
      </div>

      {Object.keys(execution.workstream_evidence).length > 0 && (
        <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-2.5 font-mono-tech text-[11px]">
          <p className="mb-1 text-[10px] uppercase text-[#64748B]">Recorded Evidence</p>
          {Object.entries(execution.workstream_evidence).map(([sig, ref]) => (
            <div key={sig} className="flex items-center justify-between text-[#94A3B8]">
              <span>{sig}</span>
              <span className="text-[#00C8F5]">{ref}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
