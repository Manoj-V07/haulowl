import type {
  DriverIncidentItem,
  DriverOverview,
  DriverTrip,
  GeoLocation,
  IncidentDomain,
  Language,
  NavigationView,
  StopCard,
} from '../types/haulowl';

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
    this.detail = detail;
  }
}

export function normalizeBaseUrl(url: string): string {
  return url.trim().replace(/\/+$/, '');
}

export const API_BASE_URL = normalizeBaseUrl(process.env.EXPO_PUBLIC_API_BASE_URL ?? '')
  || 'https://haulowl-api.onrender.com';

async function request<T>(
  baseUrl: string,
  path: string,
  options: RequestInit = {},
  token?: string
): Promise<T> {
  const cleanBase = normalizeBaseUrl(baseUrl);
  const headers: Record<string, string> = {
    ...(options.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  if (options.body && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json';
  }

  let res: Response;
  try {
    res = await fetch(`${cleanBase}${path}`, { ...options, headers });
  } catch {
    throw new ApiError(0, 'Unable to connect to HaulOwl. Check your connection and try again.');
  }

  if (!res.ok) {
    const payload = res.status < 500 ? await res.json().catch(() => null) : null;
    const rawDetail = typeof payload?.detail === 'string' && payload.detail ? payload.detail : '';
    const detail =
      res.status === 404 && (!rawDetail || rawDetail === 'Not Found')
        ? `Not Found on ${cleanBase}. Check the server URL in settings (gear icon) — if your trip or driver routes are running locally, switch from Render to your local backend URL.`
        : rawDetail || 'HaulOwl could not complete the request. Please try again.';
    throw new ApiError(res.status, detail);
  }

  const contentType = res.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    return (await res.json()) as T;
  }
  return (await res.text()) as unknown as T;
}

export type DriverAccountSession = { baseUrl: string; token: string; language: Language };

export type DriverNotification = {
  id: string;
  kind: 'trip_offer' | 'dispatch_event';
  status?: 'PENDING' | 'ACCEPTED' | 'DECLINED';
  event_type?: string;
  trip_id?: string;
  vehicle_id?: string;
  origin_label?: string | null;
  destination_label?: string | null;
  driver_notes?: string | null;
  title: string;
  message: string;
  created_at?: string | null;
};

export type DriverAccount = {
  name: string;
  username: string;
  vehicle_id?: string | null;
  can_open_trip?: boolean;
  offer: {
    trip_id: string;
    vehicle_id: string;
    origin_label: string;
    destination_label: string;
    driver_notes: string | null;
    decline_reason?: string | null;
    created_at?: string | null;
    status: 'PENDING' | 'ACCEPTED' | 'DECLINED' | 'CANCELLED';
  } | null;
  nearby_transfers?: { incident_id: string; vehicle_id: string; distance_km: number }[];
  trip_history?: DriverTrip[];
  notifications?: DriverNotification[];
};

export const driverApi = {
  authenticateAccount: (
    baseUrl: string,
    username: string,
    password: string,
    name?: string,
    vehicleId?: string
  ) =>
    request<{ token: string }>(baseUrl, name === undefined ? '/api/auth/drivers/login' : '/api/auth/drivers/register', {
      method: 'POST',
      body: JSON.stringify({
        username,
        password,
        name,
        ...(vehicleId ? { vehicle_id: vehicleId } : {}),
      }),
    }),

  getAccount: ({ baseUrl, token }: DriverAccountSession) =>
    request<DriverAccount>(baseUrl, '/api/driver-account', {}, token),

  volunteerTransfer: ({ baseUrl, token }: DriverAccountSession, incidentId: string) =>
    request(baseUrl, `/api/driver-account/transfers/${encodeURIComponent(incidentId)}`, { method: 'POST' }, token),

  logoutAccount: ({ baseUrl, token }: DriverAccountSession) =>
    request(baseUrl, '/api/auth/drivers/logout', { method: 'POST' }, token),

  respondToOffer: (
    { baseUrl, token }: DriverAccountSession,
    tripId: string,
    accepted: boolean,
    reason?: string
  ) =>
    request<DriverAccount>(baseUrl, `/api/driver-account/offers/${encodeURIComponent(tripId)}/decision`, {
      method: 'POST',
      body: JSON.stringify({
        accepted,
        ...(reason?.trim() ? { reason: reason.trim() } : {}),
      }),
    }, token),

  redeemTripCode: (baseUrl: string, vehicleId: string, tripCode: string) =>
    request<{ vehicle_id: string; token: string }>(baseUrl, '/api/driver/trip-code/redeem', {
      method: 'POST',
      body: JSON.stringify({ vehicle_id: vehicleId.trim(), trip_code: tripCode.trim() }),
    }),

  verifyDriverAuth: (baseUrl: string, vehicleId: string, token: string) =>
    request<{
      authenticated: boolean;
      role: string;
      vehicle_id: string | null;
      capabilities: Record<string, boolean>;
    }>(baseUrl, '/api/auth/verify', {
      method: 'POST',
      body: JSON.stringify({
        token,
        role_hint: 'driver',
        vehicle_id: vehicleId,
      }),
    }),

  getDriverOverview: (baseUrl: string, vehicleId: string, token: string) =>
    request<DriverOverview>(
      baseUrl,
      `/api/driver/${encodeURIComponent(vehicleId)}/overview`,
      {},
      token
    ),

  startTrip: (baseUrl: string, vehicleId: string, token: string, notes?: string) =>
    request<{ trip: DriverTrip }>(
      baseUrl,
      `/api/driver/${encodeURIComponent(vehicleId)}/trip/start`,
      {
        method: 'POST',
        body: JSON.stringify(notes ? { notes } : {}),
      },
      token
    ),

  cancelTrip: (baseUrl: string, vehicleId: string, token: string, reason?: string) =>
    request<{ cancelled: boolean; trip: DriverTrip | null }>(
      baseUrl,
      `/api/driver/${encodeURIComponent(vehicleId)}/trip/cancel`,
      {
        method: 'POST',
        body: JSON.stringify(reason?.trim() ? { reason: reason.trim() } : {}),
      },
      token
    ),

  completeTrip: (
    baseUrl: string,
    vehicleId: string,
    token: string,
    payload: {
      completion_notes?: string;
      pod_reference?: string;
      odometer_km?: number;
      location?: GeoLocation;
    }
  ) =>
    request<{ trip: DriverTrip }>(
      baseUrl,
      `/api/driver/${encodeURIComponent(vehicleId)}/trip/complete`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
      token
    ),

  sendTelemetry: (
    baseUrl: string,
    vehicleId: string,
    token: string,
    payload: {
      location: GeoLocation;
      ignition_on?: boolean;
      fuel_level_liters?: number;
      battery_soc_pct?: number;
      estimated_range_km?: number;
      cargo_temp_c?: number;
    }
  ) =>
    request<{ disposition: string }>(
      baseUrl,
      `/api/driver/${encodeURIComponent(vehicleId)}/telemetry`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
      token
    ),

  submitProblemReport: (
    baseUrl: string,
    vehicleId: string,
    token: string,
    payload: {
      text: string;
      language: Language;
      reported_domain?: IncidentDomain;
      immobilized?: boolean;
      roadside_hazard?: boolean;
      location?: GeoLocation;
    }
  ) =>
    request<{ report_id: string; dispositions: string[] }>(
      baseUrl,
      `/api/driver/${encodeURIComponent(vehicleId)}/report`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
      token
    ),

  getDriverIncidents: (baseUrl: string, vehicleId: string, token: string) =>
    request<DriverIncidentItem[]>(
      baseUrl,
      `/api/driver/${encodeURIComponent(vehicleId)}/incidents`,
      {},
      token
    ),

  resolveIncident: (
    baseUrl: string,
    vehicleId: string,
    token: string,
    incidentId: string,
    notes?: string
  ) =>
    request<{ incident: DriverIncidentItem['incident']; resumed: boolean }>(
      baseUrl,
      `/api/driver/${encodeURIComponent(vehicleId)}/incidents/${encodeURIComponent(incidentId)}/resolve`,
      {
        method: 'POST',
        body: JSON.stringify(notes ? { notes } : {}),
      },
      token
    ),

  requestStopsText: (
    baseUrl: string,
    vehicleId: string,
    token: string,
    text: string,
    language: Language
  ) =>
    request<StopCard>(
      baseUrl,
      `/driver/${encodeURIComponent(vehicleId)}/stops/text`,
      {
        method: 'POST',
        body: JSON.stringify({ text, language }),
      },
      token
    ),

  confirmStop: (
    baseUrl: string,
    vehicleId: string,
    token: string,
    proposalId: string,
    accepted: boolean
  ) =>
    request<StopCard>(
      baseUrl,
      `/driver/${encodeURIComponent(vehicleId)}/stops/${encodeURIComponent(proposalId)}/confirmation`,
      {
        method: 'POST',
        body: JSON.stringify({ accepted }),
      },
      token
    ),

  confirmNavigation: (
    baseUrl: string,
    vehicleId: string,
    token: string,
    proposalId: string,
    accepted: boolean
  ) =>
    request<NavigationView>(
      baseUrl,
      `/driver/${encodeURIComponent(vehicleId)}/navigation/${encodeURIComponent(proposalId)}/confirmation`,
      {
        method: 'POST',
        body: JSON.stringify({ accepted }),
      },
      token
    ),
};

export function createDriverWebSocketUrl(
  baseUrl: string,
  vehicleId: string,
  token: string
): string {
  const clean = normalizeBaseUrl(baseUrl);
  const wsBase = clean.replace(/^http:\/\//i, 'ws://').replace(/^https:\/\//i, 'wss://');
  return `${wsBase}/api/driver/${encodeURIComponent(vehicleId)}/ws?token=${encodeURIComponent(token)}`;
}
