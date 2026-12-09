import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import type { DomainEventSummary, UserRole } from '@/types/haulowl';

export interface NotificationItem {
  id: string;
  title: string;
  message: string;
  severity: 'info' | 'warning' | 'critical' | 'success';
  category: 'incident' | 'recovery' | 'safety' | 'agent' | 'system';
  timestamp: string;
  read: boolean;
  vehicleId?: string | null;
  incidentId?: string | null;
}

export type WsConnectionStatus = 'disconnected' | 'connecting' | 'connected' | 'reconnecting';

interface AuthState {
  token: string;
  role: UserRole | null;
  vehicleId: string | null;
  capabilities: Record<string, boolean>;
  sidebarCollapsed: boolean;
  preferredLanguage: 'ta' | 'en';
  distanceUnit: 'km' | 'mi';
  speedUnit: 'kmh' | 'mph';
  voiceAlertsEnabled: boolean;
  wsStatus: WsConnectionStatus;
  lastHeartbeatAt: string | null;
  notifications: NotificationItem[];
  liveEvents: DomainEventSummary[];

  setSession: (session: {
    token: string;
    role: UserRole;
    vehicleId: string | null;
    capabilities: Record<string, boolean>;
  }) => void;
  clearSession: () => void;
  toggleSidebar: () => void;
  setSidebarCollapsed: (collapsed: boolean) => void;
  setPreferences: (patch: Partial<Pick<AuthState, 'preferredLanguage' | 'distanceUnit' | 'speedUnit' | 'voiceAlertsEnabled'>>) => void;
  setWsStatus: (status: WsConnectionStatus) => void;
  recordLiveEvent: (event: DomainEventSummary) => void;
  addNotification: (item: Omit<NotificationItem, 'id' | 'read'>) => void;
  markNotificationRead: (id: string) => void;
  markAllNotificationsRead: () => void;
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      token: '',
      role: null,
      vehicleId: null,
      capabilities: {},
      sidebarCollapsed: false,
      preferredLanguage: 'en',
      distanceUnit: 'km',
      speedUnit: 'kmh',
      voiceAlertsEnabled: true,
      wsStatus: 'disconnected',
      lastHeartbeatAt: null,
      notifications: [],
      liveEvents: [],

      setSession: ({ token, role, vehicleId, capabilities }) =>
        set({ token, role, vehicleId, capabilities }),

      clearSession: () =>
        set({
          token: '',
          role: null,
          vehicleId: null,
          capabilities: {},
          wsStatus: 'disconnected',
          liveEvents: [],
        }),

      toggleSidebar: () => set((s) => ({ sidebarCollapsed: !s.sidebarCollapsed })),
      setSidebarCollapsed: (sidebarCollapsed) => set({ sidebarCollapsed }),

      setPreferences: (patch) => set((s) => ({ ...s, ...patch })),

      setWsStatus: (wsStatus) =>
        set((s) => ({
          wsStatus,
          lastHeartbeatAt: wsStatus === 'connected' ? new Date().toISOString() : s.lastHeartbeatAt,
        })),

      recordLiveEvent: (event) =>
        set((s) => {
          const exists = s.liveEvents.some((e) => e.event_id === event.event_id);
          if (exists) return { lastHeartbeatAt: new Date().toISOString() };
          const nextEvents = [event, ...s.liveEvents].slice(0, 100);

          let notif: NotificationItem | null = null;
          if (event.event_type === 'IncidentOpened') {
            notif = {
              id: event.event_id,
              title: `Incident Opened · ${event.vehicle_id ?? ''}`,
              message: `New incident ${event.incident_id ?? ''} detected by Vehicle Monitoring Agent`,
              severity: 'critical',
              category: 'incident',
              timestamp: event.emitted_at,
              read: false,
              vehicleId: event.vehicle_id,
              incidentId: event.incident_id,
            };
          } else if (event.event_type === 'RiskUpdated') {
            notif = {
              id: event.event_id,
              title: `Risk Updated · ${event.vehicle_id ?? ''}`,
              message: `Agent 2 re-evaluated risk for ${event.incident_id ?? ''}`,
              severity: 'warning',
              category: 'agent',
              timestamp: event.emitted_at,
              read: false,
              vehicleId: event.vehicle_id,
              incidentId: event.incident_id,
            };
          } else if (event.event_type === 'RescueExecutionUpdated') {
            notif = {
              id: event.event_id,
              title: `Rescue Update · ${event.vehicle_id ?? ''}`,
              message: `Agent 5 updated rescue saga (${String(event.payload?.state ?? 'ACTIVE')})`,
              severity: 'info',
              category: 'recovery',
              timestamp: event.emitted_at,
              read: false,
              vehicleId: event.vehicle_id,
              incidentId: event.incident_id,
            };
          } else if (event.event_type === 'LoopBRiskSignal') {
            notif = {
              id: event.event_id,
              title: `Corridor Escalation · ${event.vehicle_id ?? ''}`,
              message: `Loop B escalated corridor risk to fleet assessment`,
              severity: 'warning',
              category: 'safety',
              timestamp: event.emitted_at,
              read: false,
              vehicleId: event.vehicle_id,
              incidentId: event.incident_id,
            };
          }

          return {
            lastHeartbeatAt: new Date().toISOString(),
            liveEvents: nextEvents,
            notifications: notif ? [notif, ...s.notifications].slice(0, 80) : s.notifications,
          };
        }),

      addNotification: (item) =>
        set((s) => ({
          notifications: [
            { ...item, id: crypto.randomUUID(), read: false },
            ...s.notifications,
          ].slice(0, 80),
        })),

      markNotificationRead: (id) =>
        set((s) => ({
          notifications: s.notifications.map((n) => (n.id === id ? { ...n, read: true } : n)),
        })),

      markAllNotificationsRead: () =>
        set((s) => ({
          notifications: s.notifications.map((n) => ({ ...n, read: true })),
        })),
    }),
    {
      name: 'haulowl-session-v1',
      partialize: (state) => ({
        token: state.token,
        role: state.role,
        vehicleId: state.vehicleId,
        capabilities: state.capabilities,
        sidebarCollapsed: state.sidebarCollapsed,
        preferredLanguage: state.preferredLanguage,
        distanceUnit: state.distanceUnit,
        speedUnit: state.speedUnit,
        voiceAlertsEnabled: state.voiceAlertsEnabled,
      }),
    }
  )
);
