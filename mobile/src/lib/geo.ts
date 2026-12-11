import type { GeoLocation } from '../types/haulowl';

export function haversineKm(a: GeoLocation, b: GeoLocation): number {
  const toRad = (deg: number) => (deg * Math.PI) / 180;
  const R = 6371;
  const dLat = toRad(b.latitude - a.latitude);
  const dLon = toRad(b.longitude - a.longitude);
  const lat1 = toRad(a.latitude);
  const lat2 = toRad(b.latitude);
  const h =
    Math.sin(dLat / 2) * Math.sin(dLat / 2) +
    Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLon / 2) * Math.sin(dLon / 2);
  return 2 * R * Math.atan2(Math.sqrt(h), Math.sqrt(1 - h));
}

export function routeTotalKm(polyline?: GeoLocation[] | null): number {
  if (!polyline || polyline.length < 2) return 0;
  let total = 0;
  for (let i = 1; i < polyline.length; i += 1) {
    total += haversineKm(polyline[i - 1], polyline[i]);
  }
  return total;
}

export function formatRelativeTime(iso?: string | null): string {
  if (!iso) return '—';
  const target = new Date(iso).getTime();
  if (Number.isNaN(target)) return '—';
  const diffMin = Math.round((target - Date.now()) / 60000);
  if (Math.abs(diffMin) < 1) return 'now';
  if (diffMin > 0) {
    if (diffMin < 60) return `in ${diffMin}m`;
    const hrs = Math.floor(diffMin / 60);
    const mins = diffMin % 60;
    return mins > 0 ? `in ${hrs}h ${mins}m` : `in ${hrs}h`;
  }
  const abs = Math.abs(diffMin);
  if (abs < 60) return `${abs}m ago`;
  const hrs = Math.floor(abs / 60);
  const mins = abs % 60;
  return mins > 0 ? `${hrs}h ${mins}m ago` : `${hrs}h ago`;
}

export function formatShortTime(iso?: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

export function formatIndianVehicleReg(raw: string): string {
  const clean = raw.toUpperCase().replace(/[^A-Z0-9]/g, '');
  if (!clean) return '';
  const match = clean.match(/^([A-Z]{1,2})(\d{1,2})?([A-Z]{1,3})?(\d{1,4})?(.*)$/);
  if (!match) return clean;
  const parts = [match[1], match[2], match[3], match[4]].filter(Boolean);
  if (match[5]) parts.push(match[5]);
  return parts.join('-');
}
