import { useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  Bot,
  CheckCircle2,
  Clock,
  FileWarning,
  Info,
  MapPin,
  ShieldAlert,
  Wrench,
} from 'lucide-react';
import { toast } from 'sonner';
import { api } from '@/lib/api';
import {
  domainLabel,
  formatCurrencyINR,
  formatTimestamp,
} from '@/lib/utils';
import {
  IncidentStatusBadge,
  SeverityBadge,
  SimulatedBadge,
} from '@/components/shared/StatusBadges';
import { ErrorState, LoadingSkeleton } from '@/components/shared/States';
import type { IncidentStatus } from '@/types/haulowl';

const LIFECYCLE_STEPS: IncidentStatus[] = ['OPEN', 'ASSESSED', 'PLANNING', 'EXECUTING', 'CLOSED'];

export function IncidentDetailPage() {
  const { incidentId } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [resolving, setResolving] = useState(false);

  const detailQuery = useQuery({
    queryKey: ['incident-detail', incidentId],
    queryFn: () => api.getIncidentDetail(incidentId!),
    enabled: Boolean(incidentId),
    refetchInterval: 6000,
  });

  const handleResolve = async () => {
    if (!incidentId) return;
    setResolving(true);
    try {
      const res = await api.resolveIncident(incidentId, 'Resolved by dispatcher');
      toast.success(res.resumed ? 'Issue resolved — truck resumed on route.' : 'Issue resolved.');
      queryClient.invalidateQueries({ queryKey: ['incident-detail', incidentId] });
      queryClient.invalidateQueries({ queryKey: ['incidents'] });
      queryClient.invalidateQueries({ queryKey: ['vehicles'] });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Unable to resolve incident');
    } finally {
      setResolving(false);
    }
  };

  if (detailQuery.isLoading) return <LoadingSkeleton rows={6} />;
  if (detailQuery.error || !detailQuery.data) {
    return (
      <ErrorState
        title="Unable to load incident dossier"
        error={detailQuery.error}
        onRetry={() => detailQuery.refetch()}
      />
    );
  }

  const { incident, profile, risk, planning, catalog, execution, timeline, simulated } = detailQuery.data;
  const currentStepIdx = LIFECYCLE_STEPS.indexOf(incident.status);

  return (
    <div className="space-y-4">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => navigate('/incidents')}
            className="rounded-lg border border-[#202C39] bg-[#111923] p-2 text-[#94A3B8] hover:text-[#F1F5F9]"
          >
            <ArrowLeft className="h-4 w-4" />
          </button>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="font-display text-xl font-bold text-[#F1F5F9]">
                {incident.incident_id}
              </h1>
              {simulated && <SimulatedBadge />}
              <SeverityBadge tier={risk?.urgency_tier} />
              <IncidentStatusBadge status={incident.status} />
            </div>
            <p className="text-xs text-[#94A3B8]">
              {domainLabel(incident.incident_domain)} · Vehicle{' '}
              <Link
                to={`/vehicles/${encodeURIComponent(incident.vehicle_id)}`}
                className="font-mono-tech text-[#00C8F5] hover:underline"
              >
                {incident.vehicle_id}
              </Link>{' '}
              · Detected {formatTimestamp(incident.opened_at)}
            </p>
          </div>
        </div>

        <Link
          to={`/recovery?incident=${encodeURIComponent(incident.incident_id)}`}
          className="inline-flex items-center gap-1.5 rounded-lg bg-[#3975FF] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#3975FF]/90"
        >
          <Wrench className="h-3.5 w-3.5" />
          Open in Recovery Centre
        </Link>
      </div>

      {/* Incident Lifecycle Stepper */}
      <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
        <p className="mb-3 font-mono-tech text-[10px] uppercase tracking-wider text-[#64748B]">
          Incident timeline
        </p>
        <div className="grid grid-cols-5 gap-2">
          {LIFECYCLE_STEPS.map((step, idx) => {
            const reached = idx <= currentStepIdx;
            const current = idx === currentStepIdx;
            return (
              <div
                key={step}
                className={`rounded-lg border px-3 py-2 text-center font-mono-tech text-[11px] ${
                  current
                    ? 'border-[#00C8F5] bg-[#00C8F5]/15 text-[#00C8F5] font-bold'
                    : reached
                    ? 'border-[#22C55E]/40 bg-[#22C55E]/10 text-[#22C55E]'
                    : 'border-[#202C39] bg-[#0B111B] text-[#64748B]'
                }`}
              >
                {step}
              </div>
            );
          })}
        </div>
      </div>

      {/* Evidence + Risk Assessment + Recovery Preview */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* Left: Telemetry & Evidence */}
        <div className="lg:col-span-5 space-y-4">
          <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4 space-y-3">
            <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
              Supporting Evidence &amp; Signals
            </h2>
            <p className="text-xs text-[#F1F5F9]">{incident.summary}</p>

            <div className="grid grid-cols-2 gap-2 rounded-lg border border-[#202C39] bg-[#0B111B] p-3 font-mono-tech text-[11px]">
              <div>
                <p className="text-[9px] text-[#64748B]">LOCATION</p>
                <p className="flex items-center gap-1 text-[#F1F5F9]">
                  <MapPin className="h-3 w-3 text-[#00C8F5]" />
                  {incident.latitude != null && incident.longitude != null
                    ? `${incident.latitude.toFixed(4)}, ${incident.longitude.toFixed(4)}`
                    : 'Unknown GPS'}
                </p>
              </div>
              <div>
                <p className="text-[9px] text-[#64748B]">PROFILE</p>
                <p className="text-[#F1F5F9]">
                  {profile ? `${profile.body_type} / ${profile.powertrain}` : '—'}
                </p>
              </div>
            </div>

            {incident.fault_codes.length > 0 && (
              <div>
                <p className="mb-1 font-mono-tech text-[10px] uppercase text-[#64748B]">
                  Fault Codes
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {incident.fault_codes.map((c) => (
                    <span
                      key={c}
                      className="rounded border border-[#EF4444]/40 bg-[#EF4444]/15 px-2 py-0.5 font-mono-tech text-[11px] text-[#EF4444]"
                    >
                      {c}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {incident.driver_reports.length > 0 && (
              <div>
                <p className="mb-1 font-mono-tech text-[10px] uppercase text-[#64748B]">
                  Driver Voice / Text Reports
                </p>
                <div className="space-y-1.5">
                  {incident.driver_reports.map((rep, idx) => (
                    <div
                      key={idx}
                      className="rounded-lg border border-[#202C39] bg-[#0B111B] p-2 text-xs text-[#F1F5F9]"
                    >
                      “{rep}”
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Risk assessment */}
          <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
                Risk assessment
              </h2>
              <ShieldAlert className="h-4 w-4 text-[#F59E0B]" />
            </div>
            {risk ? (
              <div className="space-y-2.5">
                <div className="grid grid-cols-3 gap-2 font-mono-tech text-xs">
                  <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-2">
                    <p className="text-[9px] text-[#64748B]">SCORE</p>
                    <p className="font-bold text-[#F1F5F9]">{risk.risk_score}/100</p>
                  </div>
                  <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-2">
                    <p className="text-[9px] text-[#64748B]">DELIVERY TIME BUFFER</p>
                    <p className="font-bold text-[#00C8F5]">
                      {risk.deadline_slack_min != null ? `${risk.deadline_slack_min.toFixed(1)}m` : '—'}
                    </p>
                  </div>
                  <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-2">
                    <p className="text-[9px] text-[#64748B]">
                      {risk.time_to_breach_min != null ? 'TIME UNTIL CARGO AT RISK' : 'RANGE BUFFER'}
                    </p>
                    <p className="font-bold text-[#F59E0B]">
                      {risk.time_to_breach_min != null
                        ? `${risk.time_to_breach_min.toFixed(1)}m`
                        : risk.reserve_margin_km != null
                        ? `${risk.reserve_margin_km.toFixed(1)} km`
                        : '—'}
                    </p>
                  </div>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {risk.reason_codes.map((code) => (
                    <span
                      key={code}
                      className="rounded border border-[#A78BFA]/35 bg-[#A78BFA]/10 px-2 py-0.5 font-mono-tech text-[10px] text-[#A78BFA]"
                    >
                      {code}
                    </span>
                  ))}
                </div>
              </div>
            ) : (
              <p className="text-xs text-[#64748B]">Risk assessment pending.</p>
            )}
          </div>
        </div>

        {/* Right: Chronological Timeline + Recovery Summary */}
        <div className="lg:col-span-7 space-y-4">
          {/* Planning / Execution Summary */}
          <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
            <div className="mb-2.5 flex items-center justify-between">
              <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
                Associated Recovery Plans &amp; Resources
              </h2>
              <span className="font-mono-tech text-[11px] text-[#A78BFA]">
                {planning.status}
              </span>
            </div>

            {planning.recommendation ? (
              <div className="rounded-lg border border-[#C6F64E]/40 bg-[#0B111B] p-3 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-mono-tech font-bold text-[#C6F64E]">
                    RECOMMENDED: {planning.recommendation.workflow_type}
                  </span>
                  <span className="font-mono-tech text-[#F1F5F9]">
                    {formatCurrencyINR(planning.recommendation.total_estimated_cost_inr)} ·{' '}
                    {planning.recommendation.commitment_minutes}m
                  </span>
                </div>
                <p className="mt-1 text-[#94A3B8]">{planning.recommendation.rationale}</p>
                <p className="mt-1.5 font-mono-tech text-[11px] text-[#00C8F5]">
                  Resources: {planning.recommendation.assigned_resource_ids.join(', ')}
                </p>
              </div>
            ) : planning.escalation ? (() => {
              const isInfo = planning.escalation.violated_constraints.some(
                (c) => c === 'MANUAL_RECOVERY_DOMAIN' || c === 'ROUTE_RISK_REQUIRES_DISPATCH_REVIEW'
              );
              return (
                <div
                  className={
                    isInfo
                      ? 'rounded-lg border border-[#00C8F5]/40 bg-[#00C8F5]/10 p-3 text-xs'
                      : 'rounded-lg border border-[#EF4444]/40 bg-[#EF4444]/10 p-3 text-xs'
                  }
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div
                      className={
                        isInfo
                          ? 'flex items-center gap-1.5 font-mono-tech font-bold text-[#00C8F5]'
                          : 'flex items-center gap-1.5 font-mono-tech font-bold text-[#EF4444]'
                      }
                    >
                      {isInfo ? <Info className="h-4 w-4" /> : <FileWarning className="h-4 w-4" />}
                      {isInfo ? 'MANUAL_DISPATCH_GUIDANCE' : 'NO_FEASIBLE_PLAN'}
                    </div>
                    {incident.status !== 'CLOSED' && (
                      <button
                        type="button"
                        disabled={resolving}
                        onClick={handleResolve}
                        className="inline-flex items-center gap-1 rounded bg-[#C6F64E] px-2.5 py-1 text-[11px] font-semibold text-[#080D14] hover:bg-[#C6F64E]/90 disabled:opacity-50"
                      >
                        <CheckCircle2 className="h-3 w-3" />
                        {resolving ? 'Resolving…' : 'Mark Resolved'}
                      </button>
                    )}
                  </div>
                  <p className="mt-1 text-[#F1F5F9]">
                    {isInfo
                      ? 'Route safety delays and security alerts are handled via manual dispatch coordination rather than automated tow/mechanic booking.'
                      : planning.escalation.bottleneck_summary}
                  </p>
                </div>
              );
            })() : (
              <p className="text-xs text-[#64748B]">
                No recovery recommendation computed yet (requires HIGH or URGENT risk tier).
              </p>
            )}

            {catalog && (
              <div className="mt-3 grid grid-cols-2 gap-2 text-[11px] font-mono-tech">
                <div className="rounded border border-[#202C39] bg-[#0B111B] p-2">
                  <span className="text-[#22C55E]">
                    {catalog.providers.length} Compatible Providers
                  </span>
                </div>
                <div className="rounded border border-[#202C39] bg-[#0B111B] p-2">
                  <span className="text-[#94A3B8]">
                    {Object.keys(catalog.rejected).length} Unavailable
                  </span>
                </div>
              </div>
            )}

            {execution && (
              <div className="mt-3 rounded-lg border border-[#00C8F5]/35 bg-[#00C8F5]/5 p-2.5 font-mono-tech text-xs">
                Recovery status{' '}
                <span className="font-bold text-[#00C8F5]">{execution.state}</span>
              </div>
            )}
          </div>

          {/* Complete Chronological Activity Timeline */}
          <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
            <h2 className="mb-3 font-display text-sm font-semibold text-[#F1F5F9]">
              Chronological Activity Timeline
            </h2>
            <div className="relative space-y-3 pl-5 before:absolute before:left-1.5 before:top-1 before:bottom-1 before:w-px before:bg-[#202C39]">
              {timeline.map((entry, idx) => (
                <div key={idx} className="relative">
                  <span className="absolute -left-[18px] top-1.5 h-2.5 w-2.5 rounded-full border border-[#00C8F5] bg-[#080D14]" />
                  <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-2.5">
                    <div className="flex items-center justify-between gap-2 font-mono-tech text-[10px]">
                      <span className="flex items-center gap-1 text-[#A78BFA] font-semibold">
                        <Bot className="h-3 w-3" />
                        {entry.actor} · {entry.type}
                      </span>
                      <span className="flex items-center gap-1 text-[#64748B]">
                        <Clock className="h-3 w-3" />
                        {formatTimestamp(entry.timestamp)}
                      </span>
                    </div>
                    <p className="mt-1 text-xs text-[#F1F5F9]">{entry.summary}</p>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
