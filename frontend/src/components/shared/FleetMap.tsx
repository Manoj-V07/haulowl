import { useEffect, useMemo, useRef, useState } from 'react';
import maplibregl, { type GeoJSONSource, type StyleSpecification } from 'maplibre-gl';
import {
  Compass,
  Layers,
  Map as MapIcon,
  Maximize2,
  Minimize2,
  Minus,
  Navigation,
  Plus,
  Route as RouteIcon,
} from 'lucide-react';
import { api } from '@/lib/api';
import { cn } from '@/lib/utils';
import type {
  CorridorPOI,
  GeoLocation,
  IncidentRecord,
  ProviderResource,
  SafetyHazard,
  VehicleOverview,
  Waypoint,
} from '@/types/haulowl';

export type MapStyleMode =
  | 'road-detail'
  | 'dark-vector'
  | 'perspective-3d'
  | 'satellite'
  | 'tactical-grid';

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
          {
            type: 'Feature',
            properties: { kind: 'highway' },
            geometry: {
              type: 'LineString',
              coordinates: [
                [77.91215, 10.51945], [77.94238, 10.50646], [77.94719, 10.46161],
                [77.95925, 10.40135], [77.96698, 10.37878], [77.98028, 10.36733],
                [77.97697, 10.3632], [77.96618, 10.35537], [77.95309, 10.34902],
                [77.95028, 10.31931], [77.93855, 10.29619], [77.92762, 10.2827],
                [77.93303, 10.26872], [77.9161, 10.26649], [77.90717, 10.21664],
                [77.91826, 10.16589], [77.93404, 10.11756], [77.96608, 10.08486],
                [77.9924, 10.05397], [78.0163, 10.02087], [78.03698, 10.02161],
                [78.06543, 10.01364], [78.08858, 10.00459], [78.09974, 9.98716],
                [78.09846, 9.95734], [78.11164, 9.93649], [78.1198, 9.92521],
              ],
            },
          },
        ],
      },
    },
  },
  layers: [
    { id: 'bg', type: 'background', paint: { 'background-color': '#080D14' } },
    { id: 'nh44-corridor', type: 'line', source: 'corridor-grid', paint: { 'line-color': '#16212D', 'line-width': 6 } },
  ],
};

const SATELLITE_STYLE: StyleSpecification = {
  version: 8,
  name: 'Satellite Hybrid',
  sources: {
    esri: {
      type: 'raster',
      tiles: ['https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'],
      tileSize: 256,
    },
  },
  layers: [{ id: 'esri-sat', type: 'raster', source: 'esri' }],
};

const OPENFREEMAP_LIBERTY_STYLE = 'https://tiles.openfreemap.org/styles/liberty';
const CARTO_DARK_STYLE = 'https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json';

function createTruckMarkerSvg(color: string, isSelected: boolean): string {
  const glow = isSelected
    ? `filter:drop-shadow(0 0 6px ${color});`
    : 'filter:drop-shadow(0 2px 4px rgba(0,0,0,0.75));';
  return `
    <svg viewBox="0 0 28 48" width="22" height="38" style="${glow}">
      <rect x="4" y="14" width="20" height="30" rx="3" fill="#E2E8F0" stroke="#0F172A" stroke-width="1.6"/>
      <rect x="6.5" y="17" width="15" height="24" rx="1.5" fill="#F8FAFC"/>
      <line x1="6.5" y1="29" x2="21.5" y2="29" stroke="#CBD5E1" stroke-width="1"/>
      <path d="M5 13 L5 6 C5 3.8 6.8 2 9 2 L19 2 C21.2 2 23 3.8 23 6 L23 13 Z" fill="${color}" stroke="#0F172A" stroke-width="1.6"/>
      <path d="M7.2 8.5 L8.4 4.8 L19.6 4.8 L20.8 8.5 Z" fill="#0B111B"/>
      <rect x="2" y="6" width="2.5" height="4" rx="1" fill="#0F172A"/>
      <rect x="23.5" y="6" width="2.5" height="4" rx="1" fill="#0F172A"/>
    </svg>
  `;
}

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
  waypoints?: Waypoint[];
  onlySelectedRoute?: boolean;
  center?: [number, number];
  zoom?: number;
  initialStyle?: MapStyleMode;
  showLayerControl?: boolean;
  showControls?: boolean;
  showSpeedometer?: boolean;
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
  waypoints = [],
  onlySelectedRoute = false,
  center = [77.9803, 10.18],
  zoom = 9.5,
  initialStyle = 'dark-vector',
  showLayerControl = true,
  showControls = true,
  showSpeedometer = false,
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
  const [loadedStyle, setLoadedStyle] = useState<string | StyleSpecification | null>(null);
  const activeStyleRef = useRef<string | StyleSpecification | null>(null);
  const [snappedRoutes, setSnappedRoutes] = useState<Record<string, GeoLocation[]>>({});
  const [snappedHighlight, setSnappedHighlight] = useState<GeoLocation[] | null>(null);
  const lastFocusedVehicleRef = useRef<string | null>(null);
  const initialBoundsFittedRef = useRef<boolean>(false);

  const selectedVehicle = useMemo(
    () => vehicles.find((v) => v.profile.vehicle_id === selectedVehicleId) ?? null,
    [vehicles, selectedVehicleId]
  );

  // Auto-snap sparse vehicle routes (< 10 points) to real road geometry
  useEffect(() => {
    let cancelled = false;
    vehicles.forEach((v) => {
      if (v.route_simulation_status) return;
      const vid = v.profile.vehicle_id;
      const poly = v.navigation?.approved_path?.polyline || v.route?.polyline;
      if (!poly || poly.length < 2 || poly.length >= 10) return;
      if (snappedRoutes[vid]) return;
      api
        .snapRouteToRoads(poly)
        .then((res) => {
          if (!cancelled && res.polyline.length >= 2) {
            setSnappedRoutes((prev) => ({ ...prev, [vid]: res.polyline }));
          }
        })
        .catch(() => {});
    });
    return () => {
      cancelled = true;
    };
  }, [vehicles, snappedRoutes]);

  useEffect(() => {
    let cancelled = false;
    if (!highlightedRoute || highlightedRoute.length < 2 || highlightedRoute.length >= 10) {
      setSnappedHighlight(null);
      return;
    }
    api
      .snapRouteToRoads(highlightedRoute)
      .then((res) => {
        if (!cancelled && res.polyline.length >= 2) {
          setSnappedHighlight(res.polyline);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [highlightedRoute]);

  const effectiveStyle = useMemo(() => {
    if (styleMode === 'tactical-grid') return TACTICAL_GRID_STYLE;
    if (styleMode === 'satellite') return SATELLITE_STYLE;
    if (styleMode === 'road-detail') return OPENFREEMAP_LIBERTY_STYLE;
    return CARTO_DARK_STYLE;
  }, [styleMode]);

  useEffect(() => {
    if (!containerRef.current) return;
    activeStyleRef.current = effectiveStyle;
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
      if (!fellBack && activeStyleRef.current !== TACTICAL_GRID_STYLE) {
        fellBack = true;
        setStyleMode('tactical-grid');
      }
    });

    const markLoaded = () => {
      if (map.isStyleLoaded()) {
        setStyleReady(true);
        setLoadedStyle(activeStyleRef.current);
      }
    };

    map.on('style.load', markLoaded);
    map.on('styledata', markLoaded);
    map.on('idle', markLoaded);

    return () => {
      setStyleReady(false);
      setLoadedStyle(null);
      markersRef.current.forEach((m) => m.remove());
      markersRef.current = [];
      map.remove();
      mapRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Switch basemap style cleanly in-place, preserving camera position & zoom
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (activeStyleRef.current === effectiveStyle) return;
    activeStyleRef.current = effectiveStyle;
    setStyleReady(false);
    setLoadedStyle(null);
    map.setStyle(effectiveStyle, { diff: false });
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

  // Zoom and focus smoothly onto the newly selected truck
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (!selectedVehicleId) {
      lastFocusedVehicleRef.current = null;
      return;
    }
    if (lastFocusedVehicleRef.current === selectedVehicleId) return;
    const v = vehicles.find((item) => item.profile.vehicle_id === selectedVehicleId);
    if (!v) return;
    const gps = v.telemetry?.gps;
    const incLoc = v.open_incidents.find((i) => i.latitude != null && i.longitude != null);
    const fallback = v.route?.polyline[0];
    const lat = gps?.latitude ?? incLoc?.latitude ?? fallback?.latitude;
    const lon = gps?.longitude ?? incLoc?.longitude ?? fallback?.longitude;
    if (lat == null || lon == null) return;

    lastFocusedVehicleRef.current = selectedVehicleId;
    map.flyTo({
      center: [lon, lat],
      zoom: Math.max(map.getZoom(), 11.8),
      duration: 650,
    });
  }, [selectedVehicleId, vehicles]);

  // Auto-fit map bounds to show all trucks when vehicles first load (with none selected)
  useEffect(() => {
    const map = mapRef.current;
    if (!map || initialBoundsFittedRef.current || selectedVehicleId || vehicles.length === 0) return;
    const coords: [number, number][] = [];
    vehicles.forEach((v) => {
      const gps = v.telemetry?.gps;
      const incLoc = v.open_incidents.find((i) => i.latitude != null && i.longitude != null);
      const fallback = v.route?.polyline[0];
      const lat = gps?.latitude ?? incLoc?.latitude ?? fallback?.latitude;
      const lon = gps?.longitude ?? incLoc?.longitude ?? fallback?.longitude;
      if (lat != null && lon != null) coords.push([lon, lat]);
    });
    if (coords.length === 0) return;
    initialBoundsFittedRef.current = true;
    if (coords.length >= 2) {
      const bounds = coords.reduce(
        (b, c) => b.extend(c),
        new maplibregl.LngLatBounds(coords[0], coords[0])
      );
      map.fitBounds(bounds, { padding: 70, maxZoom: 12, duration: 500 });
    } else {
      map.flyTo({ center: coords[0], zoom: 11.2, duration: 500 });
    }
  }, [vehicles, selectedVehicleId]);

  // Sync GeoJSON route & hazard polygon layers
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !styleReady || loadedStyle !== effectiveStyle) return;

    const routeFeatures: GeoJSON.Feature[] = [];
    if (layers.routes) {
      vehicles.forEach((v) => {
        if (onlySelectedRoute && v.profile.vehicle_id !== selectedVehicleId) {
          return;
        }
        const poly = v.route_simulation_status
          ? v.route_simulation_path ?? v.route?.polyline
          : snappedRoutes[v.profile.vehicle_id] ?? v.navigation?.approved_path?.polyline ?? v.route?.polyline;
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
      const activeHighlight = snappedHighlight || highlightedRoute;
      if (activeHighlight && activeHighlight.length >= 2) {
        routeFeatures.push({
          type: 'Feature',
          properties: { kind: 'selected' },
          geometry: {
            type: 'LineString',
            coordinates: activeHighlight.map((p) => [p.longitude, p.latitude]),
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

    const isLightRoad = styleMode === 'road-detail';
    const selectedLineColor = isLightRoad ? '#DC2626' : '#00C8F5';
    const plannedLineColor = isLightRoad ? '#EA580C' : '#3975FF';
    const casingColor = isLightRoad ? '#FFFFFF' : '#080D14';

    const routeSource = map.getSource('haulowl-routes') as GeoJSONSource | undefined;
    const routeFc: GeoJSON.FeatureCollection = { type: 'FeatureCollection', features: routeFeatures };
    if (routeSource) {
      routeSource.setData(routeFc);
    } else if (map.isStyleLoaded()) {
      map.addSource('haulowl-routes', { type: 'geojson', data: routeFc });
      map.addLayer({
        id: 'haulowl-routes-casing',
        type: 'line',
        source: 'haulowl-routes',
        layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: { 'line-color': casingColor, 'line-width': 7.5, 'line-opacity': 0.75 },
      });
      map.addLayer({
        id: 'haulowl-routes-planned',
        type: 'line',
        source: 'haulowl-routes',
        filter: ['==', ['get', 'kind'], 'planned'],
        layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: { 'line-color': plannedLineColor, 'line-width': 3.5, 'line-opacity': 0.7 },
      });
      map.addLayer({
        id: 'haulowl-routes-selected',
        type: 'line',
        source: 'haulowl-routes',
        filter: ['==', ['get', 'kind'], 'selected'],
        layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: { 'line-color': selectedLineColor, 'line-width': 4.5, 'line-opacity': 0.96 },
      });
      map.addLayer({
        id: 'haulowl-routes-completed',
        type: 'line',
        source: 'haulowl-routes',
        filter: ['==', ['get', 'kind'], 'completed'],
        layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: { 'line-color': '#22C55E', 'line-width': 4.5, 'line-opacity': 0.96 },
      });
    }

    const hazardSource = map.getSource('haulowl-hazards') as GeoJSONSource | undefined;
    const hazardFc: GeoJSON.FeatureCollection = { type: 'FeatureCollection', features: hazardFeatures };
    if (hazardSource) {
      hazardSource.setData(hazardFc);
    } else if (map.isStyleLoaded()) {
      map.addSource('haulowl-hazards', { type: 'geojson', data: hazardFc });
      map.addLayer({
        id: 'haulowl-hazards-fill',
        type: 'fill',
        source: 'haulowl-hazards',
        paint: {
          'fill-color': ['match', ['get', 'kind'], 'theft', '#EF4444', 'closure', '#EF4444', '#F59E0B'],
          'fill-opacity': 0.22,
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
  }, [
    onlySelectedRoute,
    styleReady,
    loadedStyle,
    effectiveStyle,
    styleMode,
    vehicles,
    selectedVehicleId,
    snappedRoutes,
    snappedHighlight,
    highlightedRoute,
    completedRoute,
    hazards,
    layers.routes,
    layers.safetyZones,
  ]);

  // Render interactive markers (top-down rotated truck SVGs + POIs + hazards + incidents)
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    markersRef.current.forEach((m) => m.remove());
    markersRef.current = [];

    // 1. POIs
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
      el.style.cssText = `width:20px;height:20px;border-radius:6px;border:1.5px solid ${color};background:#0B111B;color:${color};font-size:10px;font-weight:700;font-family:JetBrains Mono,monospace;display:flex;align-items:center;justify-content:center;cursor:pointer;box-shadow:0 2px 6px rgba(0,0,0,0.45);`;
      el.textContent = poi.kind === 'energy' ? (poi.ports.length > 0 ? '⚡' : 'F') : poi.kind === 'parking' ? 'P' : 'D';
      el.onclick = () => onSelectPoi?.(poi);
      markersRef.current.push(
        new maplibregl.Marker({ element: el })
          .setLngLat([poi.location.longitude, poi.location.latitude])
          .addTo(map)
      );
    });

    // 1b. Selected Vehicle Planned Waypoints / Stops
    if (layers.restAreas || layers.fuelStations) {
      waypoints.forEach((wp, idx) => {
        const el = document.createElement('div');
        el.title = `Stop ${idx + 1}: ${wp.name} (${wp.action})`;
        el.style.cssText =
          'display:flex;align-items:center;gap:4px;padding:2px 6px;border-radius:999px;border:1.5px solid #C6F64E;background:#0B111B;color:#C6F64E;font-family:JetBrains Mono,monospace;font-size:10px;font-weight:700;box-shadow:0 2px 8px rgba(0,0,0,0.65);';
        el.textContent = `S${idx + 1} · ${wp.name}`;
        markersRef.current.push(
          new maplibregl.Marker({ element: el })
            .setLngLat([wp.location.longitude, wp.location.latitude])
            .addTo(map)
        );
      });
    }

    // 2. Recovery Resources
    if (layers.resources) {
      resources.forEach((res) => {
        const el = document.createElement('button');
        el.type = 'button';
        el.title = `${res.provider_name} (${res.category})`;
        el.style.cssText =
          'width:20px;height:20px;border-radius:999px;border:1.5px solid #A78BFA;background:#111923;color:#A78BFA;font-size:10px;font-weight:700;font-family:JetBrains Mono,monospace;display:flex;align-items:center;justify-content:center;cursor:pointer;box-shadow:0 2px 6px rgba(0,0,0,0.45);';
        el.textContent = 'R';
        el.onclick = () => onSelectResource?.(res);
        markersRef.current.push(
          new maplibregl.Marker({ element: el })
            .setLngLat([res.longitude, res.latitude])
            .addTo(map)
        );
      });
    }

    // 3. Safety Hazards
    if (layers.safetyZones) {
      hazards.forEach((h) => {
        if (!h.point) return;
        const el = document.createElement('button');
        el.type = 'button';
        el.title = `${h.kind.toUpperCase()} (Severity ${h.severity}/5)`;
        const c = h.kind === 'theft' || h.kind === 'closure' || h.severity >= 4 ? '#EF4444' : '#F59E0B';
        el.style.cssText = `width:22px;height:22px;border-radius:5px;transform:rotate(45deg);border:1.5px solid ${c};background:#111923;color:${c};display:flex;align-items:center;justify-content:center;cursor:pointer;box-shadow:0 0 10px ${c}55;`;
        const inner = document.createElement('span');
        inner.style.cssText = 'transform:rotate(-45deg);font-size:11px;font-weight:700;';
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
          'width:24px;height:24px;border-radius:999px;border:2px solid #EF4444;background:rgba(239,68,68,0.85);color:#FFFFFF;font-size:11px;font-weight:700;display:flex;align-items:center;justify-content:center;cursor:pointer;box-shadow:0 0 14px rgba(239,68,68,0.6);';
        el.textContent = '⚠';
        el.onclick = () => onSelectIncident?.(inc.incident_id);
        markersRef.current.push(
          new maplibregl.Marker({ element: el })
            .setLngLat([inc.longitude, inc.latitude])
            .addTo(map)
        );
      });
    }

    // 5. Vehicles (Top-Down Rotated Truck SVG + Reg Pill)
    if (layers.vehicles) {
      vehicles.forEach((v) => {
        const gps = v.telemetry?.gps;
        const incLoc = v.open_incidents.find((i) => i.latitude != null && i.longitude != null);
        const fallback = v.route?.polyline[0];
        const lat = gps?.latitude ?? incLoc?.latitude ?? fallback?.latitude;
        const lon = gps?.longitude ?? incLoc?.longitude ?? fallback?.longitude;
        if (lat == null || lon == null) return;

        const isSelected = v.profile.vehicle_id === selectedVehicleId;
        const hasInc = v.open_incidents.length > 0;
        const cabColor = hasInc ? '#EF4444' : isSelected ? '#C6F64E' : '#00C8F5';
        const heading = gps?.heading_deg ?? 175;

        const wrapper = document.createElement('button');
        wrapper.type = 'button';
        wrapper.title = `${v.profile.vehicle_id} (${Math.round(gps?.speed_kmh ?? 0)} km/h)`;
        wrapper.style.cssText =
          'display:flex;flex-direction:column;align-items:center;gap:2px;background:transparent;border:0;padding:0;cursor:pointer;';

        const truckEl = document.createElement('div');
        truckEl.style.cssText = `transform:rotate(${heading}deg);transition:transform 0.3s ease;`;
        truckEl.innerHTML = createTruckMarkerSvg(cabColor, isSelected);

        const label = document.createElement('span');
        label.style.cssText = `padding:1px 6px;border-radius:5px;border:1px solid ${cabColor};background:#0B111B;color:#F1F5F9;font-family:JetBrains Mono,monospace;font-size:9px;font-weight:600;white-space:nowrap;box-shadow:0 2px 6px rgba(0,0,0,0.65);`;
        label.textContent = v.profile.vehicle_id;

        wrapper.appendChild(truckEl);
        wrapper.appendChild(label);
        wrapper.onclick = () => onSelectVehicle?.(v.profile.vehicle_id);

        markersRef.current.push(
          new maplibregl.Marker({ element: wrapper, anchor: 'center' })
            .setLngLat([lon, lat])
            .addTo(map)
        );
      });
    }
  }, [styleReady, vehicles, waypoints, incidents, pois, hazards, resources, selectedVehicleId, layers, onSelectVehicle, onSelectIncident, onSelectPoi, onSelectHazard, onSelectResource]);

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

  const cycleStyle = () => {
    setStyleMode((m) => {
      if (m === 'road-detail') return 'dark-vector';
      if (m === 'dark-vector') return 'satellite';
      if (m === 'satellite') return 'perspective-3d';
      if (m === 'perspective-3d') return 'tactical-grid';
      return 'road-detail';
    });
  };

  const styleLabel =
    styleMode === 'road-detail'
      ? 'Highway Map'
      : styleMode === 'satellite'
      ? 'Satellite'
      : styleMode === 'perspective-3d'
      ? '3D Tilt'
      : styleMode === 'tactical-grid'
      ? 'Tactical'
      : 'Dark Map';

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

      {/* Top-Left Layer Controls */}
      {showLayerControl && (
        <div className="absolute left-3 top-3 z-10 flex flex-col gap-1.5">
          <div className="flex flex-wrap items-center gap-1.5">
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
              onClick={cycleStyle}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#202C39] bg-[#111923]/95 px-2.5 py-1.5 font-mono-tech text-[11px] text-[#C6F64E] shadow-lg hover:border-[#00C8F5]/45"
              title="Cycle Highway Map / Dark Map / Satellite / 3D Tilt"
            >
              <MapIcon className="h-3.5 w-3.5" />
              {styleLabel}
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

      {/* Floating Speedometer Pill (bottom-left) */}
      {showSpeedometer && selectedVehicle && (
        <div className="absolute left-3 bottom-3 z-10 flex items-center gap-2 rounded-[10px] border border-[#202C39] bg-[#111923]/95 px-3 py-2 shadow-xl">
          <div className="flex flex-col items-center leading-none pr-2 border-r border-[#202C39]">
            <span className="font-display text-lg font-bold text-[#F59E0B] tabular-nums">
              {Math.round(selectedVehicle.telemetry?.gps?.speed_kmh ?? 0)}
            </span>
            <span className="font-mono-tech text-[9px] text-[#64748B]">km/h</span>
          </div>
          <div className="font-mono-tech text-[10px] leading-tight">
            <p className="text-[#F1F5F9] font-semibold">{selectedVehicle.profile.vehicle_id}</p>
            <p className="text-[#94A3B8]">
              {selectedVehicle.telemetry?.gps
                ? `${selectedVehicle.telemetry.gps.latitude.toFixed(4)}, ${selectedVehicle.telemetry.gps.longitude.toFixed(4)}`
                : 'GPS Pending'}
            </p>
          </div>
        </div>
      )}

      {/* Right-Side Floating Quick Action & Zoom Rail */}
      {showControls && (
        <div className="absolute right-3 top-3 z-10 flex flex-col gap-2">
          <div className="flex flex-col overflow-hidden rounded-lg border border-[#202C39] bg-[#111923]/95 shadow-lg">
            <button
              type="button"
              onClick={() => setLayers((prev) => ({ ...prev, routes: !prev.routes }))}
              className={cn(
                'flex h-8 w-8 items-center justify-center border-b border-[#202C39] transition',
                layers.routes ? 'bg-[#EF4444] text-white' : 'text-[#94A3B8] hover:bg-[#16212D]'
              )}
              title="Toggle Route Trace"
            >
              <RouteIcon className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={cycleStyle}
              className="flex h-8 w-8 items-center justify-center border-b border-[#202C39] text-[#00C8F5] hover:bg-[#16212D]"
              title="Switch Map Layer Style"
            >
              <MapIcon className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={handleRecenter}
              className="flex h-8 w-8 items-center justify-center border-b border-[#202C39] text-[#C6F64E] hover:bg-[#16212D]"
              title="Recenter / Fit Fleet"
            >
              <Compass className="h-4 w-4" />
            </button>
            <button
              type="button"
              aria-label="Zoom in"
              onClick={() => mapRef.current?.zoomIn()}
              className="flex h-7 w-8 items-center justify-center border-b border-[#202C39] text-[#F1F5F9] hover:bg-[#16212D]"
            >
              <Plus className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              aria-label="Zoom out"
              onClick={() => mapRef.current?.zoomOut()}
              className="flex h-7 w-8 items-center justify-center border-b border-[#202C39] text-[#F1F5F9] hover:bg-[#16212D]"
            >
              <Minus className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              aria-label="Recenter"
              onClick={handleRecenter}
              className="flex h-7 w-8 items-center justify-center border-b border-[#202C39] text-[#94A3B8] hover:bg-[#16212D]"
              title="Fit active vehicles & routes"
            >
              <Navigation className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              aria-label="Toggle fullscreen"
              onClick={toggleFullscreen}
              className="flex h-7 w-8 items-center justify-center text-[#94A3B8] hover:bg-[#16212D] hover:text-[#F1F5F9]"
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
