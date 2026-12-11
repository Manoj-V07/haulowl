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
import {
  API_BASE_URL,
  ApiError,
  createDriverWebSocketUrl,
  driverApi,
  normalizeBaseUrl,
  type DriverAccount,
  type DriverAccountSession,
} from '../lib/api';
import type { DriverIncidentItem, DriverOverview, Language, LiveEvent } from '../types/haulowl';

const STORAGE_KEY = 'haulowl_driver_session_v1';
const ACCOUNT_STORAGE_KEY = 'haulowl.driverAccount';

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
  accountTrip?: boolean;
  tripCodeSession?: boolean;
}

interface DriverContextValue {
  hydrated: boolean;
  session: SessionState | null;
  accountSession: DriverAccountSession | null;
  accountData: DriverAccount | null;
  accountError: string | null;
  overview: DriverOverview | null;
  incidents: DriverIncidentItem[];
  loading: boolean;
  error: string | null;
  wsStatus: WsStatus;
  lastEvent: LiveEvent | null;
  banner: BannerNotice | null;
  dismissBanner: () => void;
  notify: (tone: BannerNotice['tone'], message: string) => void;
  signInAccount: (next: DriverAccountSession) => Promise<void>;
  signOutAccount: () => Promise<void>;
  respondToOffer: (tripId: string, accepted: boolean, reason?: string) => Promise<void>;
  refreshAccount: () => Promise<void>;
  signIn: (params: SessionState & { persist?: boolean }) => Promise<void>;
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
      return { tone: 'warning', message: 'Your dispatcher has been notified of the incident.' };
    case 'RiskUpdated':
      return { tone: 'warning', message: 'Risk assessment updated for active incident.' };
    case 'RecoveryPlanningUpdated':
      return { tone: 'info', message: 'Recovery plan generated — awaiting dispatcher approval.' };
    case 'RescueExecutionUpdated':
      return { tone: 'success', message: 'Dispatcher rescue plan updated!' };
    case 'IncidentResolved':
      return { tone: 'success', message: 'Issue resolved — truck resumed on route.' };
    case 'DriverWaypointsConfirmed':
      return { tone: 'success', message: 'Stop waypoints added to route guidance.' };
    default:
      return null;
  }
}

export function DriverProvider({ children }: { children: React.ReactNode }) {
  const [hydrated, setHydrated] = useState(false);
  const [session, setSession] = useState<SessionState | null>(null);
  const [accountSession, setAccountSession] = useState<DriverAccountSession | null>(null);
  const [accountData, setAccountData] = useState<DriverAccount | null>(null);
  const [accountError, setAccountError] = useState<string | null>(null);
  const [overview, setOverview] = useState<DriverOverview | null>(null);
  const [incidents, setIncidents] = useState<DriverIncidentItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [wsStatus, setWsStatus] = useState<WsStatus>('disconnected');
  const [lastEvent, setLastEvent] = useState<LiveEvent | null>(null);
  const [banner, setBanner] = useState<BannerNotice | null>(null);
  const bannerTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const currentToken = useRef<string | null>(null);
  const lastOfferIdRef = useRef<string | null>(null);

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
    Promise.all([
      AsyncStorage.getItem(STORAGE_KEY),
      AsyncStorage.getItem(ACCOUNT_STORAGE_KEY),
    ])
      .then(([rawSession, rawAccount]) => {
        if (rawAccount) {
          const parsedAcc = JSON.parse(rawAccount) as DriverAccountSession;
          if (parsedAcc.token && normalizeBaseUrl(parsedAcc.baseUrl ?? '') === API_BASE_URL) {
            setAccountSession({
              baseUrl: API_BASE_URL,
              token: parsedAcc.token,
              language: parsedAcc.language === 'ta' ? 'ta' : 'en',
            });
          }
        }
        if (rawSession) {
          const parsed = JSON.parse(rawSession) as SessionState;
          if (parsed.vehicleId && parsed.token && normalizeBaseUrl(parsed.baseUrl ?? '') === API_BASE_URL) {
            currentToken.current = parsed.token;
            setLoading(true);
            setWsStatus('connecting');
            setSession({
              baseUrl: API_BASE_URL,
              vehicleId: parsed.vehicleId,
              token: parsed.token,
              language: parsed.language === 'ta' ? 'ta' : 'en',
              tripCodeSession: parsed.tripCodeSession === true,
            });
          }
        }
      })
      .catch(() => {
        // Ignore storage read errors
      })
      .finally(() => setHydrated(true));
  }, []);

  const signOut = useCallback(async () => {
    currentToken.current = null;
    setSession(null);
    setOverview(null);
    setIncidents([]);
    setError(null);
    setBanner(null);
    setWsStatus('disconnected');
    await AsyncStorage.removeItem(STORAGE_KEY);
  }, []);

  const signOutAccount = useCallback(async () => {
    if (accountSession) {
      await driverApi.logoutAccount(accountSession).catch(() => {});
    }
    lastOfferIdRef.current = null;
    setAccountSession(null);
    setAccountData(null);
    setAccountError(null);
    await AsyncStorage.removeItem(ACCOUNT_STORAGE_KEY);
    await signOut();
  }, [accountSession, signOut]);

  const signIn = useCallback(
    async (params: SessionState & { persist?: boolean }) => {
      const cleanUrl = normalizeBaseUrl(params.baseUrl);
      const vid = params.vehicleId.trim().toUpperCase();
      const tok = params.token.trim();
      await driverApi.verifyDriverAuth(cleanUrl, vid, tok);
      const nextSession: SessionState = {
        baseUrl: cleanUrl,
        vehicleId: vid,
        token: tok,
        language: params.language,
        accountTrip: params.persist === false,
        tripCodeSession: params.tripCodeSession,
      };
      const [ov, incs] = await Promise.all([
        driverApi.getDriverOverview(cleanUrl, vid, tok),
        driverApi.getDriverIncidents(cleanUrl, vid, tok),
      ]);
      if (params.persist !== false) await AsyncStorage.setItem(STORAGE_KEY, JSON.stringify(nextSession));
      currentToken.current = nextSession.token;
      setOverview(ov);
      setIncidents(incs);
      setError(null);
      setWsStatus('connecting');
      setSession(nextSession);
    },
    []
  );

  const refreshAccount = useCallback(async () => {
    if (!accountSession) return;
    try {
      const next = await driverApi.getAccount(accountSession);
      setAccountData(next);
      setAccountError(null);
      if (next.offer?.status === 'PENDING' && lastOfferIdRef.current !== next.offer.trip_id) {
        lastOfferIdRef.current = next.offer.trip_id;
        notify('info', `New trip offer: ${next.offer.origin_label} → ${next.offer.destination_label}`);
      }
      if (next.can_open_trip && next.offer?.vehicle_id && !session) {
        await signIn({
          baseUrl: accountSession.baseUrl,
          vehicleId: next.offer.vehicle_id,
          token: accountSession.token,
          language: accountSession.language,
          persist: false,
        });
      } else if (session?.accountTrip && !next.can_open_trip) {
        await signOut();
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        await signOutAccount();
        notify('info', 'Driver session expired. Please sign in again.');
      } else {
        setAccountError(err instanceof Error ? err.message : 'Unable to sync driver account');
      }
    }
  }, [accountSession, notify, session, signIn, signOut, signOutAccount]);

  const signInAccount = useCallback(
    async (next: DriverAccountSession) => {
      const normalized: DriverAccountSession = {
        baseUrl: normalizeBaseUrl(next.baseUrl),
        token: next.token,
        language: next.language === 'ta' ? 'ta' : 'en',
      };
      await AsyncStorage.setItem(ACCOUNT_STORAGE_KEY, JSON.stringify(normalized));
      setAccountSession(normalized);
      const data = await driverApi.getAccount(normalized);
      setAccountData(data);
      setAccountError(null);
      if (data.can_open_trip && data.offer?.vehicle_id) {
        await signIn({
          baseUrl: normalized.baseUrl,
          vehicleId: data.offer.vehicle_id,
          token: normalized.token,
          language: normalized.language,
          persist: false,
        });
      }
    },
    [signIn]
  );

  const respondToOffer = useCallback(
    async (tripId: string, accepted: boolean, reason?: string) => {
      if (!accountSession) return;
      const updated = await driverApi.respondToOffer(accountSession, tripId, accepted, reason);
      setAccountData(updated);
      setAccountError(null);
      if (accepted && updated.can_open_trip && updated.offer?.vehicle_id) {
        const vid = updated.offer.vehicle_id;
        await signIn({
          baseUrl: accountSession.baseUrl,
          vehicleId: vid,
          token: accountSession.token,
          language: accountSession.language,
          persist: false,
        });
        await driverApi.startTrip(accountSession.baseUrl, vid, accountSession.token).catch(() => {});
        const [ov, incs] = await Promise.all([
          driverApi.getDriverOverview(accountSession.baseUrl, vid, accountSession.token),
          driverApi.getDriverIncidents(accountSession.baseUrl, vid, accountSession.token),
        ]);
        setOverview(ov);
        setIncidents(incs);
        notify('success', `Trip accepted and started for ${vid}.`);
      } else if (!accepted) {
        notify('info', reason?.trim() ? `Trip declined: ${reason.trim()}` : 'Trip offer declined.');
      }
    },
    [accountSession, notify, signIn]
  );

  // Poll driver account every 5s so offers, history, and notifications stay live
  useEffect(() => {
    if (!accountSession) return;
    void refreshAccount();
    const timer = setInterval(() => {
      void refreshAccount();
    }, 5000);
    return () => clearInterval(timer);
  }, [accountSession, refreshAccount]);

  const refreshAll = useCallback(async () => {
    if (!session) return;
    try {
      const [ov, incs] = await Promise.all([
        driverApi.getDriverOverview(session.baseUrl, session.vehicleId, session.token),
        driverApi.getDriverIncidents(session.baseUrl, session.vehicleId, session.token),
      ]);
      if (currentToken.current !== session.token) return;
      setOverview(ov);
      setIncidents(incs);
      setError(null);
    } catch (err) {
      if (currentToken.current !== session.token) return;
      if ((session.tripCodeSession || session.accountTrip) && err instanceof ApiError && err.status === 401) {
        await signOut();
        if (session.tripCodeSession) notify('info', 'This trip has ended. Enter a new code to open another trip.');
      } else {
        setError(err instanceof Error ? err.message : 'Unable to connect to dispatch');
      }
    }
  }, [session, signOut, notify]);

  const setLanguage = useCallback((lang: Language) => {
    setAccountSession((prev) => {
      if (!prev) return prev;
      const updated = { ...prev, language: lang };
      AsyncStorage.setItem(ACCOUNT_STORAGE_KEY, JSON.stringify(updated)).catch(() => {});
      return updated;
    });
    setSession((prev) => {
      if (!prev) return prev;
      const updated = { ...prev, language: lang };
      if (!updated.accountTrip) AsyncStorage.setItem(STORAGE_KEY, JSON.stringify(updated)).catch(() => {});
      return updated;
    });
  }, []);

  // Initial load + background polling fallback every 8 seconds
  useEffect(() => {
    if (!session) return;
    const initialRefresh = setTimeout(() => {
      refreshAll().finally(() => setLoading(false));
    }, 0);
    const interval = setInterval(refreshAll, 8000);
    return () => {
      clearTimeout(initialRefresh);
      clearInterval(interval);
    };
  }, [session, refreshAll]);

  // Live driver updates from the dispatch service
  useEffect(() => {
    if (!session) return;
    let closedByUser = false;
    let ws: WebSocket | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

    const connect = () => {
      if (closedByUser) return;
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
        reconnectTimer = setTimeout(connect, 3000);
      };
    };

    connect();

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
      accountSession,
      accountData,
      accountError,
      overview,
      incidents,
      loading,
      error,
      wsStatus,
      lastEvent,
      banner,
      dismissBanner,
      notify,
      signInAccount,
      signOutAccount,
      respondToOffer,
      refreshAccount,
      signIn,
      signOut,
      setLanguage,
      refreshAll,
    }),
    [
      hydrated,
      session,
      accountSession,
      accountData,
      accountError,
      overview,
      incidents,
      loading,
      error,
      wsStatus,
      lastEvent,
      banner,
      dismissBanner,
      notify,
      signInAccount,
      signOutAccount,
      respondToOffer,
      refreshAccount,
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
