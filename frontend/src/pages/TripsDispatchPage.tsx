import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { z } from 'zod';
import { AlertTriangle, Calendar, Plus, Route as RouteIcon, X } from 'lucide-react';
import { toast } from 'sonner';
import { api } from '@/lib/api';
import {
  cn,
  formatRelativeTime,
  formatTimestamp,
  routeTotalKm,
} from '@/lib/utils';
import { SimulatedBadge } from '@/components/shared/StatusBadges';
import { EmptyState, ErrorState, LoadingSkeleton } from '@/components/shared/States';
import type { BodyType, CargoCategory, Powertrain } from '@/types/haulowl';

const tripSchema = z
  .object({
    vehicle_id: z.string().min(1, 'Vehicle ID is required'),
    profile_id: z.string().min(1, 'Profile ID is required'),
    body_type: z.enum(['DRY_VAN', 'REEFER', 'FLATBED', 'TANKER', 'CONTAINER_CHASSIS', 'TIPPER']),
    powertrain: z.enum(['DIESEL', 'BEV', 'CNG', 'LNG', 'HYBRID', 'HYDROGEN']),
    cargo_category: z.enum([
      'GENERAL_DRY',
      'FROZEN_FOOD',
      'CHILLED_FOOD',
      'PHARMA',
      'HAZMAT',
      'LIVESTOCK',
      'INDUSTRIAL',
    ]),
    cargo_description: z.string().min(1),
    payload_weight_kg: z.coerce.number().positive(),
    max_temp_c: z.coerce.number().optional(),
    min_temp_c: z.coerce.number().optional(),
    height_m: z.coerce.number().positive().max(5.5),
    width_m: z.coerce.number().positive().max(3.5),
    length_m: z.coerce.number().positive().max(25),
    loaded_gvw_kg: z.coerce.number().positive().max(80000),
    axle_count: z.coerce.number().int().min(2).max(10),
    delivery_hours_from_now: z.coerce.number().positive().max(168),
    min_range_reserve_km: z.coerce.number().min(0),
    min_soc_reserve_pct: z.coerce.number().min(0).max(50).optional(),
    preferred_language: z.enum(['ta', 'en']),
  })
  .refine(
    (v) =>
      v.body_type !== 'REEFER' &&
      !['FROZEN_FOOD', 'CHILLED_FOOD', 'PHARMA'].includes(v.cargo_category)
        ? true
        : v.max_temp_c !== undefined && !Number.isNaN(v.max_temp_c),
    {
      message: 'Reefer or temperature-controlled cargo requires max_temp_c',
      path: ['max_temp_c'],
    }
  );

type TripFormValues = z.infer<typeof tripSchema>;

export function TripsDispatchPage() {
  const queryClient = useQueryClient();
  const [viewMode, setViewMode] = useState<'timeline' | 'table'>('timeline');
  const [createOpen, setCreateOpen] = useState(false);

  const vehiclesQuery = useQuery({
    queryKey: ['vehicles'],
    queryFn: api.getVehicles,
    refetchInterval: 10000,
  });

  const {
    register,
    handleSubmit,
    watch,
    reset,
    formState: { errors, isSubmitting },
  } = useForm<TripFormValues>({
    resolver: zodResolver(tripSchema),
    defaultValues: {
      vehicle_id: '',
      profile_id: `PROF-${Date.now().toString().slice(-4)}`,
      body_type: 'DRY_VAN',
      powertrain: 'DIESEL',
      cargo_category: 'GENERAL_DRY',
      cargo_description: 'General commercial freight',
      payload_weight_kg: 9000,
      height_m: 3.8,
      width_m: 2.5,
      length_m: 9.6,
      loaded_gvw_kg: 18500,
      axle_count: 3,
      delivery_hours_from_now: 4,
      min_range_reserve_km: 30,
      min_soc_reserve_pct: 15,
      preferred_language: 'ta',
    },
  });

  const watchBody = watch('body_type');
  const watchPowertrain = watch('powertrain');
  const watchCargo = watch('cargo_category');
  const needsThermal =
    watchBody === 'REEFER' || ['FROZEN_FOOD', 'CHILLED_FOOD', 'PHARMA'].includes(watchCargo);

  const onCreateSubmit = async (vals: TripFormValues) => {
    const deadline = new Date(Date.now() + vals.delivery_hours_from_now * 3600 * 1000).toISOString();
    try {
      await api.registerProfile(vals.vehicle_id.trim(), {
        profile_id: vals.profile_id.trim(),
        vehicle_id: vals.vehicle_id.trim(),
        body_type: vals.body_type as BodyType,
        powertrain: vals.powertrain as Powertrain,
        cargo: {
          category: vals.cargo_category as CargoCategory,
          description: vals.cargo_description,
          payload_weight_kg: vals.payload_weight_kg,
          min_temp_c: needsThermal ? vals.min_temp_c ?? -24 : null,
          max_temp_c: needsThermal ? vals.max_temp_c ?? -15 : null,
          high_value_theft_sensitive: false,
        },
        dimensions_weight: {
          height_m: vals.height_m,
          width_m: vals.width_m,
          length_m: vals.length_m,
          loaded_gvw_kg: vals.loaded_gvw_kg,
          axle_count: vals.axle_count,
        },
        delivery_deadline: deadline,
        safety_reserve: {
          min_range_reserve_km: vals.min_range_reserve_km,
          min_soc_reserve_pct: vals.powertrain === 'BEV' ? vals.min_soc_reserve_pct ?? 15 : null,
          min_fuel_reserve_liters: vals.powertrain === 'DIESEL' ? 30 : null,
        },
        charger_connectors: vals.powertrain === 'BEV' ? ['CCS2'] : [],
        preferred_language: vals.preferred_language,
        has_cargo_sensors: needsThermal,
      });
      toast.success(`Registered shipment profile for ${vals.vehicle_id}`);
      setCreateOpen(false);
      reset();
      queryClient.invalidateQueries({ queryKey: ['vehicles'] });
      queryClient.invalidateQueries({ queryKey: ['dispatcher-overview'] });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to register trip profile');
    }
  };

  const vehicles = vehiclesQuery.data ?? [];

  const ganttRows = useMemo(() => {
    const nowMs = Date.now();
    return vehicles.map((v) => {
      const deadlineMs = new Date(v.profile.delivery_deadline).getTime();
      const totalKm = routeTotalKm(v.route?.polyline);
      const progKm = v.navigation?.route_progress_km ?? 0;
      const pct = totalKm > 0 ? Math.min(100, Math.round((progKm / totalKm) * 100)) : 0;
      const delayed =
        v.open_incidents.length > 0 ||
        v.navigation?.confirmed_deviation ||
        deadlineMs < nowMs;
      return { vehicle: v, totalKm, progKm, pct, delayed, deadlineMs };
    });
  }, [vehicles]);

  if (vehiclesQuery.isLoading) return <LoadingSkeleton rows={5} />;
  if (vehiclesQuery.error) {
    return (
      <ErrorState
        title="Unable to load Trips & Dispatch"
        error={vehiclesQuery.error}
        onRetry={() => vehiclesQuery.refetch()}
      />
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="font-display text-xl font-bold text-[#F1F5F9]">
            Trips &amp; Dispatch Schedule
          </h1>
          <p className="text-xs text-[#94A3B8]">
            Active vehicle shipment profiles, route progress, delivery SLA deadlines, and incident delays.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="inline-flex rounded-lg border border-[#202C39] bg-[#111923] p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setViewMode('timeline')}
              className={cn(
                'rounded-md px-3 py-1 font-medium',
                viewMode === 'timeline' ? 'bg-[#3975FF] text-white' : 'text-[#94A3B8]'
              )}
            >
              Timeline
            </button>
            <button
              type="button"
              onClick={() => setViewMode('table')}
              className={cn(
                'rounded-md px-3 py-1 font-medium',
                viewMode === 'table' ? 'bg-[#3975FF] text-white' : 'text-[#94A3B8]'
              )}
            >
              Table
            </button>
          </div>

          <button
            type="button"
            onClick={() => setCreateOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#C6F64E] px-3.5 py-2 text-xs font-semibold text-[#080D14] hover:bg-[#C6F64E]/90"
          >
            <Plus className="h-3.5 w-3.5" />
            Register Profile
          </button>
        </div>
      </div>

      {vehicles.length === 0 ? (
        <EmptyState
          title="No active trips or shipment profiles"
          description="Register a VehicleShipmentProfile or run the corridor simulation to populate the dispatch timeline."
        />
      ) : viewMode === 'timeline' ? (
        /* Maestro-inspired Horizontal Gantt Schedule */
        <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4 space-y-3">
          <div className="flex items-center justify-between border-b border-[#202C39] pb-2.5">
            <div className="flex items-center gap-2">
              <Calendar className="h-4 w-4 text-[#00C8F5]" />
              <span className="font-display text-sm font-semibold text-[#F1F5F9]">
                Freight Dispatch Schedule
              </span>
            </div>
            <div className="flex items-center gap-3 font-mono-tech text-[10px]">
              <span className="flex items-center gap-1 text-[#00C8F5]">
                <span className="h-2 w-2 rounded-sm bg-[#00C8F5]" /> Active Route
              </span>
              <span className="flex items-center gap-1 text-[#C6F64E]">
                <span className="h-2 w-2 rounded-sm bg-[#C6F64E]" /> Progress
              </span>
              <span className="flex items-center gap-1 text-[#EF4444]">
                <span className="h-2 w-2 rounded-sm bg-[#EF4444]" /> Delayed / Incident
              </span>
            </div>
          </div>

          <div className="space-y-3">
            {ganttRows.map(({ vehicle: v, totalKm, progKm, pct, delayed }) => (
              <div
                key={v.profile.vehicle_id}
                className="grid grid-cols-12 items-center gap-3 rounded-lg border border-[#202C39] bg-[#0B111B] p-3"
              >
                <div className="col-span-12 md:col-span-3 min-w-0">
                  <div className="flex items-center gap-1.5">
                    <Link
                      to={`/vehicles/${encodeURIComponent(v.profile.vehicle_id)}`}
                      className="font-mono-tech text-xs font-bold text-[#F1F5F9] hover:text-[#00C8F5]"
                    >
                      {v.profile.vehicle_id}
                    </Link>
                    {v.simulated && <SimulatedBadge />}
                  </div>
                  <p className="truncate text-[11px] text-[#94A3B8]">
                    {v.profile.cargo.description}
                  </p>
                </div>

                <div className="col-span-12 md:col-span-6">
                  <div className="relative h-7 w-full overflow-hidden rounded-md border border-[#202C39] bg-[#111923]">
                    <div
                      className={cn(
                        'h-full',
                        delayed
                          ? 'bg-[#EF4444]/25 border-r-2 border-[#EF4444]'
                          : 'bg-[#00C8F5]/20 border-r-2 border-[#C6F64E]'
                      )}
                      style={{ width: `${Math.max(4, pct)}%` }}
                    />
                    <span
                      className={cn(
                        'pointer-events-none absolute inset-y-0 left-2.5 right-2.5 flex items-center truncate font-mono-tech text-[10px] font-semibold',
                        delayed ? 'text-[#EF4444]' : 'text-[#00C8F5]'
                      )}
                    >
                      {v.route ? v.route.route_id : v.profile.profile_id}
                    </span>
                  </div>
                </div>

                <div className="col-span-12 md:col-span-3 flex items-center justify-between md:justify-end gap-3 font-mono-tech text-[11px]">
                  <span className="text-[#94A3B8]">
                    {totalKm > 0 ? `${progKm.toFixed(0)}/${totalKm.toFixed(0)} km` : 'No route'}
                  </span>
                  {delayed ? (
                    <span className="inline-flex items-center gap-1 rounded bg-[#EF4444]/15 px-2 py-0.5 text-[10px] text-[#EF4444]">
                      <AlertTriangle className="h-3 w-3" /> DELAY RISK
                    </span>
                  ) : (
                    <span className="text-[#C6F64E]">
                      Due {formatRelativeTime(v.profile.delivery_deadline)}
                    </span>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-[10px] border border-[#202C39] bg-[#111923]">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-[#202C39] bg-[#0B111B] font-mono-tech text-[10px] uppercase text-[#64748B]">
                <th className="px-4 py-3">Profile / Vehicle</th>
                <th className="px-4 py-3">Route</th>
                <th className="px-4 py-3">Cargo</th>
                <th className="px-4 py-3">Delivery Deadline</th>
                <th className="px-4 py-3">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#202C39]">
              {ganttRows.map(({ vehicle: v, delayed }) => (
                <tr key={v.profile.vehicle_id} className="hover:bg-[#16212D]/60">
                  <td className="px-4 py-3 font-mono-tech">
                    <Link
                      to={`/vehicles/${encodeURIComponent(v.profile.vehicle_id)}`}
                      className="font-semibold text-[#00C8F5] hover:underline"
                    >
                      {v.profile.vehicle_id}
                    </Link>
                    <p className="text-[10px] text-[#64748B]">{v.profile.profile_id}</p>
                  </td>
                  <td className="px-4 py-3 font-mono-tech text-[11px] text-[#F1F5F9]">
                    {v.route ? v.route.route_id : 'Unassigned'}
                  </td>
                  <td className="px-4 py-3 text-[#94A3B8]">
                    {v.profile.cargo.description} ({(v.profile.cargo.payload_weight_kg / 1000).toFixed(1)}t)
                  </td>
                  <td className="px-4 py-3 font-mono-tech text-[11px] text-[#F1F5F9]">
                    {formatTimestamp(v.profile.delivery_deadline)}
                  </td>
                  <td className="px-4 py-3 font-mono-tech text-[11px]">
                    {delayed ? (
                      <span className="text-[#EF4444]">
                        {v.open_incidents.length} Open Incident(s)
                      </span>
                    ) : (
                      <span className="text-[#22C55E]">On Schedule</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Register Profile Modal (Strictly mapped to VehicleShipmentProfile schema) */}
      {createOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 overflow-y-auto">
          <form
            onSubmit={handleSubmit(onCreateSubmit)}
            className="w-full max-w-2xl rounded-[10px] border border-[#202C39] bg-[#111923] p-5 shadow-2xl space-y-4"
          >
            <div className="flex items-center justify-between border-b border-[#202C39] pb-3">
              <div className="flex items-center gap-2">
                <RouteIcon className="h-4 w-4 text-[#C6F64E]" />
                <h2 className="font-display text-base font-bold text-[#F1F5F9]">
                  Register Vehicle Shipment Profile
                </h2>
              </div>
              <button
                type="button"
                onClick={() => setCreateOpen(false)}
                className="text-[#64748B] hover:text-[#F1F5F9]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
              <div>
                <label className="mb-1 block font-mono-tech text-[10px] text-[#94A3B8]">
                  VEHICLE ID
                </label>
                <input
                  {...register('vehicle_id')}
                  placeholder="TN-57-DV-1099"
                  className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 font-mono-tech text-[#F1F5F9]"
                />
                {errors.vehicle_id && (
                  <p className="mt-1 text-[10px] text-[#EF4444]">{errors.vehicle_id.message}</p>
                )}
              </div>
              <div>
                <label className="mb-1 block font-mono-tech text-[10px] text-[#94A3B8]">
                  PROFILE ID
                </label>
                <input
                  {...register('profile_id')}
                  className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 font-mono-tech text-[#F1F5F9]"
                />
              </div>

              <div>
                <label className="mb-1 block font-mono-tech text-[10px] text-[#94A3B8]">
                  BODY TYPE
                </label>
                <select
                  {...register('body_type')}
                  className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 text-[#F1F5F9]"
                >
                  <option value="DRY_VAN">DRY_VAN</option>
                  <option value="REEFER">REEFER</option>
                  <option value="FLATBED">FLATBED</option>
                  <option value="TANKER">TANKER</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block font-mono-tech text-[10px] text-[#94A3B8]">
                  POWERTRAIN
                </label>
                <select
                  {...register('powertrain')}
                  className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 text-[#F1F5F9]"
                >
                  <option value="DIESEL">DIESEL</option>
                  <option value="BEV">BEV</option>
                </select>
              </div>

              <div>
                <label className="mb-1 block font-mono-tech text-[10px] text-[#94A3B8]">
                  CARGO CATEGORY
                </label>
                <select
                  {...register('cargo_category')}
                  className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 text-[#F1F5F9]"
                >
                  <option value="GENERAL_DRY">GENERAL_DRY</option>
                  <option value="FROZEN_FOOD">FROZEN_FOOD</option>
                  <option value="CHILLED_FOOD">CHILLED_FOOD</option>
                  <option value="PHARMA">PHARMA</option>
                  <option value="HAZMAT">HAZMAT</option>
                  <option value="INDUSTRIAL">INDUSTRIAL</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block font-mono-tech text-[10px] text-[#94A3B8]">
                  PAYLOAD WEIGHT (KG)
                </label>
                <input
                  type="number"
                  {...register('payload_weight_kg')}
                  className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 font-mono-tech text-[#F1F5F9]"
                />
              </div>

              {needsThermal && (
                <>
                  <div>
                    <label className="mb-1 block font-mono-tech text-[10px] text-[#F59E0B]">
                      MIN TEMP (°C)
                    </label>
                    <input
                      type="number"
                      step="0.5"
                      {...register('min_temp_c')}
                      placeholder="-24"
                      className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 font-mono-tech text-[#F1F5F9]"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block font-mono-tech text-[10px] text-[#F59E0B]">
                      MAX TEMP (°C) *
                    </label>
                    <input
                      type="number"
                      step="0.5"
                      {...register('max_temp_c')}
                      placeholder="-15"
                      className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 font-mono-tech text-[#F1F5F9]"
                    />
                    {errors.max_temp_c && (
                      <p className="mt-1 text-[10px] text-[#EF4444]">
                        {errors.max_temp_c.message}
                      </p>
                    )}
                  </div>
                </>
              )}

              <div>
                <label className="mb-1 block font-mono-tech text-[10px] text-[#94A3B8]">
                  DELIVERY WINDOW (HOURS)
                </label>
                <input
                  type="number"
                  step="0.5"
                  {...register('delivery_hours_from_now')}
                  className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 font-mono-tech text-[#F1F5F9]"
                />
              </div>
              <div>
                <label className="mb-1 block font-mono-tech text-[10px] text-[#94A3B8]">
                  LOADED GVW (KG)
                </label>
                <input
                  type="number"
                  {...register('loaded_gvw_kg')}
                  className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 font-mono-tech text-[#F1F5F9]"
                />
              </div>
            </div>

            {watchPowertrain === 'BEV' && (
              <p className="text-[11px] font-mono-tech text-[#C6F64E]">
                BEV profile enforces CCS2 charger connector + SoC/km safety reserve automatically.
              </p>
            )}

            <div className="flex justify-end gap-2 border-t border-[#202C39] pt-3">
              <button
                type="button"
                onClick={() => setCreateOpen(false)}
                className="rounded-lg border border-[#202C39] bg-[#16212D] px-3.5 py-2 text-xs text-[#94A3B8]"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={isSubmitting}
                className="rounded-lg bg-[#C6F64E] px-4 py-2 text-xs font-semibold text-[#080D14] disabled:opacity-50"
              >
                {isSubmitting ? 'Saving...' : 'Save Shipment Profile'}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
