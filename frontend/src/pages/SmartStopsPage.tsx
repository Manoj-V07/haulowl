import { useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  BatteryCharging,
  Check,
  Fuel,
  ParkingSquare,
  Send,
  ShieldCheck,
  Sparkles,
  Utensils,
  Volume2,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { api } from '@/lib/api';
import { cn, formatRelativeTime } from '@/lib/utils';
import { useAuthStore } from '@/store/authStore';
import { FleetMap } from '@/components/shared/FleetMap';
import { EmptyState, ErrorState, LoadingSkeleton } from '@/components/shared/States';

export function SmartStopsPage() {
  const { role, vehicleId: authVehicleId, preferredLanguage } = useAuthStore();
  const queryClient = useQueryClient();

  const [selectedVehicle, setSelectedVehicle] = useState(authVehicleId || '');
  const [queryText, setQueryText] = useState('');
  const [lang, setLang] = useState<'ta' | 'en'>(preferredLanguage);
  const [submitting, setSubmitting] = useState(false);

  const vehiclesQuery = useQuery({
    queryKey: ['vehicles'],
    queryFn: api.getVehicles,
    enabled: role === 'dispatcher',
  });

  useEffect(() => {
    if (role === 'driver' && authVehicleId) {
      setSelectedVehicle(authVehicleId);
    } else if (role === 'dispatcher' && !selectedVehicle && vehiclesQuery.data?.length) {
      setSelectedVehicle(vehiclesQuery.data[0].profile.vehicle_id);
    }
  }, [role, authVehicleId, selectedVehicle, vehiclesQuery.data]);

  const activeVid = role === 'driver' ? authVehicleId || '' : selectedVehicle;

  const driverQuery = useQuery({
    queryKey: ['driver-overview', activeVid],
    queryFn: () => api.getDriverOverview(activeVid),
    enabled: role === 'driver' && Boolean(activeVid),
    refetchInterval: 8000,
  });

  const dispatcherVehicleQuery = useQuery({
    queryKey: ['vehicle-detail', activeVid],
    queryFn: () => api.getVehicle(activeVid),
    enabled: role === 'dispatcher' && Boolean(activeVid),
    refetchInterval: 8000,
  });

  const resourcesQuery = useQuery({
    queryKey: ['dispatcher-resources'],
    queryFn: api.getResources,
    enabled: role === 'dispatcher',
  });

  const vehicleData = role === 'driver' ? driverQuery.data : dispatcherVehicleQuery.data;
  const pois =
    role === 'driver'
      ? driverQuery.data?.pois ?? []
      : resourcesQuery.data?.pois ?? [];

  const stopCard = vehicleData?.stop_card ?? null;

  const handleRequestStop = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!queryText.trim() || !activeVid) return;
    setSubmitting(true);
    try {
      await api.requestDriverStopsText(activeVid, queryText.trim(), lang);
      toast.success('Agents 6 & 7 generated a coordinated stop recommendation');
      setQueryText('');
      queryClient.invalidateQueries({ queryKey: ['driver-overview', activeVid] });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Stop request failed');
    } finally {
      setSubmitting(false);
    }
  };

  const handleConfirmStop = async (accepted: boolean) => {
    if (!stopCard || !activeVid) return;
    try {
      await api.confirmDriverStop(activeVid, stopCard.proposal_id, accepted);
      toast.success(accepted ? 'Stop waypoints handed off to Agent 8 (Route Guidance)' : 'Proposal declined');
      queryClient.invalidateQueries({ queryKey: ['driver-overview', activeVid] });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Confirmation failed');
    }
  };

  const playExplanation = async () => {
    if (!stopCard || !activeVid) return;
    try {
      const url = await api.fetchSpeechBlob(
        `/driver/${encodeURIComponent(activeVid)}/stops/${encodeURIComponent(stopCard.proposal_id)}/speech`
      );
      await new Audio(url).play();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Speech synthesis unavailable');
    }
  };

  const isLoading = role === 'driver' ? driverQuery.isLoading : dispatcherVehicleQuery.isLoading;
  const error = role === 'driver' ? driverQuery.error : dispatcherVehicleQuery.error;

  const stopPoiPreview = useMemo(() => {
    if (!stopCard) return pois;
    return pois;
  }, [stopCard, pois]);

  if (!activeVid) {
    return (
      <EmptyState
        title="No vehicle selected"
        description="Assign a vehicle and route to run Agent 6 + Agent 7 collaborative stop optimization."
      />
    );
  }
  if (isLoading) return <LoadingSkeleton rows={5} />;
  if (error || !vehicleData) {
    return (
      <ErrorState
        title="Unable to load Smart Stop Intelligence"
        error={error}
        onRetry={() => (role === 'driver' ? driverQuery.refetch() : dispatcherVehicleQuery.refetch())}
      />
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="font-display text-xl font-bold text-[#F1F5F9]">
            Smart Stop Intelligence (Agents 6 + 7)
          </h1>
          <p className="text-xs text-[#94A3B8]">
            Unified powertrain reachability, corridor dining review analysis, verified truck parking, and split-stop decoupling.
          </p>
        </div>

        {role === 'dispatcher' && vehiclesQuery.data && (
          <select
            value={activeVid}
            onChange={(e) => setSelectedVehicle(e.target.value)}
            className="rounded-lg border border-[#202C39] bg-[#111923] px-3 py-1.5 font-mono-tech text-xs text-[#F1F5F9]"
          >
            {vehiclesQuery.data.map((v) => (
              <option key={v.profile.vehicle_id} value={v.profile.vehicle_id}>
                {v.profile.vehicle_id} · {v.profile.powertrain}
              </option>
            ))}
          </select>
        )}
      </div>

      {/* Driver Request Form (active for driver role) */}
      {role === 'driver' && (
        <form
          onSubmit={handleRequestStop}
          className="flex flex-wrap items-center gap-2 rounded-[10px] border border-[#202C39] bg-[#111923] p-3"
        >
          <select
            value={lang}
            onChange={(e) => setLang(e.target.value as 'ta' | 'en')}
            className="rounded-lg border border-[#202C39] bg-[#0B111B] px-2.5 py-2 font-mono-tech text-xs text-[#F1F5F9]"
          >
            <option value="ta">Tamil (ta)</option>
            <option value="en">English (en)</option>
          </select>
          <input
            type="text"
            value={queryText}
            onChange={(e) => setQueryText(e.target.value)}
            placeholder={
              lang === 'ta'
                ? 'எ.கா: டீசல் போட்டுட்டு சைவ சாப்பாடு வேண்டும்'
                : 'e.g. Need diesel and vegetarian lunch with safe truck parking'
            }
            className="flex-1 min-w-[240px] rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 text-xs text-[#F1F5F9] placeholder:text-[#64748B] focus:border-[#00C8F5] focus:outline-none"
          />
          <button
            type="submit"
            disabled={submitting}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#C6F64E] px-4 py-2 text-xs font-semibold text-[#080D14] hover:bg-[#C6F64E]/90 disabled:opacity-50"
          >
            <Send className="h-3.5 w-3.5" />
            {submitting ? 'Co-Optimizing...' : 'Find Smart Stop'}
          </button>
        </form>
      )}

      {/* Split-Screen Layout: Route Map + Ranked Candidates & Recommendation Detail */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* Left: Interactive Route Map */}
        <div className="lg:col-span-6 min-h-[460px]">
          <FleetMap
            vehicles={[vehicleData]}
            selectedVehicleId={activeVid}
            highlightedRoute={vehicleData.route?.polyline}
            pois={stopPoiPreview}
            className="h-full min-h-[460px]"
          />
        </div>

        {/* Right: Coordinated Stop Recommendation + Energy Candidates */}
        <div className="lg:col-span-6 flex flex-col gap-3">
          {stopCard ? (
            <>
              {/* Coordinated Stop Card */}
              <div className="rounded-[10px] border border-[#C6F64E]/45 bg-[#111923] p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Sparkles className="h-4 w-4 text-[#C6F64E]" />
                    <span className="font-display text-sm font-bold text-[#F1F5F9]">
                      Coordinated Plan: {stopCard.plan.kind.toUpperCase()}
                    </span>
                    <span className="rounded bg-[#00C8F5]/15 px-2 py-0.5 font-mono-tech text-[10px] text-[#00C8F5] uppercase">
                      {stopCard.status}
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="font-mono-tech text-[10px] text-[#94A3B8]">
                      Safe Reach: {stopCard.safe_reach_km.toFixed(1)} km
                    </span>
                    {role === 'driver' && (
                      <button
                        type="button"
                        onClick={playExplanation}
                        className="rounded-lg border border-[#202C39] bg-[#0B111B] p-1.5 text-[#00C8F5] hover:border-[#00C8F5]"
                        title="Listen in Tamil / English"
                      >
                        <Volume2 className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                </div>

                {/* Transparent Agent 7 Rationale */}
                <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-3 text-xs leading-relaxed text-[#F1F5F9]">
                  {stopCard.explanation}
                </div>

                {/* Waypoints in Coordinated Plan */}
                <div className="space-y-1.5">
                  {stopCard.plan.waypoints.map((wp, idx) => (
                    <div
                      key={`${wp.poi_id}-${idx}`}
                      className="flex items-center justify-between rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 text-xs"
                    >
                      <div className="flex items-center gap-2">
                        <span className="flex h-5 w-5 items-center justify-center rounded-full bg-[#C6F64E]/15 font-mono-tech text-[10px] font-bold text-[#C6F64E]">
                          {idx + 1}
                        </span>
                        <div>
                          <p className="font-medium text-[#F1F5F9]">{wp.name}</p>
                          <p className="font-mono-tech text-[10px] uppercase text-[#00C8F5]">
                            {wp.action} · {wp.stay_minutes} min stay
                          </p>
                        </div>
                      </div>
                      <span className="font-mono-tech text-[11px] text-[#94A3B8]">
                        ETA {formatRelativeTime(wp.eta)}
                      </span>
                    </div>
                  ))}
                </div>

                {/* Facility & Review Signals */}
                <div className="flex flex-wrap gap-2 text-[11px]">
                  <span
                    className={cn(
                      'inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono-tech',
                      stopCard.plan.verified_parking
                        ? 'border-[#22C55E]/35 bg-[#22C55E]/10 text-[#22C55E]'
                        : 'border-[#F59E0B]/35 bg-[#F59E0B]/10 text-[#F59E0B]'
                    )}
                  >
                    <ParkingSquare className="h-3 w-3" />
                    {stopCard.plan.verified_parking ? 'Verified Truck Parking' : 'Unverified Parking'}
                  </span>
                  {stopCard.plan.parking_staffed && (
                    <span className="inline-flex items-center gap-1 rounded border border-[#22C55E]/35 bg-[#22C55E]/10 px-2 py-0.5 font-mono-tech text-[#22C55E]">
                      <ShieldCheck className="h-3 w-3" /> Staffed
                    </span>
                  )}
                  {stopCard.plan.avoided_unverified_parking && (
                    <span className="inline-flex items-center gap-1 rounded border border-[#A78BFA]/35 bg-[#A78BFA]/10 px-2 py-0.5 font-mono-tech text-[#A78BFA]">
                      Avoided Unverified Lot
                    </span>
                  )}
                  {Object.entries(stopCard.plan.avoided_complaints).map(([k, score]) => (
                    <span
                      key={k}
                      className="inline-flex items-center gap-1 rounded border border-[#EF4444]/35 bg-[#EF4444]/10 px-2 py-0.5 font-mono-tech text-[#EF4444]"
                    >
                      <AlertTriangle className="h-3 w-3" /> Avoided {k} ({score.toFixed(1)})
                    </span>
                  ))}
                </div>

                {role === 'driver' && stopCard.status === 'awaiting_confirmation' && (
                  <div className="flex items-center justify-end gap-2 border-t border-[#202C39] pt-3">
                    <button
                      type="button"
                      onClick={() => handleConfirmStop(false)}
                      className="inline-flex items-center gap-1 rounded-lg border border-[#202C39] bg-[#16212D] px-3 py-1.5 text-xs text-[#94A3B8] hover:text-[#F1F5F9]"
                    >
                      <X className="h-3.5 w-3.5" /> Decline
                    </button>
                    <button
                      type="button"
                      onClick={() => handleConfirmStop(true)}
                      className="inline-flex items-center gap-1 rounded-lg bg-[#C6F64E] px-4 py-1.5 text-xs font-semibold text-[#080D14]"
                    >
                      <Check className="h-3.5 w-3.5" /> Confirm &amp; Route
                    </button>
                  </div>
                )}
              </div>

              {/* Ranked Reachable Energy Candidates */}
              <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
                <h3 className="mb-2.5 font-display text-sm font-semibold text-[#F1F5F9]">
                  Reachable Energy Stations ({stopCard.candidates.length})
                </h3>
                <div className="space-y-2 max-h-56 overflow-y-auto">
                  {stopCard.candidates.map((c) => (
                    <div
                      key={c.station.poi_id}
                      className="flex items-center justify-between rounded-lg border border-[#202C39] bg-[#0B111B] p-2.5 text-xs"
                    >
                      <div className="flex items-center gap-2.5">
                        {c.charge_kw ? (
                          <BatteryCharging className="h-4 w-4 text-[#C6F64E]" />
                        ) : (
                          <Fuel className="h-4 w-4 text-[#00C8F5]" />
                        )}
                        <div>
                          <p className="font-medium text-[#F1F5F9]">{c.station.name}</p>
                          <p className="font-mono-tech text-[10px] text-[#64748B]">
                            {c.travel_km.toFixed(1)} km ahead · Detour +{c.detour_km.toFixed(1)} km (
                            {c.detour_minutes.toFixed(0)}m)
                          </p>
                        </div>
                      </div>
                      <div className="text-right font-mono-tech text-[11px]">
                        <p className="text-[#C6F64E]">
                          {c.remaining_range_km.toFixed(1)} km margin
                        </p>
                        <p className="text-[10px] text-[#94A3B8]">
                          {c.charge_kw
                            ? `${c.charge_kw} kW`
                            : c.station.diesel_lpm
                            ? `${c.station.diesel_lpm} L/min`
                            : 'Energy'}
                        </p>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </>
          ) : (
            <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4 space-y-3">
              <EmptyState
                title="No active stop proposal for this vehicle"
                description={
                  role === 'driver'
                    ? 'Submit a Tamil or English stop request above (or trigger a low-range telemetry reading) to generate a combined/split stop card.'
                    : 'No driver stop proposal has been requested yet for this vehicle. Corridor POIs are shown below.'
                }
                className="py-6"
              />
              <div>
                <h3 className="mb-2 font-display text-xs font-semibold uppercase tracking-wider text-[#94A3B8]">
                  Corridor Inventory POIs ({pois.length})
                </h3>
                <div className="space-y-1.5 max-h-56 overflow-y-auto">
                  {pois.map((poi) => (
                    <div
                      key={poi.poi_id}
                      className="flex items-center justify-between rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 text-xs"
                    >
                      <div className="flex items-center gap-2">
                        {poi.kind === 'energy' ? (
                          <Fuel className="h-3.5 w-3.5 text-[#00C8F5]" />
                        ) : poi.kind === 'parking' ? (
                          <ParkingSquare className="h-3.5 w-3.5 text-[#22C55E]" />
                        ) : (
                          <Utensils className="h-3.5 w-3.5 text-[#3975FF]" />
                        )}
                        <span className="font-medium text-[#F1F5F9]">{poi.name}</span>
                      </div>
                      <span className="font-mono-tech text-[10px] uppercase text-[#64748B]">
                        {poi.kind}
                        {poi.kind === 'parking' && (poi.verified ? ' · VERIFIED' : ' · UNVERIFIED')}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
