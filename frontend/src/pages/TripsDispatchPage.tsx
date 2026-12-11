import { useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { z } from 'zod';
import { AlertTriangle, Calendar, CheckCircle2, KeyRound, MapPin, Plus, Route as RouteIcon, X, XCircle } from 'lucide-react';
import { toast } from 'sonner';
import { api } from '@/lib/api';
import { useAuthStore } from '@/store/authStore';
import {
  CORRIDOR_HUBS,
  cn,
  estimateDeliveryWindowHours,
  formatIndianVehicleReg,
  formatRelativeTime,
  formatTimestamp,
  routeTotalKm,
} from '@/lib/utils';
import { SimulatedBadge } from '@/components/shared/StatusBadges';
import { EmptyState, ErrorState, LoadingSkeleton } from '@/components/shared/States';
import type { BodyType, CargoCategory, GeoLocation, Powertrain, VehicleOverview } from '@/types/haulowl';

const tripSchema = z
  .object({
    vehicle_id: z
      .string()
      .min(4, 'Enter a valid truck number (e.g. TN-66-AX-4307)'),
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
    origin_hub: z.string().min(1),
    destination_hub: z.string().min(1),
    origin_lat: z.coerce.number().min(-90).max(90),
    origin_lng: z.coerce.number().min(-180).max(180),
    dest_lat: z.coerce.number().min(-90).max(90),
    dest_lng: z.coerce.number().min(-180).max(180),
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

function newProfileId() {
  const random = crypto.getRandomValues(new Uint32Array(2));
  return 'PROF-' + Array.from(random, (part) => part.toString(16).padStart(8, '0')).join('');
}

export function TripsDispatchPage() {
  const queryClient = useQueryClient();
  const isDispatcher = useAuthStore((state) => state.role === 'dispatcher');
  const [searchParams, setSearchParams] = useSearchParams();
  const driverUsername = searchParams.get('driver') || undefined;
  const [viewMode, setViewMode] = useState<'timeline' | 'table'>('timeline');
  const [createOpen, setCreateOpen] = useState(false);

  // Separate route assignment modal for existing trucks
  const [routeEditVehicle, setRouteEditVehicle] = useState<VehicleOverview | null>(null);
  const [editOriginHub, setEditOriginHub] = useState('Dindigul');
  const [editDestHub, setEditDestHub] = useState('Madurai');
  const [editOriginCoord, setEditOriginCoord] = useState<GeoLocation>({
    latitude: 10.3673,
    longitude: 77.9803,
  });
  const [editDestCoord, setEditDestCoord] = useState<GeoLocation>({
    latitude: 9.9252,
    longitude: 78.1198,
  });
  const [editDriverNotes, setEditDriverNotes] = useState('');
  const [savingRoute, setSavingRoute] = useState(false);
  const [tripCodeModal, setTripCodeModal] = useState<{ vehicleId: string; code: string } | null>(null);
  const [cancelTripVehicle, setCancelTripVehicle] = useState<string | null>(null);
  const [cancellingTrip, setCancellingTrip] = useState(false);
  const [deliveryManuallyEdited, setDeliveryManuallyEdited] = useState(false);

  const vehiclesQuery = useQuery({
    queryKey: ['vehicles'],
    queryFn: api.getVehicles,
    refetchInterval: 10000,
  });

  const {
    register,
    handleSubmit,
    watch,
    setValue,
    getValues,
    reset,
    formState: { errors, isSubmitting },
  } = useForm<TripFormValues>({
    resolver: zodResolver(tripSchema),
    defaultValues: {
      vehicle_id: '',
      profile_id: '',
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
      origin_hub: 'Dindigul',
      destination_hub: 'Madurai',
      origin_lat: 10.3673,
      origin_lng: 77.9803,
      dest_lat: 9.9252,
      dest_lng: 78.1198,
    },
  });

  const watchBody = watch('body_type');
  const watchPowertrain = watch('powertrain');
  const watchCargo = watch('cargo_category');
  const watchOriginHub = watch('origin_hub');
  const watchDestHub = watch('destination_hub');
  const watchOriginLat = Number(watch('origin_lat'));
  const watchOriginLng = Number(watch('origin_lng'));
  const watchDestLat = Number(watch('dest_lat'));
  const watchDestLng = Number(watch('dest_lng'));

  const routeEstimate = useMemo(() => {
    if (
      [watchOriginLat, watchOriginLng, watchDestLat, watchDestLng].some((v) =>
        Number.isNaN(v)
      )
    ) {
      return { straightKm: 0, roadKm: 0, recommendedHours: 4 };
    }
    return estimateDeliveryWindowHours(
      { latitude: watchOriginLat, longitude: watchOriginLng },
      { latitude: watchDestLat, longitude: watchDestLng }
    );
  }, [watchOriginLat, watchOriginLng, watchDestLat, watchDestLng]);

  useEffect(() => {
    if (!deliveryManuallyEdited) {
      setValue('delivery_hours_from_now', routeEstimate.recommendedHours, {
        shouldValidate: true,
      });
    }
  }, [deliveryManuallyEdited, routeEstimate.recommendedHours, setValue]);
  const needsThermal =
    watchBody === 'REEFER' || ['FROZEN_FOOD', 'CHILLED_FOOD', 'PHARMA'].includes(watchCargo);

  const handleHubChange = (kind: 'origin' | 'destination', hubName: string) => {
    const hub = CORRIDOR_HUBS.find((h) => h.name === hubName);
    if (kind === 'origin') {
      setValue('origin_hub', hubName);
      if (hub) {
        setValue('origin_lat', hub.latitude);
        setValue('origin_lng', hub.longitude);
      }
    } else {
      setValue('destination_hub', hubName);
      if (hub) {
        setValue('dest_lat', hub.latitude);
        setValue('dest_lng', hub.longitude);
      }
    }
  };

  const onCreateSubmit = async (vals: TripFormValues) => {
    const formattedVehicleId = formatIndianVehicleReg(vals.vehicle_id);
    if (
      vals.origin_lat === vals.dest_lat &&
      vals.origin_lng === vals.dest_lng
    ) {
      toast.error('Origin and Destination cannot be the exact same coordinates');
      return;
    }

    const deadline = new Date(Date.now() + vals.delivery_hours_from_now * 3600 * 1000).toISOString();
    const originPoint: GeoLocation = { latitude: vals.origin_lat, longitude: vals.origin_lng };
    const destPoint: GeoLocation = { latitude: vals.dest_lat, longitude: vals.dest_lng };

    try {
      await api.registerProfile(formattedVehicleId, {
        profile_id: vals.profile_id.trim(),
        vehicle_id: formattedVehicleId,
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

      const originTag = vals.origin_hub.toUpperCase().replace(/[^A-Z0-9]/g, '');
      const destTag = vals.destination_hub.toUpperCase().replace(/[^A-Z0-9]/g, '');
      const assignment = await api.assignDispatcherRoute(formattedVehicleId, {
        driver_username: driverUsername,
        route_id: `${originTag}-${destTag}-${formattedVehicleId}`,
        origin: originPoint,
        destination: destPoint,
        full_range_km: vals.powertrain === 'BEV' ? 300 : 450,
        tank_capacity_liters: vals.powertrain === 'DIESEL' ? 180 : null,
        battery_capacity_kwh: vals.powertrain === 'BEV' ? 240 : null,
        origin_label: vals.origin_hub,
        destination_label: vals.destination_hub,
      });

      // Seed initial GPS position at Origin so truck appears immediately on Live Fleet Radar
      try {
        await api.sendTelemetry({
          vehicle_id: formattedVehicleId,
          timestamp: new Date().toISOString(),
          location: {
            latitude: originPoint.latitude,
            longitude: originPoint.longitude,
            speed_kmh: 0,
            heading_deg: 180,
          },
          ignition_on: true,
          fuel_level_liters: vals.powertrain === 'DIESEL' ? 140 : undefined,
          battery_soc_pct: vals.powertrain === 'BEV' ? 88 : undefined,
          estimated_range_km: vals.powertrain === 'BEV' ? 265 : 410,
          cargo_temp_c: needsThermal ? (vals.min_temp_c ?? -20) : undefined,
        });
      } catch {
        // Route polyline[0] still places the truck on the map if separate fleet ingest token is enforced
      }

      const offeredDriver = 'offer' in assignment ? assignment.offer?.driver_username || driverUsername : driverUsername;
      if (offeredDriver) {
        toast.success(`Trip offer sent to @${offeredDriver} (${formattedVehicleId})`);
        if (driverUsername) setSearchParams({});
        queryClient.invalidateQueries({ queryKey: ['driver-accounts'] });
      } else toast.success(`Dispatched ${formattedVehicleId} (${vals.origin_hub} → ${vals.destination_hub})`);
      setCreateOpen(false);
      setDeliveryManuallyEdited(false);
      reset();
      queryClient.invalidateQueries({ queryKey: ['vehicles'] });
      queryClient.invalidateQueries({ queryKey: ['dispatcher-overview'] });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to register trip profile');
    }
  };

  const openRouteEditor = (v: VehicleOverview) => {
    setRouteEditVehicle(v);
    const gps = v.telemetry?.gps ?? v.route?.polyline[0];
    if (gps) {
      setEditOriginHub('Custom');
      setEditOriginCoord({ latitude: Number(gps.latitude.toFixed(5)), longitude: Number(gps.longitude.toFixed(5)) });
    } else {
      setEditOriginHub('Dindigul');
      setEditOriginCoord({ latitude: 10.3673, longitude: 77.9803 });
    }
    const end = v.route?.polyline[v.route.polyline.length - 1];
    if (end) {
      setEditDestHub('Custom');
      setEditDestCoord({ latitude: Number(end.latitude.toFixed(5)), longitude: Number(end.longitude.toFixed(5)) });
    } else {
      setEditDestHub('Madurai');
      setEditDestCoord({ latitude: 9.9252, longitude: 78.1198 });
    }
  };

  const handleSaveRouteEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!routeEditVehicle) return;
    if (
      editOriginCoord.latitude === editDestCoord.latitude &&
      editOriginCoord.longitude === editDestCoord.longitude
    ) {
      toast.error('Origin and Destination coordinates must differ');
      return;
    }
    setSavingRoute(true);
    try {
      const vid = routeEditVehicle.profile.vehicle_id;
      const oTag = editOriginHub.toUpperCase().replace(/[^A-Z0-9]/g, '') || 'ORIG';
      const dTag = editDestHub.toUpperCase().replace(/[^A-Z0-9]/g, '') || 'DEST';
      const assignment = await api.assignDispatcherRoute(vid, {
        driver_username: driverUsername,
        route_id: `${oTag}-${dTag}-${vid}`,
        origin: editOriginCoord,
        destination: editDestCoord,
        full_range_km: routeEditVehicle.profile.powertrain === 'BEV' ? 300 : 450,
        origin_label: editOriginHub,
        destination_label: editDestHub,
        driver_notes: editDriverNotes.trim() || undefined,
      });
      const offeredDriver = 'offer' in assignment ? assignment.offer?.driver_username || driverUsername : driverUsername;
      if (offeredDriver) {
        toast.success(`Trip offer sent to @${offeredDriver} (${vid})`);
        if (driverUsername) setSearchParams({});
        queryClient.invalidateQueries({ queryKey: ['driver-accounts'] });
      } else toast.success(`Assigned trip for ${vid} (${editOriginHub} → ${editDestHub})`);
      setRouteEditVehicle(null);
      setEditDriverNotes('');
      queryClient.invalidateQueries({ queryKey: ['vehicles'] });
      queryClient.invalidateQueries({ queryKey: ['dispatcher-overview'] });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to update route');
    } finally {
      setSavingRoute(false);
    }
  };

  const handleCancelVehicleTrip = async () => {
    if (!cancelTripVehicle) return;
    setCancellingTrip(true);
    try {
      await api.cancelTrip(cancelTripVehicle, 'Cancelled by dispatcher');
      toast.success(`Trip cancelled for ${cancelTripVehicle}`);
      setCancelTripVehicle(null);
      queryClient.invalidateQueries({ queryKey: ['vehicles'] });
      queryClient.invalidateQueries({ queryKey: ['dispatcher-overview'] });
      queryClient.invalidateQueries({ queryKey: ['driver-accounts'] });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Unable to cancel trip');
    } finally {
      setCancellingTrip(false);
    }
  };

  const renderTripCodeButton = (vehicle: VehicleOverview) => {
    const trip = vehicle.active_trip;
    if (!isDispatcher || !trip || trip.assigned_to_account) return null;

    return (
      <button
        type="button"
        onClick={async () => {
          try {
            const result = await api.getTripCode(vehicle.profile.vehicle_id, trip.trip_id);
            setTripCodeModal({ vehicleId: result.vehicle_id, code: result.trip_code });
          } catch (err) {
            toast.error(err instanceof Error ? err.message : 'Could not open trip code');
          }
        }}
        className="inline-flex items-center gap-1 rounded border border-[#202C39] bg-[#16212D] px-2 py-1 text-[10px] text-[#C6F64E] hover:border-[#C6F64E]/50"
      >
        <KeyRound className="h-3 w-3" />
        Trip code
      </button>
    );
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
      {driverUsername && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#202C39] bg-[#111923] p-3 text-sm text-[#F1F5F9]">
          <span>Assigning a trip to @{driverUsername}</span>
          <div className="flex items-center gap-3">
            {vehicles.length > 0 && (
              <select aria-label="Vehicle for trip" className="rounded border border-[#202C39] bg-[#0B111B] p-2" value={routeEditVehicle?.profile.vehicle_id ?? ''} onChange={(event) => {
                const vehicle = vehicles.find((item) => item.profile.vehicle_id === event.target.value);
                if (vehicle) openRouteEditor(vehicle);
              }}>
                <option value="" disabled>Choose an existing vehicle</option>
                {vehicles.map((vehicle) => <option key={vehicle.profile.vehicle_id}>{vehicle.profile.vehicle_id}</option>)}
              </select>
            )}
            <button type="button" onClick={() => setSearchParams({})}>Clear driver</button>
          </div>
        </div>
      )}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="font-display text-xl font-bold text-[#F1F5F9]">
            Trips &amp; Dispatch Schedule
          </h1>
          <p className="text-xs text-[#94A3B8]">
            Active vehicle shipment profiles, route destinations, delivery deadlines, and incident delays.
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
            onClick={() => {
              setDeliveryManuallyEdited(false);
              if (!getValues('profile_id')) setValue('profile_id', newProfileId());
              setCreateOpen(true);
            }}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#C6F64E] px-3.5 py-2 text-xs font-semibold text-[#080D14] hover:bg-[#C6F64E]/90"
          >
            <Plus className="h-3.5 w-3.5" />
            New Trip / Profile
          </button>
        </div>
      </div>

      {vehicles.length === 0 ? (
        <EmptyState
          title="No active trips or shipment profiles"
          description="Add a vehicle and enter its pickup and delivery locations."
        />
      ) : viewMode === 'timeline' ? (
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

                <div className="col-span-12 md:col-span-5">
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

                <div className="col-span-12 md:col-span-4 flex flex-wrap items-center justify-between md:justify-end gap-2 font-mono-tech text-[11px]">
                  <span className="text-[#94A3B8]">
                    {totalKm > 0 ? `${progKm.toFixed(0)}/${totalKm.toFixed(0)} km` : 'No route'}
                  </span>
                  {v.active_trip ? (
                    <span className="inline-flex items-center gap-1 rounded bg-[#00C8F5]/15 px-2 py-0.5 text-[10px] text-[#00C8F5]">
                      {v.active_trip.status}
                    </span>
                  ) : v.recent_trips?.[0]?.status === 'COMPLETED' ? (
                    <span className="inline-flex items-center gap-1 rounded bg-[#22C55E]/15 px-2 py-0.5 text-[10px] text-[#22C55E]">
                      <CheckCircle2 className="h-3 w-3" /> COMPLETED
                    </span>
                  ) : null}
                  {delayed ? (
                    <span className="inline-flex items-center gap-1 rounded bg-[#EF4444]/15 px-2 py-0.5 text-[10px] text-[#EF4444]">
                      <AlertTriangle className="h-3 w-3" /> DELAY RISK
                    </span>
                  ) : (
                    <span className="text-[#C6F64E]">
                      Due {formatRelativeTime(v.profile.delivery_deadline)}
                    </span>
                  )}
                  {renderTripCodeButton(v)}
                  {isDispatcher && v.active_trip && (
                    <button
                      type="button"
                      onClick={() => setCancelTripVehicle(v.profile.vehicle_id)}
                      className="inline-flex items-center gap-1 rounded border border-[#EF4444]/40 bg-[#EF4444]/10 px-2 py-1 text-[10px] text-[#EF4444] hover:bg-[#EF4444]/20"
                    >
                      <XCircle className="h-3 w-3" />
                      Cancel Trip
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => openRouteEditor(v)}
                    className="inline-flex items-center gap-1 rounded border border-[#202C39] bg-[#16212D] px-2 py-1 text-[10px] text-[#F1F5F9] hover:border-[#00C8F5]/50"
                  >
                    <MapPin className="h-3 w-3 text-[#00C8F5]" />
                    Assign Trip
                  </button>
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
                <th className="px-4 py-3 text-right">Action</th>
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
                    {v.active_trip ? (
                      <span className="mr-2 rounded bg-[#00C8F5]/15 px-1.5 py-0.5 text-[10px] text-[#00C8F5]">
                        {v.active_trip.status}
                      </span>
                    ) : v.recent_trips?.[0]?.status === 'COMPLETED' ? (
                      <span className="mr-2 rounded bg-[#22C55E]/15 px-1.5 py-0.5 text-[10px] text-[#22C55E]">
                        COMPLETED{v.recent_trips[0].pod_reference ? ` · ${v.recent_trips[0].pod_reference}` : ''}
                      </span>
                    ) : null}
                    {delayed ? (
                      <span className="text-[#EF4444]">
                        {v.open_incidents.length} Open Incident(s)
                      </span>
                    ) : (
                      <span className="text-[#22C55E]">On Schedule</span>
                    )}
                  </td>
                  <td className="space-x-2 px-4 py-3 text-right">
                    {renderTripCodeButton(v)}
                    {isDispatcher && v.active_trip && (
                      <button
                        type="button"
                        onClick={() => setCancelTripVehicle(v.profile.vehicle_id)}
                        className="rounded border border-[#EF4444]/40 bg-[#EF4444]/10 px-2.5 py-1 text-[11px] text-[#EF4444] hover:bg-[#EF4444]/20"
                      >
                        Cancel Trip
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => openRouteEditor(v)}
                      className="rounded border border-[#202C39] bg-[#16212D] px-2.5 py-1 text-[11px] text-[#F1F5F9] hover:border-[#00C8F5]/50"
                    >
                      Set Destination
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* New Trip / Register Profile Modal */}
      {createOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 overflow-y-auto">
          <form
            onSubmit={handleSubmit(onCreateSubmit)}
            className="w-full max-w-2xl rounded-[10px] border border-[#202C39] bg-[#111923] p-5 shadow-2xl space-y-4 my-auto"
          >
            <div className="flex items-center justify-between border-b border-[#202C39] pb-3">
              <div className="flex items-center gap-2">
                <RouteIcon className="h-4 w-4 text-[#C6F64E]" />
                <h2 className="font-display text-base font-bold text-[#F1F5F9]">
                  New Trip &amp; Vehicle Shipment Profile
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
                  TRUCK NUMBER (AUTO-FORMATS TO TN-66-AX-4307)
                </label>
                <input
                  {...register('vehicle_id', {
                    onChange: (e) => {
                      const formatted = formatIndianVehicleReg(e.target.value);
                      setValue('vehicle_id', formatted, { shouldValidate: true });
                    },
                  })}
                  placeholder="TN-66-AX-4307 (type tn66ax4307)"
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

              {/* Origin & Destination Selection */}
              <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-2.5 space-y-2">
                <label className="block font-mono-tech text-[10px] text-[#00C8F5]">
                  TRIP ORIGIN
                </label>
                <select
                  value={watchOriginHub}
                  onChange={(e) => handleHubChange('origin', e.target.value)}
                  className="w-full rounded-lg border border-[#202C39] bg-[#111923] px-2.5 py-1.5 text-[#F1F5F9]"
                >
                  {CORRIDOR_HUBS.map((hub) => (
                    <option key={hub.name} value={hub.name}>
                      {hub.name}
                    </option>
                  ))}
                  <option value="Custom">Custom Coordinates</option>
                </select>
                <div className="grid grid-cols-2 gap-1.5 font-mono-tech text-[11px]">
                  <input
                    type="number"
                    step="0.0001"
                    {...register('origin_lat')}
                    placeholder="Lat"
                    className="rounded border border-[#202C39] bg-[#111923] px-2 py-1 text-[#F1F5F9]"
                  />
                  <input
                    type="number"
                    step="0.0001"
                    {...register('origin_lng')}
                    placeholder="Lng"
                    className="rounded border border-[#202C39] bg-[#111923] px-2 py-1 text-[#F1F5F9]"
                  />
                </div>
              </div>

              <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-2.5 space-y-2">
                <label className="block font-mono-tech text-[10px] text-[#C6F64E]">
                  TRIP DESTINATION
                </label>
                <select
                  value={watchDestHub}
                  onChange={(e) => handleHubChange('destination', e.target.value)}
                  className="w-full rounded-lg border border-[#202C39] bg-[#111923] px-2.5 py-1.5 text-[#F1F5F9]"
                >
                  {CORRIDOR_HUBS.map((hub) => (
                    <option key={hub.name} value={hub.name}>
                      {hub.name}
                    </option>
                  ))}
                  <option value="Custom">Custom Coordinates</option>
                </select>
                <div className="grid grid-cols-2 gap-1.5 font-mono-tech text-[11px]">
                  <input
                    type="number"
                    step="0.0001"
                    {...register('dest_lat')}
                    placeholder="Lat"
                    className="rounded border border-[#202C39] bg-[#111923] px-2 py-1 text-[#F1F5F9]"
                  />
                  <input
                    type="number"
                    step="0.0001"
                    {...register('dest_lng')}
                    placeholder="Lng"
                    className="rounded border border-[#202C39] bg-[#111923] px-2 py-1 text-[#F1F5F9]"
                  />
                </div>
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
                <div className="mb-1 flex items-center justify-between">
                  <label className="block font-mono-tech text-[10px] text-[#94A3B8]">
                    DELIVERY WINDOW (HOURS)
                  </label>
                  {deliveryManuallyEdited && (
                    <button
                      type="button"
                      onClick={() => {
                        setDeliveryManuallyEdited(false);
                        setValue('delivery_hours_from_now', routeEstimate.recommendedHours, {
                          shouldValidate: true,
                        });
                      }}
                      className="font-mono-tech text-[10px] text-[#00C8F5] hover:underline"
                    >
                      Auto ({routeEstimate.recommendedHours}h)
                    </button>
                  )}
                </div>
                <input
                  type="number"
                  step="0.5"
                  {...register('delivery_hours_from_now', {
                    onChange: () => setDeliveryManuallyEdited(true),
                  })}
                  className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 font-mono-tech text-[#F1F5F9]"
                />
                <p className="mt-1 font-mono-tech text-[10px] text-[#64748B]">
                  ~{Math.round(routeEstimate.roadKm)} km road · suggested {routeEstimate.recommendedHours}h
                </p>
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
                {isSubmitting ? 'Saving trip...' : driverUsername ? 'Send trip offer' : 'Dispatch Trip & Route'}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Set / Update Route Destination Modal for Existing Trucks */}
      {routeEditVehicle && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
          <form
            onSubmit={handleSaveRouteEdit}
            className="w-full max-w-md rounded-[10px] border border-[#202C39] bg-[#111923] p-5 shadow-2xl space-y-4"
          >
            <div className="flex items-center justify-between border-b border-[#202C39] pb-2.5">
              <div>
                <h3 className="font-display text-sm font-bold text-[#F1F5F9]">
                  Set Trip Origin &amp; Destination
                </h3>
                <p className="font-mono-tech text-[11px] text-[#00C8F5]">
                  {routeEditVehicle.profile.vehicle_id}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setRouteEditVehicle(null)}
                className="text-[#64748B] hover:text-[#F1F5F9]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="space-y-3 text-xs">
              <div className="space-y-1.5">
                <label className="block font-mono-tech text-[10px] text-[#00C8F5]">
                  ORIGIN HUB
                </label>
                <select
                  value={editOriginHub}
                  onChange={(e) => {
                    const name = e.target.value;
                    setEditOriginHub(name);
                    const hub = CORRIDOR_HUBS.find((h) => h.name === name);
                    if (hub) setEditOriginCoord({ latitude: hub.latitude, longitude: hub.longitude });
                  }}
                  className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 text-[#F1F5F9]"
                >
                  {CORRIDOR_HUBS.map((h) => (
                    <option key={h.name} value={h.name}>
                      {h.name}
                    </option>
                  ))}
                  <option value="Custom">Current GPS / Custom</option>
                </select>
                <div className="grid grid-cols-2 gap-2 font-mono-tech text-[11px]">
                  <input
                    type="number"
                    step="0.0001"
                    value={editOriginCoord.latitude}
                    onChange={(e) =>
                      setEditOriginCoord((c) => ({ ...c, latitude: Number(e.target.value) }))
                    }
                    className="rounded border border-[#202C39] bg-[#0B111B] px-2 py-1 text-[#F1F5F9]"
                  />
                  <input
                    type="number"
                    step="0.0001"
                    value={editOriginCoord.longitude}
                    onChange={(e) =>
                      setEditOriginCoord((c) => ({ ...c, longitude: Number(e.target.value) }))
                    }
                    className="rounded border border-[#202C39] bg-[#0B111B] px-2 py-1 text-[#F1F5F9]"
                  />
                </div>
              </div>

              <div className="space-y-1.5">
                <label className="block font-mono-tech text-[10px] text-[#C6F64E]">
                  DESTINATION HUB
                </label>
                <select
                  value={editDestHub}
                  onChange={(e) => {
                    const name = e.target.value;
                    setEditDestHub(name);
                    const hub = CORRIDOR_HUBS.find((h) => h.name === name);
                    if (hub) setEditDestCoord({ latitude: hub.latitude, longitude: hub.longitude });
                  }}
                  className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 text-[#F1F5F9]"
                >
                  {CORRIDOR_HUBS.map((h) => (
                    <option key={h.name} value={h.name}>
                      {h.name}
                    </option>
                  ))}
                  <option value="Custom">Custom Coordinates</option>
                </select>
                <div className="grid grid-cols-2 gap-2 font-mono-tech text-[11px]">
                  <input
                    type="number"
                    step="0.0001"
                    value={editDestCoord.latitude}
                    onChange={(e) =>
                      setEditDestCoord((c) => ({ ...c, latitude: Number(e.target.value) }))
                    }
                    className="rounded border border-[#202C39] bg-[#0B111B] px-2 py-1 text-[#F1F5F9]"
                  />
                  <input
                    type="number"
                    step="0.0001"
                    value={editDestCoord.longitude}
                    onChange={(e) =>
                      setEditDestCoord((c) => ({ ...c, longitude: Number(e.target.value) }))
                    }
                    className="rounded border border-[#202C39] bg-[#0B111B] px-2 py-1 text-[#F1F5F9]"
                  />
                </div>
              </div>
              <div className="space-y-1.5">
                <label className="block font-mono-tech text-[10px] text-[#94A3B8]">
                  DRIVER INSTRUCTIONS (OPTIONAL)
                </label>
                <textarea
                  rows={2}
                  value={editDriverNotes}
                  onChange={(e) => setEditDriverNotes(e.target.value)}
                  placeholder="Gate pass code, dock number, or special cargo handling note..."
                  className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 text-xs text-[#F1F5F9] placeholder:text-[#64748B]"
                />
              </div>
            </div>

            <div className="flex justify-end gap-2 border-t border-[#202C39] pt-3">
              <button
                type="button"
                onClick={() => setRouteEditVehicle(null)}
                className="rounded-lg border border-[#202C39] bg-[#16212D] px-3 py-1.5 text-xs text-[#94A3B8]"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={savingRoute}
                className="rounded-lg bg-[#00C8F5] px-4 py-1.5 text-xs font-semibold text-[#080D14] disabled:opacity-50"
              >
                {savingRoute ? 'Saving trip...' : driverUsername ? 'Send trip offer' : 'Save Road Route'}
              </button>
            </div>
          </form>
        </div>
      )}
      {tripCodeModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
          <div role="dialog" aria-modal="true" aria-labelledby="trip-code-title" className="w-full max-w-md rounded-[10px] border border-[#202C39] bg-[#111923] p-5 shadow-2xl space-y-3">
            <div className="flex items-center justify-between border-b border-[#202C39] pb-2">
              <div className="flex items-center gap-2">
                <KeyRound className="h-4 w-4 text-[#C6F64E]" />
                <h3 id="trip-code-title" className="font-display text-sm font-bold text-[#F1F5F9]">
                  Share trip code
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setTripCodeModal(null)}
                aria-label="Close trip code"
                className="text-[#64748B] hover:text-[#F1F5F9]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <p className="text-xs text-[#94A3B8]">
              Share the vehicle ID and trip code with the assigned driver. The code works while this trip is active.
            </p>
            <div className="space-y-2 rounded-lg border border-[#202C39] bg-[#0B111B] p-3 font-mono-tech text-xs">
              <div>
                <span className="text-[10px] text-[#64748B]">VEHICLE ID</span>
                <p className="font-bold text-[#00C8F5]">{tripCodeModal.vehicleId}</p>
              </div>
              <div>
                <span className="text-[10px] text-[#64748B]">TRIP CODE</span>
                <p className="break-all font-bold text-[#C6F64E]">{tripCodeModal.code}</p>
              </div>
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(tripCodeModal.code);
                    toast.success('Trip code copied');
                  } catch {
                    toast.error('Select the trip code to copy it manually.');
                  }
                }}
                className="rounded-lg bg-[#C6F64E] px-3.5 py-1.5 text-xs font-semibold text-[#080D14]"
              >
                Copy code
              </button>
              <button
                type="button"
                onClick={() => setTripCodeModal(null)}
                className="rounded-lg border border-[#202C39] bg-[#16212D] px-3.5 py-1.5 text-xs text-[#94A3B8]"
              >
                Done
              </button>
            </div>
          </div>
        </div>
      )}

      {cancelTripVehicle && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
          <div className="w-full max-w-sm rounded-[10px] border border-[#202C39] bg-[#111923] p-5 shadow-2xl space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <XCircle className="h-4 w-4 text-[#EF4444]" />
                <h3 className="font-display text-sm font-bold text-[#F1F5F9]">Cancel Active Trip</h3>
              </div>
              <button type="button" onClick={() => setCancelTripVehicle(null)} className="text-[#64748B] hover:text-[#F1F5F9]">
                <X className="h-4 w-4" />
              </button>
            </div>
            <p className="text-xs text-[#94A3B8]">
              Cancel the active trip for <span className="font-mono-tech text-[#F1F5F9]">{cancelTripVehicle}</span>? This will stop route simulation and notify the driver.
            </p>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                disabled={cancellingTrip}
                onClick={() => setCancelTripVehicle(null)}
                className="rounded-lg border border-[#202C39] bg-[#16212D] px-3 py-1.5 text-xs text-[#94A3B8]"
              >
                Keep Trip
              </button>
              <button
                type="button"
                disabled={cancellingTrip}
                onClick={handleCancelVehicleTrip}
                className="rounded-lg bg-[#EF4444] px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-[#EF4444]/90 disabled:opacity-50"
              >
                {cancellingTrip ? 'Cancelling…' : 'Confirm Cancel'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
