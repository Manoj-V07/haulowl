import { useAuthStore } from '@/store/authStore';
import type {
  AuditLogsResponse,
  CorridorPOI,
  DispatcherOverview,
  DriverTrip,
  GeoLocation,
  IncidentDomain,
  IncidentDetailResponse,
  IncidentListItem,
  NavigationView,
  PlanInspection,
  ProviderResource,
  RescueExecution,
  RiskAssessment,
  SafetyHazard,
  StorageSyncStatus,
  StopCard,
  StaffRole,
  TripRoute,
  UserRole,
  VehicleOverview,
  VehicleShipmentProfile,
} from '@/types/haulowl';

const rawApiBase = (
  import.meta.env.VITE_API_BASE_URL ||
  import.meta.env.VITE_BACKEND_URL ||
  ''
).trim();

export const API_BASE_URL = rawApiBase.replace(/\/+$/, '');

export function resolveApiUrl(path: string): string {
  if (/^https?:\/\//i.test(path)) {
    return path;
  }
  const normalized = path.startsWith('/') ? path : `/${path}`;
  return API_BASE_URL ? `${API_BASE_URL}${normalized}` : normalized;
}

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
    this.detail = detail;
  }
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  overrideToken?: string
): Promise<T> {
  const token = overrideToken ?? useAuthStore.getState().token;
  const headers = new Headers(options.headers);
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }
  if (options.body && !(options.body instanceof ArrayBuffer) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  let res: Response;
  try {
    res = await fetch(resolveApiUrl(path), { ...options, headers });
  } catch {
    throw new ApiError(0, 'Unable to connect to HaulOwl. Check your connection and try again.');
  }
  if (!res.ok) {
    const payload = res.status < 500 ? await res.json().catch(() => null) : null;
    const detail = typeof payload?.detail === 'string' && payload.detail
      ? payload.detail
      : 'HaulOwl could not complete the request. Please try again.';
    throw new ApiError(res.status, detail);
  }
  const contentType = res.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    return res.json() as Promise<T>;
  }
  return res.text() as unknown as T;
}

interface AuthDetails {
  authenticated: boolean;
  role: UserRole;
  vehicle_id: string | null;
  capabilities: Record<string, boolean>;
}

export const api = {
  registerStaff: (body: { role: StaffRole; name: string; username: string; password: string }) =>
    request<AuthDetails & { token: string; expires_at: number }>('/api/auth/register', {
      method: 'POST',
      body: JSON.stringify(body),
    }, ''),
  loginStaff: (body: { role: StaffRole; username: string; password: string }) =>
    request<AuthDetails & { token: string; expires_at: number }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify(body),
    }, ''),
  registerDriver: (body: { name: string; username: string; password: string; vehicle_id?: string }) =>
    request<{ token: string }>('/api/auth/drivers/register', {
      method: 'POST',
      body: JSON.stringify(body),
    }, ''),
  logoutStaff: () => request<void>('/api/auth/logout', { method: 'POST' }),
  verifyAuth: (body: { token: string; role_hint?: UserRole; vehicle_id?: string }) =>
    request<AuthDetails>('/api/auth/verify', {
      method: 'POST',
      body: JSON.stringify(body),
    }, ''),

  // Dispatcher Read APIs
  getDispatcherOverview: () => request<DispatcherOverview>('/api/dispatcher/overview'),
  getDispatcherRisks: () => request<RiskAssessment[]>('/dispatcher/risks'),
  getVehicles: () => request<VehicleOverview[]>('/api/dispatcher/vehicles'),
  getVehicle: (vehicleId: string) =>
    request<VehicleOverview>(`/api/dispatcher/vehicles/${encodeURIComponent(vehicleId)}`),
  getIncidents: (params?: { status?: string; domain?: string; vehicle_id?: string; include_closed?: boolean }) => {
    const q = new URLSearchParams();
    if (params?.status) q.set('status', params.status);
    if (params?.domain) q.set('domain', params.domain);
    if (params?.vehicle_id) q.set('vehicle_id', params.vehicle_id);
    if (params?.include_closed !== undefined) q.set('include_closed', String(params.include_closed));
    const qs = q.toString();
    return request<IncidentListItem[]>(`/api/dispatcher/incidents${qs ? `?${qs}` : ''}`);
  },
  shareTransferNote: (id: string, message: string) => request(`/api/dispatcher/transfer-notes/${encodeURIComponent(id)}`, {
    method: 'POST', body: JSON.stringify({ message }),
  }),
  getTransfer: (id: string) => request<{
    notes: string[];
    helpers: { username: string; name: string; vehicle_id: string; distance_km: number }[];
    assignment: { name: string; vehicle_id: string; status: string } | null;
  } | null>(`/api/dispatcher/transfers/${encodeURIComponent(id)}`),
  dispatchTransfer: (id: string, username: string) => request(`/api/dispatcher/transfers/${encodeURIComponent(id)}/${encodeURIComponent(username)}`, { method: 'POST' }),
  getIncidentDetail: (incidentId: string) =>
    request<IncidentDetailResponse>(`/api/dispatcher/incidents/${encodeURIComponent(incidentId)}`),
  reportTripIssue: (vehicleId: string, text: string, reported_domain: IncidentDomain) =>
    request<{ report_id: string }>(`/api/dispatcher/vehicles/${encodeURIComponent(vehicleId)}/report`, {
      method: 'POST',
      body: JSON.stringify({ text, reported_domain }),
    }),
  getIncidentPlans: (incidentId: string) =>
    request<{
      incident_status: string;
      risk: RiskAssessment | null;
      planning: PlanInspection;
      execution: RescueExecution | null;
    }>(`/incidents/${encodeURIComponent(incidentId)}/plans`),
  approveRecoveryPlan: (incidentId: string, plan_id: string, approved_backup_plan_ids: string[] = []) =>
    request<RescueExecution>(`/incidents/${encodeURIComponent(incidentId)}/approve-plan`, {
      method: 'POST',
      body: JSON.stringify({ plan_id, approved_backup_plan_ids }),
    }),
  resolveIncident: (incidentId: string, notes?: string) =>
    request<{ incident: unknown; resumed: boolean }>(
      `/api/dispatcher/incidents/${encodeURIComponent(incidentId)}/resolve`,
      { method: 'POST', body: JSON.stringify(notes ? { notes } : {}) }
    ),
  getResources: () =>
    request<{
      generated_at: string;
      providers: ProviderResource[];
      pois: CorridorPOI[];
      hazards: SafetyHazard[];
    }>('/api/dispatcher/resources'),
  getAuditLogs: (limit = 100, offset = 0) =>
    request<AuditLogsResponse>(`/api/dispatcher/audit-logs?limit=${limit}&offset=${offset}`),
  getAuditHead: () => request<{ records: number; digest: string }>('/dispatcher/audit-head'),
  getWebhookDeadLetters: () => request<Record<string, unknown>[]>('/dispatcher/webhook-dead-letters'),
  getPolicies: () => request<Record<string, Record<string, unknown>>>('/api/dispatcher/policies'),

  // Fleet Ingestion / Profile Registration
  registerProfile: (vehicleId: string, profile: VehicleShipmentProfile, ingestToken?: string) =>
    request<VehicleShipmentProfile>(
      `/profiles/${encodeURIComponent(vehicleId)}`,
      { method: 'PUT', body: JSON.stringify(profile) },
      ingestToken
    ),
  sendTelemetry: (tick: Record<string, unknown>, ingestToken?: string) =>
    request<{ disposition: string }>(
      '/telemetry',
      { method: 'POST', body: JSON.stringify(tick) },
      ingestToken
    ),
  submitDriverIncidentText: (body: {
    vehicle_id: string;
    report_id: string;
    timestamp: string;
    text: string;
    language?: 'ta' | 'en';
    reported_domain?: string;
    immobilized?: boolean;
    roadside_hazard?: boolean;
    location?: { latitude: number; longitude: number; speed_kmh?: number };
  }) =>
    request<{ dispositions: unknown[] }>('/driver/text', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  // Driver Co-Pilot & Navigation (scoped to vehicle_id)
  getDriverOverview: (vehicleId: string, driverToken?: string) =>
    request<
      VehicleOverview & {
        pois: CorridorPOI[];
        hazards: SafetyHazard[];
        nearby_recovery_resources: ProviderResource[];
        speech_available: boolean;
      }
    >(`/api/driver/${encodeURIComponent(vehicleId)}/overview`, {}, driverToken),

  assignDriverRoute: (vehicleId: string, route: TripRoute, driverToken?: string) =>
    request<TripRoute>(
      `/driver/${encodeURIComponent(vehicleId)}/route`,
      { method: 'PUT', body: JSON.stringify(route) },
      driverToken
    ),

  getDriverStops: (vehicleId: string, driverToken?: string) =>
    request<StopCard>(`/driver/${encodeURIComponent(vehicleId)}/stops`, {}, driverToken),

  requestDriverStopsText: (vehicleId: string, text: string, language: 'ta' | 'en' = 'en', driverToken?: string) =>
    request<StopCard>(
      `/driver/${encodeURIComponent(vehicleId)}/stops/text`,
      { method: 'POST', body: JSON.stringify({ text, language }) },
      driverToken
    ),

  confirmDriverStop: (vehicleId: string, proposalId: string, accepted: boolean, driverToken?: string) =>
    request<StopCard>(
      `/driver/${encodeURIComponent(vehicleId)}/stops/${encodeURIComponent(proposalId)}/confirmation`,
      { method: 'POST', body: JSON.stringify({ accepted }) },
      driverToken
    ),

  getDriverNavigation: (vehicleId: string, driverToken?: string) =>
    request<NavigationView>(`/driver/${encodeURIComponent(vehicleId)}/navigation`, {}, driverToken),

  confirmDriverNavigation: (
    vehicleId: string,
    proposalId: string,
    accepted: boolean,
    driverToken?: string
  ) =>
    request<NavigationView>(
      `/driver/${encodeURIComponent(vehicleId)}/navigation/${encodeURIComponent(proposalId)}/confirmation`,
      { method: 'POST', body: JSON.stringify({ accepted }) },
      driverToken
    ),

  fetchSpeechBlob: async (path: string, token?: string): Promise<string> => {
    const authToken = token ?? useAuthStore.getState().token;
    const res = await fetch(resolveApiUrl(path), {
      headers: authToken ? { Authorization: `Bearer ${authToken}` } : {},
    });
    if (!res.ok) {
      throw new ApiError(res.status, 'Speech synthesis unavailable');
    }
    const blob = await res.blob();
    return URL.createObjectURL(blob);
  },

  getDriverAccounts: () =>
    request<Array<{
      username: string;
      name: string;
      vehicle_id?: string | null;
      offer: {
        trip_id: string;
        vehicle_id: string;
        status: 'PENDING' | 'ACCEPTED' | 'DECLINED';
        decline_reason?: string | null;
      } | null;
    }>>('/api/dispatcher/drivers'),

  // Dispatcher Route Assignment (Origin -> Destination road-snapped)
  assignDispatcherRoute: (
    vehicleId: string,
    body: {
      driver_username?: string;
      route_id: string;
      origin: GeoLocation;
      destination: GeoLocation;
      waypoints?: GeoLocation[];
      full_range_km?: number | null;
      tank_capacity_liters?: number | null;
      battery_capacity_kwh?: number | null;
      max_detour_km?: number;
      minimum_rest_minutes?: number;
      origin_label?: string;
      destination_label?: string;
      driver_notes?: string;
    }
  ) =>
    request<{ route: TripRoute; routing_provider: string; trip: DriverTrip } | { offer: { trip_id: string; driver_username?: string; vehicle_id?: string } }>(
      `/api/dispatcher/vehicles/${encodeURIComponent(vehicleId)}/route`,
      { method: 'PUT', body: JSON.stringify(body) }
    ),

  getTripCode: (vehicleId: string, tripId: string) =>
    request<{ vehicle_id: string; trip_code: string }>(
      `/api/dispatcher/vehicles/${encodeURIComponent(vehicleId)}/trips/${encodeURIComponent(tripId)}/code`,
      { method: 'POST' }
    ),

  cancelTrip: (vehicleId: string, reason?: string) =>
    request<{ cancelled: boolean; trip: DriverTrip | null }>(
      `/api/dispatcher/vehicles/${encodeURIComponent(vehicleId)}/trip/cancel`,
      { method: 'POST', body: JSON.stringify(reason?.trim() ? { reason: reason.trim() } : {}) }
    ),

  redeemTripCode: (vehicleId: string, tripCode: string) =>
    request<{ vehicle_id: string; token: string }>(
      '/api/driver/trip-code/redeem',
      { method: 'POST', body: JSON.stringify({ vehicle_id: vehicleId, trip_code: tripCode }) },
      ''
    ),

  // Road-snapped polyline routing
  snapRouteToRoads: (waypoints: GeoLocation[]) =>
    request<{ provider: string; polyline: GeoLocation[] }>('/api/routing/snap', {
      method: 'POST',
      body: JSON.stringify({ waypoints }),
    }),

  // Simulation
  runSimulation: (body: {
    scenario: 'all' | 'diesel_dry_van_dindigul' | 'bev_range_drop' | 'reefer_cooling_loss_with_tamper';
    include_safety_hazards?: boolean;
    assign_routes?: boolean;
  }) =>
    request<{ simulated: boolean; scenarios: unknown[] }>('/api/simulation/run', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  // Storage & Offline Sync Status
  getStorageStatus: (checkAtlas = true) =>
    request<StorageSyncStatus>(`/api/dispatcher/storage-status?check_atlas=${checkAtlas}`),

  triggerSync: () =>
    request<{
      sync_result: { synced: number; failed: number; skipped_duplicates: number; conflicts: number };
      status: StorageSyncStatus;
    }>('/api/dispatcher/sync', { method: 'POST' }),
};

export function openWebSocket(path: string, token: string): WebSocket {
  const url = new URL(resolveApiUrl(path), window.location.origin);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  if (token.startsWith('staff-')) {
    return new WebSocket(url, ['haulowl.session', token]);
  }
  url.searchParams.set('token', token);
  return new WebSocket(url);
}
