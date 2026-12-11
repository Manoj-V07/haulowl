import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';
import type {
  GeoLocation,
  IncidentDomain,
  IncidentStatus,
  Powertrain,
  UrgencyTier,
  VehicleOverview,
} from '@/types/haulowl';

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const ts = new Date(iso).getTime();
  if (Number.isNaN(ts)) return '—';
  const diffSec = Math.round((Date.now() - ts) / 1000);
  const abs = Math.abs(diffSec);
  if (abs < 10) return 'just now';
  if (abs < 60) return diffSec >= 0 ? `${abs}s ago` : `in ${abs}s`;
  const mins = Math.round(abs / 60);
  if (mins < 60) return diffSec >= 0 ? `${mins}m ago` : `in ${mins}m`;
  const hrs = Math.round(mins / 60);
  if (hrs < 24) return diffSec >= 0 ? `${hrs}h ago` : `in ${hrs}h`;
  const days = Math.round(hrs / 24);
  return diffSec >= 0 ? `${days}d ago` : `in ${days}d`;
}

export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}

export function formatCurrencyINR(amount: number | null | undefined): string {
  if (amount == null) return '—';
  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency: 'INR',
    maximumFractionDigits: 0,
  }).format(amount);
}

export function haversineKm(a: GeoLocation, b: GeoLocation): number {
  const toRad = (deg: number) => (deg * Math.PI) / 180;
  const dLat = toRad(b.latitude - a.latitude);
  const dLon = toRad(b.longitude - a.longitude);
  const sinLat = Math.sin(dLat / 2);
  const sinLon = Math.sin(dLon / 2);
  const h =
    sinLat * sinLat +
    Math.cos(toRad(a.latitude)) * Math.cos(toRad(b.latitude)) * sinLon * sinLon;
  return 6371 * 2 * Math.asin(Math.min(1, Math.sqrt(h)));
}

export function routeTotalKm(polyline: GeoLocation[] | null | undefined): number {
  if (!polyline || polyline.length < 2) return 0;
  let total = 0;
  for (let i = 1; i < polyline.length; i += 1) {
    total += haversineKm(polyline[i - 1], polyline[i]);
  }
  return total;
}

export function estimateDeliveryWindowHours(
  origin: GeoLocation,
  destination: GeoLocation
): { straightKm: number; roadKm: number; recommendedHours: number } {
  const straightKm = haversineKm(origin, destination);
  const roadKm = straightKm * 1.25;
  const recommendedHours = Math.min(168, Math.max(2, Math.ceil(roadKm / 45 + 1.5)));
  return { straightKm, roadKm, recommendedHours };
}

export function isTelemetryStale(lastTick: string | null | undefined, maxAgeSec = 120): boolean {
  if (!lastTick) return true;
  const age = (Date.now() - new Date(lastTick).getTime()) / 1000;
  return age > maxAgeSec;
}

export function vehicleOperationalStatus(v: VehicleOverview): {
  label: string;
  tone: 'success' | 'warning' | 'critical' | 'cyan' | 'muted';
} {
  if (v.open_incidents.length > 0) {
    const hasUrgent = v.open_incidents.some(
      (i) => i.risk?.urgency_tier === 'URGENT' || i.risk?.urgency_tier === 'HIGH'
    );
    return {
      label: hasUrgent ? 'Incident Critical' : 'Incident Active',
      tone: hasUrgent ? 'critical' : 'warning',
    };
  }
  if (v.navigation?.confirmed_deviation) {
    return { label: 'Off Route', tone: 'warning' };
  }
  const speed = v.telemetry?.gps?.speed_kmh ?? 0;
  if (speed > 2) {
    return { label: 'En Route', tone: 'success' };
  }
  if (v.route) {
    return { label: 'Stopped on Route', tone: 'cyan' };
  }
  return { label: 'Idle / Ready', tone: 'muted' };
}

export function urgencyMeta(tier: UrgencyTier | undefined): {
  label: string;
  bg: string;
  text: string;
  border: string;
  dot: string;
} {
  switch (tier) {
    case 'URGENT':
      return {
        label: 'URGENT',
        bg: 'bg-[#EF4444]/15',
        text: 'text-[#EF4444]',
        border: 'border-[#EF4444]/40',
        dot: 'bg-[#EF4444]',
      };
    case 'HIGH':
      return {
        label: 'HIGH',
        bg: 'bg-[#F59E0B]/15',
        text: 'text-[#F59E0B]',
        border: 'border-[#F59E0B]/40',
        dot: 'bg-[#F59E0B]',
      };
    case 'MEDIUM':
      return {
        label: 'MEDIUM',
        bg: 'bg-[#00C8F5]/15',
        text: 'text-[#00C8F5]',
        border: 'border-[#00C8F5]/40',
        dot: 'bg-[#00C8F5]',
      };
    default:
      return {
        label: tier ?? 'LOW',
        bg: 'bg-[#22C55E]/15',
        text: 'text-[#22C55E]',
        border: 'border-[#22C55E]/40',
        dot: 'bg-[#22C55E]',
      };
  }
}

export function incidentStatusMeta(status: IncidentStatus): {
  label: string;
  cls: string;
} {
  switch (status) {
    case 'OPEN':
      return { label: 'OPEN', cls: 'bg-[#EF4444]/15 text-[#EF4444] border-[#EF4444]/35' };
    case 'ASSESSED':
      return { label: 'ASSESSED', cls: 'bg-[#F59E0B]/15 text-[#F59E0B] border-[#F59E0B]/35' };
    case 'PLANNING':
      return { label: 'PLANNING', cls: 'bg-[#A78BFA]/15 text-[#A78BFA] border-[#A78BFA]/35' };
    case 'EXECUTING':
      return { label: 'EXECUTING', cls: 'bg-[#00C8F5]/15 text-[#00C8F5] border-[#00C8F5]/35' };
    case 'CLOSED':
      return { label: 'CLOSED', cls: 'bg-[#22C55E]/15 text-[#22C55E] border-[#22C55E]/35' };
  }
}

export function domainLabel(domain: IncidentDomain): string {
  switch (domain) {
    case 'MECHANICAL_BREAKDOWN':
      return 'Mechanical Breakdown';
    case 'ENERGY_RANGE_RISK':
      return 'Energy / Range Risk';
    case 'CARGO_THERMAL_FAULT':
      return 'Cargo Thermal Fault';
    case 'SECURITY_TAMPER':
      return 'Security / Tamper';
    case 'ROUTE_SAFETY_DELAY':
      return 'Route Safety Delay';
  }
}

export function powertrainLabel(pt: Powertrain): string {
  return pt === 'BEV' ? 'Battery Electric' : pt;
}

/**
 * Formats Indian commercial vehicle registration inputs like "tn66ax4307"
 * into standard hyphenated format "TN-66-AX-4307".
 */
export function formatIndianVehicleReg(raw: string): string {
  const clean = raw.toUpperCase().replace(/[^A-Z0-9]/g, '');
  if (!clean) return '';
  const match = clean.match(/^([A-Z]{1,2})(\d{1,2})?([A-Z]{1,3})?(\d{1,4})?(.*)$/);
  if (!match) return clean;
  const parts = [match[1], match[2], match[3], match[4]].filter(Boolean);
  if (match[5]) parts.push(match[5]);
  return parts.join('-');
}

export interface CorridorHub {
  name: string;
  latitude: number;
  longitude: number;
}

export const CORRIDOR_HUBS: CorridorHub[] = [
  { name: 'Dindigul', latitude: 10.3673, longitude: 77.9803 },
  { name: 'Madurai', latitude: 9.9252, longitude: 78.1198 },
  { name: 'Coimbatore', latitude: 11.0168, longitude: 76.9558 },
  { name: 'Salem', latitude: 11.6643, longitude: 78.146 },
  { name: 'Trichy', latitude: 10.7905, longitude: 78.7047 },
  { name: 'Chennai', latitude: 13.0827, longitude: 80.2707 },
  { name: 'Karur', latitude: 10.9601, longitude: 78.0766 },
  { name: 'Erode', latitude: 11.341, longitude: 77.7172 },
  { name: 'Namakkal', latitude: 11.2189, longitude: 78.1677 },
  { name: 'Hosur', latitude: 12.7409, longitude: 77.8253 },
  { name: 'Bengaluru', latitude: 12.9716, longitude: 77.5946 },
  { name: 'Tirunelveli', latitude: 8.7139, longitude: 77.7567 },
  { name: 'Thoothukudi', latitude: 8.7642, longitude: 78.1348 },
  { name: 'Vellore', latitude: 12.9165, longitude: 79.1325 },
];

