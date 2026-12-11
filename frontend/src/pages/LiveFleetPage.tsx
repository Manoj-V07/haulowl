import { useMemo, useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  AlertTriangle,
  BatteryCharging,
  Clock,
  ExternalLink,
  Filter,
  Fuel,
  KeyRound,
  MapPin,
  Navigation,
  Route as RouteIcon,
  Search,
  Thermometer,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { api } from '@/lib/api';
import {
  cn,
  domainLabel,
  formatRelativeTime,
  haversineKm,
  routeTotalKm,
  vehicleOperationalStatus,
} from '@/lib/utils';
import { FleetMap } from '@/components/shared/FleetMap';
import {
  FreshnessBadge,
  SeverityBadge,
  SimulatedBadge,
} from '@/components/shared/StatusBadges';
import { EmptyState, ErrorState, LoadingSkeleton } from '@/components/shared/States';
import type { BodyType, IncidentDomain, Powertrain } from '@/types/haulowl';

const ISSUE_DOMAINS: IncidentDomain[] = [
  'ROUTE_SAFETY_DELAY', 'MECHANICAL_BREAKDOWN', 'ENERGY_RANGE_RISK', 'CARGO_THERMAL_FAULT', 'SECURITY_TAMPER',
];

function ReportTripIssue({ vehicleId }: { vehicleId: string }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const description = String(data.get('description') ?? '').trim();
    if (!description || submitting) return;
    setSubmitting(true);
    try {
      await api.reportTripIssue(vehicleId, description, data.get('domain') as IncidentDomain);
      void queryClient.invalidateQueries({ queryKey: ['vehicles'] });
      void queryClient.invalidateQueries({ queryKey: ['incidents'] });
      setOpen(false);
      toast.success('Issue reported.');
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Unable to report issue');
    } finally {
      setSubmitting(false);
    }
  };

  if (!open) {
    return (
      <button type="button" onClick={() => setOpen(true)} className="mt-2 inline-flex items-center gap-1.5 text-xs font-medium text-[#FBBF24] hover:underline">
        <AlertTriangle className="h-3.5 w-3.5" />
        Report Issue
      </button>
    );
  }

  const fieldClass = 'mt-1 block w-full rounded border border-[#202C39] bg-[#0B111B] px-2 py-1.5 text-[#F1F5F9]';
  return (
    <form onSubmit={submit} className="mt-2 space-y-2 rounded-lg border border-[#202C39] p-2.5 text-xs text-[#94A3B8]">
      <label className="block">
        Issue type
        <select name="domain" className={fieldClass}>
          {ISSUE_DOMAINS.map((domain) => <option key={domain} value={domain}>{domainLabel(domain)}</option>)}
        </select>
      </label>
      <label className="block">
        Describe the issue
        <textarea name="description" required maxLength={4000} rows={2} className={fieldClass} />
      </label>
      <div className="flex gap-2">
        <button type="submit" disabled={submitting} className="rounded bg-[#FBBF24] px-2.5 py-1 font-semibold text-[#080D14] disabled:opacity-50">
          {submitting ? 'Reporting…' : 'Report Issue'}
        </button>
        <button type="button" onClick={() => setOpen(false)} disabled={submitting} className="rounded px-2.5 py-1 hover:text-[#F1F5F9]">
          Cancel
        </button>
      </div>
    </form>
  );
}

export function LiveFleetPage() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();

  const [search, setSearch] = useState(searchParams.get('search') ?? '');
  const [powertrainFilter, setPowertrainFilter] = useState<Powertrain | 'ALL'>('ALL');
  const [bodyFilter, setBodyFilter] = useState<BodyType | 'ALL'>('ALL');
  const [onlyAvailable, setOnlyAvailable] = useState(false);
  const [maxDistanceKm, setMaxDistanceKm] = useState<number | ''>('');
  const [selectedVehicleId, setSelectedVehicleId] = useState<string | null>(null);

  const vehiclesQuery = useQuery({
    queryKey: ['vehicles'],
    queryFn: api.getVehicles,
    refetchInterval: 8000,
  });

  const resourcesQuery = useQuery({
    queryKey: ['dispatcher-resources'],
    queryFn: api.getResources,
    refetchInterval: 30000,
  });

  const vehicles = vehiclesQuery.data ?? [];
  const resources = resourcesQuery.data;

  const selectedVehicle = useMemo(
    () => vehicles.find((v) => v.profile.vehicle_id === selectedVehicleId) ?? null,
    [vehicles, selectedVehicleId]
  );

  const selectedWaypoints = useMemo(() => {
    if (!selectedVehicle) return [];
    const navWps = selectedVehicle.navigation?.waypoints ?? [];
    if (navWps.length > 0) return navWps;
    return selectedVehicle.stop_card?.plan.waypoints ?? [];
  }, [selectedVehicle]);

  const selectedRouteKm = useMemo(
    () => routeTotalKm(selectedVehicle?.route?.polyline),
    [selectedVehicle]
  );

  const anchorPoint = selectedVehicle?.telemetry?.gps ?? selectedVehicle?.route?.polyline[0] ?? null;

  const filteredVehicles = useMemo(() => {
    return vehicles
      .map((v) => {
        const pos = v.telemetry?.gps ?? v.route?.polyline[0] ?? null;
        const dist = anchorPoint && pos ? haversineKm(anchorPoint, pos) : null;
        return { vehicle: v, distanceKm: dist };
      })
      .filter(({ vehicle, distanceKm }) => {
        if (search.trim()) {
          const q = search.trim().toLowerCase();
          const match =
            vehicle.profile.vehicle_id.toLowerCase().includes(q) ||
            vehicle.profile.cargo.description.toLowerCase().includes(q) ||
            (vehicle.route?.route_id.toLowerCase().includes(q) ?? false);
          if (!match) return false;
        }
        if (powertrainFilter !== 'ALL' && vehicle.profile.powertrain !== powertrainFilter) {
          return false;
        }
        if (bodyFilter !== 'ALL' && vehicle.profile.body_type !== bodyFilter) {
          return false;
        }
        if (onlyAvailable && vehicle.open_incidents.length > 0) {
          return false;
        }
        if (maxDistanceKm !== '' && distanceKm !== null && distanceKm > Number(maxDistanceKm)) {
          return false;
        }
        return true;
      });
  }, [vehicles, anchorPoint, search, powertrainFilter, bodyFilter, onlyAvailable, maxDistanceKm]);

  if (vehiclesQuery.isLoading) {
    return <LoadingSkeleton rows={6} />;
  }

  if (vehiclesQuery.error) {
    return (
      <ErrorState
        title="Unable to load live fleet radar"
        error={vehiclesQuery.error}
        onRetry={() => vehiclesQuery.refetch()}
      />
    );
  }

  return (
    <div className="flex h-[calc(100vh-5.5rem)] flex-col gap-3 lg:flex-row">
      {/* Left Vehicle & Nearby Discovery Panel (EnRoute style) */}
      <aside className="flex w-full lg:w-96 shrink-0 flex-col rounded-[10px] border border-[#202C39] bg-[#111923] overflow-hidden">
        <div className="border-b border-[#202C39] p-3.5">
          <div className="flex items-center justify-between">
            <h1 className="font-display text-base font-bold text-[#F1F5F9]">
              Live Fleet Radar
            </h1>
            <span className="rounded-md border border-[#3975FF]/35 bg-[#3975FF]/15 px-2 py-0.5 font-mono-tech text-[11px] text-[#3975FF]">
              {filteredVehicles.length} / {vehicles.length}
            </span>
          </div>

          {/* Search */}
          <div className="relative mt-2.5">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#64748B]" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter registration, route, or cargo..."
              className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] py-1.5 pl-8 pr-3 text-xs text-[#F1F5F9] placeholder:text-[#64748B] focus:border-[#3975FF] focus:outline-none"
            />
          </div>

          {/* Nearby & Suitability Filters */}
          <div className="mt-2.5 grid grid-cols-2 gap-1.5">
            <select
              value={powertrainFilter}
              onChange={(e) => setPowertrainFilter(e.target.value as Powertrain | 'ALL')}
              className="rounded-lg border border-[#202C39] bg-[#0B111B] px-2 py-1 text-[11px] text-[#94A3B8]"
            >
              <option value="ALL">All Powertrains</option>
              <option value="DIESEL">Diesel</option>
              <option value="BEV">BEV</option>
            </select>
            <select
              value={bodyFilter}
              onChange={(e) => setBodyFilter(e.target.value as BodyType | 'ALL')}
              className="rounded-lg border border-[#202C39] bg-[#0B111B] px-2 py-1 text-[11px] text-[#94A3B8]"
            >
              <option value="ALL">All Body Types</option>
              <option value="DRY_VAN">Dry Van</option>
              <option value="REEFER">Reefer</option>
              <option value="FLATBED">Flatbed</option>
              <option value="TANKER">Tanker</option>
            </select>
            <div className="flex items-center gap-1.5 rounded-lg border border-[#202C39] bg-[#0B111B] px-2 py-1">
              <Filter className="h-3 w-3 text-[#64748B]" />
              <input
                type="number"
                min={1}
                placeholder="Max km"
                value={maxDistanceKm}
                onChange={(e) => setMaxDistanceKm(e.target.value ? Number(e.target.value) : '')}
                className="w-full bg-transparent font-mono-tech text-[11px] text-[#F1F5F9] placeholder:text-[#64748B] focus:outline-none"
              />
            </div>
            <label className="flex cursor-pointer items-center gap-1.5 rounded-lg border border-[#202C39] bg-[#0B111B] px-2 py-1 text-[11px] text-[#94A3B8]">
              <input
                type="checkbox"
                checked={onlyAvailable}
                onChange={(e) => setOnlyAvailable(e.target.checked)}
                className="accent-[#3975FF]"
              />
              <span>No incidents</span>
            </label>
          </div>
        </div>

        {/* Scrollable Vehicle List */}
        <div className="flex-1 overflow-y-auto p-2 space-y-1.5">
          {filteredVehicles.length === 0 ? (
            <EmptyState
              title="No matching vehicles"
              description="Adjust filters or register vehicles to view live positions."
              className="my-4 py-6"
            />
          ) : (
            filteredVehicles.map(({ vehicle: v, distanceKm }) => {
              const selected = v.profile.vehicle_id === selectedVehicleId;
              const status = vehicleOperationalStatus(v);
              const speed = Math.round(v.telemetry?.gps?.speed_kmh ?? 0);
              const dotCls =
                status.tone === 'critical'
                  ? 'bg-[#EF4444]'
                  : status.tone === 'warning'
                  ? 'bg-[#F59E0B]'
                  : status.tone === 'success'
                  ? 'bg-[#22C55E]'
                  : 'bg-[#00C8F5]';

              return (
                <button
                  key={v.profile.vehicle_id}
                  type="button"
                  onClick={() =>
                    setSelectedVehicleId((cur) =>
                      cur === v.profile.vehicle_id ? null : v.profile.vehicle_id
                    )
                  }
                  className={cn(
                    'flex w-full items-center justify-between gap-2.5 rounded-lg border p-2.5 text-left transition',
                    selected
                      ? 'border-[#3975FF] bg-[#3975FF]/12'
                      : 'border-[#202C39] bg-[#0B111B] hover:border-[#3975FF]/40'
                  )}
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className={cn('h-2 w-2 rounded-full shrink-0', dotCls)} />
                      <span className="truncate font-mono-tech text-xs font-semibold text-[#F1F5F9]">
                        {v.profile.vehicle_id}
                      </span>
                      {v.simulated && <SimulatedBadge />}
                    </div>
                    <p className="mt-0.5 truncate text-[11px] text-[#94A3B8]">
                      {v.profile.body_type.replace('_', ' ')} · {v.profile.powertrain} · {status.label}
                    </p>
                    <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono-tech text-[10px] text-[#64748B]">
                      <span className="truncate max-w-[140px]">
                        {v.route ? v.route.route_id : 'Unassigned route'}
                      </span>
                      {distanceKm !== null && v.profile.vehicle_id !== selectedVehicleId && (
                        <span className="whitespace-nowrap">· {distanceKm.toFixed(1)} km away</span>
                      )}
                    </div>
                  </div>

                  <div className="flex flex-col items-end gap-1 shrink-0">
                    <span className="flex h-8 min-w-[44px] items-center justify-center rounded-full border border-[#202C39] bg-[#16212D] px-2 font-mono-tech text-[11px] font-semibold text-[#F1F5F9]">
                      {speed} <span className="ml-0.5 text-[9px] text-[#64748B]">km/h</span>
                    </span>
                    {v.open_incidents.length > 0 && (
                      <span className="inline-flex items-center gap-0.5 font-mono-tech text-[10px] text-[#EF4444]">
                        <AlertTriangle className="h-2.5 w-2.5" />
                        {v.open_incidents.length}
                      </span>
                    )}
                  </div>
                </button>
              );
            })
          )}
        </div>
      </aside>

      {/* Main Map Area with Contextual Vehicle Popup */}
      <div className="relative flex-1 min-h-[420px]">
        <FleetMap
          vehicles={filteredVehicles.map((item) => item.vehicle)}
          selectedVehicleId={selectedVehicleId}
          onSelectVehicle={setSelectedVehicleId}
          onlySelectedRoute
          waypoints={selectedWaypoints}
          incidents={selectedVehicle ? selectedVehicle.open_incidents : []}
          onSelectIncident={(id) => navigate(`/incidents/${encodeURIComponent(id)}`)}
          pois={selectedVehicle ? resources?.pois ?? [] : []}
          hazards={selectedVehicle ? resources?.hazards ?? [] : []}
          resources={selectedVehicle ? resources?.providers ?? [] : []}
          initialStyle="road-detail"
          showSpeedometer
          className="h-full w-full"
        >
          {!selectedVehicle && filteredVehicles.length > 0 && (
            <div className="pointer-events-none absolute bottom-3 left-1/2 -translate-x-1/2 z-10 rounded-full border border-[#202C39] bg-[#111923]/95 px-3.5 py-1.5 font-mono-tech text-[11px] text-[#94A3B8] shadow-xl">
              Select a truck on the map or list to view its route, stops &amp; live telemetry
            </div>
          )}

          {/* Floating Contextual Popup (FleetTrack + EnRoute style) */}
          {selectedVehicle && (
            <div className="absolute bottom-3 right-3 z-20 w-80 max-w-[calc(100%-1.5rem)] rounded-[10px] border border-[#202C39] bg-[#111923]/95 p-3.5 shadow-2xl backdrop-blur-sm max-h-[82vh] overflow-y-auto">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="flex items-center gap-1.5">
                    <span className="font-mono-tech text-sm font-bold text-[#F59E0B]">
                      {selectedVehicle.profile.vehicle_id}
                    </span>
                    {selectedVehicle.simulated && <SimulatedBadge />}
                  </div>
                  <p className="text-[11px] text-[#94A3B8]">
                    {vehicleOperationalStatus(selectedVehicle).label} · {selectedVehicle.profile.body_type.replace('_', ' ')}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setSelectedVehicleId(null)}
                  className="rounded p-1 text-[#64748B] hover:text-[#F1F5F9]"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>

              {/* FleetTrack-style Ignition + Last Updated + Freshness */}
              <div className="mt-2 flex flex-wrap items-center gap-2 font-mono-tech text-[10px]">
                <span
                  className={cn(
                    'inline-flex items-center gap-1 rounded border px-1.5 py-0.5',
                    selectedVehicle.telemetry?.readings.ignition_on?.value
                      ? 'border-[#22C55E]/35 bg-[#22C55E]/10 text-[#22C55E]'
                      : 'border-[#EF4444]/35 bg-[#EF4444]/10 text-[#EF4444]'
                  )}
                >
                  <KeyRound className="h-3 w-3" />
                  {selectedVehicle.telemetry?.readings.ignition_on?.value ? 'Ignition ON' : 'Ignition OFF'}
                </span>
                <span className="inline-flex items-center gap-1 text-[#94A3B8]">
                  <Clock className="h-3 w-3" />
                  {formatRelativeTime(selectedVehicle.telemetry?.last_tick)}
                </span>
                <FreshnessBadge observedAt={selectedVehicle.telemetry?.last_tick} />
              </div>

              {selectedVehicle.open_incidents[0]?.risk && (
                <div className="mt-1.5">
                  <SeverityBadge tier={selectedVehicle.open_incidents[0].risk.urgency_tier} />
                </div>
              )}
              {selectedVehicle.route_simulation_status === 'PAUSED' && (
                <p className="mt-2 text-xs font-medium text-[#FBBF24]">Trip simulation paused until all issues are resolved.</p>
              )}
              {selectedVehicle.route_simulation_status === 'ARRIVED' && (
                <p className="mt-2 text-xs font-medium text-[#C6F64E]">Truck reached its destination.</p>
              )}

              {/* Telemetry Snapshot */}
              <div className="mt-3 grid grid-cols-2 gap-2 rounded-lg border border-[#202C39] bg-[#0B111B] p-2.5 font-mono-tech text-[11px]">
                <div className="flex items-center gap-1.5">
                  <Navigation className="h-3.5 w-3.5 text-[#00C8F5]" />
                  <div>
                    <p className="text-[9px] text-[#64748B]">SPEED</p>
                    <p className="text-[#F1F5F9]">
                      {selectedVehicle.telemetry?.gps?.speed_kmh ?? 0} km/h
                    </p>
                  </div>
                </div>
                {selectedVehicle.profile.powertrain === 'BEV' ? (
                  <div className="flex items-center gap-1.5">
                    <BatteryCharging className="h-3.5 w-3.5 text-[#C6F64E]" />
                    <div>
                      <p className="text-[9px] text-[#64748B]">SOC / RANGE</p>
                      <p className="text-[#F1F5F9]">
                        {selectedVehicle.telemetry?.readings.battery_soc_pct?.value != null
                          ? `${selectedVehicle.telemetry.readings.battery_soc_pct.value}%`
                          : '—'}{' '}
                        ·{' '}
                        {selectedVehicle.telemetry?.readings.estimated_range_km?.value != null
                          ? `${selectedVehicle.telemetry.readings.estimated_range_km.value} km`
                          : '—'}
                      </p>
                    </div>
                  </div>
                ) : (
                  <div className="flex items-center gap-1.5">
                    <Fuel className="h-3.5 w-3.5 text-[#00C8F5]" />
                    <div>
                      <p className="text-[9px] text-[#64748B]">FUEL / RANGE</p>
                      <p className="text-[#F1F5F9]">
                        {selectedVehicle.telemetry?.readings.fuel_level_liters?.value != null
                          ? `${selectedVehicle.telemetry.readings.fuel_level_liters.value} L`
                          : '—'}
                      </p>
                    </div>
                  </div>
                )}

                {selectedVehicle.policy.requires_cargo_ttb_check && (
                  <div className="col-span-2 flex items-center gap-1.5 border-t border-[#202C39] pt-1.5">
                    <Thermometer className="h-3.5 w-3.5 text-[#F59E0B]" />
                    <span className="text-[#94A3B8]">Cargo Temp:</span>
                    <span className="text-[#F1F5F9]">
                      {selectedVehicle.telemetry?.readings.cargo_temp_c?.value != null
                        ? `${selectedVehicle.telemetry.readings.cargo_temp_c.value}°C`
                        : 'Unavailable'}
                    </span>
                    <span className="ml-auto text-[10px] text-[#64748B]">
                      Max {selectedVehicle.profile.cargo.max_temp_c}°C
                    </span>
                  </div>
                )}
              </div>

              {/* Route & Stops Details for Selected Truck */}
              <div className="mt-2.5 rounded-lg border border-[#202C39] bg-[#0B111B] p-2.5 space-y-1.5 text-[11px]">
                <div className="flex items-center justify-between gap-2 font-mono-tech">
                  <span className="flex items-center gap-1 text-[#00C8F5]">
                    <RouteIcon className="h-3 w-3" />
                    {selectedVehicle.route ? selectedVehicle.route.route_id : 'No route assigned'}
                  </span>
                  {selectedRouteKm > 0 && (
                    <span className="text-[#94A3B8]">
                      {(selectedVehicle.navigation?.route_progress_km ?? 0).toFixed(1)}/{selectedRouteKm.toFixed(1)} km
                    </span>
                  )}
                </div>
                {selectedWaypoints.length > 0 ? (
                  <div className="space-y-1 border-t border-[#202C39] pt-1.5">
                    {selectedWaypoints.map((wp, idx) => (
                      <div key={`${wp.poi_id}-${idx}`} className="flex items-center justify-between font-mono-tech text-[10px]">
                        <span className="flex items-center gap-1 text-[#C6F64E] truncate">
                          <MapPin className="h-2.5 w-2.5 shrink-0" />
                          S{idx + 1}: {wp.name} ({wp.action})
                        </span>
                        <span className="text-[#64748B] shrink-0">{wp.stay_minutes}m</span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="font-mono-tech text-[10px] text-[#64748B]">
                    {resources?.pois.length ?? 0} corridor stops available along route
                  </p>
                )}
              </div>

              {/* Active Incidents for Selected Vehicle */}
              {selectedVehicle.open_incidents.length > 0 && (
                <div className="mt-2.5 space-y-1">
                  {selectedVehicle.open_incidents.map((inc) => (
                    <Link
                      key={inc.incident_id}
                      to={`/incidents/${encodeURIComponent(inc.incident_id)}`}
                      className="flex items-center justify-between rounded border border-[#EF4444]/35 bg-[#EF4444]/10 px-2 py-1 text-[11px] text-[#F1F5F9] hover:bg-[#EF4444]/20"
                    >
                      <span className="truncate font-mono-tech">{inc.incident_domain}</span>
                      <span className="text-[#EF4444]">Open →</span>
                    </Link>
                  ))}
                </div>
              )}
              {selectedVehicle.active_trip?.status === 'IN_PROGRESS' && (
                <ReportTripIssue key={selectedVehicle.active_trip.trip_id} vehicleId={selectedVehicle.profile.vehicle_id} />
              )}

              <div className="mt-3 grid grid-cols-2 gap-2">
                <Link
                  to={`/vehicles/${encodeURIComponent(selectedVehicle.profile.vehicle_id)}`}
                  className="inline-flex items-center justify-center gap-1 rounded-lg bg-[#3975FF] px-2.5 py-1.5 text-xs font-medium text-white hover:bg-[#3975FF]/90"
                >
                  <Activity className="h-3.5 w-3.5" />
                  Digital Twin
                </Link>
                <Link
                  to={`/driver/${encodeURIComponent(selectedVehicle.profile.vehicle_id)}`}
                  className="inline-flex items-center justify-center gap-1 rounded-lg border border-[#202C39] bg-[#16212D] px-2.5 py-1.5 text-xs font-medium text-[#F1F5F9] hover:border-[#00C8F5]/50"
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                  Co-Pilot View
                </Link>
              </div>
              <p className="mt-2 text-right font-mono-tech text-[10px] text-[#64748B]">
                Updated {formatRelativeTime(selectedVehicle.telemetry?.last_tick)}
              </p>
            </div>
          )}
        </FleetMap>
      </div>
    </div>
  );
}
