import { Platform } from 'react-native';
import type {
  AuthConfigResponse,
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

export function defaultBaseUrl(): string {
  if (Platform.OS === 'android') {
    return 'http://10.0.2.2:8000';
  }
  return 'http://localhost:8000';
}

export function normalizeBaseUrl(url: string): string {
  return url.trim().replace(/\/+$/, '');
}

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

  const res = await fetch(`${cleanBase}${path}`, {
    ...options,
    headers,
  });

  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const payload = await res.json();
      detail = payload.detail || JSON.stringify(payload);
    } catch {
      detail = res.statusText || detail;
    }
    throw new ApiError(res.status, detail);
  }

  const contentType = res.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    return (await res.json()) as T;
  }
  return (await res.text()) as unknown as T;
}

export const driverApi = {
  getAuthConfig: (baseUrl: string) =>
    request<AuthConfigResponse>(baseUrl, '/api/auth/config'),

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
