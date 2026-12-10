import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { createDriverWebSocketUrl, defaultBaseUrl, driverApi, normalizeBaseUrl } from '../lib/api';
import type { DriverIncidentItem, DriverOverview, Language, LiveEvent } from '../types/haulowl';

const STORAGE_KEY = 'haulowl_driver_session_v1';

export type WsStatus = 'disconnected' | 'connecting' | 'connected' | 'reconnecting';

export interface BannerNotice {
  id: number;
  tone: 'info' | 'success' | 'warning' | 'error';
  message: string;
}

interface SessionState {
  baseUrl: string;
  vehicleId: string;
  token: string;
  language: Language;
}

interface DriverContextValue {
  hydrated: boolean;
  session: SessionState | null;
  draftBaseUrl: string;
  setDraftBaseUrl: (url: string) => void;
  overview: DriverOverview | null;
  incidents: DriverIncidentItem[];
  loading: boolean;
  error: string | null;
  wsStatus: WsStatus;
  lastEvent: LiveEvent | null;
  banner: BannerNotice | null;
  dismissBanner: () => void;
  notify: (tone: BannerNotice['tone'], message: string) => void;
  signIn: (params: { baseUrl: string; vehicleId: string; token: string; language?: Language }) => Promise<void>;
  signOut: () => Promise<void>;
  setLanguage: (lang: Language) => void;
  refreshAll: () => Promise<void>;
}

const DriverContext = createContext<DriverContextValue | null>(null);

function describeLiveEvent(ev: LiveEvent): { tone: BannerNotice['tone']; message: string } | null {
  switch (ev.event_type) {
    case 'TripAssigned':
      return { tone: 'info', message: 'Dispatcher assigned a new trip & route.' };
    case 'TripStarted':
      return { tone: 'success', message: 'Trip marked In Progress.' };
    case 'TripCompleted':
      return { tone: 'success', message: 'Trip completed and synced with dispatcher.' };
    case 'IncidentOpened':
      return { tone: 'warning', message: 'Incident opened — Agent 2 assessing risk.' };
    case 'RiskUpdated':
      return { tone: 'warning', message: 'Risk assessment updated for active incident.' };
    case 'RecoveryPlanningUpdated':
      return { tone: 'info', message: 'Recovery plan generated — awaiting dispatcher approval.' };
    case 'RescueExecutionUpdated':
      return { tone: 'success', message: 'Dispatcher rescue plan updated!' };
    case 'DriverWaypointsConfirmed':
      return { tone: 'success', message: 'Stop waypoints added to route guidance.' };
    default:
      return null;
  }
}

export function DriverProvider({ children }: { children: React.ReactNode }) {
  const [hydrated, setHydrated] = useState(false);
  const [session, setSession] = useState<SessionState | null>(null);
  const [draftBaseUrl, setDraftBaseUrl] = useState(defaultBaseUrl());
  const [overview, setOverview] = useState<DriverOverview | null>(null);
  const [incidents, setIncidents] = useState<DriverIncidentItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [wsStatus, setWsStatus] = useState<WsStatus>('disconnected');
  const [lastEvent, setLastEvent] = useState<LiveEvent | null>(null);
  const [banner, setBanner] = useState<BannerNotice | null>(null);
  const bannerTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const notify = useCallback((tone: BannerNotice['tone'], message: string) => {
    const id = Date.now();
    setBanner({ id, tone, message });
    if (bannerTimerRef.current) clearTimeout(bannerTimerRef.current);
    bannerTimerRef.current = setTimeout(() => {
      setBanner((cur) => (cur?.id === id ? null : cur));
    }, 4500);
  }, []);

  const dismissBanner = useCallback(() => {
    setBanner(null);
  }, []);

  useEffect(() => {
    AsyncStorage.getItem(STORAGE_KEY)
      .then((raw) => {
        if (raw) {
          const parsed = JSON.parse(raw) as SessionState;
          if (parsed.baseUrl) setDraftBaseUrl(parsed.baseUrl);
          if (parsed.baseUrl && parsed.vehicleId && parsed.token) {
            setSession({
              baseUrl: normalizeBaseUrl(parsed.baseUrl),
              vehicleId: parsed.vehicleId,
              token: parsed.token,
              language: parsed.language === 'ta' ? 'ta' : 'en',
            });
          }
        }
      })
      .catch(() => {
        // Ignore storage read errors
      })
      .finally(() => setHydrated(true));
  }, []);

  const refreshAll = useCallback(async () => {
    if (!session) return;
    try {
      const [ov, incs] = await Promise.all([
        driverApi.getDriverOverview(session.baseUrl, session.vehicleId, session.token),
        driverApi.getDriverIncidents(session.baseUrl, session.vehicleId, session.token),
      ]);
      setOverview(ov);
      setIncidents(incs);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to reach HaulOwl server');
    }
  }, [session]);

  const signIn = useCallback(
    async (params: { baseUrl: string; vehicleId: string; token: string; language?: Language }) => {
      const cleanUrl = normalizeBaseUrl(params.baseUrl);
      const vid = params.vehicleId.trim().toUpperCase();
      const tok = params.token.trim();
      await driverApi.verifyDriverAuth(cleanUrl, vid, tok);
      const nextSession: SessionState = {
        baseUrl: cleanUrl,
        vehicleId: vid,
        token: tok,
        language: params.language ?? 'en',
      };
      setDraftBaseUrl(cleanUrl);
      setLoading(true);
      setSession(nextSession);
      await AsyncStorage.setItem(STORAGE_KEY, JSON.stringify(nextSession));
      try {
        const [ov, incs] = await Promise.all([
          driverApi.getDriverOverview(cleanUrl, vid, tok),
          driverApi.getDriverIncidents(cleanUrl, vid, tok),
        ]);
        setOverview(ov);
        setIncidents(incs);
        setError(null);
      } finally {
        setLoading(false);
      }
    },
    []
  );

  const signOut = useCallback(async () => {
    setSession(null);
    setOverview(null);
    setIncidents([]);
    setError(null);
    setWsStatus('disconnected');
    await AsyncStorage.removeItem(STORAGE_KEY);
  }, []);

  const setLanguage = useCallback((lang: Language) => {
    setSession((prev) => {
      if (!prev) return prev;
      const updated = { ...prev, language: lang };
      AsyncStorage.setItem(STORAGE_KEY, JSON.stringify(updated)).catch(() => {});
      return updated;
    });
  }, []);

  // Initial load + background polling fallback every 8 seconds
  useEffect(() => {
    if (!session) return;
    setLoading(true);
    refreshAll().finally(() => setLoading(false));
    const interval = setInterval(() => {
      refreshAll();
    }, 8000);
    return () => clearInterval(interval);
  }, [session, refreshAll]);

  // Live Driver WebSocket connected to Dispatcher/Agent event bus
  useEffect(() => {
    if (!session) {
      setWsStatus('disconnected');
      return;
    }
    let closedByUser = false;
    let ws: WebSocket | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

    const connect = (retry = false) => {
      if (closedByUser) return;
      setWsStatus(retry ? 'reconnecting' : 'connecting');
      const wsUrl = createDriverWebSocketUrl(session.baseUrl, session.vehicleId, session.token);
      ws = new WebSocket(wsUrl);

      ws.onopen = () => {
        setWsStatus('connected');
      };

      ws.onmessage = (msg) => {
        try {
          const data = JSON.parse(msg.data) as LiveEvent;
          if (data.event_type && data.event_type !== 'Connected') {
            setLastEvent(data);
            const info = describeLiveEvent(data);
            if (info) notify(info.tone, info.message);
            refreshAll();
          }
        } catch {
          // Ignore invalid JSON frames
        }
      };

      ws.onerror = () => {
        ws?.close();
      };

      ws.onclose = () => {
        if (closedByUser) {
          setWsStatus('disconnected');
          return;
        }
        setWsStatus('reconnecting');
        reconnectTimer = setTimeout(() => connect(true), 3000);
      };
    };

    connect(false);

    return () => {
      closedByUser = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      ws?.close();
      setWsStatus('disconnected');
    };
  }, [session, refreshAll, notify]);

  const value = useMemo<DriverContextValue>(
    () => ({
      hydrated,
      session,
      draftBaseUrl,
      setDraftBaseUrl,
      overview,
      incidents,
      loading,
      error,
      wsStatus,
      lastEvent,
      banner,
      dismissBanner,
      notify,
      signIn,
      signOut,
      setLanguage,
      refreshAll,
    }),
    [
      hydrated,
      session,
      draftBaseUrl,
      overview,
      incidents,
      loading,
      error,
      wsStatus,
      lastEvent,
      banner,
      dismissBanner,
      notify,
      signIn,
      signOut,
      setLanguage,
      refreshAll,
    ]
  );

  return <DriverContext.Provider value={value}>{children}</DriverContext.Provider>;
}

export function useDriver() {
  const ctx = useContext(DriverContext);
  if (!ctx) throw new Error('useDriver must be used within DriverProvider');
  return ctx;
}
