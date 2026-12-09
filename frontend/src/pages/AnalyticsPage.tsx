import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { Activity, BarChart3, Bot, CheckCircle2, Clock } from 'lucide-react';
import { api } from '@/lib/api';
import { domainLabel } from '@/lib/utils';
import { KpiCard } from '@/components/shared/KpiCard';
import { EmptyState, ErrorState, LoadingSkeleton } from '@/components/shared/States';
import type { Powertrain } from '@/types/haulowl';

const DOMAIN_COLORS = ['#00C8F5', '#F59E0B', '#EF4444', '#A78BFA', '#22C55E'];

export function AnalyticsPage() {
  const [powertrainFilter, setPowertrainFilter] = useState<Powertrain | 'ALL'>('ALL');
  const [windowHours, setWindowHours] = useState<number>(24);

  const vehiclesQuery = useQuery({
    queryKey: ['vehicles'],
    queryFn: api.getVehicles,
  });

  const incidentsQuery = useQuery({
    queryKey: ['incidents'],
    queryFn: () => api.getIncidents({ include_closed: true }),
  });

  const agentsQuery = useQuery({
    queryKey: ['agents'],
    queryFn: api.getAgents,
  });

  const vehicles = vehiclesQuery.data ?? [];
  const incidents = incidentsQuery.data ?? [];
  const agents = agentsQuery.data?.agents ?? [];

  const matchingVehicleIds = useMemo(() => {
    return new Set(
      vehicles
        .filter((v) => powertrainFilter === 'ALL' || v.profile.powertrain === powertrainFilter)
        .map((v) => v.profile.vehicle_id)
    );
  }, [vehicles, powertrainFilter]);

  const filteredIncidents = useMemo(() => {
    const cutoff = Date.now() - windowHours * 3600 * 1000;
    return incidents.filter((item) => {
      if (!matchingVehicleIds.has(item.incident.vehicle_id)) return false;
      return new Date(item.incident.opened_at).getTime() >= cutoff;
    });
  }, [incidents, matchingVehicleIds, windowHours]);

  const metrics = useMemo(() => {
    const filteredVehicles = vehicles.filter((v) => matchingVehicleIds.has(v.profile.vehicle_id));
    const activeTrips = filteredVehicles.filter((v) => v.route !== null).length;
    const utilization =
      filteredVehicles.length > 0 ? Math.round((activeTrips / filteredVehicles.length) * 100) : 0;

    const closed = filteredIncidents.filter((i) => i.incident.status === 'CLOSED');
    const successRate =
      filteredIncidents.length > 0
        ? Math.round((closed.length / filteredIncidents.length) * 100)
        : null;

    const durationsMin = closed
      .filter((i) => i.incident.closed_at)
      .map(
        (i) =>
          (new Date(i.incident.closed_at!).getTime() - new Date(i.incident.opened_at).getTime()) /
          60000
      );
    const avgRecoveryMin =
      durationsMin.length > 0
        ? (durationsMin.reduce((a, b) => a + b, 0) / durationsMin.length).toFixed(1)
        : null;

    const byDomain = new Map<string, number>();
    filteredIncidents.forEach((item) => {
      const label = domainLabel(item.incident.incident_domain);
      byDomain.set(label, (byDomain.get(label) ?? 0) + 1);
    });
    const domainData = Array.from(byDomain.entries()).map(([name, count]) => ({ name, count }));

    const agentLatencyData = agents
      .filter((a) => a.avg_duration_ms !== null)
      .map((a) => ({
        name: `A${a.number}`,
        avgMs: a.avg_duration_ms ?? 0,
        calls: a.invocations,
      }));

    return {
      utilization,
      activeTrips,
      totalVehicles: filteredVehicles.length,
      successRate,
      avgRecoveryMin,
      domainData,
      agentLatencyData,
    };
  }, [vehicles, matchingVehicleIds, filteredIncidents, agents]);

  if (vehiclesQuery.isLoading || incidentsQuery.isLoading || agentsQuery.isLoading) {
    return <LoadingSkeleton rows={6} />;
  }
  if (vehiclesQuery.error || incidentsQuery.error || agentsQuery.error) {
    return (
      <ErrorState
        title="Unable to load analytics"
        error={vehiclesQuery.error || incidentsQuery.error || agentsQuery.error}
      />
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="font-display text-xl font-bold text-[#F1F5F9]">
            Fleet &amp; Agent Analytics
          </h1>
          <p className="text-xs text-[#94A3B8]">
            Operational metrics computed strictly from recorded incidents, active routes, and OpenTelemetry journal spans.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <select
            value={powertrainFilter}
            onChange={(e) => setPowertrainFilter(e.target.value as Powertrain | 'ALL')}
            className="rounded-lg border border-[#202C39] bg-[#111923] px-2.5 py-1.5 text-xs text-[#F1F5F9]"
          >
            <option value="ALL">All Powertrains</option>
            <option value="DIESEL">Diesel</option>
            <option value="BEV">BEV</option>
          </select>
          <select
            value={windowHours}
            onChange={(e) => setWindowHours(Number(e.target.value))}
            className="rounded-lg border border-[#202C39] bg-[#111923] px-2.5 py-1.5 text-xs text-[#F1F5F9]"
          >
            <option value={1}>Last 1 Hour</option>
            <option value={24}>Last 24 Hours</option>
            <option value={168}>Last 7 Days</option>
          </select>
        </div>
      </div>

      {/* KPI Strip */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <KpiCard
          title="Route Utilization"
          value={`${metrics.utilization}%`}
          subtitle={`${metrics.activeTrips}/${metrics.totalVehicles} vehicles routed`}
          icon={Activity}
          accent="cyan"
        />
        <KpiCard
          title="Incidents in Window"
          value={filteredIncidents.length}
          subtitle="All domains"
          icon={BarChart3}
          accent="warning"
        />
        <KpiCard
          title="Resolution Rate"
          value={metrics.successRate !== null ? `${metrics.successRate}%` : '—'}
          subtitle="Verified closed vs total"
          icon={CheckCircle2}
          accent="success"
        />
        <KpiCard
          title="Avg Recovery Time"
          value={metrics.avgRecoveryMin !== null ? `${metrics.avgRecoveryMin}m` : '—'}
          subtitle="Opened to verified closure"
          icon={Clock}
          accent="violet"
        />
      </div>

      {/* Charts */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
          <h2 className="mb-3 font-display text-sm font-semibold text-[#F1F5F9]">
            Incident Distribution by Domain
          </h2>
          {metrics.domainData.length > 0 ? (
            <div className="h-64">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={metrics.domainData}>
                  <CartesianGrid stroke="#202C39" strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="name" stroke="#94A3B8" fontSize={10} />
                  <YAxis stroke="#94A3B8" fontSize={10} allowDecimals={false} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: '#0B111B',
                      borderColor: '#202C39',
                      fontSize: '11px',
                    }}
                  />
                  <Bar dataKey="count" radius={[6, 6, 0, 0]}>
                    {metrics.domainData.map((_, i) => (
                      <Cell key={i} fill={DOMAIN_COLORS[i % DOMAIN_COLORS.length]} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <EmptyState
              title="No incidents in selected window"
              description="Incident domain distribution will appear once incidents are recorded."
              className="h-64"
            />
          )}
        </div>

        <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
              Agent Execution Latency (ms)
            </h2>
            <Bot className="h-4 w-4 text-[#A78BFA]" />
          </div>
          {metrics.agentLatencyData.length > 0 ? (
            <div className="h-64">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={metrics.agentLatencyData}>
                  <CartesianGrid stroke="#202C39" strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="name" stroke="#94A3B8" fontSize={10} />
                  <YAxis stroke="#94A3B8" fontSize={10} unit="ms" />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: '#0B111B',
                      borderColor: '#202C39',
                      fontSize: '11px',
                    }}
                  />
                  <Bar dataKey="avgMs" name="Avg Latency (ms)" fill="#A78BFA" radius={[6, 6, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <EmptyState
              title="No journal latency spans recorded yet"
              description="Run operations on the Phase 5 runtime to collect per-agent latency histograms."
              className="h-64"
            />
          )}
        </div>
      </div>
    </div>
  );
}
