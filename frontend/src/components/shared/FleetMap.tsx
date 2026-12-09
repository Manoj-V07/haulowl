import { useEffect, useMemo, useRef, useState } from 'react';
import maplibregl, { type GeoJSONSource, type StyleSpecification } from 'maplibre-gl';
import {
  Compass,
  Layers,
  Maximize2,
  Minimize2,
  Minus,
  Navigation,
  Plus,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import type {
  CorridorPOI,
  GeoLocation,
  IncidentRecord,
  ProviderResource,
  SafetyHazard,
  VehicleOverview,
} from '@/types/haulowl';

export type MapStyleMode = 'dark-vector' | 'perspective-3d' | 'tactical-grid';

export interface MapLayerVisibility {
  vehicles: boolean;
  routes: boolean;
  incidents: boolean;
  safetyZones: boolean;
  fuelStations: boolean;
  restAreas: boolean;
  resources: boolean;
}

const DEFAULT_LAYERS: MapLayerVisibility = {
  vehicles: true,
  routes: true,
  incidents: true,
  safetyZones: true,
  fuelStations: true,
  restAreas: true,
  resources: true,
};

const TACTICAL_GRID_STYLE: StyleSpecification = {
  version: 8,
  name: 'HaulOwl Tactical Dark',
  sources: {
    'corridor-grid': {
      type: 'geojson',
      data: {
        type: 'FeatureCollection',
        features: [
          // NH-44 Dindigul -> Madurai reference corridor backbone
          {
            type: 'Feature',
            properties: { kind: 'highway' },
            geometry: {
              type: 'LineString',
              coordinates: [
                [77.91, 10.52],
                [77.975, 10.382],
                [77.9803, 10.3673],
                [77.9803, 10.2054],
                [77.966, 10.085],
                [78.04, 10.02],
                [78.1198, 9.9252],
              ],
            },
          },
        ],
      },
    },
  },
  layers: [
    {
      id: 'bg',
      type: 'background',
      paint: { 'background-color': '#080D14' },
    },
    {
      id: 'nh44-corridor',
      type: 'line',
      source: 'corridor-grid',
      paint: {
        'line-color': '#16212D',
        'line-width': 6,
      },
    },
  ],
};

const REMOTE_DARK_STYLE = 'https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json';

interface FleetMapProps {
  vehicles?: VehicleOverview[];
  selectedVehicleId?: string | null;
  onSelectVehicle?: (vehicleId: string) => void;
  incidents?: IncidentRecord[];
  onSelectIncident?: (incidentId: string) => void;
  pois?: CorridorPOI[];
  onSelectPoi?: (poi: CorridorPOI) => void;
  hazards?: SafetyHazard[];
  onSelectHazard?: (hazard: SafetyHazard) => void;
  resources?: ProviderResource[];
  onSelectResource?: (resource: ProviderResource) => void;
  highlightedRoute?: GeoLocation[];
  completedRoute?: GeoLocation[];
  center?: [number, number];
  zoom?: number;
  initialStyle?: MapStyleMode;
  showLayerControl?: boolean;
  showControls?: boolean;
  compact?: boolean;
  className?: string;
  children?: React.ReactNode;
}

export function FleetMap({
  vehicles = [],
  selectedVehicleId,
  onSelectVehicle,
  incidents = [],
  onSelectIncident,
  pois = [],
  onSelectPoi,
  hazards = [],
  onSelectHazard,
  resources = [],
  onSelectResource,
  highlightedRoute,
  completedRoute,
  center = [77.9803, 10.18],
  zoom = 9.2,
  initialStyle = 'dark-vector',
  showLayerControl = true,
  showControls = true,
  compact = false,
  className,
  children,
}: FleetMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const wrapperRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const markersRef = useRef<maplibregl.Marker[]>([]);

  const [styleMode, setStyleMode] = useState<MapStyleMode>(initialStyle);
  const [layersOpen, setLayersOpen] = useState(false);
  const [layers, setLayers] = useState<MapLayerVisibility>(DEFAULT_LAYERS);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [styleReady, setStyleReady] = useState(false);

  const effectiveStyle = useMemo(() => {
    if (styleMode === 'tactical-grid') return TACTICAL_GRID_STYLE;
    return REMOTE_DARK_STYLE;
  }, [styleMode]);

  useEffect(() => {
    if (!containerRef.current) return;
    const map = new maplibregl.Map({
      container: containerRef.current,
      style: effectiveStyle,
      center,
      zoom,
      pitch: styleMode === 'perspective-3d' ? 52 : 0,
      bearing: styleMode === 'perspective-3d' ? -15 : 0,
      attributionControl: false,
    });
    mapRef.current = map;

    let fellBack = false;
    map.on('error', () => {
      if (!fellBack && styleMode !== 'tactical-grid') {
        fellBack = true;
        map.setStyle(TACTICAL_GRID_STYLE);
      }
    });

    map.on('style.load', () => {
      setStyleReady(true);
    });

    return () => {
      setStyleReady(false);
      markersRef.current.forEach((m) => m.remove());
      markersRef.current = [];
      map.remove();
      mapRef.current = null;
    };
    // Re-init map when base style switches
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [effectiveStyle]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    map.easeTo({
      pitch: styleMode === 'perspective-3d' ? 52 : 0,
      bearing: styleMode === 'perspective-3d' ? -15 : 0,
      duration: 450,
    });
  }, [styleMode]);

  // Sync GeoJSON route & hazard polygon layers
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !styleReady) return;

    const routeFeatures: GeoJSON.Feature[] = [];
    if (layers.routes) {
      vehicles.forEach((v) => {
        const poly = v.navigation?.approved_path?.polyline || v.route?.polyline;
        if (poly && poly.length >= 2) {
          routeFeatures.push({
            type: 'Feature',
            properties: {
              kind: v.profile.vehicle_id === selectedVehicleId ? 'selected' : 'planned',
            },
            geometry: {
              type: 'LineString',
              coordinates: poly.map((p) => [p.longitude, p.latitude]),
            },
          });
        }
      });
      if (highlightedRoute && highlightedRoute.length >= 2) {
        routeFeatures.push({
          type: 'Feature',
          properties: { kind: 'selected' },
          geometry: {
            type: 'LineString',
            coordinates: highlightedRoute.map((p) => [p.longitude, p.latitude]),
          },
        });
      }
      if (completedRoute && completedRoute.length >= 2) {
        routeFeatures.push({
          type: 'Feature',
          properties: { kind: 'completed' },
          geometry: {
            type: 'LineString',
            coordinates: completedRoute.map((p) => [p.longitude, p.latitude]),
          },
        });
      }
    }

    const hazardFeatures: GeoJSON.Feature[] = [];
    if (layers.safetyZones) {
      hazards.forEach((h) => {
        if (h.polygon && h.polygon.length >= 3) {
          const ring = h.polygon.map((p) => [p.longitude, p.latitude]);
          ring.push(ring[0]);
          hazardFeatures.push({
            type: 'Feature',
            properties: { kind: h.kind, severity: h.severity },
            geometry: { type: 'Polygon', coordinates: [ring] },
          });
        }
      });
    }

    const routeSource = map.getSource('haulowl-routes') as GeoJSONSource | undefined;
    const routeFc: GeoJSON.FeatureCollection = { type: 'FeatureCollection', features: routeFeatures };
    if (routeSource) {
      routeSource.setData(routeFc);
    } else {
      map.addSource('haulowl-routes', { type: 'geojson', data: routeFc });
      map.addLayer({
        id: 'haulowl-routes-planned',
        type: 'line',
        source: 'haulowl-routes',
        filter: ['==', ['get', 'kind'], 'planned'],
        paint: { 'line-color': '#00C8F5', 'line-width': 2.5, 'line-opacity': 0.45 },
      });
      map.addLayer({
        id: 'haulowl-routes-selected',
        type: 'line',
        source: 'haulowl-routes',
        filter: ['==', ['get', 'kind'], 'selected'],
        paint: { 'line-color': '#00C8F5', 'line-width': 4.5, 'line-opacity': 0.95 },
      });
      map.addLayer({
        id: 'haulowl-routes-completed',
        type: 'line',
        source: 'haulowl-routes',
        filter: ['==', ['get', 'kind'], 'completed'],
        paint: { 'line-color': '#C6F64E', 'line-width': 4.5, 'line-opacity': 0.95 },
      });
    }

    const hazardSource = map.getSource('haulowl-hazards') as GeoJSONSource | undefined;
    const hazardFc: GeoJSON.FeatureCollection = { type: 'FeatureCollection', features: hazardFeatures };
    if (hazardSource) {
      hazardSource.setData(hazardFc);
    } else {
      map.addSource('haulowl-hazards', { type: 'geojson', data: hazardFc });
      map.addLayer({
        id: 'haulowl-hazards-fill',
        type: 'fill',
        source: 'haulowl-hazards',
        paint: {
          'fill-color': ['match', ['get', 'kind'], 'theft', '#EF4444', 'closure', '#EF4444', '#F59E0B'],
          'fill-opacity': 0.2,
        },
      });
      map.addLayer({
        id: 'haulowl-hazards-line',
        type: 'line',
        source: 'haulowl-hazards',
        paint: {
          'line-color': ['match', ['get', 'kind'], 'theft', '#EF4444', 'closure', '#EF4444', '#F59E0B'],
          'line-width': 1.5,
        },
      });
    }
  }, [styleReady, vehicles, selectedVehicleId, highlightedRoute, completedRoute, hazards, layers.routes, layers.safetyZones]);

  // Render interactive markers
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    markersRef.current.forEach((m) => m.remove());
    markersRef.current = [];

    // 1. POIs (Energy, Dining, Parking)
    pois.forEach((poi) => {
      const isEnergy = poi.kind === 'energy';
      const isRest = poi.kind === 'dining' || poi.kind === 'parking';
      if (isEnergy && !layers.fuelStations) return;
      if (isRest && !layers.restAreas) return;

      const el = document.createElement('button');
      el.type = 'button';
      el.title = poi.name;
      const color =
        poi.kind === 'energy'
          ? poi.ports.length > 0
            ? '#C6F64E'
            : '#00C8F5'
          : poi.kind === 'parking'
          ? poi.verified
            ? '#22C55E'
            : '#F59E0B'
          : '#3975FF';
      el.style.cssText = `width:18px;height:18px;border-radius:5px;border:1.5px solid ${color};background:#0B111B;color:${color};font-size:9px;font-family:JetBrains Mono,monospace;display:flex;align-items:center;justify-content:center;cursor:pointer;`;
      el.textContent = poi.kind === 'energy' ? (poi.ports.length > 0 ? '⚡' : 'F') : poi.kind === 'parking' ? 'P' : 'D';
      el.onclick = () => onSelectPoi?.(poi);
      markersRef.current.push(
        new maplibregl.Marker({ element: el })
          .setLngLat([poi.location.longitude, poi.location.latitude])
          .addTo(map)
      );
    });

    // 2. Recovery Resources
    if (layers.resources) {
      resources.forEach((res) => {
        const el = document.createElement('button');
        el.type = 'button';
        el.title = `${res.provider_name} (${res.category})`;
        el.style.cssText =
          'width:18px;height:18px;border-radius:999px;border:1.5px solid #A78BFA;background:#111923;color:#A78BFA;font-size:9px;font-family:JetBrains Mono,monospace;display:flex;align-items:center;justify-content:center;cursor:pointer;';
        el.textContent = 'R';
        el.onclick = () => onSelectResource?.(res);
        markersRef.current.push(
          new maplibregl.Marker({ element: el })
            .setLngLat([res.longitude, res.latitude])
            .addTo(map)
        );
      });
    }

    // 3. Safety Hazards (points)
    if (layers.safetyZones) {
      hazards.forEach((h) => {
        if (!h.point) return;
        const el = document.createElement('button');
        el.type = 'button';
        el.title = `${h.kind.toUpperCase()} (Severity ${h.severity}/5)`;
        const c = h.kind === 'theft' || h.kind === 'closure' || h.severity >= 4 ? '#EF4444' : '#F59E0B';
        el.style.cssText = `width:20px;height:20px;border-radius:4px;transform:rotate(45deg);border:1.5px solid ${c};background:#111923;color:${c};display:flex;align-items:center;justify-content:center;cursor:pointer;box-shadow:0 0 10px ${c}44;`;
        const inner = document.createElement('span');
        inner.style.cssText = 'transform:rotate(-45deg);font-size:10px;font-weight:700;';
        inner.textContent = '!';
        el.appendChild(inner);
        el.onclick = () => onSelectHazard?.(h);
        markersRef.current.push(
          new maplibregl.Marker({ element: el })
            .setLngLat([h.point.longitude, h.point.latitude])
            .addTo(map)
        );
      });
    }

    // 4. Incidents
    if (layers.incidents) {
      incidents.forEach((inc) => {
        if (inc.latitude == null || inc.longitude == null) return;
        const el = document.createElement('button');
        el.type = 'button';
        el.title = `${inc.incident_id}: ${inc.incident_domain}`;
        el.style.cssText =
          'width:22px;height:22px;border-radius:999px;border:2px solid #EF4444;background:rgba(239,68,68,0.22);color:#F1F5F9;font-size:10px;font-weight:700;display:flex;align-items:center;justify-content:center;cursor:pointer;box-shadow:0 0 14px rgba(239,68,68,0.55);';
        el.textContent = '⚠';
        el.onclick = () => onSelectIncident?.(inc.incident_id);
        markersRef.current.push(
          new maplibregl.Marker({ element: el })
            .setLngLat([inc.longitude, inc.latitude])
            .addTo(map)
        );
      });
    }

    // 5. Vehicles
    if (layers.vehicles) {
      vehicles.forEach((v) => {
        const gps = v.telemetry?.gps;
        const fallback = v.route?.polyline[0];
        const lat = gps?.latitude ?? fallback?.latitude;
        const lon = gps?.longitude ?? fallback?.longitude;
        if (lat == null || lon == null) return;

        const isSelected = v.profile.vehicle_id === selectedVehicleId;
        const hasInc = v.open_incidents.length > 0;
        const ringColor = hasInc ? '#EF4444' : isSelected ? '#C6F64E' : '#00C8F5';
        const heading = gps?.heading_deg ?? 0;

        const el = document.createElement('button');
        el.type = 'button';
        el.title = `${v.profile.vehicle_id} (${Math.round(gps?.speed_kmh ?? 0)} km/h)`;
        el.style.cssText = `
          display:flex;align-items:center;gap:4px;padding:3px 7px 3px 5px;border-radius:999px;
          border:1.5px solid ${ringColor};
          background:${isSelected ? '#16212D' : '#0B111B'};
          color:#F1F5F9;font-family:JetBrains Mono,monospace;font-size:10px;font-weight:600;
          box-shadow:0 0 ${isSelected ? '18px' : '10px'} ${ringColor}55;cursor:pointer;
        `;
        const arrow = document.createElement('span');
        arrow.style.cssText = `display:inline-flex;transform:rotate(${heading}deg);color:${ringColor};font-size:11px;line-height:1;`;
        arrow.textContent = '▲';
        const label = document.createElement('span');
        label.textContent = v.profile.vehicle_id;
        el.appendChild(arrow);
        el.appendChild(label);
        el.onclick = () => onSelectVehicle?.(v.profile.vehicle_id);

        markersRef.current.push(
          new maplibregl.Marker({ element: el })
            .setLngLat([lon, lat])
            .addTo(map)
        );
      });
    }
  }, [vehicles, incidents, pois, hazards, resources, selectedVehicleId, layers, onSelectVehicle, onSelectIncident, onSelectPoi, onSelectHazard, onSelectResource]);

  const handleRecenter = () => {
    const map = mapRef.current;
    if (!map) return;
    const coords: [number, number][] = [];
    vehicles.forEach((v) => {
      const gps = v.telemetry?.gps;
      if (gps) coords.push([gps.longitude, gps.latitude]);
      else if (v.route?.polyline[0]) coords.push([v.route.polyline[0].longitude, v.route.polyline[0].latitude]);
    });
    if (highlightedRoute) highlightedRoute.forEach((p) => coords.push([p.longitude, p.latitude]));
    if (coords.length >= 2) {
      const bounds = coords.reduce(
        (b, c) => b.extend(c),
        new maplibregl.LngLatBounds(coords[0], coords[0])
      );
      map.fitBounds(bounds, { padding: 55, maxZoom: 13, duration: 500 });
    } else if (coords.length === 1) {
      map.flyTo({ center: coords[0], zoom: 12, duration: 500 });
    } else {
      map.flyTo({ center, zoom, duration: 500 });
    }
  };

  const toggleFullscreen = async () => {
    if (!wrapperRef.current) return;
    if (!document.fullscreenElement) {
      await wrapperRef.current.requestFullscreen().catch(() => {});
      setIsFullscreen(true);
    } else {
      await document.exitFullscreen().catch(() => {});
      setIsFullscreen(false);
    }
  };

  return (
    <div
      ref={wrapperRef}
      className={cn(
        'relative overflow-hidden rounded-[10px] border border-[#202C39] bg-[#080D14]',
        compact ? 'min-h-[240px]' : 'min-h-[380px]',
        className
      )}
    >
      <div ref={containerRef} className="h-full w-full" />

      {/* Top-Left Layer Controls (EnRoute style) */}
      {showLayerControl && (
        <div className="absolute left-3 top-3 z-10 flex flex-col gap-1.5">
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setLayersOpen((v) => !v)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#202C39] bg-[#111923]/95 px-2.5 py-1.5 text-xs font-medium text-[#F1F5F9] shadow-lg hover:border-[#00C8F5]/45"
            >
              <Layers className="h-3.5 w-3.5 text-[#00C8F5]" />
              Data Layers
            </button>
            <button
              type="button"
              onClick={() =>
                setStyleMode((m) =>
                  m === 'dark-vector'
                    ? 'perspective-3d'
                    : m === 'perspective-3d'
                    ? 'tactical-grid'
                    : 'dark-vector'
                )
              }
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#202C39] bg-[#111923]/95 px-2.5 py-1.5 font-mono-tech text-[11px] text-[#94A3B8] shadow-lg hover:border-[#00C8F5]/45 hover:text-[#F1F5F9]"
              title="Switch map style / 3D perspective"
            >
              <Compass className="h-3.5 w-3.5 text-[#C6F64E]" />
              {styleMode === 'perspective-3d'
                ? '3D Tilt'
                : styleMode === 'tactical-grid'
                ? 'Tactical'
                : 'Dark Map'}
            </button>
          </div>

          {layersOpen && (
            <div className="w-48 rounded-[10px] border border-[#202C39] bg-[#111923]/95 p-2.5 shadow-2xl">
              <p className="mb-1.5 font-mono-tech text-[10px] uppercase tracking-wider text-[#64748B]">
                Map Overlays
              </p>
              {(
                [
                  ['vehicles', 'Fleet Vehicles'],
                  ['routes', 'Active Routes'],
                  ['incidents', 'Incidents'],
                  ['safetyZones', 'Safety & Risk Zones'],
                  ['fuelStations', 'Fuel & Chargers'],
                  ['restAreas', 'Dining & Parking'],
                  ['resources', 'Recovery Assets'],
                ] as const
              ).map(([key, label]) => (
                <label
                  key={key}
                  className="flex cursor-pointer items-center gap-2 rounded px-1.5 py-1 text-xs text-[#F1F5F9] hover:bg-[#16212D]"
                >
                  <input
                    type="checkbox"
                    checked={layers[key]}
                    onChange={(e) => setLayers((prev) => ({ ...prev, [key]: e.target.checked }))}
                    className="h-3.5 w-3.5 rounded border-[#202C39] accent-[#3975FF]"
                  />
                  <span>{label}</span>
                </label>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Top-Right Zoom & Map Controls */}
      {showControls && (
        <div className="absolute right-3 top-3 z-10 flex flex-col gap-1.5">
          <div className="flex flex-col overflow-hidden rounded-lg border border-[#202C39] bg-[#111923]/95 shadow-lg">
            <button
              type="button"
              aria-label="Zoom in"
              onClick={() => mapRef.current?.zoomIn()}
              className="flex h-7 w-7 items-center justify-center border-b border-[#202C39] text-[#F1F5F9] hover:bg-[#16212D]"
            >
              <Plus className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              aria-label="Zoom out"
              onClick={() => mapRef.current?.zoomOut()}
              className="flex h-7 w-7 items-center justify-center border-b border-[#202C39] text-[#F1F5F9] hover:bg-[#16212D]"
            >
              <Minus className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              aria-label="Recenter map"
              onClick={handleRecenter}
              className="flex h-7 w-7 items-center justify-center border-b border-[#202C39] text-[#00C8F5] hover:bg-[#16212D]"
              title="Fit active vehicles & routes"
            >
              <Navigation className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              aria-label="Toggle fullscreen"
              onClick={toggleFullscreen}
              className="flex h-7 w-7 items-center justify-center text-[#94A3B8] hover:bg-[#16212D] hover:text-[#F1F5F9]"
            >
              {isFullscreen ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
            </button>
          </div>
        </div>
      )}

      {children}
    </div>
  );
}
