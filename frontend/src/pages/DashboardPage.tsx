import { useMemo } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  AlertTriangle,
  ArrowRight,
  Bot,
  CheckCircle2,
  FlaskConical,
  Plus,
  Route as RouteIcon,
  ShieldAlert,
  Truck,
  Wrench,
} from 'lucide-react';
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { api } from '@/lib/api';
import {
  cn,
  domainLabel,
  formatCurrencyINR,
  formatRelativeTime,
  vehicleOperationalStatus,
} from '@/lib/utils';
import { KpiCard } from '@/components/shared/KpiCard';
import { FleetMap } from '@/components/shared/FleetMap';
import {
  IncidentStatusBadge,
  SeverityBadge,
  SimulatedBadge,
} from '@/components/shared/StatusBadges';
import { EmptyState, ErrorState, LoadingSkeleton } from '@/components/shared/States';

export function DashboardPage() {
  const navigate = useNavigate();

  const overviewQuery = useQuery({
    queryKey: ['dispatcher-overview'],
    queryFn: api.getDispatcherOverview,
    refetchInterval: 15000,
  });

  const resourcesQuery = useQuery({
    queryKey: ['dispatcher-resources'],
    queryFn: api.getResources,
    refetchInterval: 30000,
  });

  const agentsQuery = useQuery({
    queryKey: ['agents'],
    queryFn: api.getAgents,
    refetchInterval: 20000,
  });

  const data = overviewQuery.data;
  const resources = resourcesQuery.data;

  // Derive real event activity buckets by minute from actual EventBus / Journal timestamps
  const activitySeries = useMemo(() => {
    const events = data?.recent_events ?? [];
    if (events.length === 0) return [];
    const buckets = new Map<
      string,
      { label: string; telemetry: number; incidents: number; recovery: number }
    >();
    [...events].reverse().forEach((ev) => {
      const d = new Date(ev.emitted_at);
      const key = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
      const existing = buckets.get(key) ?? {
        label: key,
        telemetry: 0,
        incidents: 0,
        recovery: 0,
      };
      if (ev.event_type.includes('Telemetry') || ev.event_type.includes('Driver')) {
        existing.telemetry += 1;
      } else if (ev.event_type.includes('Incident') || ev.event_type.includes('Risk')) {
        existing.incidents += 1;
      } else {
        existing.recovery += 1;
      }
      buckets.set(key, existing);
    });
    return Array.from(buckets.values()).slice(-12);
  }, [data?.recent_events]);

  if (overviewQuery.isLoading) {
    return <LoadingSkeleton rows={5} />;
  }

  if (overviewQuery.error || !data) {
    return (
      <ErrorState
        title="Could not load fleet overview"
        error={overviewQuery.error}
        onRetry={() => overviewQuery.refetch()}
      />
    );
  }

  const { kpis, vehicles, pending_approvals, active_recoveries, no_feasible_plans, recent_events } = data;
  const activeAgentCount =
    agentsQuery.data?.agents.filter((a) => a.invocations > 0).length ?? 0;

  const openIncidentsList = vehicles.flatMap((v) =>
    v.open_incidents.map((inc) => ({ ...inc, simulated: v.simulated }))
  );

  return (
    <div className="space-y-4">
      {/* FreteCerto-inspired Header Row */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="font-display text-xl font-bold tracking-tight text-[#F1F5F9]">
              Fleet Command Overview
            </h1>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[#22C55E]/35 bg-[#22C55E]/10 px-2.5 py-0.5 font-mono-tech text-[11px] text-[#22C55E]">
              <span className="h-1.5 w-1.5 rounded-full bg-[#22C55E]" />
              Updated {formatRelativeTime(data.generated_at)}
            </span>
          </div>
          <p className="mt-0.5 text-xs text-[#94A3B8]">
            Real-time multi-agent monitoring, risk escalation, and autonomous recovery operations.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Link
            to="/trips"
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#C6F64E] px-3.5 py-2 text-xs font-semibold text-[#080D14] transition hover:bg-[#C6F64E]/90"
          >
            <Plus className="h-3.5 w-3.5" />
            New Trip / Profile
          </Link>
        </div>
      </div>

      {/* KPI Strip */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <KpiCard
          title="Fleet Vehicles"
          value={kpis.total_vehicles}
          subtitle={`${kpis.active_vehicles} moving`}
          icon={Truck}
          accent="cyan"
          onClick={() => navigate('/vehicles')}
        />
        <KpiCard
          title="Active Trips"
          value={kpis.active_trips}
          subtitle="Assigned routes"
          icon={RouteIcon}
          accent="blue"
          onClick={() => navigate('/trips')}
        />
        <KpiCard
          title="At Risk"
          value={kpis.vehicles_at_risk}
          subtitle="With open cases"
          icon={ShieldAlert}
          accent={kpis.vehicles_at_risk > 0 ? 'warning' : 'success'}
          onClick={() => navigate('/live-fleet')}
        />
        <KpiCard
          title="Open Incidents"
          value={kpis.open_incidents}
          subtitle={`${kpis.no_feasible_plans} unfeasible`}
          icon={AlertTriangle}
          accent={kpis.open_incidents > 0 ? 'critical' : 'success'}
          onClick={() => navigate('/incidents')}
        />
        <KpiCard
          title="Pending HITL"
          value={kpis.pending_approvals}
          subtitle="Awaiting approval"
          icon={Wrench}
          accent="violet"
          onClick={() => navigate('/recovery')}
        />
        <KpiCard
          title="Active Rescues"
          value={kpis.ongoing_recoveries}
          subtitle="Agent 5 sagas"
          icon={Wrench}
          accent="cyan"
          onClick={() => navigate('/recovery')}
        />
        <KpiCard
          title="Resolved"
          value={kpis.resolved_incidents}
          subtitle="Verified closed"
          icon={CheckCircle2}
          accent="success"
          onClick={() => navigate('/incidents?status=CLOSED')}
        />
        <KpiCard
          title="Active Agents"
          value={`${activeAgentCount}/9`}
          subtitle={`${data.bus_dead_letters_count} DLQ`}
          icon={Bot}
          accent="violet"
          onClick={() => navigate('/agents')}
        />
      </div>

      {/* Row 2: Real-Time Fleet Map Preview + Critical Alerts & Pending Approvals */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        {/* Real-time Tracking Preview (FreteCerto middle-left) */}
        <div className="xl:col-span-7 flex flex-col rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
          <div className="mb-3 flex items-center justify-between">
            <div>
              <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
                Real-Time Fleet Tracking
              </h2>
              <p className="text-[11px] text-[#64748B]">
                Live vehicle positions, active corridors, and incident markers
              </p>
            </div>
            <Link
              to="/live-fleet"
              className="inline-flex items-center gap-1 rounded-lg border border-[#202C39] bg-[#16212D] px-2.5 py-1 text-xs font-medium text-[#00C8F5] hover:border-[#00C8F5]/50"
            >
              Open Live Radar
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </div>

          <div className="grid grid-cols-1 gap-3 lg:grid-cols-12 flex-1">
            <div className="lg:col-span-7 min-h-[260px]">
              <FleetMap
                vehicles={vehicles}
                incidents={openIncidentsList}
                hazards={resources?.hazards ?? []}
                compact
                showLayerControl={false}
                className="h-full min-h-[260px]"
                onSelectVehicle={(vid) => navigate(`/vehicles/${encodeURIComponent(vid)}`)}
                onSelectIncident={(iid) => navigate(`/incidents/${encodeURIComponent(iid)}`)}
              />
            </div>

            <div className="lg:col-span-5 flex flex-col gap-2 max-h-[280px] overflow-y-auto pr-1">
              {vehicles.length === 0 ? (
                <EmptyState
                  title="No vehicles registered"
                  description="Register a shipment profile or run the corridor simulation to stream live vehicles."
                  className="h-full py-6"
                />
              ) : (
                vehicles.map((v) => {
                  const st = vehicleOperationalStatus(v);
                  const speed = Math.round(v.telemetry?.gps?.speed_kmh ?? 0);
                  const badgeCls =
                    st.tone === 'critical'
                      ? 'bg-[#EF4444]/15 text-[#EF4444] border-[#EF4444]/35'
                      : st.tone === 'warning'
                      ? 'bg-[#F59E0B]/15 text-[#F59E0B] border-[#F59E0B]/35'
                      : st.tone === 'success'
                      ? 'bg-[#22C55E]/15 text-[#22C55E] border-[#22C55E]/35'
                      : 'bg-[#00C8F5]/15 text-[#00C8F5] border-[#00C8F5]/35';

                  return (
                    <button
                      key={v.profile.vehicle_id}
                      type="button"
                      onClick={() => navigate(`/vehicles/${encodeURIComponent(v.profile.vehicle_id)}`)}
                      className="flex items-center justify-between gap-2 rounded-lg border border-[#202C39] bg-[#0B111B] p-2.5 text-left transition hover:border-[#00C8F5]/45"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="whitespace-nowrap font-mono-tech text-xs font-semibold text-[#F1F5F9]">
                            {v.profile.vehicle_id}
                          </span>
                          {v.simulated && <SimulatedBadge />}
                        </div>
                        <p className="mt-0.5 truncate text-[11px] text-[#94A3B8]">
                          {v.profile.body_type.replace('_', ' ')} · {v.profile.powertrain}
                        </p>
                        <p className="mt-0.5 font-mono-tech text-[10px] text-[#64748B]">
                          {speed} km/h · {v.route ? v.route.route_id : 'No route'}
                        </p>
                      </div>
                      <span
                        className={cn(
                          'shrink-0 rounded-md border px-2 py-0.5 font-mono-tech text-[10px] font-medium',
                          badgeCls
                        )}
                      >
                        {st.label}
                      </span>
                    </button>
                  );
                })
              )}
            </div>
          </div>
        </div>

        {/* Critical Alerts & Pending Dispatcher Approvals (FreteCerto middle-right) */}
        <div className="xl:col-span-5 flex flex-col rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
          <div className="mb-3 flex items-center justify-between">
            <div>
              <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
                Urgent Incidents &amp; Pending Approvals
              </h2>
              <p className="text-[11px] text-[#64748B]">
                Actionable Loop A assessments and HITL recovery blueprints
              </p>
            </div>
            <Link to="/incidents" className="text-xs font-medium text-[#3975FF] hover:underline">
              View all
            </Link>
          </div>

          <div className="space-y-2.5 flex-1 overflow-y-auto max-h-[290px] pr-1">
            {pending_approvals.map((item) => (
              <div
                key={item.incident.incident_id}
                className="rounded-lg border border-[#A78BFA]/35 bg-[#0B111B] p-3"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <SeverityBadge tier={item.risk?.urgency_tier} />
                    <span className="font-mono-tech text-xs font-semibold text-[#F1F5F9]">
                      {item.incident.vehicle_id}
                    </span>
                  </div>
                  <span className="font-mono-tech text-[10px] text-[#A78BFA]">
                    HITL APPROVAL READY
                  </span>
                </div>
                <p className="mt-1.5 text-xs text-[#94A3B8]">
                  {domainLabel(item.incident.incident_domain)} — {item.incident.summary}
                </p>
                {item.planning.recommendation && (
                  <div className="mt-2 flex items-center justify-between border-t border-[#202C39] pt-2 text-[11px]">
                    <span className="font-mono-tech text-[#C6F64E]">
                      {item.planning.recommendation.workflow_type} ·{' '}
                      {formatCurrencyINR(item.planning.recommendation.total_estimated_cost_inr)}
                    </span>
                    <Link
                      to={`/recovery?incident=${encodeURIComponent(item.incident.incident_id)}`}
                      className="font-medium text-[#00C8F5] hover:underline"
                    >
                      Review Plan →
                    </Link>
                  </div>
                )}
              </div>
            ))}

            {no_feasible_plans.map((item) => (
              <div
                key={item.incident.incident_id}
                className="rounded-lg border border-[#EF4444]/40 bg-[#EF4444]/5 p-3"
              >
                <div className="flex items-center justify-between">
                  <span className="font-mono-tech text-xs font-semibold text-[#EF4444]">
                    NO_FEASIBLE_PLAN · {item.incident.vehicle_id}
                  </span>
                  <Link
                    to={`/incidents/${encodeURIComponent(item.incident.incident_id)}`}
                    className="text-[11px] font-medium text-[#F1F5F9] underline"
                  >
                    Inspect
                  </Link>
                </div>
                <p className="mt-1 text-xs text-[#94A3B8]">{item.escalation.bottleneck_summary}</p>
              </div>
            ))}

            {openIncidentsList
              .filter(
                (i) =>
                  !pending_approvals.some((p) => p.incident.incident_id === i.incident_id) &&
                  !no_feasible_plans.some((n) => n.incident.incident_id === i.incident_id)
              )
              .map((inc) => (
                <Link
                  key={inc.incident_id}
                  to={`/incidents/${encodeURIComponent(inc.incident_id)}`}
                  className="flex items-center justify-between gap-3 rounded-lg border border-[#202C39] bg-[#0B111B] p-2.5 hover:border-[#00C8F5]/45"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <SeverityBadge tier={inc.risk?.urgency_tier} />
                      <span className="font-mono-tech text-xs font-semibold text-[#F1F5F9]">
                        {inc.vehicle_id}
                      </span>
                      <IncidentStatusBadge status={inc.status} />
                    </div>
                    <p className="mt-1 truncate text-xs text-[#94A3B8]">
                      {domainLabel(inc.incident_domain)} · {inc.summary}
                    </p>
                  </div>
                  <span className="shrink-0 font-mono-tech text-[10px] text-[#64748B]">
                    {formatRelativeTime(inc.updated_at)}
                  </span>
                </Link>
              ))}

            {openIncidentsList.length === 0 && (
              <EmptyState
                title="All corridors nominal"
                description="No open incidents or pending recovery approvals at this moment."
                className="py-6"
              />
            )}
          </div>
        </div>
      </div>

      {/* Row 3: Performance & Agent Activity Trends + Active Recoveries & Recent AI Decisions */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        {/* Fleet Event & Agent Activity Trend */}
        <div className="xl:col-span-6 rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
          <div className="mb-3 flex items-center justify-between">
            <div>
              <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
                Live Event &amp; Agent Decision Stream
              </h2>
              <p className="text-[11px] text-[#64748B]">
                Observed domain events across telemetry, risk assessment, and recovery
              </p>
            </div>
            <Link to="/agents" className="text-xs font-medium text-[#A78BFA] hover:underline">
              Agent Centre →
            </Link>
          </div>

          {activitySeries.length > 1 ? (
            <div className="h-44 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={activitySeries}>
                  <CartesianGrid stroke="#202C39" strokeDasharray="3 3" vertical={false} />
                  <XAxis
                    dataKey="label"
                    stroke="#64748B"
                    fontSize={10}
                    tickLine={false}
                    axisLine={false}
                  />
                  <YAxis
                    stroke="#64748B"
                    fontSize={10}
                    tickLine={false}
                    axisLine={false}
                    allowDecimals={false}
                  />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: '#0B111B',
                      borderColor: '#202C39',
                      borderRadius: '8px',
                      fontSize: '11px',
                    }}
                  />
                  <Line
                    type="monotone"
                    dataKey="telemetry"
                    name="Telemetry"
                    stroke="#00C8F5"
                    strokeWidth={2}
                    dot={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="incidents"
                    name="Incidents & Risk"
                    stroke="#F59E0B"
                    strokeWidth={2}
                    dot={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="recovery"
                    name="Recovery & Co-Pilot"
                    stroke="#A78BFA"
                    strokeWidth={2}
                    dot={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <EmptyState
              title="Awaiting multi-minute event stream"
              description="As telemetry ticks, risk updates, and recovery actions occur, live throughput curves populate here."
              className="h-44 py-4"
            />
          )}
        </div>

        {/* Active Recoveries & Recent AI Decisions */}
        <div className="xl:col-span-6 grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
            <div className="mb-2.5 flex items-center justify-between">
              <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
                Active Recoveries
              </h2>
              <Link to="/recovery" className="text-[11px] text-[#00C8F5] hover:underline">
                Centre
              </Link>
            </div>
            <div className="space-y-2 max-h-44 overflow-y-auto">
              {active_recoveries.length === 0 ? (
                <p className="py-6 text-center text-xs text-[#64748B]">
                  No active Agent 5 rescue sagas.
                </p>
              ) : (
                active_recoveries.map((r) => (
                  <Link
                    key={r.execution.saga_id}
                    to={`/recovery?incident=${encodeURIComponent(r.incident.incident_id)}`}
                    className="block rounded-lg border border-[#202C39] bg-[#0B111B] p-2.5 hover:border-[#00C8F5]/50"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-mono-tech text-xs font-semibold text-[#F1F5F9]">
                        {r.incident.vehicle_id}
                      </span>
                      <span className="rounded bg-[#00C8F5]/15 px-1.5 py-0.5 font-mono-tech text-[10px] text-[#00C8F5]">
                        {r.execution.state}
                      </span>
                    </div>
                    <p className="mt-1 font-mono-tech text-[10px] text-[#94A3B8]">
                      {r.execution.workflow_type} · {r.execution.bookings.length} bookings
                    </p>
                  </Link>
                ))
              )}
            </div>
          </div>

          <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
            <div className="mb-2.5 flex items-center justify-between">
              <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
                Recent AI Decisions
              </h2>
              <Link to="/agents" className="text-[11px] text-[#A78BFA] hover:underline">
                Feed
              </Link>
            </div>
            <div className="space-y-2 max-h-44 overflow-y-auto">
              {recent_events.length === 0 ? (
                <p className="py-6 text-center text-xs text-[#64748B]">
                  No recent domain events recorded.
                </p>
              ) : (
                recent_events.slice(0, 6).map((ev) => (
                  <div
                    key={ev.event_id}
                    className="flex items-center justify-between gap-2 rounded-lg border border-[#202C39] bg-[#0B111B] px-2.5 py-2"
                  >
                    <div className="min-w-0">
                      <p className="truncate font-mono-tech text-[11px] font-medium text-[#A78BFA]">
                        {ev.event_type}
                      </p>
                      <p className="truncate font-mono-tech text-[10px] text-[#64748B]">
                        {ev.vehicle_id || ev.incident_id || ev.event_id.slice(0, 10)}
                      </p>
                    </div>
                    <span className="shrink-0 font-mono-tech text-[10px] text-[#64748B]">
                      {formatRelativeTime(ev.emitted_at)}
                    </span>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </div>

      {/* Simulation Reminder Banner when simulated vehicles exist */}
      {vehicles.some((v) => v.simulated) && (
        <div className="flex items-center justify-between rounded-lg border border-[#A78BFA]/30 bg-[#A78BFA]/5 px-3.5 py-2 text-xs text-[#A78BFA]">
          <div className="flex items-center gap-2">
            <FlaskConical className="h-4 w-4" />
            <span>
              Simulation telemetry active for{' '}
              {vehicles.filter((v) => v.simulated).map((v) => v.profile.vehicle_id).join(', ')}.
              Simulated vehicles are tagged clearly across all views.
            </span>
          </div>
        </div>
      )}
    </div>
  );
}
