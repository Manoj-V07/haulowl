import { useMemo } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  BatteryCharging,
  Cpu,
  Fuel,
  Gauge,
  Lock,
  ShieldCheck,
  Thermometer,
  Wrench,
} from 'lucide-react';
import {
  Area,
  AreaChart,
  CartesianGrid,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { api } from '@/lib/api';
import {
  domainLabel,
  formatRelativeTime,
  formatTimestamp,
  powertrainLabel,
} from '@/lib/utils';
import { useAuthStore } from '@/store/authStore';
import { TruckBlueprint } from '@/components/shared/TruckBlueprint';
import {
  FreshnessBadge,
  IncidentStatusBadge,
  SeverityBadge,
  SimulatedBadge,
} from '@/components/shared/StatusBadges';
import { EmptyState, ErrorState, LoadingSkeleton } from '@/components/shared/States';

export function VehicleDigitalTwinPage() {
  const { vehicleId } = useParams();
  const navigate = useNavigate();
  const { role, vehicleId: authVehicleId } = useAuthStore();

  const targetVehicleId = role === 'driver' ? authVehicleId || vehicleId : vehicleId;

  const vehicleQuery = useQuery({
    queryKey: ['vehicle-detail', targetVehicleId, role],
    queryFn: () =>
      role === 'driver'
        ? api.getDriverOverview(targetVehicleId!)
        : api.getVehicle(targetVehicleId!),
    enabled: Boolean(targetVehicleId),
    refetchInterval: 8000,
  });

  const data = vehicleQuery.data;

  const tempChartData = useMemo(() => {
    if (!data?.temperature_history) return [];
    return data.temperature_history.map((pt) => ({
      time: new Date(pt.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
      temp_c: pt.temp_c,
    }));
  }, [data?.temperature_history]);

  if (vehicleQuery.isLoading) return <LoadingSkeleton rows={6} />;
  if (vehicleQuery.error || !data) {
    return (
      <ErrorState
        title="Unable to load Vehicle Digital Twin"
        error={vehicleQuery.error}
        onRetry={() => vehicleQuery.refetch()}
      />
    );
  }

  const { profile, policy, telemetry, open_incidents, incident_history } = data;
  const isBEV = profile.powertrain === 'BEV';
  const isReefer = policy.requires_cargo_ttb_check;
  const readings = telemetry?.readings ?? {};

  const dtcCodes = (readings.engine_dtc_codes?.value as string[] | undefined) ?? [];
  const bmsCodes = (readings.bms_fault_codes?.value as string[] | undefined) ?? [];
  const reeferCodes = (readings.reefer_fault_codes?.value as string[] | undefined) ?? [];
  const bodyCodes = (readings.body_fault_codes?.value as string[] | undefined) ?? [];
  const allAnomalies = [...dtcCodes, ...bmsCodes, ...reeferCodes, ...bodyCodes];

  const hasMech = open_incidents.some((i) => i.incident_domain === 'MECHANICAL_BREAKDOWN');
  const hasThermal = open_incidents.some((i) => i.incident_domain === 'CARGO_THERMAL_FAULT');
  const hasEnergy = open_incidents.some((i) => i.incident_domain === 'ENERGY_RANGE_RISK');
  const hasTamper = open_incidents.some((i) => i.incident_domain === 'SECURITY_TAMPER');

  return (
    <div className="space-y-4">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          {role === 'dispatcher' && (
            <button
              type="button"
              onClick={() => navigate('/vehicles')}
              className="rounded-lg border border-[#202C39] bg-[#111923] p-2 text-[#94A3B8] hover:text-[#F1F5F9]"
            >
              <ArrowLeft className="h-4 w-4" />
            </button>
          )}
          <div>
            <div className="flex items-center gap-2">
              <h1 className="font-display text-xl font-bold text-[#F1F5F9]">
                {profile.vehicle_id}
              </h1>
              {data.simulated && <SimulatedBadge />}
              <FreshnessBadge observedAt={telemetry?.last_tick} />
            </div>
            <p className="text-xs text-[#94A3B8]">
              Profile {profile.profile_id} · {profile.body_type.replace('_', ' ')} ·{' '}
              {powertrainLabel(profile.powertrain)} · {profile.cargo.category.replace('_', ' ')}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <Link
            to={`/driver/${encodeURIComponent(profile.vehicle_id)}`}
            className="rounded-lg border border-[#202C39] bg-[#111923] px-3 py-1.5 text-xs font-medium text-[#00C8F5] hover:border-[#00C8F5]/50"
          >
            Driver Command View
          </Link>
        </div>
      </div>

      {/* Top Grid: Digital Blueprint + Profile-Specific Sensor Telemetry */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* Left: Interactive Truck Blueprint & Policy Matrix */}
        <div className="lg:col-span-5 rounded-[10px] border border-[#202C39] bg-[#111923] p-4 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
              Truck Diagnostic Blueprint
            </h2>
            <span
              className={`rounded px-2 py-0.5 font-mono-tech text-[10px] font-semibold ${
                open_incidents.length > 0
                  ? 'bg-[#EF4444]/15 text-[#EF4444]'
                  : 'bg-[#22C55E]/15 text-[#22C55E]'
              }`}
            >
              {open_incidents.length > 0 ? `${open_incidents.length} ACTIVE FAULT(S)` : 'HEALTH NOMINAL'}
            </span>
          </div>

          <TruckBlueprint
            bodyType={profile.body_type}
            powertrain={profile.powertrain}
            hasMechanicalFault={hasMech}
            hasThermalFault={hasThermal}
            hasEnergyRisk={hasEnergy}
            hasTamperAlarm={hasTamper}
          />

          {/* Dimensions & Policy Constraints */}
          <div className="grid grid-cols-2 gap-2 rounded-lg border border-[#202C39] bg-[#0B111B] p-3 font-mono-tech text-xs">
            <div>
              <p className="text-[10px] text-[#64748B]">DIMENSIONS (H×W×L)</p>
              <p className="text-[#F1F5F9]">
                {profile.dimensions_weight.height_m}m × {profile.dimensions_weight.width_m}m ×{' '}
                {profile.dimensions_weight.length_m}m
              </p>
            </div>
            <div>
              <p className="text-[10px] text-[#64748B]">LOADED GVW / AXLES</p>
              <p className="text-[#F1F5F9]">
                {(profile.dimensions_weight.loaded_gvw_kg / 1000).toFixed(1)}t ·{' '}
                {profile.dimensions_weight.axle_count} axles
              </p>
            </div>
            <div>
              <p className="text-[10px] text-[#64748B]">ACTIVE RISK EVALUATORS</p>
              <p className="text-[#A78BFA] text-[11px]">
                {policy.active_risk_evaluators.join(', ')}
              </p>
            </div>
            <div>
              <p className="text-[10px] text-[#64748B]">RECOVERY REQUIREMENTS</p>
              <p className="text-[#00C8F5] text-[11px]">
                {policy.requires_ev_flatbed_towing ? 'EV Flatbed Required' : 'Standard Heavy Tow'}
              </p>
            </div>
          </div>
        </div>

        {/* Right: Applicable Telemetry Sensors (strictly filtered by truck configuration) */}
        <div className="lg:col-span-7 space-y-4">
          <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
            <h2 className="mb-3 font-display text-sm font-semibold text-[#F1F5F9]">
              Profile-Applicable Telemetry Streams
            </h2>

            <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 font-mono-tech">
              {/* GPS & Ignition (All Trucks) */}
              <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-3">
                <p className="flex items-center gap-1.5 text-[10px] text-[#64748B]">
                  <Gauge className="h-3.5 w-3.5 text-[#00C8F5]" />
                  SPEED / IGNITION
                </p>
                <p className="mt-1 text-base font-bold text-[#F1F5F9]">
                  {telemetry?.gps?.speed_kmh ?? 0} km/h
                </p>
                <p className="mt-0.5 text-[10px] text-[#94A3B8]">
                  Ignition:{' '}
                  {readings.ignition_on?.value === true
                    ? 'ON'
                    : readings.ignition_on?.value === false
                    ? 'OFF'
                    : 'Unknown'}
                </p>
              </div>

              {/* Powertrain-Specific Energy Sensor */}
              {isBEV ? (
                <>
                  <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-3">
                    <p className="flex items-center gap-1.5 text-[10px] text-[#64748B]">
                      <BatteryCharging className="h-3.5 w-3.5 text-[#C6F64E]" />
                      BATTERY SOC
                    </p>
                    <p className="mt-1 text-base font-bold text-[#C6F64E]">
                      {readings.battery_soc_pct?.value != null
                        ? `${readings.battery_soc_pct.value}%`
                        : '—'}
                    </p>
                    <p className="mt-0.5 text-[10px] text-[#94A3B8]">
                      Reserve ≥ {profile.safety_reserve.min_soc_reserve_pct ?? 0}%
                    </p>
                  </div>
                  <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-3">
                    <p className="flex items-center gap-1.5 text-[10px] text-[#64748B]">
                      <Cpu className="h-3.5 w-3.5 text-[#00C8F5]" />
                      CONNECTORS &amp; RANGE
                    </p>
                    <p className="mt-1 text-base font-bold text-[#F1F5F9]">
                      {readings.estimated_range_km?.value != null
                        ? `${readings.estimated_range_km.value} km`
                        : '—'}
                    </p>
                    <p className="mt-0.5 text-[10px] text-[#00C8F5]">
                      {profile.charger_connectors.join(' / ')}
                    </p>
                  </div>
                </>
              ) : (
                <>
                  <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-3">
                    <p className="flex items-center gap-1.5 text-[10px] text-[#64748B]">
                      <Fuel className="h-3.5 w-3.5 text-[#00C8F5]" />
                      DIESEL FUEL LEVEL
                    </p>
                    <p className="mt-1 text-base font-bold text-[#F1F5F9]">
                      {readings.fuel_level_liters?.value != null
                        ? `${readings.fuel_level_liters.value} L`
                        : '—'}
                    </p>
                    <p className="mt-0.5 text-[10px] text-[#94A3B8]">
                      Reserve ≥ {profile.safety_reserve.min_fuel_reserve_liters ?? 0} L
                    </p>
                  </div>
                  <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-3">
                    <p className="flex items-center gap-1.5 text-[10px] text-[#64748B]">
                      <Activity className="h-3.5 w-3.5 text-[#C6F64E]" />
                      EST. RANGE
                    </p>
                    <p className="mt-1 text-base font-bold text-[#C6F64E]">
                      {readings.estimated_range_km?.value != null
                        ? `${readings.estimated_range_km.value} km`
                        : '—'}
                    </p>
                    <p className="mt-0.5 text-[10px] text-[#94A3B8]">
                      Buffer ≥ {profile.safety_reserve.min_range_reserve_km} km
                    </p>
                  </div>
                </>
              )}

              {/* Refrigeration Sensor (ONLY shown for thermal-configured / reefer profiles) */}
              {isReefer && (
                <div className="rounded-lg border border-[#F59E0B]/30 bg-[#0B111B] p-3">
                  <p className="flex items-center gap-1.5 text-[10px] text-[#F59E0B]">
                    <Thermometer className="h-3.5 w-3.5" />
                    CARGO COMPARTMENT
                  </p>
                  <p className="mt-1 text-base font-bold text-[#F1F5F9]">
                    {readings.cargo_temp_c?.value != null
                      ? `${readings.cargo_temp_c.value}°C`
                      : 'Unavailable'}
                  </p>
                  <p className="mt-0.5 text-[10px] text-[#94A3B8]">
                    Bounds: {profile.cargo.min_temp_c ?? '—'}°C to {profile.cargo.max_temp_c}°C
                  </p>
                </div>
              )}

              {/* Door / Security Seal */}
              <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-3">
                <p className="flex items-center gap-1.5 text-[10px] text-[#64748B]">
                  <Lock className="h-3.5 w-3.5 text-[#A78BFA]" />
                  CARGO SECURITY
                </p>
                <p
                  className={`mt-1 text-sm font-bold ${
                    readings.door_tamper_alarm?.value ? 'text-[#EF4444]' : 'text-[#22C55E]'
                  }`}
                >
                  {readings.door_tamper_alarm?.value ? 'TAMPER ALARM' : 'SEAL INTACT'}
                </p>
                <p className="mt-0.5 text-[10px] text-[#94A3B8]">
                  {profile.cargo.high_value_theft_sensitive ? 'High-Value Watch' : 'Standard'}
                </p>
              </div>
            </div>

            {/* Active Fault Codes */}
            <div className="mt-3 rounded-lg border border-[#202C39] bg-[#0B111B] p-3">
              <p className="font-mono-tech text-[10px] uppercase text-[#64748B]">
                Active Diagnostic Codes (OBD-II / J1939 / BMS / Reefer)
              </p>
              {allAnomalies.length > 0 ? (
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {allAnomalies.map((code) => (
                    <span
                      key={code}
                      className="inline-flex items-center gap-1 rounded border border-[#EF4444]/40 bg-[#EF4444]/15 px-2 py-0.5 font-mono-tech text-xs font-semibold text-[#EF4444]"
                    >
                      <AlertTriangle className="h-3 w-3" />
                      {code}
                    </span>
                  ))}
                </div>
              ) : (
                <p className="mt-1 flex items-center gap-1.5 text-xs text-[#22C55E]">
                  <ShieldCheck className="h-3.5 w-3.5" />
                  No active fault codes reported.
                </p>
              )}
            </div>
          </div>

          {/* Thermal History Chart (Reefer / Thermal Profiles Only) */}
          {isReefer && (
            <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
              <div className="mb-2 flex items-center justify-between">
                <h3 className="font-display text-sm font-semibold text-[#F1F5F9]">
                  Cargo Compartment Thermal Trend (60m Window)
                </h3>
                <span className="font-mono-tech text-[11px] text-[#F59E0B]">
                  Upper Limit: {profile.cargo.max_temp_c}°C
                </span>
              </div>
              {tempChartData.length > 0 ? (
                <div className="h-44">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={tempChartData}>
                      <CartesianGrid stroke="#202C39" strokeDasharray="3 3" vertical={false} />
                      <XAxis dataKey="time" stroke="#64748B" fontSize={10} />
                      <YAxis stroke="#64748B" fontSize={10} unit="°C" />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: '#0B111B',
                          borderColor: '#202C39',
                          fontSize: '11px',
                        }}
                      />
                      {profile.cargo.max_temp_c != null && (
                        <ReferenceLine
                          y={profile.cargo.max_temp_c}
                          stroke="#EF4444"
                          strokeDasharray="4 4"
                          label={{ value: 'Limit', fill: '#EF4444', fontSize: 10 }}
                        />
                      )}
                      <Area
                        type="monotone"
                        dataKey="temp_c"
                        stroke="#00C8F5"
                        fill="#00C8F5"
                        fillOpacity={0.15}
                        strokeWidth={2}
                      />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              ) : (
                <EmptyState
                  title="No thermal history points"
                  description="Waiting for TimescaleDB / temperature readings."
                  className="py-5"
                />
              )}
            </div>
          )}
        </div>
      </div>

      {/* Concurrent Open Incidents & Recent History */}
      <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
            Vehicle Incident Dossiers (Independent by Domain)
          </h2>
          <span className="font-mono-tech text-[11px] text-[#64748B]">
            Composite Key: ({profile.vehicle_id}, domain)
          </span>
        </div>

        {(incident_history ?? open_incidents).length === 0 ? (
          <EmptyState
            title="Clean diagnostic record"
            description="No incidents recorded for this vehicle."
            className="py-6"
          />
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {(incident_history ?? open_incidents).map((inc) => {
              const matchedRisk = open_incidents.find((o) => o.incident_id === inc.incident_id)?.risk;
              return (
                <div
                  key={inc.incident_id}
                  className="flex flex-col justify-between rounded-lg border border-[#202C39] bg-[#0B111B] p-3"
                >
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono-tech text-xs font-semibold text-[#00C8F5]">
                        {inc.incident_id}
                      </span>
                      <div className="flex items-center gap-1.5">
                        {matchedRisk && <SeverityBadge tier={matchedRisk.urgency_tier} />}
                        <IncidentStatusBadge status={inc.status} />
                      </div>
                    </div>
                    <p className="mt-1 text-xs font-medium text-[#F1F5F9]">
                      {domainLabel(inc.incident_domain)}
                    </p>
                    <p className="mt-0.5 text-xs text-[#94A3B8]">{inc.summary}</p>
                  </div>
                  <div className="mt-2.5 flex items-center justify-between border-t border-[#202C39] pt-2 font-mono-tech text-[10px] text-[#64748B]">
                    <span>Opened {formatTimestamp(inc.opened_at)}</span>
                    {role === 'dispatcher' && (
                      <Link
                        to={`/incidents/${encodeURIComponent(inc.incident_id)}`}
                        className="inline-flex items-center gap-1 text-[#3975FF] hover:underline"
                      >
                        <Wrench className="h-3 w-3" /> Inspect Dossier
                      </Link>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
