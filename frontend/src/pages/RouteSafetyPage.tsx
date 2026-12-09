import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Clock, ParkingSquare, ShieldAlert, ShieldCheck } from 'lucide-react';
import { api } from '@/lib/api';
import { cn, formatTimestamp } from '@/lib/utils';
import { useAuthStore } from '@/store/authStore';
import { FleetMap } from '@/components/shared/FleetMap';
import { EmptyState, ErrorState, LoadingSkeleton } from '@/components/shared/States';
import type { HazardKind, SafetyHazard } from '@/types/haulowl';

const HAZARD_ACTION: Record<HazardKind, string> = {
  theft: 'Relocate planned overnight stop to staffed, well-lit verified truck parking ahead.',
  blackspot: 'Reduce speed ahead of blackspot corridor; maintain safe following distance.',
  crash: 'Expect lane blockage and emergency response units; evaluate detour if delay > SLA slack.',
  traffic: 'Monitor projected delay against delivery deadline slack (Agent 9 -> Agent 2 bridge).',
  closure: 'Halt corridor entry or route via Valhalla truck-legal detour with dispatcher review.',
};

export function RouteSafetyPage() {
  const { role, vehicleId } = useAuthStore();
  const [kindFilter, setKindFilter] = useState<HazardKind | 'ALL'>('ALL');
  const [selectedHazard, setSelectedHazard] = useState<SafetyHazard | null>(null);

  const resourcesQuery = useQuery({
    queryKey: ['dispatcher-resources'],
    queryFn: api.getResources,
    enabled: role === 'dispatcher',
    refetchInterval: 15000,
  });

  const driverQuery = useQuery({
    queryKey: ['driver-overview', vehicleId],
    queryFn: () => api.getDriverOverview(vehicleId!),
    enabled: role === 'driver' && Boolean(vehicleId),
    refetchInterval: 15000,
  });

  const vehiclesQuery = useQuery({
    queryKey: ['vehicles'],
    queryFn: api.getVehicles,
    enabled: role === 'dispatcher',
  });

  const hazards =
    role === 'driver'
      ? driverQuery.data?.hazards ?? []
      : resourcesQuery.data?.hazards ?? [];
  const pois =
    role === 'driver'
      ? driverQuery.data?.pois ?? []
      : resourcesQuery.data?.pois ?? [];
  const safeParking = useMemo(
    () => pois.filter((p) => p.kind === 'parking' && p.verified && p.staffed),
    [pois]
  );

  const filteredHazards = useMemo(
    () => hazards.filter((h) => kindFilter === 'ALL' || h.kind === kindFilter),
    [hazards, kindFilter]
  );

  const isLoading = role === 'driver' ? driverQuery.isLoading : resourcesQuery.isLoading;
  const error = role === 'driver' ? driverQuery.error : resourcesQuery.error;

  if (isLoading) return <LoadingSkeleton rows={5} />;
  if (error) {
    return (
      <ErrorState
        title="Unable to load Route Safety Intelligence"
        error={error}
        onRetry={() => (role === 'driver' ? driverQuery.refetch() : resourcesQuery.refetch())}
      />
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="font-display text-xl font-bold text-[#F1F5F9]">
            Route Safety Intelligence (Agent 9)
          </h1>
          <p className="text-xs text-[#94A3B8]">
            Corridor cargo-theft hotspots, crash blackspots, road closures, and verified safe parking locations.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {(['ALL', 'theft', 'blackspot', 'crash', 'traffic', 'closure'] as const).map((k) => (
            <button
              key={k}
              type="button"
              onClick={() => setKindFilter(k)}
              className={cn(
                'rounded-lg border px-2.5 py-1 font-mono-tech text-[11px] uppercase transition',
                kindFilter === k
                  ? 'border-[#3975FF] bg-[#3975FF]/15 text-[#F1F5F9]'
                  : 'border-[#202C39] bg-[#111923] text-[#94A3B8] hover:text-[#F1F5F9]'
              )}
            >
              {k}
            </button>
          ))}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* Map */}
        <div className="lg:col-span-8 min-h-[480px]">
          <FleetMap
            vehicles={
              role === 'driver' && driverQuery.data
                ? [driverQuery.data]
                : vehiclesQuery.data ?? []
            }
            hazards={filteredHazards}
            pois={safeParking}
            onSelectHazard={setSelectedHazard}
            className="h-full min-h-[480px]"
          />
        </div>

        {/* Right Hazard Inspector & Verified Safe Parking */}
        <div className="lg:col-span-4 flex flex-col gap-3">
          {selectedHazard ? (
            <div className="rounded-[10px] border border-[#EF4444]/40 bg-[#111923] p-4 space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="font-mono-tech text-xs font-bold uppercase text-[#EF4444]">
                  {selectedHazard.kind} HAZARD
                </span>
                <span className="rounded bg-[#EF4444]/15 px-2 py-0.5 font-mono-tech text-[10px] text-[#EF4444]">
                  Severity {selectedHazard.severity}/5
                </span>
              </div>
              <p className="font-mono-tech text-xs text-[#F1F5F9]">{selectedHazard.hazard_id}</p>
              <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-2.5 font-mono-tech text-[11px] text-[#94A3B8] space-y-1">
                <p>
                  Pattern:{' '}
                  <span className="text-[#F1F5F9]">
                    {selectedHazard.kind === 'blackspot'
                      ? 'Historical Crash Pattern'
                      : 'Live Reported Safety Feed'}
                  </span>
                </p>
                <p>Observed: {formatTimestamp(selectedHazard.observed_at)}</p>
                <p>Expires: {formatTimestamp(selectedHazard.expires_at)}</p>
                {selectedHazard.delay_minutes > 0 && (
                  <p className="text-[#F59E0B]">Projected Delay: +{selectedHazard.delay_minutes} min</p>
                )}
              </div>
              <div className="rounded-lg border border-[#00C8F5]/30 bg-[#00C8F5]/8 p-2.5 text-xs text-[#F1F5F9]">
                <p className="font-mono-tech text-[10px] uppercase text-[#00C8F5]">
                  Recommended Preventive Action
                </p>
                <p className="mt-1">{HAZARD_ACTION[selectedHazard.kind]}</p>
              </div>
            </div>
          ) : (
            <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4 text-xs text-[#94A3B8]">
              Select any hazard marker on the map or list below to inspect source, severity, and preventive guidance.
            </div>
          )}

          {/* Active Hazards List */}
          <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4 flex-1">
            <h2 className="mb-2.5 font-display text-sm font-semibold text-[#F1F5F9]">
              Active Corridor Hazards ({filteredHazards.length})
            </h2>
            {filteredHazards.length === 0 ? (
              <EmptyState
                title="No active hazards"
                description="Safety feed has no unexpired hazards matching this filter."
                className="py-6"
              />
            ) : (
              <div className="space-y-2 max-h-60 overflow-y-auto">
                {filteredHazards.map((h) => (
                  <button
                    key={h.hazard_id}
                    type="button"
                    onClick={() => setSelectedHazard(h)}
                    className={cn(
                      'w-full rounded-lg border p-2.5 text-left text-xs transition',
                      selectedHazard?.hazard_id === h.hazard_id
                        ? 'border-[#EF4444] bg-[#EF4444]/10'
                        : 'border-[#202C39] bg-[#0B111B] hover:border-[#F59E0B]/50'
                    )}
                  >
                    <div className="flex items-center justify-between">
                      <span className="flex items-center gap-1.5 font-mono-tech font-semibold uppercase text-[#F59E0B]">
                        <ShieldAlert className="h-3.5 w-3.5" />
                        {h.kind}
                      </span>
                      <span className="font-mono-tech text-[10px] text-[#94A3B8]">
                        Sev {h.severity}/5
                      </span>
                    </div>
                    <p className="mt-1 font-mono-tech text-[10px] text-[#64748B]">
                      {h.hazard_id} · <Clock className="inline h-2.5 w-2.5" />{' '}
                      {formatTimestamp(h.observed_at)}
                    </p>
                  </button>
                ))}
              </div>
            )}

            {/* Safe Rest Locations */}
            <h3 className="mt-4 mb-2 font-display text-xs font-semibold uppercase tracking-wider text-[#22C55E]">
              Verified Staffed Safe Parking ({safeParking.length})
            </h3>
            <div className="space-y-1.5">
              {safeParking.map((p) => (
                <div
                  key={p.poi_id}
                  className="flex items-center justify-between rounded-lg border border-[#22C55E]/30 bg-[#0B111B] px-2.5 py-2 text-xs"
                >
                  <span className="flex items-center gap-1.5 text-[#F1F5F9]">
                    <ParkingSquare className="h-3.5 w-3.5 text-[#22C55E]" />
                    {p.name}
                  </span>
                  <span className="flex items-center gap-1 font-mono-tech text-[10px] text-[#22C55E]">
                    <ShieldCheck className="h-3 w-3" /> {p.kind === 'parking' ? `${p.spaces} bays` : ''}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
