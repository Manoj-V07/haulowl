export type BodyType =
  | 'DRY_VAN'
  | 'REEFER'
  | 'FLATBED'
  | 'TANKER'
  | 'CONTAINER_CHASSIS'
  | 'TIPPER';

export type Powertrain = 'DIESEL' | 'BEV' | 'CNG' | 'LNG' | 'HYBRID' | 'HYDROGEN';

export type IncidentDomain =
  | 'MECHANICAL_BREAKDOWN'
  | 'ENERGY_RANGE_RISK'
  | 'CARGO_THERMAL_FAULT'
  | 'SECURITY_TAMPER'
  | 'ROUTE_SAFETY_DELAY';

export type IncidentStatus = 'OPEN' | 'ASSESSED' | 'PLANNING' | 'EXECUTING' | 'CLOSED';

export type UrgencyTier = 'LOW' | 'MEDIUM' | 'HIGH' | 'URGENT';

export type TripStatus = 'ASSIGNED' | 'IN_PROGRESS' | 'COMPLETED' | 'CANCELLED';

export type Language = 'en' | 'ta';

export interface GeoLocation {
  latitude: number;
  longitude: number;
  speed_kmh?: number;
  heading_deg?: number | null;
}

export interface DriverTrip {
  trip_id: string;
  vehicle_id: string;
  route_id: string;
  origin_label?: string | null;
  destination_label?: string | null;
  driver_notes?: string | null;
  status: TripStatus;
  assigned_at: string;
  started_at?: string | null;
  completed_at?: string | null;
  completion_notes?: string | null;
  pod_reference?: string | null;
  odometer_km?: number | null;
  assigned_by?: string;
}

export interface TripRoute {
  route_id: string;
  polyline: GeoLocation[];
  full_range_km?: number | null;
  tank_capacity_liters?: number | null;
  battery_capacity_kwh?: number | null;
  charge_target_pct: number;
  charge_acceptance_kw: number;
  max_detour_km: number;
  mandatory_rest_by?: string | null;
  minimum_rest_minutes: number;
}

export interface VehicleShipmentProfile {
  profile_id: string;
  vehicle_id: string;
  body_type: BodyType;
  powertrain: Powertrain;
  cargo: {
    category: string;
    description: string;
    payload_weight_kg: number;
    min_temp_c?: number | null;
    max_temp_c?: number | null;
    high_value_theft_sensitive: boolean;
  };
  dimensions_weight: {
    height_m: number;
    width_m: number;
    length_m: number;
    loaded_gvw_kg: number;
    axle_count: number;
  };
  delivery_deadline: string;
  safety_reserve: {
    min_fuel_reserve_liters?: number | null;
    min_soc_reserve_pct?: number | null;
    min_range_reserve_km: number;
  };
  charger_connectors: string[];
  preferred_language: string;
  has_cargo_sensors: boolean;
}

export interface ResolvedProfilePolicy {
  profile_id: string;
  vehicle_id: string;
  requires_cargo_ttb_check: boolean;
  requires_ev_flatbed_towing: boolean;
  required_charger_connectors: string[];
  min_tow_capacity_kg: number;
  theft_sensitivity_high: boolean;
}

export interface TelemetryReading<T = unknown> {
  value: T;
  observed_at: string;
}

export interface VehicleTelemetryState {
  profile_id: string;
  last_tick: string | null;
  gps: (GeoLocation & { observed_at: string }) | null;
  readings: Record<string, TelemetryReading>;
  moving_at: string | null;
  stopped_at: string | null;
}

export interface Waypoint {
  poi_id: string;
  name: string;
  location: GeoLocation;
  action: 'diesel' | 'charge' | 'food' | 'rest' | 'food_rest';
  eta: string;
  stay_minutes: number;
}

export interface NavigationAlert {
  alert_id: string;
  kind: 'deviation' | 'safety' | 'stranding';
  language: Language;
  text: string;
  created_at: string;
  hazard_id?: string | null;
  severity?: number | null;
}

export interface NavigationProposal {
  proposal_id: string;
  kind: 'return' | 'relocate_rest';
  expires_at: string;
  status: 'pending' | 'confirmed' | 'declined' | 'expired';
  path?: {
    polyline: GeoLocation[];
    distance_km: number;
    minutes: number;
    instructions: string[];
  } | null;
  waypoints: Waypoint[];
  replaced_stop?: string | null;
}

export interface NavigationView {
  route_id: string;
  waypoints: Waypoint[];
  approved_path: {
    polyline: GeoLocation[];
    distance_km: number;
    minutes: number;
    instructions: string[];
  } | null;
  confirmed_deviation: boolean;
  lateral_offset_m: number | null;
  heading_divergence: number | null;
  proposal: NavigationProposal | null;
  alerts: NavigationAlert[];
  route_progress_km?: number | null;
  last_sample_at?: string | null;
}

export interface StopCard {
  proposal_id: string;
  route_id: string;
  language: Language;
  trigger: 'driver' | 'low_range';
  safe_reach_km: number;
  plan: {
    kind: 'combined' | 'split' | 'energy_only' | 'rest_only' | 'unavailable';
    waypoints: Waypoint[];
    dining_name?: string | null;
    verified_parking: boolean;
    parking_lit: boolean;
    parking_staffed: boolean;
    detour_km: number;
    detour_minutes: number;
    post_service_range_km?: number | null;
  };
  explanation: string;
  expires_at: string;
  status: 'awaiting_confirmation' | 'unavailable' | 'confirmed' | 'declined' | 'expired';
}

export interface RiskAssessment {
  incident_id: string;
  vehicle_id: string;
  incident_domain: IncidentDomain;
  urgency_tier: UrgencyTier;
  risk_score: number;
  reason_codes: string[];
  time_to_breach_min?: number | null;
  deadline_slack_min?: number | null;
  reserve_margin_km?: number | null;
  assessed_at: string;
}

export interface IncidentRecord {
  incident_id: string;
  vehicle_id: string;
  incident_domain: IncidentDomain;
  status: IncidentStatus;
  summary: string;
  latitude: number | null;
  longitude: number | null;
  driver_reports: string[];
  fault_codes: string[];
  opened_at: string;
  updated_at: string;
  closed_at?: string | null;
}

export interface RescueExecution {
  saga_id: string;
  incident_id: string;
  plan_id: string;
  workflow_type: string;
  state: string;
  updated_at: string;
  bookings: {
    booking_id: string;
    resource_id: string;
    state: 'RESERVED' | 'REQUESTED' | 'ACCEPTED' | 'CANCELLED';
  }[];
  option: {
    estimated_arrival_min: number;
    estimated_transfer_or_repair_min: number;
    rationale: string;
  };
}

export interface DriverIncidentItem {
  incident: IncidentRecord;
  risk: RiskAssessment | null;
  planning: {
    status: string;
    recommendation: {
      plan_id: string;
      workflow_type: string;
      estimated_arrival_min: number;
      rationale: string;
    } | null;
    escalation: {
      bottleneck_summary: string;
    } | null;
  };
  execution: RescueExecution | null;
}

export interface SafetyHazard {
  hazard_id: string;
  kind: string;
  observed_at: string;
  expires_at: string;
  point?: GeoLocation | null;
  severity: number;
  delay_minutes: number;
}

export interface CorridorPOI {
  kind: 'energy' | 'dining' | 'parking';
  poi_id: string;
  name: string;
  location: GeoLocation;
  available: boolean;
}

export interface DriverOverview {
  transfer_helpers?: { incident_id: string; name: string; vehicle_id: string; status: string }[];
  profile: VehicleShipmentProfile;
  policy: ResolvedProfilePolicy;
  simulated: boolean;
  telemetry: VehicleTelemetryState | null;
  route: TripRoute | null;
  active_trip?: DriverTrip | null;
  route_simulation_status?: 'MOVING' | 'PAUSED' | 'ARRIVED' | null;
  route_simulation_path?: GeoLocation[] | null;
  recent_trips?: DriverTrip[];
  stop_card: StopCard | null;
  navigation: NavigationView | null;
  open_incidents: (IncidentRecord & { risk: RiskAssessment | null })[];
  pois: CorridorPOI[];
  hazards: SafetyHazard[];
  speech_available: boolean;
}

export interface AuthConfigResponse {
  dispatcher_configured: boolean;
  fleet_ingest_token_required: boolean;
  driver_vehicles_count: number;
  enrolled_driver_vehicles: string[];
  speech_available: boolean;
  booking_gateway_configured: boolean;
  storage_backend: string;
}

export interface LiveEvent {
  event_id?: string;
  event_type: string;
  vehicle_id?: string | null;
  emitted_at: string;
  payload?: Record<string, unknown>;
}
