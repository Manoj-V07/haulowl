import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import type { DomainEventSummary, UserRole } from '@/types/haulowl';

export interface NotificationItem {
  id: string;
  title: string;
  message: string;
  severity: 'info' | 'warning' | 'critical' | 'success';
  category: 'incident' | 'recovery' | 'safety' | 'system';
  timestamp: string;
  read: boolean;
  vehicleId?: string | null;
  incidentId?: string | null;
}

export type WsConnectionStatus = 'disconnected' | 'connecting' | 'connected' | 'reconnecting';

interface AuthState {
  token: string;
  expiresAt: number | null;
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
    expiresAt?: number;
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

type SavedSession = Pick<AuthState,
  'token' | 'expiresAt' | 'role' | 'vehicleId' | 'capabilities' | 'sidebarCollapsed' |
  'preferredLanguage' | 'distanceUnit' | 'speedUnit' | 'voiceAlertsEnabled'
>;

export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      token: '',
      expiresAt: null,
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

      setSession: ({ token, role, vehicleId, capabilities, expiresAt = null }) =>
        set({ token, role, vehicleId, capabilities, expiresAt }),

      clearSession: () =>
        set({
          token: '',
          expiresAt: null,
          role: null,
          vehicleId: null,
          capabilities: {},
          wsStatus: 'disconnected',
          lastHeartbeatAt: null,
          notifications: [],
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
              message: `New incident ${event.incident_id ?? ''} reported`,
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
              message: `Risk assessment updated for ${event.incident_id ?? ''}`,
              severity: 'warning',
              category: 'incident',
              timestamp: event.emitted_at,
              read: false,
              vehicleId: event.vehicle_id,
              incidentId: event.incident_id,
            };
          } else if (event.event_type === 'RescueExecutionUpdated') {
            notif = {
              id: event.event_id,
              title: `Rescue Update · ${event.vehicle_id ?? ''}`,
              message: `Your recovery plan has an update.`,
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
              message: `A new safety concern was reported along the route.`,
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
      version: 1,
      migrate: (saved) => {
        const session = saved as SavedSession;
        if (session.role === 'driver') return { ...session, expiresAt: null };
        return { ...session, token: '', expiresAt: null, role: null, vehicleId: null, capabilities: {} };
      },
      partialize: (state) => ({
        token: state.token,
        expiresAt: state.expiresAt,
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
