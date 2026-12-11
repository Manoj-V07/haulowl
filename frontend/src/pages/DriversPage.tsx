import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Compass, Globe, Search, ShieldCheck, UserCheck } from 'lucide-react';
import { api } from '@/lib/api';
import { formatRelativeTime, formatTimestamp } from '@/lib/utils';
import { SimulatedBadge } from '@/components/shared/StatusBadges';
import { EmptyState, ErrorState, LoadingSkeleton } from '@/components/shared/States';

export function DriversPage() {
  const [search, setSearch] = useState('');

  const vehiclesQuery = useQuery({
    queryKey: ['vehicles'],
    queryFn: api.getVehicles,
    refetchInterval: 10000,
  });

  const driversQuery = useQuery({
    queryKey: ['driver-accounts'],
    queryFn: api.getDriverAccounts,
    refetchInterval: 5000,
  });

  if (vehiclesQuery.isLoading) return <LoadingSkeleton rows={5} />;
  if (vehiclesQuery.error) {
    return (
      <ErrorState
        title="Unable to load driver sessions"
        error={vehiclesQuery.error}
        onRetry={() => vehiclesQuery.refetch()}
      />
    );
  }

  const vehicles = (vehiclesQuery.data ?? []).filter((v) => {
    if (!search.trim()) return true;
    const q = search.trim().toLowerCase();
    return (
      v.profile.vehicle_id.toLowerCase().includes(q) ||
      v.profile.preferred_language.toLowerCase().includes(q)
    );
  });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="font-display text-xl font-bold text-[#F1F5F9]">
            Drivers
          </h1>
          <p className="text-xs text-[#94A3B8]">
            View registered drivers, trip offers, and upcoming rest breaks.
          </p>
        </div>

        <div className="relative w-72">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#64748B]" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter by driver, vehicle ID or language..."
            className="w-full rounded-lg border border-[#202C39] bg-[#111923] py-1.5 pl-8 pr-3 text-xs text-[#F1F5F9] placeholder:text-[#64748B]"
          />
        </div>
      </div>

      <section className="space-y-3">
        <h2 className="font-display text-lg font-bold text-[#F1F5F9]">Registered Drivers</h2>
        {driversQuery.isLoading && <LoadingSkeleton rows={2} />}
        {driversQuery.error && (
          <ErrorState title="Unable to load registered drivers" error={driversQuery.error} onRetry={() => driversQuery.refetch()} />
        )}
        {driversQuery.data?.length === 0 && <p className="text-sm text-[#94A3B8]">Drivers appear here after registering in the mobile app.</p>}
        {driversQuery.data?.filter((driver) =>
          [driver.name, driver.username, driver.vehicle_id, driver.offer?.vehicle_id].some((value) => value?.toLowerCase().includes(search.trim().toLowerCase()))
        ).map((driver) => (
          <article key={driver.username} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#202C39] bg-[#111923] p-4">
            <div>
              <h3 className="font-semibold text-[#F1F5F9]">{driver.name}</h3>
              <p className="text-xs text-[#94A3B8]">
                @{driver.username}
                {driver.vehicle_id ? ` · Truck ${driver.vehicle_id}` : ''}
                {driver.offer
                  ? ` · ${driver.offer.vehicle_id} · ${
                      driver.offer.status === 'PENDING'
                        ? 'Awaiting response'
                        : driver.offer.status === 'ACCEPTED'
                        ? 'Accepted'
                        : `Declined${driver.offer.decline_reason ? ` (${driver.offer.decline_reason})` : ''}`
                    }`
                  : ' · No trip offer'}
              </p>
            </div>
            {driver.offer?.status !== 'PENDING' && (
              <Link to={`/trips?driver=${encodeURIComponent(driver.username)}`} className="rounded-lg bg-[#C6F64E] px-3 py-2 text-xs font-semibold text-[#080D14]">
                Assign trip
              </Link>
            )}
          </article>
        ))}
      </section>

      <h2 className="font-display text-lg font-bold text-[#F1F5F9]">Driver activity by vehicle</h2>
      {vehicles.length === 0 ? (
        <EmptyState
          title="No active driver sessions"
          description="Assign a trip to see driver activity for a vehicle."
        />
      ) : (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
          {vehicles.map((v) => {
            return (
              <div
                key={v.profile.vehicle_id}
                className="flex flex-col justify-between rounded-[10px] border border-[#202C39] bg-[#111923] p-4 space-y-3"
              >
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <UserCheck className="h-4 w-4 text-[#00C8F5]" />
                      <span className="font-mono-tech text-sm font-bold text-[#F1F5F9]">
                        {v.profile.vehicle_id}
                      </span>
                      {v.simulated && <SimulatedBadge />}
                    </div>
                    <span className="inline-flex items-center gap-1 rounded border border-[#202C39] bg-[#0B111B] px-2 py-0.5 font-mono-tech text-[10px] text-[#94A3B8] uppercase">
                      <Globe className="h-3 w-3 text-[#C6F64E]" />
                      {v.profile.preferred_language}
                    </span>
                  </div>

                  <div className="mt-3 space-y-1.5 rounded-lg border border-[#202C39] bg-[#0B111B] p-2.5 font-mono-tech text-[11px]">
                    <div className="flex justify-between">
                      <span className="text-[#64748B]">Active Route</span>
                      <span className="text-[#F1F5F9] truncate max-w-[160px]">
                        {v.route ? v.route.route_id : 'Unassigned'}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-[#64748B]">Mandatory Rest By</span>
                      <span className="text-[#F59E0B]">
                        {v.route?.mandatory_rest_by
                          ? formatTimestamp(v.route.mandatory_rest_by)
                          : '—'}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-[#64748B]">Last update</span>
                      <span className="text-[#94A3B8]">
                        {formatRelativeTime(v.telemetry?.last_tick)}
                      </span>
                    </div>
                  </div>
                </div>

                <div className="flex items-center justify-between border-t border-[#202C39] pt-2.5">
                  <span className="inline-flex items-center gap-1 font-mono-tech text-[10px] text-[#94A3B8]">
                    <ShieldCheck className="h-3.5 w-3.5 text-[#22C55E]" />
                    {v.stop_card ? `Stop: ${v.stop_card.status}` : 'No pending stop'}
                  </span>
                  <Link
                    to={`/driver/${encodeURIComponent(v.profile.vehicle_id)}`}
                    className="inline-flex items-center gap-1 rounded-lg bg-[#3975FF]/15 border border-[#3975FF]/40 px-2.5 py-1 text-xs font-medium text-[#F1F5F9] hover:bg-[#3975FF]/25"
                  >
                    <Compass className="h-3.5 w-3.5 text-[#00C8F5]" />
                    Co-Pilot View
                  </Link>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
