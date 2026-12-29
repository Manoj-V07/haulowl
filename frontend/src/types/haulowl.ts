export type BodyType =
  | 'DRY_VAN'
  | 'REEFER'
  | 'FLATBED'
  | 'TANKER'
  | 'CONTAINER_CHASSIS'
  | 'TIPPER';

export type Powertrain =
  | 'DIESEL'
  | 'BEV'
  | 'CNG'
  | 'LNG'
  | 'HYBRID'
  | 'HYDROGEN';

export type CargoCategory =
  | 'GENERAL_DRY'
  | 'FROZEN_FOOD'
  | 'CHILLED_FOOD'
  | 'PHARMA'
  | 'HAZMAT'
  | 'LIVESTOCK'
  | 'INDUSTRIAL';

export type ChargerConnector = 'CCS2' | 'MCS' | 'CHADEMO';

export type IncidentDomain =
  | 'MECHANICAL_BREAKDOWN'
  | 'ENERGY_RANGE_RISK'
  | 'CARGO_THERMAL_FAULT'
  | 'SECURITY_TAMPER'
  | 'ROUTE_SAFETY_DELAY';

export type IncidentStatus =
  | 'OPEN'
  | 'ASSESSED'
  | 'PLANNING'
  | 'EXECUTING'
  | 'CLOSED';

export type UrgencyTier = 'LOW' | 'MEDIUM' | 'HIGH' | 'URGENT';

export type ResourceCategory =
  | 'MECHANIC'
  | 'TOW_TRUCK'
  | 'REPLACEMENT_TRUCK'
  | 'TRANSFER_VEHICLE'
  | 'MOBILE_EV_CHARGER'
  | 'COLD_STORAGE'
  | 'CROSS_DOCK_WAREHOUSE';

export type RecoveryWorkflowType =
  | 'ROADSIDE_REPAIR'
  | 'MOBILE_CHARGE'
  | 'TOW_ONLY'
  | 'TOW_AND_TRANSFER';

export type HazardKind = 'theft' | 'blackspot' | 'crash' | 'traffic' | 'closure';

export type UserRole = 'dispatcher' | 'driver' | 'fleet_operator' | 'safety_provider';
export type StaffRole = Extract<UserRole, 'dispatcher' | 'fleet_operator'>;

export interface GeoLocation {
  latitude: number;
  longitude: number;
  speed_kmh?: number;
  heading_deg?: number | null;
}

export interface CargoSpec {
  category: CargoCategory;
  description: string;
  payload_weight_kg: number;
  min_temp_c?: number | null;
  max_temp_c?: number | null;
  max_exposure_minutes?: number | null;
  high_value_theft_sensitive: boolean;
  hazmat_class?: string | null;
}

export interface DimensionsWeight {
  height_m: number;
  width_m: number;
  length_m: number;
  loaded_gvw_kg: number;
  axle_count: number;
}

export interface SafetyReserveConfig {
  min_fuel_reserve_liters?: number | null;
  min_soc_reserve_pct?: number | null;
  min_range_reserve_km: number;
}

export interface VehicleShipmentProfile {
  profile_id: string;
  vehicle_id: string;
  body_type: BodyType;
  powertrain: Powertrain;
  cargo: CargoSpec;
  dimensions_weight: DimensionsWeight;
  delivery_deadline: string;
  safety_reserve: SafetyReserveConfig;
  charger_connectors: ChargerConnector[];
  preferred_language: string;
  has_cargo_sensors: boolean;
}

export interface ResolvedProfilePolicy {
  profile_id: string;
  vehicle_id: string;
  required_telemetry: string[];
  optional_telemetry: string[];
  active_risk_evaluators: string[];
  requires_cargo_ttb_check: boolean;
  requires_ev_flatbed_towing: boolean;
  required_charger_connectors: ChargerConnector[];
  min_tow_capacity_kg: number;
  max_vehicle_height_m: number;
  max_vehicle_length_m: number;
  has_hazmat_route_restrictions: boolean;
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

export interface TemperaturePoint {
  timestamp: string;
  temp_c: number;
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
  latest_payload: Record<string, unknown>;
  opened_at: string;
  updated_at: string;
  closed_at?: string | null;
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
  evidence: Record<string, unknown>;
}

export interface WorkOrder {
  resource_id: string;
  category: ResourceCategory;
  eta_minutes: number;
  service_minutes: number;
  service_after?: string | null;
}

export interface RecoveryOption {
  plan_id: string;
  incident_id: string;
  workflow_type: RecoveryWorkflowType;
  assigned_resource_ids: string[];
  backup_resource_ids: string[];
  estimated_arrival_min: number;
  estimated_transfer_or_repair_min: number;
  total_estimated_cost_inr: number;
  validated_against_cargo_ttb: boolean;
  validated_against_sla_window: boolean;
  rationale: string;
  work_orders: WorkOrder[];
  staged_storage: boolean;
  commitment_minutes: number;
  cargo_safe_minutes?: number | null;
  reliability: number;
  deadline_margin_min: number;
  cargo_margin_min?: number | null;
}

export interface NoFeasiblePlan {
  incident_id: string;
  violated_constraints: string[];
  bottleneck_summary: string;
  mitigation_options: string[];
  escalated_at: string;
}

export interface PlanInspection {
  recommendation: RecoveryOption | null;
  alternatives: RecoveryOption[];
  escalation: NoFeasiblePlan | null;
  status: 'READY_FOR_APPROVAL' | 'NO_FEASIBLE_PLAN' | 'AWAITING_ASSESSMENT';
}

export interface ClosureMilestones {
  repair_or_charge_completed: boolean;
  trip_resumed_confirmed: boolean;
  cargo_handed_over_or_delivered: boolean;
  disabled_vehicle_recovered: boolean;
  tow_pickup_confirmed: boolean;
  load_handoff_confirmed: boolean;
}

export interface BookingSummary {
  booking_id: string;
  resource_id: string;
  state: 'RESERVED' | 'REQUESTED' | 'ACCEPTED' | 'CANCELLED';
}

export interface RescueExecution {
  saga_id: string;
  incident_id: string;
  plan_id: string;
  workflow_type: RecoveryWorkflowType;
  vehicle_id: string;
  option: RecoveryOption;
  bookings: BookingSummary[];
  approved_backups: Record<string, number>;
  excluded_resources: string[];
  workstream_evidence: Record<string, string>;
  milestones: ClosureMilestones;
  state: string;
  updated_at: string;
  acceptance_deadline: string;
  execution_deadline: string;
  cargo_deadline?: string | null;
  service_completed_at?: string | null;
  latitude: number;
  longitude: number;
  failure_reason?: string | null;
}

export interface Waypoint {
  poi_id: string;
  name: string;
  location: GeoLocation;
  action: 'diesel' | 'charge' | 'food' | 'rest' | 'food_rest';
  eta: string;
  stay_minutes: number;
}

export interface RoutePath {
  polyline: GeoLocation[];
  distance_km: number;
  minutes: number;
  instructions: string[];
}

export interface NavigationAlert {
  alert_id: string;
  kind: 'deviation' | 'safety' | 'stranding';
  language: 'ta' | 'en';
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
  path?: RoutePath | null;
  waypoints: Waypoint[];
  replaced_stop?: string | null;
}

export interface NavigationView {
  route_id: string;
  waypoints: Waypoint[];
  approved_path: RoutePath | null;
  confirmed_deviation: boolean;
  lateral_offset_m: number | null;
  heading_divergence: number | null;
  proposal: NavigationProposal | null;
  alerts: NavigationAlert[];
  route_progress_km?: number | null;
  last_sample_at?: string | null;
  last_match_at?: string | null;
  fixes?: { at: string; location: GeoLocation }[];
}

export interface StopPlan {
  kind: 'combined' | 'split' | 'energy_only' | 'rest_only' | 'unavailable';
  waypoints: Waypoint[];
  dining_name?: string | null;
  complaints: Record<string, number>;
  avoided_complaints: Record<string, number>;
  avoided_unverified_parking: boolean;
  verified_parking: boolean;
  parking_lit: boolean;
  parking_staffed: boolean;
  unmet_food_rest: boolean;
  detour_km: number;
  detour_minutes: number;
  post_service_range_km?: number | null;
}

export interface EnergyCandidate {
  station: EnergyStation;
  position: {
    along_km: number;
    inbound_km: number;
    outbound_km: number;
    along_minutes: number;
    inbound_minutes: number;
    outbound_minutes: number;
  };
  eta: string;
  travel_km: number;
  remaining_range_km: number;
  detour_km: number;
  detour_minutes: number;
  charge_kw?: number | null;
}

export interface StopCard {
  proposal_id: string;
  route_id: string;
  language: 'ta' | 'en';
  trigger: 'driver' | 'low_range';
  intent: {
    energy?: 'diesel' | 'charge' | 'auto' | null;
    food: boolean;
    rest_minutes: number;
    diet?: 'vegetarian' | 'nonvegetarian' | 'vegan' | null;
  };
  safe_reach_km: number;
  candidates: EnergyCandidate[];
  plan: StopPlan;
  explanation: string;
  expires_at: string;
  status: 'awaiting_confirmation' | 'unavailable' | 'confirmed' | 'declined' | 'expired';
}

export interface RouteLimits {
  max_height_m: number;
  max_width_m: number;
  max_length_m: number;
  max_gvw_kg: number;
}

export interface ProviderResource {
  resource_id: string;
  category: ResourceCategory;
  provider_name: string;
  latitude: number;
  longitude: number;
  eta_minutes: number;
  estimated_cost_inr: number;
  duration_min: number;
  available: boolean;
  reliability: number;
  rated_gvw_kg?: number | null;
  supports_ev_flatbed: boolean;
  min_temp_c?: number | null;
  available_capacity_kg?: number | null;
  body_types: BodyType[];
  powertrains: Powertrain[];
  cargo_categories: CargoCategory[];
  charger_connectors: ChargerConnector[];
  temperature_setpoint_c?: number | null;
  operating_start_utc?: string | null;
  operating_end_utc?: string | null;
}

export interface EnergyStation {
  kind: 'energy';
  poi_id: string;
  name: string;
  location: GeoLocation;
  available: boolean;
  access: RouteLimits;
  diesel_lpm?: number | null;
  ports: { connector: ChargerConnector; power_kw: number; available: boolean }[];
  service_minutes: number;
}

export interface DiningPOI {
  kind: 'dining';
  poi_id: string;
  name: string;
  location: GeoLocation;
  available: boolean;
  diets: string[];
  parking_ids: string[];
  reviews: { review_id: string; created_at: string; text: string }[];
}

export interface TruckParkingPOI {
  kind: 'parking';
  poi_id: string;
  name: string;
  location: GeoLocation;
  available: boolean;
  access: RouteLimits;
  verified: boolean;
  spaces: number;
  lit: boolean;
  staffed: boolean;
  secure: boolean;
  reviews: { review_id: string; created_at: string; text: string }[];
}

export type CorridorPOI = EnergyStation | DiningPOI | TruckParkingPOI;

export interface SafetyHazard {
  hazard_id: string;
  kind: HazardKind;
  observed_at: string;
  expires_at: string;
  point?: GeoLocation | null;
  polygon?: GeoLocation[] | null;
  severity: number;
  delay_minutes: number;
}

export type TripStatus = 'ASSIGNED' | 'IN_PROGRESS' | 'COMPLETED' | 'CANCELLED';

export interface DriverTrip {
  assigned_to_account?: boolean;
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

export interface VehicleOverview {
  profile: VehicleShipmentProfile;
  policy: ResolvedProfilePolicy;
  simulated: boolean;
  telemetry: VehicleTelemetryState | null;
  temperature_history: TemperaturePoint[];
  route: TripRoute | null;
  active_trip?: DriverTrip | null;
  route_simulation_status?: 'MOVING' | 'PAUSED' | 'ARRIVED' | null;
  route_simulation_path?: GeoLocation[] | null;
  recent_trips?: DriverTrip[];
  stop_card: StopCard | null;
  navigation: NavigationView | null;
  open_incidents: (IncidentRecord & { risk: RiskAssessment | null })[];
  incident_history?: IncidentRecord[];
}

export interface DomainEventSummary {
  event_id: string;
  event_type: string;
  vehicle_id?: string | null;
  incident_id?: string | null;
  emitted_at: string;
  payload: Record<string, unknown>;
}

export interface DispatcherOverview {
  generated_at: string;
  kpis: {
    total_vehicles: number;
    active_vehicles: number;
    active_trips: number;
    vehicles_at_risk: number;
    open_incidents: number;
    ongoing_recoveries: number;
    resolved_incidents: number;
    pending_approvals: number;
    no_feasible_plans: number;
  };
  capabilities: {
    booking_gateway_configured: boolean;
    speech_available: boolean;
    journal_enabled: boolean;
  };
  vehicles: VehicleOverview[];
  pending_approvals: {
    incident: IncidentRecord;
    risk: RiskAssessment | null;
    planning: PlanInspection;
  }[];
  active_recoveries: {
    incident: IncidentRecord;
    risk: RiskAssessment | null;
    execution: RescueExecution;
  }[];
  no_feasible_plans: {
    incident: IncidentRecord;
    risk: RiskAssessment | null;
    escalation: NoFeasiblePlan;
  }[];
  recent_events: DomainEventSummary[];
  bus_dead_letters_count: number;
  journal_status: { records: number; digest: string | null; verified: boolean } | null;
}

export interface IncidentListItem {
  incident: IncidentRecord;
  simulated: boolean;
  risk: RiskAssessment | null;
  planning: PlanInspection;
  execution: RescueExecution | null;
}

export interface IncidentDetailResponse extends IncidentListItem {
  profile: VehicleShipmentProfile | null;
  policy: ResolvedProfilePolicy | null;
  catalog: {
    providers: ProviderResource[];
    rejected: Record<string, string[]>;
  } | null;
  timeline: {
    timestamp: string;
    type: string;
    actor: string;
    summary: string;
  }[];
}

export interface AuditLogsResponse {
  journal_enabled: boolean;
  verified: boolean | null;
  records: number;
  digest: string | null;
  entries: {
    sequence: number;
    previous: string;
    digest: string;
    entry: Record<string, unknown>;
  }[];
}

export interface StorageSyncStatus {
  storage_backend: string;
  hybrid_sync_enabled: boolean;
  atlas_connected: boolean;
  atlas_database: string | null;
  atlas_latency_ms: number | null;
  sqlite_status: string;
  pending_count: number;
  failed_count: number;
  synced_count: number;
  conflict_count: number;
  last_successful_sync: string | null;
  recent_errors: {
    event_id: string;
    entity_type: string;
    entity_id: string;
    attempts: number;
    last_error: string;
    next_retry_at: string;
  }[];
  recent_conflicts: {
    conflict_id: string;
    entity_type: string;
    entity_id: string;
    resolution: string;
    detected_at: string;
  }[];
}
