import { useEffect } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { createWebSocketUrl } from '@/lib/api';
import { useAuthStore } from '@/store/authStore';

/**
 * Maintains the real-time WebSocket stream for dispatcher or driver sessions
 * and automatically invalidates relevant TanStack Query caches on incoming events.
 */
export function useRealtimeStream() {
  const { token, role, vehicleId, setWsStatus, recordLiveEvent } = useAuthStore();
  const queryClient = useQueryClient();

  useEffect(() => {
    if (!token || !role) {
      setWsStatus('disconnected');
      return;
    }
    if (role !== 'dispatcher' && role !== 'driver') {
      setWsStatus('disconnected');
      return;
    }

    const wsPath =
      role === 'dispatcher'
        ? '/api/dispatcher/ws'
        : `/driver/${encodeURIComponent(vehicleId ?? '')}/navigation/ws`;

    let ws: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let startTimer: number | null = null;
    let closedByUser = false;

    const connect = (isRetry = false) => {
      if (closedByUser) return;
      setWsStatus(isRetry ? 'reconnecting' : 'connecting');
      const url = createWebSocketUrl(wsPath, token);
      ws = new WebSocket(url);

      ws.onopen = () => {
        setWsStatus('connected');
      };

      ws.onmessage = (msg) => {
        try {
          const data = JSON.parse(msg.data);
          if (role === 'dispatcher') {
            if (Array.isArray(data.recent_events)) {
              data.recent_events.forEach(recordLiveEvent);
            } else if (data.event_type) {
              recordLiveEvent(data);
              // Invalidate live queries selectively
              queryClient.invalidateQueries({ queryKey: ['dispatcher-overview'] });
              if (
                data.event_type.includes('Incident') ||
                data.event_type.includes('Risk') ||
                data.event_type.includes('Recovery') ||
                data.event_type.includes('Rescue')
              ) {
                queryClient.invalidateQueries({ queryKey: ['incidents'] });
                queryClient.invalidateQueries({ queryKey: ['agents'] });
              }
              if (
                data.event_type.includes('Telemetry') ||
                data.event_type.includes('Driver') ||
                data.event_type.includes('Trip')
              ) {
                queryClient.invalidateQueries({ queryKey: ['vehicles'] });
                queryClient.invalidateQueries({ queryKey: ['vehicle-detail'] });
              }
            }
          } else {
            // Driver navigation snapshot
            queryClient.invalidateQueries({ queryKey: ['driver-overview', vehicleId] });
            queryClient.invalidateQueries({ queryKey: ['driver-navigation', vehicleId] });
          }
        } catch {
          // Ignore malformed heartbeat frames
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
        reconnectTimer = window.setTimeout(() => connect(true), 3000);
      };
    };

    startTimer = window.setTimeout(() => connect(false), 60);

    return () => {
      closedByUser = true;
      if (startTimer !== null) window.clearTimeout(startTimer);
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      ws?.close();
      setWsStatus('disconnected');
    };
  }, [token, role, vehicleId, setWsStatus, recordLiveEvent, queryClient]);
}
