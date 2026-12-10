import { useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertOctagon,
  BatteryCharging,
  Check,
  Compass,
  Fuel,
  MapPin,
  Navigation,
  PhoneCall,
  Route as RouteIcon,
  ShieldAlert,
  Sparkles,
  Thermometer,
  Truck,
  Volume2,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { ApiError, api } from '@/lib/api';
import {
  cn,
  formatRelativeTime,
  formatTimestamp,
  routeTotalKm,
} from '@/lib/utils';
import { useAuthStore } from '@/store/authStore';
import { FleetMap } from '@/components/shared/FleetMap';
import { TruckBlueprint } from '@/components/shared/TruckBlueprint';
import {
  FreshnessBadge,
  IncidentStatusBadge,
  SeverityBadge,
  SimulatedBadge,
} from '@/components/shared/StatusBadges';
import { EmptyState, ErrorState, LoadingSkeleton } from '@/components/shared/States';

/**
 * Maestro-inspired Driver Command Centre.
 * Works for authenticated drivers (scoped to their vehicle) and dispatchers inspecting a vehicle.
 */
export function DriverCommandPage() {
  const { vehicleId: routeParamVehicle } = useParams();
  const { role, vehicleId: authVehicleId, preferredLanguage, token, clearSession } = useAuthStore();
  const queryClient = useQueryClient();

  const [selectedVehicle, setSelectedVehicle] = useState<string>(
    routeParamVehicle || authVehicleId || ''
  );
  const [mobileTab, setMobileTab] = useState<'nav' | 'trip' | 'truck' | 'sos'>('nav');
  const [sosOpen, setSosOpen] = useState(false);
  const [sosText, setSosText] = useState('');
  const [sosImmobilized, setSosImmobilized] = useState(true);
  const [sosSending, setSosSending] = useState(false);

  // If dispatcher and no vehicleId chosen yet, fetch fleet list to pick first vehicle
  const fleetListQuery = useQuery({
    queryKey: ['vehicles'],
    queryFn: api.getVehicles,
    enabled: role === 'dispatcher',
  });

  useEffect(() => {
    if (routeParamVehicle) {
      setSelectedVehicle(routeParamVehicle);
    } else if (role === 'driver' && authVehicleId) {
      setSelectedVehicle(authVehicleId);
    } else if (role === 'dispatcher' && !selectedVehicle && fleetListQuery.data?.length) {
      setSelectedVehicle(fleetListQuery.data[0].profile.vehicle_id);
    }
  }, [routeParamVehicle, role, authVehicleId, selectedVehicle, fleetListQuery.data]);

  const activeVid = role === 'driver' ? authVehicleId || '' : selectedVehicle;

  const driverQuery = useQuery({
    queryKey: ['driver-overview', activeVid],
    queryFn: () => api.getDriverOverview(activeVid),
    enabled: role === 'driver' && Boolean(activeVid),
    refetchInterval: 5000,
  });

  useEffect(() => {
    if (token.startsWith('drv-trip-') && driverQuery.error instanceof ApiError && driverQuery.error.status === 401) {
      clearSession();
      queryClient.clear();
      toast.info('This trip has ended. Enter a new code to open another trip.');
    }
  }, [token, driverQuery.error, clearSession, queryClient]);

  const dispatcherVehicleQuery = useQuery({
    queryKey: ['vehicle-detail', activeVid],
    queryFn: () => api.getVehicle(activeVid),
    enabled: role === 'dispatcher' && Boolean(activeVid),
    refetchInterval: 5000,
  });

  const resourcesQuery = useQuery({
    queryKey: ['dispatcher-resources'],
    queryFn: api.getResources,
    enabled: role === 'dispatcher',
    refetchInterval: 25000,
  });

  const data = role === 'driver' ? driverQuery.data : dispatcherVehicleQuery.data;
  const pois = role === 'driver' ? driverQuery.data?.pois ?? [] : resourcesQuery.data?.pois ?? [];
  const hazards = role === 'driver' ? driverQuery.data?.hazards ?? [] : resourcesQuery.data?.hazards ?? [];
  const recoveryResources =
    role === 'driver'
      ? driverQuery.data?.nearby_recovery_resources ?? []
      : resourcesQuery.data?.providers ?? [];

  const isLoading = role === 'driver' ? driverQuery.isLoading : dispatcherVehicleQuery.isLoading;
  const error = role === 'driver' ? driverQuery.error : dispatcherVehicleQuery.error;

  const totalKm = useMemo(() => routeTotalKm(data?.route?.polyline), [data?.route?.polyline]);
  const progressKm = data?.navigation?.route_progress_km ?? 0;
  const remainingKm = Math.max(0, totalKm - progressKm);
  const progressPct = totalKm > 0 ? Math.min(100, Math.round((progressKm / totalKm) * 100)) : 0;
  const currentSpeed = Math.round(data?.telemetry?.gps?.speed_kmh ?? 0);
  const isMoving = currentSpeed > 8;

  const playAlertAudio = async (alertId: string) => {
    try {
      const url = await api.fetchSpeechBlob(
        `/driver/${encodeURIComponent(activeVid)}/navigation/alerts/${encodeURIComponent(alertId)}/speech`
      );
      const audio = new Audio(url);
      await audio.play();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Speech synthesis unavailable on server');
    }
  };

  const handleNavProposalDecision = async (proposalId: string, accepted: boolean) => {
    try {
      await api.confirmDriverNavigation(activeVid, proposalId, accepted);
      toast.success(accepted ? 'Route update confirmed' : 'Route update declined');
      queryClient.invalidateQueries({ queryKey: ['driver-overview', activeVid] });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to confirm navigation proposal');
    }
  };

  const handleEmergencySubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!sosText.trim() || !activeVid) return;
    setSosSending(true);
    try {
      await api.submitDriverIncidentText({
        vehicle_id: activeVid,
        report_id: `SOS-${Date.now()}`,
        timestamp: new Date().toISOString(),
        text: sosText.trim(),
        language: preferredLanguage,
        immobilized: sosImmobilized,
        roadside_hazard: true,
        location: data?.telemetry?.gps
          ? {
              latitude: data.telemetry.gps.latitude,
              longitude: data.telemetry.gps.longitude,
              speed_kmh: data.telemetry.gps.speed_kmh,
            }
          : undefined,
      });
      toast.success('Emergency report sent to dispatch.');
      setSosText('');
      setSosOpen(false);
      queryClient.invalidateQueries();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not dispatch emergency report');
    } finally {
      setSosSending(false);
    }
  };

  if (!activeVid) {
    return (
      <EmptyState
        title="No vehicle selected"
        description="Assign a trip to a vehicle to see driver updates."
      />
    );
  }

  if (isLoading) return <LoadingSkeleton rows={6} />;
  if (error || !data) {
    return (
      <ErrorState
        title="Unable to load Driver Command Centre"
        error={error}
        onRetry={() =>
          role === 'driver' ? driverQuery.refetch() : dispatcherVehicleQuery.refetch()
        }
      />
    );
  }

  const { profile, policy, telemetry, route, navigation, stop_card, open_incidents } = data;
  const isBEV = profile.powertrain === 'BEV';
  const isReefer = policy.requires_cargo_ttb_check;
  const hasMech = open_incidents.some((i) => i.incident_domain === 'MECHANICAL_BREAKDOWN');
  const hasThermal = open_incidents.some((i) => i.incident_domain === 'CARGO_THERMAL_FAULT');
  const hasEnergy = open_incidents.some((i) => i.incident_domain === 'ENERGY_RANGE_RISK');
  const hasTamper = open_incidents.some((i) => i.incident_domain === 'SECURITY_TAMPER');

  const fuelOrSoc = isBEV
    ? telemetry?.readings.battery_soc_pct?.value != null
      ? `${telemetry.readings.battery_soc_pct.value}%`
      : '—'
    : telemetry?.readings.fuel_level_liters?.value != null
    ? `${telemetry.readings.fuel_level_liters.value} L`
    : '—';

  const remainingRange =
    telemetry?.readings.estimated_range_km?.value != null
      ? `${telemetry.readings.estimated_range_km.value} km`
      : '—';

  const cargoTemp =
    telemetry?.readings.cargo_temp_c?.value != null
      ? `${telemetry.readings.cargo_temp_c.value}°C`
      : '—';

  const nextWaypoint = navigation?.waypoints[0] ?? stop_card?.plan.waypoints[0] ?? null;

  return (
    <div className="flex flex-col gap-3 pb-16 md:pb-0">
      {/* Top Context Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-[#202C39] bg-[#111923] px-3.5 py-2.5">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-[#00C8F5]/35 bg-[#00C8F5]/10 text-[#00C8F5]">
            <Compass className="h-4 w-4" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="font-mono-tech text-sm font-bold text-[#F1F5F9]">
                {profile.vehicle_id}
              </span>
              {data.simulated && <SimulatedBadge />}
              <FreshnessBadge observedAt={telemetry?.last_tick} />
            </div>
            <p className="text-[11px] text-[#94A3B8]">
              {profile.body_type.replace('_', ' ')} · {profile.powertrain} · {profile.cargo.description}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {role === 'dispatcher' && fleetListQuery.data && fleetListQuery.data.length > 0 && (
            <select
              value={activeVid}
              onChange={(e) => setSelectedVehicle(e.target.value)}
              className="rounded-lg border border-[#202C39] bg-[#0B111B] px-2.5 py-1.5 font-mono-tech text-xs text-[#F1F5F9]"
            >
              {fleetListQuery.data.map((v) => (
                <option key={v.profile.vehicle_id} value={v.profile.vehicle_id}>
                  {v.profile.vehicle_id} ({v.profile.powertrain})
                </option>
              ))}
            </select>
          )}
          <Link
            to="/smart-stops"
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#C6F64E]/40 bg-[#C6F64E]/10 px-3 py-1.5 text-xs font-semibold text-[#C6F64E] hover:bg-[#C6F64E]/20"
          >
            <Sparkles className="h-3.5 w-3.5" />
            Smart Stops
          </Link>
          <button
            type="button"
            onClick={() => setSosOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#EF4444] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#EF4444]/90"
          >
            <AlertOctagon className="h-3.5 w-3.5" />
            Emergency Assistance
          </button>
        </div>
      </div>

      {/* Motion safety banner when moving */}
      {isMoving && (
        <div className="flex items-center justify-between rounded-lg border border-[#00C8F5]/30 bg-[#00C8F5]/8 px-3 py-1.5 text-[11px] text-[#00C8F5]">
          <span>
            Vehicle in motion ({currentSpeed} km/h) — non-essential controls minimized; voice alerts prioritized.
          </span>
          <span className="font-mono-tech uppercase">CAB SAFE MODE</span>
        </div>
      )}

      {/* Pending Navigation Proposal Banner (Agent 8 return / Agent 9 theft relocation) */}
      {navigation?.proposal && navigation.proposal.status === 'pending' && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-[10px] border border-[#F59E0B]/50 bg-[#F59E0B]/10 p-3">
          <div>
            <p className="font-display text-xs font-bold uppercase tracking-wider text-[#F59E0B]">
              {navigation.proposal.kind === 'return'
                ? 'Confirmed Route Deviation — Truck-Legal Return Path Ready'
                : 'Security Alert — Safer Overnight Truck Parking Proposed'}
            </p>
            <p className="mt-0.5 text-xs text-[#F1F5F9]">
              {navigation.proposal.replaced_stop
                ? `Replaces compromised stop ${navigation.proposal.replaced_stop}`
                : `${navigation.proposal.path?.distance_km.toFixed(1) ?? '—'} km · ${Math.round(navigation.proposal.path?.minutes ?? 0)} min`}
            </p>
          </div>
          {role === 'driver' && (
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => handleNavProposalDecision(navigation.proposal!.proposal_id, false)}
                className="inline-flex items-center gap-1 rounded-lg border border-[#202C39] bg-[#111923] px-3 py-1.5 text-xs text-[#94A3B8] hover:text-[#F1F5F9]"
              >
                <X className="h-3.5 w-3.5" /> Decline
              </button>
              <button
                type="button"
                onClick={() => handleNavProposalDecision(navigation.proposal!.proposal_id, true)}
                className="inline-flex items-center gap-1 rounded-lg bg-[#C6F64E] px-3.5 py-1.5 text-xs font-semibold text-[#080D14]"
              >
                <Check className="h-3.5 w-3.5" /> Confirm Reroute
              </button>
            </div>
          )}
        </div>
      )}

      {/* Maestro 3-Column Desktop / Tablet Layout */}
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
        {/* LEFT PANEL — Trip Information */}
        <section
          className={cn(
            'lg:col-span-3 flex flex-col gap-3 rounded-[10px] border border-[#202C39] bg-[#111923] p-3.5',
            mobileTab !== 'trip' && 'hidden md:flex'
          )}
        >
          <div className="flex items-center justify-between border-b border-[#202C39] pb-2">
            <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
              Trip Information
            </h2>
            <span className="rounded bg-[#00C8F5]/15 px-2 py-0.5 font-mono-tech text-[10px] text-[#00C8F5]">
              {navigation?.confirmed_deviation ? 'DEVIATED' : route ? 'ACTIVE' : 'UNASSIGNED'}
            </span>
          </div>

          {route ? (
            <div className="space-y-3">
              <div>
                <p className="font-mono-tech text-[10px] uppercase text-[#64748B]">Assigned Route</p>
                <p className="font-mono-tech text-xs font-semibold text-[#F1F5F9] break-all">
                  {route.route_id}
                </p>
              </div>

              <div className="grid grid-cols-2 gap-2 rounded-lg border border-[#202C39] bg-[#0B111B] p-2.5 font-mono-tech text-[11px]">
                <div>
                  <p className="text-[9px] text-[#64748B]">ORIGIN</p>
                  <p className="text-[#F1F5F9]">
                    {route.polyline[0].latitude.toFixed(3)}, {route.polyline[0].longitude.toFixed(3)}
                  </p>
                </div>
                <div>
                  <p className="text-[9px] text-[#64748B]">DESTINATION</p>
                  <p className="text-[#F1F5F9]">
                    {route.polyline[route.polyline.length - 1].latitude.toFixed(3)},{' '}
                    {route.polyline[route.polyline.length - 1].longitude.toFixed(3)}
                  </p>
                </div>
                <div>
                  <p className="text-[9px] text-[#64748B]">REMAINING</p>
                  <p className="text-[#00C8F5]">{remainingKm.toFixed(1)} km</p>
                </div>
                <div>
                  <p className="text-[9px] text-[#64748B]">DEADLINE</p>
                  <p className="text-[#F1F5F9]">{formatRelativeTime(profile.delivery_deadline)}</p>
                </div>
              </div>

              {/* Maestro Lime/Cyan Progress Bar */}
              <div>
                <div className="mb-1 flex items-center justify-between font-mono-tech text-[10px]">
                  <span className="text-[#94A3B8]">Trip Progress</span>
                  <span className="text-[#C6F64E]">{progressPct}%</span>
                </div>
                <div className="h-2.5 w-full overflow-hidden rounded-full bg-[#080D14] border border-[#202C39]">
                  <div
                    className="h-full rounded-full bg-gradient-to-r from-[#00C8F5] to-[#C6F64E]"
                    style={{ width: `${Math.max(4, progressPct)}%` }}
                  />
                </div>
              </div>

              {/* Upcoming Stops */}
              <div>
                <p className="mb-1.5 font-mono-tech text-[10px] uppercase tracking-wider text-[#64748B]">
                  Upcoming Stops ({navigation?.waypoints.length ?? 0})
                </p>
                {navigation && navigation.waypoints.length > 0 ? (
                  <div className="space-y-1.5">
                    {navigation.waypoints.map((wp, idx) => (
                      <div
                        key={`${wp.poi_id}-${idx}`}
                        className="flex items-center justify-between rounded-lg border border-[#202C39] bg-[#0B111B] px-2.5 py-2 text-xs"
                      >
                        <div className="min-w-0">
                          <p className="truncate font-medium text-[#F1F5F9]">{wp.name}</p>
                          <p className="font-mono-tech text-[10px] uppercase text-[#C6F64E]">
                            {wp.action} · {wp.stay_minutes} min
                          </p>
                        </div>
                        <span className="font-mono-tech text-[10px] text-[#94A3B8]">
                          {formatRelativeTime(wp.eta)}
                        </span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="rounded-lg border border-dashed border-[#202C39] p-2.5 text-[11px] text-[#64748B]">
                    No confirmed stops yet. Use Smart Stops to co-optimize fuel &amp; rest.
                  </p>
                )}
              </div>

              {/* Guidance Instructions */}
              {navigation?.approved_path?.instructions && navigation.approved_path.instructions.length > 0 && (
                <div>
                  <p className="mb-1 font-mono-tech text-[10px] uppercase text-[#64748B]">
                    Route Instructions
                  </p>
                  <ol className="space-y-1 text-[11px] text-[#94A3B8] list-decimal list-inside">
                    {navigation.approved_path.instructions.slice(0, 4).map((inst, idx) => (
                      <li key={idx}>{inst}</li>
                    ))}
                  </ol>
                </div>
              )}
            </div>
          ) : (
            <EmptyState
              title="No active route assigned"
              description="Assign a corridor route from Trips & Dispatch or PUT /driver/{id}/route."
              className="py-6"
            />
          )}
        </section>

        {/* CENTRE PANEL — Interactive 3D Perspective Navigation Map + Floating Telemetry HUD */}
        <section
          className={cn(
            'lg:col-span-6 relative min-h-[420px]',
            mobileTab !== 'nav' && 'hidden md:block'
          )}
        >
          <FleetMap
            vehicles={[data]}
            selectedVehicleId={profile.vehicle_id}
            highlightedRoute={navigation?.approved_path?.polyline || route?.polyline}
            completedRoute={
              route && progressKm > 0 ? route.polyline.slice(0, 2) : undefined
            }
            incidents={open_incidents}
            pois={pois}
            hazards={hazards}
            resources={recoveryResources}
            initialStyle="perspective-3d"
            center={
              telemetry?.gps
                ? [telemetry.gps.longitude, telemetry.gps.latitude]
                : route?.polyline[0]
                ? [route.polyline[0].longitude, route.polyline[0].latitude]
                : [77.9803, 10.18]
            }
            zoom={10.5}
            className="h-full min-h-[440px]"
          >
            {/* Top-left Route Legend (Maestro style) */}
            <div className="pointer-events-none absolute left-3 bottom-36 sm:bottom-3 z-10 flex flex-col gap-2">
              <div className="pointer-events-auto w-72 rounded-[10px] border border-[#202C39] bg-[#0B111B]/95 p-3 shadow-2xl">
                <div className="flex items-center justify-between border-b border-[#202C39] pb-1.5">
                  <span className="flex items-center gap-1.5 font-mono-tech text-xs font-semibold text-[#F1F5F9]">
                    <span className="h-2 w-2 rounded-full bg-[#C6F64E]" />
                    {profile.vehicle_id}
                  </span>
                  <span className="font-mono-tech text-[10px] text-[#00C8F5]">
                    {navigation?.confirmed_deviation
                      ? `OFF ROUTE ${Math.round(navigation.lateral_offset_m ?? 0)}m`
                      : 'ON CORRIDOR'}
                  </span>
                </div>
                <div className="mt-2 grid grid-cols-2 gap-2 font-mono-tech text-[11px]">
                  <div>
                    <p className="text-[9px] text-[#64748B]">NEXT STOP</p>
                    <p className="truncate text-[#F1F5F9]">
                      {nextWaypoint ? nextWaypoint.name : 'Destination'}
                    </p>
                  </div>
                  <div>
                    <p className="text-[9px] text-[#64748B]">SPEED</p>
                    <p className="text-[#00C8F5]">{currentSpeed} km/h</p>
                  </div>
                  <div>
                    <p className="text-[9px] text-[#64748B]">REMAINING RANGE</p>
                    <p className="text-[#C6F64E]">{remainingRange}</p>
                  </div>
                  <div>
                    <p className="text-[9px] text-[#64748B]">
                      {isReefer ? 'CARGO TEMP' : isBEV ? 'BATTERY' : 'FUEL'}
                    </p>
                    <p className="text-[#F1F5F9]">{isReefer ? cargoTemp : fuelOrSoc}</p>
                  </div>
                </div>
              </div>
            </div>
          </FleetMap>
        </section>

        {/* RIGHT PANEL — Vehicle Intelligence & Blueprint (Maestro style) */}
        <section
          className={cn(
            'lg:col-span-3 flex flex-col gap-3',
            mobileTab !== 'truck' && 'hidden md:flex'
          )}
        >
          <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-3.5">
            <div className="mb-2 flex items-center justify-between">
              <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
                Vehicle Intelligence
              </h2>
              <Link
                to={`/vehicles/${encodeURIComponent(profile.vehicle_id)}`}
                className="font-mono-tech text-[10px] text-[#00C8F5] hover:underline"
              >
                Full Twin →
              </Link>
            </div>

            <TruckBlueprint
              bodyType={profile.body_type}
              powertrain={profile.powertrain}
              hasMechanicalFault={hasMech}
              hasThermalFault={hasThermal}
              hasEnergyRisk={hasEnergy}
              hasTamperAlarm={hasTamper}
            />

            {/* Applicable Telemetry Only */}
            <div className="mt-3 grid grid-cols-2 gap-2 font-mono-tech text-xs">
              <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-2">
                <p className="flex items-center gap-1 text-[9px] text-[#64748B]">
                  {isBEV ? <BatteryCharging className="h-3 w-3 text-[#C6F64E]" /> : <Fuel className="h-3 w-3 text-[#00C8F5]" />}
                  {isBEV ? 'BATTERY SOC' : 'FUEL LEVEL'}
                </p>
                <p className="mt-0.5 font-semibold text-[#F1F5F9]">{fuelOrSoc}</p>
              </div>
              <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-2">
                <p className="text-[9px] text-[#64748B]">EST. RANGE</p>
                <p className="mt-0.5 font-semibold text-[#C6F64E]">{remainingRange}</p>
              </div>
              {isReefer && (
                <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-2">
                  <p className="flex items-center gap-1 text-[9px] text-[#64748B]">
                    <Thermometer className="h-3 w-3 text-[#F59E0B]" />
                    CARGO TEMP
                  </p>
                  <p className="mt-0.5 font-semibold text-[#F1F5F9]">
                    {cargoTemp}{' '}
                    <span className="text-[10px] text-[#64748B]">
                      (≤{profile.cargo.max_temp_c}°C)
                    </span>
                  </p>
                </div>
              )}
              <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-2">
                <p className="text-[9px] text-[#64748B]">PAYLOAD / GVW</p>
                <p className="mt-0.5 font-semibold text-[#F1F5F9]">
                  {(profile.cargo.payload_weight_kg / 1000).toFixed(1)}t /{' '}
                  {(profile.dimensions_weight.loaded_gvw_kg / 1000).toFixed(1)}t
                </p>
              </div>
            </div>
          </div>

          {/* Active Warnings & Voice Alerts */}
          <div className="flex-1 rounded-[10px] border border-[#202C39] bg-[#111923] p-3.5">
            <h3 className="font-display text-xs font-semibold uppercase tracking-wider text-[#94A3B8]">
              Active Warnings &amp; Alerts
            </h3>
            <div className="mt-2 space-y-2 max-h-48 overflow-y-auto">
              {open_incidents.map((inc) => (
                <div
                  key={inc.incident_id}
                  className="rounded-lg border border-[#EF4444]/35 bg-[#EF4444]/10 p-2 text-xs"
                >
                  <div className="flex items-center justify-between gap-1">
                    <SeverityBadge tier={inc.risk?.urgency_tier} />
                    <IncidentStatusBadge status={inc.status} />
                  </div>
                  <p className="mt-1 text-[#F1F5F9]">{inc.summary}</p>
                </div>
              ))}

              {navigation?.alerts.slice(-4).reverse().map((al) => (
                <div
                  key={al.alert_id}
                  className="flex items-start justify-between gap-2 rounded-lg border border-[#F59E0B]/35 bg-[#F59E0B]/10 p-2 text-xs"
                >
                  <div>
                    <p className="font-mono-tech text-[10px] uppercase text-[#F59E0B]">
                      {al.kind} ALERT
                    </p>
                    <p className="mt-0.5 text-[#F1F5F9]">{al.text}</p>
                  </div>
                  {role === 'driver' && (
                    <button
                      type="button"
                      onClick={() => playAlertAudio(al.alert_id)}
                      className="rounded p-1 text-[#00C8F5] hover:bg-[#16212D]"
                      title="Play voice alert"
                    >
                      <Volume2 className="h-4 w-4" />
                    </button>
                  )}
                </div>
              ))}

              {open_incidents.length === 0 && (!navigation?.alerts || navigation.alerts.length === 0) && (
                <p className="py-4 text-center text-xs text-[#64748B]">
                  No active warnings or corridor alerts.
                </p>
              )}
            </div>
          </div>
        </section>
      </div>

      {/* BOTTOM SECTION — Trip Timeline & Checkpoints (Maestro bottom schedule style) */}
      <section className="hidden md:block rounded-[10px] border border-[#202C39] bg-[#111923] p-3.5">
        <div className="mb-2.5 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <RouteIcon className="h-4 w-4 text-[#00C8F5]" />
            <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
              Corridor Checkpoint &amp; Incident Timeline
            </h2>
          </div>
          <span className="font-mono-tech text-[11px] text-[#94A3B8]">
            {progressKm.toFixed(1)} km completed · {totalKm.toFixed(1)} km total
          </span>
        </div>

        <div className="relative rounded-lg border border-[#202C39] bg-[#0B111B] p-3">
          <div className="relative h-10 flex items-center">
            <div className="h-1.5 w-full rounded-full bg-[#16212D]" />
            <div
              className="absolute left-0 h-1.5 rounded-full bg-gradient-to-r from-[#00C8F5] to-[#C6F64E]"
              style={{ width: `${Math.max(2, progressPct)}%` }}
            />
            {/* NOW Vertical Marker */}
            <div
              className="absolute top-0 bottom-0 flex flex-col items-center"
              style={{ left: `${Math.min(96, Math.max(4, progressPct))}%` }}
            >
              <span className="rounded bg-[#EF4444] px-1 py-0.5 font-mono-tech text-[9px] font-bold text-white leading-none">
                NOW
              </span>
              <div className="w-0.5 flex-1 bg-[#EF4444]" />
            </div>
          </div>

          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px]">
            <div className="flex items-center gap-1.5 font-mono-tech text-[#94A3B8]">
              <MapPin className="h-3.5 w-3.5 text-[#00C8F5]" />
              <span>Origin</span>
            </div>
            {(navigation?.waypoints ?? []).map((wp) => (
              <div
                key={wp.poi_id}
                className="flex items-center gap-1.5 rounded border border-[#C6F64E]/35 bg-[#C6F64E]/10 px-2 py-0.5 font-mono-tech text-[10px] text-[#C6F64E]"
              >
                <span>{wp.name}</span>
                <span>({formatTimestamp(wp.eta)})</span>
              </div>
            ))}
            {hazards.slice(0, 3).map((hz) => (
              <div
                key={hz.hazard_id}
                className="flex items-center gap-1 rounded border border-[#F59E0B]/35 bg-[#F59E0B]/10 px-2 py-0.5 font-mono-tech text-[10px] text-[#F59E0B]"
              >
                <ShieldAlert className="h-3 w-3" />
                {hz.kind.toUpperCase()} (Sev {hz.severity})
              </div>
            ))}
            <div className="flex items-center gap-1.5 font-mono-tech text-[#94A3B8]">
              <Navigation className="h-3.5 w-3.5 text-[#C6F64E]" />
              <span>Delivery Deadline: {formatTimestamp(profile.delivery_deadline)}</span>
            </div>
          </div>
        </div>
      </section>

      {/* Mobile-first Driver Bottom Navigation Bar */}
      <nav className="fixed bottom-0 left-0 right-0 z-30 flex items-center justify-around border-t border-[#202C39] bg-[#0B111B]/95 py-2 md:hidden">
        {(
          [
            { id: 'nav', label: 'Map', icon: Compass },
            { id: 'trip', label: 'Trip', icon: RouteIcon },
            { id: 'truck', label: 'Truck', icon: Truck },
          ] as const
        ).map((tab) => {
          const Icon = tab.icon;
          const active = mobileTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => setMobileTab(tab.id)}
              className={cn(
                'flex flex-col items-center gap-0.5 px-4 py-1 text-[11px]',
                active ? 'text-[#00C8F5] font-semibold' : 'text-[#94A3B8]'
              )}
            >
              <Icon className="h-5 w-5" />
              <span>{tab.label}</span>
            </button>
          );
        })}
        <button
          type="button"
          onClick={() => setSosOpen(true)}
          className="flex flex-col items-center gap-0.5 px-4 py-1 text-[11px] font-semibold text-[#EF4444]"
        >
          <PhoneCall className="h-5 w-5" />
          <span>SOS</span>
        </button>
      </nav>

      {/* Emergency Assistance Modal */}
      {sosOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
          <form
            onSubmit={handleEmergencySubmit}
            className="w-full max-w-md rounded-[10px] border border-[#EF4444]/40 bg-[#111923] p-5 shadow-2xl"
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-[#EF4444]">
                <AlertOctagon className="h-5 w-5" />
                <h3 className="font-display text-base font-bold">Emergency Breakdown / Hazard Report</h3>
              </div>
              <button
                type="button"
                onClick={() => setSosOpen(false)}
                className="text-[#64748B] hover:text-[#F1F5F9]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <p className="mt-1.5 text-xs text-[#94A3B8]">
              Shares your latest location with dispatch.
            </p>
            <textarea
              required
              rows={3}
              value={sosText}
              onChange={(e) => setSosText(e.target.value)}
              placeholder="Describe issue (English or Tamil), e.g., Engine won't restart on highway shoulder..."
              className="mt-3 w-full rounded-lg border border-[#202C39] bg-[#0B111B] p-2.5 text-xs text-[#F1F5F9] placeholder:text-[#64748B] focus:border-[#EF4444] focus:outline-none"
            />
            <label className="mt-2.5 flex items-center gap-2 text-xs text-[#F1F5F9]">
              <input
                type="checkbox"
                checked={sosImmobilized}
                onChange={(e) => setSosImmobilized(e.target.checked)}
                className="accent-[#EF4444]"
              />
              Vehicle is immobilized / unsafe shoulder
            </label>
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setSosOpen(false)}
                className="rounded-lg border border-[#202C39] bg-[#16212D] px-3 py-1.5 text-xs text-[#94A3B8]"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={sosSending}
                className="rounded-lg bg-[#EF4444] px-4 py-1.5 text-xs font-semibold text-white hover:bg-[#EF4444]/90 disabled:opacity-50"
              >
                {sosSending ? 'Sending...' : 'Send Emergency Report'}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
