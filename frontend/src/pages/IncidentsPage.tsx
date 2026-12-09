import { useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Filter,
  Search,
  ShieldAlert,
} from 'lucide-react';
import { api } from '@/lib/api';
import {
  domainLabel,
  formatRelativeTime,
  formatTimestamp,
} from '@/lib/utils';
import { KpiCard } from '@/components/shared/KpiCard';
import {
  IncidentStatusBadge,
  SeverityBadge,
  SimulatedBadge,
} from '@/components/shared/StatusBadges';
import { EmptyState, ErrorState, LoadingSkeleton } from '@/components/shared/States';
import type { IncidentDomain, IncidentStatus, UrgencyTier } from '@/types/haulowl';

export function IncidentsPage() {
  const [searchParams] = useSearchParams();
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<IncidentStatus | 'ALL'>(
    (searchParams.get('status') as IncidentStatus | null) || 'ALL'
  );
  const [domainFilter, setDomainFilter] = useState<IncidentDomain | 'ALL'>('ALL');
  const [severityFilter, setSeverityFilter] = useState<UrgencyTier | 'ALL'>('ALL');

  const incidentsQuery = useQuery({
    queryKey: ['incidents'],
    queryFn: () => api.getIncidents({ include_closed: true }),
    refetchInterval: 8000,
  });

  const items = incidentsQuery.data ?? [];

  const summary = useMemo(() => {
    let critical = 0;
    let active = 0;
    let planning = 0;
    let resolved = 0;
    items.forEach((item) => {
      if (item.incident.status === 'CLOSED') {
        resolved += 1;
      } else {
        active += 1;
        if (item.risk?.urgency_tier === 'URGENT' || item.risk?.urgency_tier === 'HIGH') {
          critical += 1;
        }
        if (item.incident.status === 'PLANNING' || item.planning.status === 'READY_FOR_APPROVAL') {
          planning += 1;
        }
      }
    });
    return { critical, active, planning, resolved };
  }, [items]);

  const filtered = useMemo(() => {
    return items.filter((item) => {
      if (statusFilter !== 'ALL' && item.incident.status !== statusFilter) return false;
      if (domainFilter !== 'ALL' && item.incident.incident_domain !== domainFilter) return false;
      if (severityFilter !== 'ALL' && item.risk?.urgency_tier !== severityFilter) return false;
      if (search.trim()) {
        const q = search.trim().toLowerCase();
        const match =
          item.incident.incident_id.toLowerCase().includes(q) ||
          item.incident.vehicle_id.toLowerCase().includes(q) ||
          item.incident.summary.toLowerCase().includes(q);
        if (!match) return false;
      }
      return true;
    });
  }, [items, statusFilter, domainFilter, severityFilter, search]);

  if (incidentsQuery.isLoading) return <LoadingSkeleton rows={6} />;
  if (incidentsQuery.error) {
    return (
      <ErrorState
        title="Unable to load incidents"
        error={incidentsQuery.error}
        onRetry={() => incidentsQuery.refetch()}
      />
    );
  }

  return (
    <div className="space-y-4">
      <div>
        <h1 className="font-display text-xl font-bold text-[#F1F5F9]">
          Incident Management Centre
        </h1>
        <p className="text-xs text-[#94A3B8]">
          Concurrent domain-isolated dossiers correlated by (vehicle_id, incident_domain).
        </p>
      </div>

      {/* Summary Cards */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <KpiCard
          title="Urgent / High Risk"
          value={summary.critical}
          subtitle="Immediate escalation"
          icon={AlertTriangle}
          accent={summary.critical > 0 ? 'critical' : 'success'}
        />
        <KpiCard
          title="Active Open Cases"
          value={summary.active}
          subtitle="Across all domains"
          icon={ShieldAlert}
          accent="warning"
        />
        <KpiCard
          title="Pending / Planning"
          value={summary.planning}
          subtitle="Awaiting dispatcher gate"
          icon={Clock}
          accent="violet"
        />
        <KpiCard
          title="Verified Closed"
          value={summary.resolved}
          subtitle="Workflow-confirmed"
          icon={CheckCircle2}
          accent="success"
        />
      </div>

      {/* Filter Bar */}
      <div className="flex flex-wrap items-center gap-2.5 rounded-[10px] border border-[#202C39] bg-[#111923] p-3">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#64748B]" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search incident ID, vehicle ID, or summary..."
            className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] py-1.5 pl-8 pr-3 text-xs text-[#F1F5F9] placeholder:text-[#64748B]"
          />
        </div>

        <div className="flex items-center gap-1.5 text-xs text-[#64748B]">
          <Filter className="h-3.5 w-3.5" />
        </div>

        <select
          value={severityFilter}
          onChange={(e) => setSeverityFilter(e.target.value as UrgencyTier | 'ALL')}
          className="rounded-lg border border-[#202C39] bg-[#0B111B] px-2.5 py-1.5 text-xs text-[#F1F5F9]"
        >
          <option value="ALL">All Severities</option>
          <option value="URGENT">URGENT</option>
          <option value="HIGH">HIGH</option>
          <option value="MEDIUM">MEDIUM</option>
          <option value="LOW">LOW</option>
        </select>

        <select
          value={domainFilter}
          onChange={(e) => setDomainFilter(e.target.value as IncidentDomain | 'ALL')}
          className="rounded-lg border border-[#202C39] bg-[#0B111B] px-2.5 py-1.5 text-xs text-[#F1F5F9]"
        >
          <option value="ALL">All Domains</option>
          <option value="MECHANICAL_BREAKDOWN">Mechanical Breakdown</option>
          <option value="ENERGY_RANGE_RISK">Energy / Range Risk</option>
          <option value="CARGO_THERMAL_FAULT">Cargo Thermal Fault</option>
          <option value="SECURITY_TAMPER">Security / Tamper</option>
          <option value="ROUTE_SAFETY_DELAY">Route Safety Delay</option>
        </select>

        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value as IncidentStatus | 'ALL')}
          className="rounded-lg border border-[#202C39] bg-[#0B111B] px-2.5 py-1.5 text-xs text-[#F1F5F9]"
        >
          <option value="ALL">All Statuses</option>
          <option value="OPEN">OPEN</option>
          <option value="ASSESSED">ASSESSED</option>
          <option value="PLANNING">PLANNING</option>
          <option value="EXECUTING">EXECUTING</option>
          <option value="CLOSED">CLOSED</option>
        </select>
      </div>

      {/* Incidents Table */}
      {filtered.length === 0 ? (
        <EmptyState
          title="No incidents match current filters"
          description="Either no incidents exist yet or your selected filters returned no records."
        />
      ) : (
        <div className="overflow-x-auto rounded-[10px] border border-[#202C39] bg-[#111923]">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-[#202C39] bg-[#0B111B] font-mono-tech text-[10px] uppercase tracking-wider text-[#64748B]">
                <th className="px-4 py-3">Incident</th>
                <th className="px-4 py-3">Vehicle</th>
                <th className="px-4 py-3">Domain &amp; Summary</th>
                <th className="px-4 py-3">Severity</th>
                <th className="px-4 py-3">Lifecycle</th>
                <th className="px-4 py-3">Recovery</th>
                <th className="px-4 py-3">Updated</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#202C39]">
              {filtered.map(({ incident, risk, planning, execution, simulated }) => (
                <tr key={incident.incident_id} className="hover:bg-[#16212D]/60 transition">
                  <td className="px-4 py-3 font-mono-tech">
                    <Link
                      to={`/incidents/${encodeURIComponent(incident.incident_id)}`}
                      className="font-semibold text-[#00C8F5] hover:underline"
                    >
                      {incident.incident_id}
                    </Link>
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex items-center gap-1.5">
                      <Link
                        to={`/vehicles/${encodeURIComponent(incident.vehicle_id)}`}
                        className="font-mono-tech font-medium text-[#F1F5F9] hover:text-[#00C8F5]"
                      >
                        {incident.vehicle_id}
                      </Link>
                      {simulated && <SimulatedBadge />}
                    </div>
                  </td>
                  <td className="px-4 py-3 max-w-xs">
                    <p className="font-medium text-[#F1F5F9]">
                      {domainLabel(incident.incident_domain)}
                    </p>
                    <p className="truncate text-[11px] text-[#94A3B8]">{incident.summary}</p>
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex items-center gap-2">
                      <SeverityBadge tier={risk?.urgency_tier} />
                      {risk && (
                        <span className="font-mono-tech text-[11px] text-[#94A3B8]">
                          {risk.risk_score}/100
                        </span>
                      )}
                    </div>
                  </td>
                  <td className="px-4 py-3">
                    <IncidentStatusBadge status={incident.status} />
                  </td>
                  <td className="px-4 py-3 font-mono-tech text-[11px]">
                    {execution ? (
                      <Link
                        to={`/recovery?incident=${encodeURIComponent(incident.incident_id)}`}
                        className="text-[#00C8F5] hover:underline"
                      >
                        {execution.state}
                      </Link>
                    ) : planning.status === 'READY_FOR_APPROVAL' ? (
                      <Link
                        to={`/recovery?incident=${encodeURIComponent(incident.incident_id)}`}
                        className="text-[#C6F64E] hover:underline"
                      >
                        Plan Ready
                      </Link>
                    ) : planning.status === 'NO_FEASIBLE_PLAN' ? (
                      <span className="text-[#EF4444]">NO_FEASIBLE_PLAN</span>
                    ) : (
                      <span className="text-[#64748B]">{planning.status}</span>
                    )}
                  </td>
                  <td className="px-4 py-3 font-mono-tech text-[11px] text-[#64748B]">
                    <span title={formatTimestamp(incident.updated_at)}>
                      {formatRelativeTime(incident.updated_at)}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
