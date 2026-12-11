import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Linking,
  Modal,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Switch,
  Text,
  TextInput,
  View,
} from 'react-native';
import * as Location from 'expo-location';
import { Ionicons } from '@expo/vector-icons';
import { CorridorMapCard } from '../components/CorridorMapCard';
import { TripOfferDeclineModal } from '../components/TripOfferDeclineModal';
import { useDriver } from '../context/DriverContext';
import { driverApi } from '../lib/api';
import { formatRelativeTime, formatShortTime, routeTotalKm } from '../lib/geo';
import { COLORS } from '../theme';
import type { GeoLocation } from '../types/haulowl';

const CORRIDOR_PREVIEW: GeoLocation[] = [
  { latitude: 10.3673, longitude: 77.9803 },
  { latitude: 10.2734, longitude: 77.9206 },
  { latitude: 10.1659, longitude: 77.9183 },
  { latitude: 10.0540, longitude: 77.9924 },
  { latitude: 9.9252, longitude: 78.1198 },
];

export function TripScreen({ onOpenAlertsTab }: { onOpenAlertsTab?: () => void } = {}) {
  const {
    session,
    accountSession,
    accountData,
    overview,
    refreshAll,
    refreshAccount,
    respondToOffer,
    notify,
    signOut,
  } = useDriver();
  const [refreshing, setRefreshing] = useState(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [autoGps, setAutoGps] = useState(false);
  const [completeOpen, setCompleteOpen] = useState(false);
  const [cancelOpen, setCancelOpen] = useState(false);
  const [cancelReason, setCancelReason] = useState('');
  const [declineOfferOpen, setDeclineOfferOpen] = useState(false);
  const [podRef, setPodRef] = useState('');
  const [odometerKm, setOdometerKm] = useState('');
  const [completionNotes, setCompletionNotes] = useState('');
  const stepIndexRef = useRef(0);

  const route = overview?.route ?? null;
  const activeTrip = overview?.active_trip ?? null;
  const simulationStatus = overview?.route_simulation_status;
  const recentTrips = useMemo(() => {
    const merged = [...(overview?.recent_trips ?? []), ...(accountData?.trip_history ?? [])];
    const seen = new Set<string>();
    return merged.filter((item) => {
      if (seen.has(item.trip_id)) return false;
      seen.add(item.trip_id);
      return true;
    });
  }, [overview?.recent_trips, accountData?.trip_history]);
  const navigation = overview?.navigation ?? null;
  const telemetry = overview?.telemetry ?? null;
  const profile = overview?.profile ?? null;
  const pendingOffer = accountData?.offer?.status === 'PENDING' ? accountData.offer : null;

  const activePolyline = simulationStatus
    ? overview?.route_simulation_path ?? route?.polyline ?? CORRIDOR_PREVIEW
    : navigation?.approved_path?.polyline ?? route?.polyline ?? CORRIDOR_PREVIEW;
  const totalKm = useMemo(() => routeTotalKm(route?.polyline), [route?.polyline]);
  const progressKm = navigation?.route_progress_km ?? 0;
  const remainingKm = Math.max(0, totalKm - progressKm);
  const progressPct = totalKm > 0 ? Math.min(100, Math.round((progressKm / totalKm) * 100)) : 0;

  const getBestLocation = async (): Promise<GeoLocation> => {
    try {
      const perm = await Location.requestForegroundPermissionsAsync();
      if (perm.status === 'granted') {
        const pos = await Location.getCurrentPositionAsync({
          accuracy: Location.Accuracy.Balanced,
        });
        return {
          latitude: pos.coords.latitude,
          longitude: pos.coords.longitude,
          speed_kmh:
            pos.coords.speed != null && pos.coords.speed >= 0
              ? Math.round(pos.coords.speed * 3.6)
              : 45,
          heading_deg:
            pos.coords.heading != null && pos.coords.heading >= 0
              ? pos.coords.heading
              : 180,
        };
      }
    } catch {
      // Fallback to route step when device GPS is unavailable
    }

    if (route?.polyline && route.polyline.length > 0) {
      stepIndexRef.current = Math.min(
        route.polyline.length - 1,
        stepIndexRef.current + 1
      );
      const pt = route.polyline[stepIndexRef.current];
      return {
        latitude: pt.latitude,
        longitude: pt.longitude,
        speed_kmh: 52,
        heading_deg: 170,
      };
    }

    if (telemetry?.gps) {
      return {
        latitude: telemetry.gps.latitude,
        longitude: telemetry.gps.longitude,
        speed_kmh: telemetry.gps.speed_kmh ?? 0,
        heading_deg: telemetry.gps.heading_deg ?? 180,
      };
    }

    return { latitude: 10.3673, longitude: 77.9803, speed_kmh: 40, heading_deg: 180 };
  };

  const handleSendGpsPing = async (silent = false) => {
    if (!session || simulationStatus) return;
    if (!silent) setBusyAction('gps');
    try {
      const loc = await getBestLocation();
      const result = await driverApi.sendTelemetry(session.baseUrl, session.vehicleId, session.token, {
        location: loc,
        ignition_on: true,
      });
      if (!silent && result.disposition !== 'simulation_active') {
        notify(
          'success',
          `GPS synced (${loc.latitude.toFixed(4)}, ${loc.longitude.toFixed(4)})`
        );
      }
      await refreshAll();
    } catch (err) {
      if (!silent) {
        notify('error', err instanceof Error ? err.message : 'GPS update failed');
      }
    } finally {
      if (!silent) setBusyAction(null);
    }
  };

  useEffect(() => {
    if (!autoGps || !session || simulationStatus) return;
    const timer = setInterval(() => {
      handleSendGpsPing(true);
    }, 10000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoGps, session, simulationStatus]);

  const handleStartTrip = async () => {
    if (!session) return;
    setBusyAction('start');
    try {
      await driverApi.startTrip(session.baseUrl, session.vehicleId, session.token);
      notify('success', 'Trip started — dispatcher notified.');
      await refreshAll();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Could not start trip');
    } finally {
      setBusyAction(null);
    }
  };

  const handleCompleteTrip = async () => {
    if (!session) return;
    setBusyAction('complete');
    try {
      const loc = route?.polyline?.[route.polyline.length - 1] ?? telemetry?.gps ?? undefined;
      const parsedOdo = odometerKm.trim() ? Number(odometerKm.trim()) : undefined;
      await driverApi.completeTrip(session.baseUrl, session.vehicleId, session.token, {
        pod_reference: podRef.trim() || undefined,
        odometer_km: parsedOdo && !Number.isNaN(parsedOdo) ? parsedOdo : undefined,
        completion_notes: completionNotes.trim() || undefined,
        location: loc
          ? { latitude: loc.latitude, longitude: loc.longitude, speed_kmh: 0 }
          : undefined,
      });
      setCompleteOpen(false);
      setPodRef('');
      setOdometerKm('');
      setCompletionNotes('');
      setAutoGps(false);
      if (session.accountTrip || session.tripCodeSession) {
        await signOut();
        if (session.tripCodeSession) notify('success', 'Trip completed. Dispatch has been notified.');
        return;
      }
      notify('success', 'Trip completed and delivery confirmation sent to dispatch.');
      await refreshAll();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Could not complete trip');
    } finally {
      setBusyAction(null);
    }
  };

  const handleCancelTrip = async () => {
    if (!session) return;
    setBusyAction('cancel');
    try {
      await driverApi.cancelTrip(session.baseUrl, session.vehicleId, session.token, cancelReason);
      setCancelOpen(false);
      setCancelReason('');
      setAutoGps(false);
      notify('info', 'Trip cancelled.');
      if (session.accountTrip || session.tripCodeSession) {
        await refreshAccount();
        await signOut();
        return;
      }
      await refreshAll();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Could not cancel trip');
    } finally {
      setBusyAction(null);
    }
  };

  const handleProposalDecision = async (proposalId: string, accepted: boolean) => {
    if (!session) return;
    setBusyAction('proposal');
    try {
      await driverApi.confirmNavigation(
        session.baseUrl,
        session.vehicleId,
        session.token,
        proposalId,
        accepted
      );
      notify('success', accepted ? 'Reroute confirmed' : 'Reroute declined');
      await refreshAll();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to respond to proposal');
    } finally {
      setBusyAction(null);
    }
  };

  const handleOpenMaps = async () => {
    const poly = activePolyline;
    if (!poly || poly.length < 2) {
      notify('warning', 'No active route available to open in Maps.');
      return;
    }
    const origin = telemetry?.gps
      ? `${telemetry.gps.latitude},${telemetry.gps.longitude}`
      : `${poly[0].latitude},${poly[0].longitude}`;
    const dest = `${poly[poly.length - 1].latitude},${poly[poly.length - 1].longitude}`;
    const waypoints = (navigation?.waypoints ?? [])
      .map((wp) => `${wp.location.latitude},${wp.location.longitude}`)
      .join('|');
    const url =
      `https://www.google.com/maps/dir/?api=1&origin=${encodeURIComponent(origin)}` +
      `&destination=${encodeURIComponent(dest)}` +
      `&travelmode=driving` +
      (waypoints ? `&waypoints=${encodeURIComponent(waypoints)}` : '');
    try {
      await Linking.openURL(url);
    } catch {
      notify('error', 'Unable to launch Maps on this device.');
    }
  };

  const onRefresh = async () => {
    setRefreshing(true);
    await Promise.all([refreshAll(), refreshAccount()]);
    setRefreshing(false);
  };

  const tripStatus = activeTrip?.status ?? (route ? 'ASSIGNED' : null);

  return (
    <>
      <ScrollView
        style={styles.container}
        contentContainerStyle={styles.content}
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            onRefresh={onRefresh}
            tintColor={COLORS.cyan}
          />
        }
      >
        {/* Pending reroute or safety proposal */}
        {navigation?.proposal && navigation.proposal.status === 'pending' ? (
          <View style={styles.proposalBanner}>
            <View style={styles.proposalHeader}>
              <Ionicons name="warning" size={18} color={COLORS.amber} />
              <Text style={styles.proposalTitle}>
                {navigation.proposal.kind === 'return'
                  ? 'Off-Route Detected — Return Path Ready'
                  : 'Security Alert — Safer Parking Proposed'}
              </Text>
            </View>
            <Text style={styles.proposalBody}>
              {navigation.proposal.replaced_stop
                ? `Replaces compromised stop: ${navigation.proposal.replaced_stop}`
                : `${navigation.proposal.path?.distance_km.toFixed(1) ?? '—'} km · ${Math.round(
                    navigation.proposal.path?.minutes ?? 0
                  )} min truck-legal return`}
            </Text>
            <View style={styles.proposalActions}>
              <Pressable
                style={styles.declineBtn}
                disabled={busyAction === 'proposal'}
                onPress={() => handleProposalDecision(navigation.proposal!.proposal_id, false)}
              >
                <Text style={styles.declineText}>Decline</Text>
              </Pressable>
              <Pressable
                style={styles.acceptBtn}
                disabled={busyAction === 'proposal'}
                onPress={() => handleProposalDecision(navigation.proposal!.proposal_id, true)}
              >
                <Text style={styles.acceptText}>Confirm Reroute</Text>
              </Pressable>
            </View>
          </View>
        ) : null}

        {/* Active Dispatcher Trip Card */}
        <View style={styles.card}>
          <View style={styles.cardHeader}>
            <View>
              <Text style={styles.kicker}>DISPATCHER ASSIGNMENT</Text>
              <Text style={styles.routeTitle}>
                {activeTrip
                  ? `${activeTrip.origin_label || 'Origin'} → ${
                      activeTrip.destination_label || 'Destination'
                    }`
                  : route
                  ? route.route_id
                  : 'Waiting for Dispatcher Trip'}
              </Text>
            </View>
            {tripStatus ? (
              <View
                style={[
                  styles.statusBadge,
                  tripStatus === 'IN_PROGRESS'
                    ? styles.badgeInProgress
                    : styles.badgeAssigned,
                ]}
              >
                <Text
                  style={[
                    styles.statusText,
                    {
                      color:
                        tripStatus === 'IN_PROGRESS' ? COLORS.lime : COLORS.cyan,
                    },
                  ]}
                >
                  {tripStatus}
                </Text>
              </View>
            ) : null}
          </View>

          {route || activeTrip ? (
            <>
              {activeTrip?.driver_notes ? (
                <View style={styles.notesBox}>
                  <Ionicons name="chatbox-ellipses-outline" size={14} color={COLORS.cyan} />
                  <Text style={styles.notesText}>{activeTrip.driver_notes}</Text>
                </View>
              ) : null}

              <View style={styles.metricsGrid}>
                <View style={styles.metricCell}>
                  <Text style={styles.metricLabel}>CARGO</Text>
                  <Text style={styles.metricValue} numberOfLines={1}>
                    {profile?.cargo.description ?? '—'}
                  </Text>
                </View>
                <View style={styles.metricCell}>
                  <Text style={styles.metricLabel}>DEADLINE</Text>
                  <Text style={styles.metricValue}>
                    {formatRelativeTime(profile?.delivery_deadline)}
                  </Text>
                </View>
                <View style={styles.metricCell}>
                  <Text style={styles.metricLabel}>REMAINING</Text>
                  <Text style={[styles.metricValue, { color: COLORS.cyan }]}>
                    {totalKm > 0 ? `${remainingKm.toFixed(1)} km` : '—'}
                  </Text>
                </View>
                <View style={styles.metricCell}>
                  <Text style={styles.metricLabel}>ROUTE ID</Text>
                  <Text style={styles.metricValue} numberOfLines={1}>
                    {activeTrip?.route_id ?? route?.route_id ?? '—'}
                  </Text>
                </View>
              </View>

              <View style={styles.progressWrap}>
                <View style={styles.progressHeader}>
                  <Text style={styles.progressLabel}>Trip Progress</Text>
                  <Text style={styles.progressPct}>{progressPct}%</Text>
                </View>
                <View style={styles.progressTrack}>
                  <View
                    style={[
                      styles.progressFill,
                      { width: `${Math.max(4, progressPct)}%` },
                    ]}
                  />
                </View>
              </View>

              {/* Trip Action Controls */}
              <View style={styles.actionsWrap}>
                {tripStatus === 'ASSIGNED' ? (
                  <View style={styles.inProgressActions}>
                    <Pressable
                      style={[styles.primaryBtn, { flex: 2 }]}
                      onPress={handleStartTrip}
                      disabled={busyAction === 'start'}
                    >
                      {busyAction === 'start' ? (
                        <ActivityIndicator color={COLORS.bg} />
                      ) : (
                        <>
                          <Ionicons name="play" size={18} color={COLORS.bg} />
                          <Text style={styles.primaryBtnText}>Start Trip</Text>
                        </>
                      )}
                    </Pressable>
                    <Pressable
                      style={styles.secondaryBtn}
                      onPress={handleOpenMaps}
                    >
                      <Ionicons name="map-outline" size={16} color={COLORS.cyan} />
                      <Text style={styles.secondaryBtnText}>Maps</Text>
                    </Pressable>
                    <Pressable
                      style={styles.cancelTripBtn}
                      onPress={() => setCancelOpen(true)}
                    >
                      <Ionicons name="close-circle-outline" size={16} color={COLORS.red} />
                      <Text style={styles.cancelTripBtnText}>Cancel</Text>
                    </Pressable>
                  </View>
                ) : (
                  <>
                    <View style={styles.inProgressActions}>
                      {!simulationStatus && (
                        <Pressable
                          style={styles.secondaryBtn}
                          onPress={() => handleSendGpsPing(false)}
                          disabled={busyAction === 'gps'}
                        >
                          {busyAction === 'gps' ? (
                            <ActivityIndicator size="small" color={COLORS.cyan} />
                          ) : (
                            <>
                              <Ionicons name="locate" size={16} color={COLORS.cyan} />
                              <Text style={styles.secondaryBtnText}>Send GPS Ping</Text>
                            </>
                          )}
                        </Pressable>
                      )}

                      <Pressable
                        style={styles.secondaryBtn}
                        onPress={handleOpenMaps}
                      >
                        <Ionicons name="map-outline" size={16} color={COLORS.cyan} />
                        <Text style={styles.secondaryBtnText}>Maps</Text>
                      </Pressable>

                      <Pressable
                        style={styles.completeBtn}
                        onPress={() => setCompleteOpen(true)}
                      >
                        <Ionicons name="checkmark-done" size={16} color={COLORS.bg} />
                        <Text style={styles.completeBtnText}>Complete Trip</Text>
                      </Pressable>
                    </View>
                    <Pressable
                      style={styles.cancelTripRowBtn}
                      onPress={() => setCancelOpen(true)}
                    >
                      <Ionicons name="close-circle-outline" size={15} color={COLORS.red} />
                      <Text style={styles.cancelTripBtnText}>Cancel Trip</Text>
                    </Pressable>
                  </>
                )}

                {simulationStatus === 'PAUSED' && (
                  <Text style={[styles.autoGpsSub, { color: COLORS.amber }]}>
                    Trip simulation paused until all issues are resolved.
                  </Text>
                )}
                {simulationStatus === 'ARRIVED' && (
                  <Text style={[styles.autoGpsSub, { color: COLORS.lime }]}>
                    Truck reached its destination.
                  </Text>
                )}
                {tripStatus === 'IN_PROGRESS' && !simulationStatus ? (
                  <View style={styles.autoGpsRow}>
                    <View>
                      <Text style={styles.autoGpsTitle}>Auto-Stream Live GPS</Text>
                      <Text style={styles.autoGpsSub}>
                        Sends position every 10s to Dispatcher Radar
                      </Text>
                    </View>
                    <Switch
                      value={autoGps}
                      onValueChange={setAutoGps}
                      trackColor={{ false: COLORS.border, true: 'rgba(0,200,245,0.4)' }}
                      thumbColor={autoGps ? COLORS.cyan : COLORS.textDim}
                    />
                  </View>
                ) : null}
              </View>
            </>
          ) : pendingOffer ? (
            <View style={styles.emptyTrip}>
              <Ionicons name="paper-plane" size={28} color={COLORS.lime} />
              <Text style={styles.routeTitle}>
                {pendingOffer.origin_label} → {pendingOffer.destination_label}
              </Text>
              <Text style={styles.emptyTripText}>
                New trip offer for {pendingOffer.vehicle_id}
                {pendingOffer.driver_notes ? ` · ${pendingOffer.driver_notes}` : ''}
              </Text>
              <View style={styles.inProgressActions}>
                <Pressable
                  style={styles.secondaryBtn}
                  disabled={busyAction === 'offer'}
                  onPress={() => setDeclineOfferOpen(true)}
                >
                  <Text style={styles.secondaryBtnText}>Decline</Text>
                </Pressable>
                <Pressable
                  style={styles.completeBtn}
                  disabled={busyAction === 'offer'}
                  onPress={async () => {
                    setBusyAction('offer');
                    try {
                      await respondToOffer(pendingOffer.trip_id, true);
                    } finally {
                      setBusyAction(null);
                    }
                  }}
                >
                  <Ionicons name="checkmark-circle" size={16} color={COLORS.bg} />
                  <Text style={styles.completeBtnText}>Accept Trip</Text>
                </Pressable>
              </View>
            </View>
          ) : (
            <View style={styles.emptyTrip}>
              <Ionicons name="time-outline" size={28} color={COLORS.textDim} />
              <Text style={styles.emptyTripText}>
                {session
                  ? `No active trip right now. When the dispatcher assigns a route to ${session.vehicleId}, it will appear here immediately.`
                  : accountSession
                  ? 'No active trip assigned yet. You can browse your corridor map, trip history, and dispatcher notifications below.'
                  : 'Waiting for dispatcher trip assignment.'}
              </Text>
              {!session && onOpenAlertsTab ? (
                <Pressable style={styles.secondaryBtn} onPress={onOpenAlertsTab}>
                  <Ionicons name="notifications-outline" size={16} color={COLORS.cyan} />
                  <Text style={styles.secondaryBtnText}>Check Dispatcher Notifications</Text>
                </Pressable>
              ) : null}
            </View>
          )}
        </View>

        {/* Corridor Radar Map */}
        <CorridorMapCard
          polyline={activePolyline}
          truckLocation={telemetry?.gps}
          waypoints={navigation?.waypoints ?? []}
          hazards={overview?.hazards ?? []}
        />

        {/* Upcoming Confirmed Waypoints */}
        <View style={styles.card}>
          <Text style={styles.sectionTitle}>CONFIRMED WAYPOINTS</Text>
          {navigation?.waypoints && navigation.waypoints.length > 0 ? (
            navigation.waypoints.map((wp, idx) => (
              <View key={`${wp.poi_id}-${idx}`} style={styles.listItem}>
                <View style={styles.listLeft}>
                  <Text style={styles.listTitle}>{wp.name}</Text>
                  <Text style={styles.listSub}>
                    {wp.action.toUpperCase()} · {wp.stay_minutes} min stay
                  </Text>
                </View>
                <Text style={styles.listMeta}>{formatRelativeTime(wp.eta)}</Text>
              </View>
            ))
          ) : (
            <Text style={styles.emptyHint}>
              No stops confirmed yet. Open the Stops tab to plan diesel/EV charging &amp; food.
            </Text>
          )}
        </View>

        {/* Recent Trip History */}
        <View style={styles.card}>
          <Text style={styles.sectionTitle}>RECENT TRIPS</Text>
          {recentTrips.length > 0 ? (
            recentTrips.slice(0, 5).map((t) => (
              <View key={t.trip_id} style={styles.listItem}>
                <View style={styles.listLeft}>
                  <Text style={styles.listTitle} numberOfLines={1}>
                    {t.origin_label || 'Origin'} → {t.destination_label || 'Destination'}
                  </Text>
                  <Text style={styles.listSub}>
                    {t.status}
                    {t.pod_reference ? ` · POD ${t.pod_reference}` : ''}
                  </Text>
                </View>
                <Text style={styles.listMeta}>
                  {formatShortTime(t.completed_at || t.started_at || t.assigned_at)}
                </Text>
              </View>
            ))
          ) : (
            <Text style={styles.emptyHint}>No completed or historical trips recorded yet.</Text>
          )}
        </View>
      </ScrollView>

      {/* Complete Trip / ePOD Modal */}
      <Modal
        visible={completeOpen}
        transparent
        animationType="slide"
        onRequestClose={() => setCompleteOpen(false)}
      >
        <View style={styles.modalBackdrop}>
          <View style={styles.modalCard}>
            <View style={styles.modalHeader}>
              <Text style={styles.modalTitle}>Complete Trip &amp; Submit ePOD</Text>
              <Pressable onPress={() => setCompleteOpen(false)}>
                <Ionicons name="close" size={22} color={COLORS.textMuted} />
              </Pressable>
            </View>
            <Text style={styles.modalDesc}>
              Confirm delivery completion to notify the dispatcher and close this active trip.
            </Text>

            <Text style={styles.inputLabel}>PROOF OF DELIVERY / RECEIPT CODE</Text>
            <TextInput
              value={podRef}
              onChangeText={setPodRef}
              placeholder="e.g. POD-4092"
              placeholderTextColor={COLORS.textDim}
              style={styles.modalInput}
            />

            <Text style={styles.inputLabel}>ODOMETER READING (KM, OPTIONAL)</Text>
            <TextInput
              value={odometerKm}
              onChangeText={setOdometerKm}
              keyboardType="numeric"
              placeholder="e.g. 48210"
              placeholderTextColor={COLORS.textDim}
              style={styles.modalInput}
            />

            <Text style={styles.inputLabel}>DELIVERY NOTES (OPTIONAL)</Text>
            <TextInput
              value={completionNotes}
              onChangeText={setCompletionNotes}
              multiline
              numberOfLines={3}
              placeholder="Unloaded at dock 4, seal intact..."
              placeholderTextColor={COLORS.textDim}
              style={[styles.modalInput, { minHeight: 72, textAlignVertical: 'top' }]}
            />

            <View style={styles.modalActions}>
              <Pressable
                style={styles.modalCancel}
                onPress={() => setCompleteOpen(false)}
              >
                <Text style={styles.declineText}>Cancel</Text>
              </Pressable>
              <Pressable
                style={styles.modalSubmit}
                disabled={busyAction === 'complete'}
                onPress={handleCompleteTrip}
              >
                {busyAction === 'complete' ? (
                  <ActivityIndicator color={COLORS.bg} />
                ) : (
                  <Text style={styles.completeBtnText}>Confirm Completion</Text>
                )}
              </Pressable>
            </View>
          </View>
        </View>
      </Modal>

      <Modal
        visible={cancelOpen}
        transparent
        animationType="slide"
        onRequestClose={() => setCancelOpen(false)}
      >
        <View style={styles.modalBackdrop}>
          <View style={styles.modalCard}>
            <View style={styles.modalHeader}>
              <Text style={styles.modalTitle}>Cancel Active Trip</Text>
              <Pressable onPress={() => setCancelOpen(false)}>
                <Ionicons name="close" size={22} color={COLORS.textMuted} />
              </Pressable>
            </View>
            <Text style={styles.modalDesc}>
              This will cancel the trip and notify the dispatcher immediately.
            </Text>
            <Text style={styles.inputLabel}>REASON (OPTIONAL)</Text>
            <TextInput
              value={cancelReason}
              onChangeText={setCancelReason}
              placeholder="e.g. Load cancelled or vehicle unavailable"
              placeholderTextColor={COLORS.textDim}
              style={styles.modalInput}
            />
            <View style={styles.modalActions}>
              <Pressable
                style={styles.modalCancel}
                onPress={() => setCancelOpen(false)}
              >
                <Text style={styles.declineText}>Keep Trip</Text>
              </Pressable>
              <Pressable
                style={[styles.modalSubmit, { backgroundColor: COLORS.red }]}
                disabled={busyAction === 'cancel'}
                onPress={handleCancelTrip}
              >
                {busyAction === 'cancel' ? (
                  <ActivityIndicator color="#FFFFFF" />
                ) : (
                  <Text style={{ color: '#FFFFFF', fontWeight: '800', fontSize: 13 }}>Confirm Cancel</Text>
                )}
              </Pressable>
            </View>
          </View>
        </View>
      </Modal>

      <TripOfferDeclineModal
        visible={declineOfferOpen}
        submitting={busyAction === 'offer'}
        vehicleId={pendingOffer?.vehicle_id}
        onClose={() => setDeclineOfferOpen(false)}
        onSubmit={async (reason) => {
          if (!pendingOffer) return;
          setBusyAction('offer');
          try {
            await respondToOffer(pendingOffer.trip_id, false, reason);
            setDeclineOfferOpen(false);
          } finally {
            setBusyAction(null);
          }
        }}
      />
    </>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: COLORS.bg },
  content: { padding: 14, gap: 12, paddingBottom: 28 },
  proposalBanner: {
    backgroundColor: 'rgba(245, 158, 11, 0.12)',
    borderWidth: 1,
    borderColor: 'rgba(245, 158, 11, 0.5)',
    borderRadius: 12,
    padding: 12,
    gap: 8,
  },
  proposalHeader: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  proposalTitle: { color: COLORS.amber, fontSize: 13, fontWeight: '800', flex: 1 },
  proposalBody: { color: COLORS.text, fontSize: 12 },
  proposalActions: { flexDirection: 'row', gap: 10, marginTop: 4 },
  declineBtn: {
    flex: 1,
    borderWidth: 1,
    borderColor: COLORS.border,
    backgroundColor: COLORS.card,
    borderRadius: 8,
    paddingVertical: 9,
    alignItems: 'center',
  },
  declineText: { color: COLORS.textMuted, fontSize: 12, fontWeight: '700' },
  cancelTripBtn: {
    borderWidth: 1,
    borderColor: 'rgba(239, 68, 68, 0.45)',
    backgroundColor: 'rgba(239, 68, 68, 0.1)',
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 11,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 5,
  },
  cancelTripRowBtn: {
    borderWidth: 1,
    borderColor: 'rgba(239, 68, 68, 0.4)',
    backgroundColor: 'rgba(239, 68, 68, 0.08)',
    borderRadius: 10,
    paddingVertical: 10,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
  },
  cancelTripBtnText: { color: COLORS.red, fontSize: 12, fontWeight: '700' },
  acceptBtn: {
    flex: 1,
    backgroundColor: COLORS.lime,
    borderRadius: 8,
    paddingVertical: 9,
    alignItems: 'center',
  },
  acceptText: { color: COLORS.bg, fontSize: 12, fontWeight: '800' },
  card: {
    backgroundColor: COLORS.card,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: COLORS.border,
    padding: 14,
    gap: 12,
  },
  cardHeader: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    justifyContent: 'space-between',
    gap: 8,
  },
  kicker: {
    color: COLORS.textDim,
    fontSize: 10,
    fontWeight: '700',
    letterSpacing: 0.9,
  },
  routeTitle: {
    color: COLORS.text,
    fontSize: 16,
    fontWeight: '800',
    marginTop: 2,
  },
  statusBadge: {
    paddingHorizontal: 8,
    paddingVertical: 4,
    borderRadius: 6,
    borderWidth: 1,
  },
  badgeAssigned: {
    backgroundColor: 'rgba(0, 200, 245, 0.12)',
    borderColor: 'rgba(0, 200, 245, 0.35)',
  },
  badgeInProgress: {
    backgroundColor: 'rgba(198, 246, 78, 0.12)',
    borderColor: 'rgba(198, 246, 78, 0.35)',
  },
  statusText: { fontSize: 10, fontWeight: '800' },
  notesBox: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: 8,
    backgroundColor: COLORS.bgElevated,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: COLORS.border,
    padding: 10,
  },
  notesText: { color: COLORS.text, fontSize: 12, flex: 1 },
  metricsGrid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
  },
  metricCell: {
    width: '48%',
    backgroundColor: COLORS.bgElevated,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: COLORS.border,
    padding: 9,
  },
  metricLabel: { color: COLORS.textDim, fontSize: 9, fontWeight: '700' },
  metricValue: { color: COLORS.text, fontSize: 13, fontWeight: '700', marginTop: 2 },
  progressWrap: { gap: 4 },
  progressHeader: { flexDirection: 'row', justifyContent: 'space-between' },
  progressLabel: { color: COLORS.textMuted, fontSize: 11 },
  progressPct: { color: COLORS.lime, fontSize: 11, fontWeight: '800' },
  progressTrack: {
    height: 8,
    borderRadius: 4,
    backgroundColor: COLORS.bg,
    borderWidth: 1,
    borderColor: COLORS.border,
    overflow: 'hidden',
  },
  progressFill: {
    height: '100%',
    backgroundColor: COLORS.cyan,
  },
  actionsWrap: { gap: 10 },
  primaryBtn: {
    backgroundColor: COLORS.lime,
    borderRadius: 10,
    paddingVertical: 13,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
  },
  primaryBtnText: { color: COLORS.bg, fontSize: 14, fontWeight: '800' },
  inProgressActions: { flexDirection: 'row', gap: 10 },
  secondaryBtn: {
    flex: 1,
    borderWidth: 1,
    borderColor: 'rgba(0, 200, 245, 0.45)',
    backgroundColor: 'rgba(0, 200, 245, 0.1)',
    borderRadius: 10,
    paddingVertical: 12,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
  },
  secondaryBtnText: { color: COLORS.cyan, fontSize: 13, fontWeight: '700' },
  completeBtn: {
    flex: 1,
    backgroundColor: COLORS.lime,
    borderRadius: 10,
    paddingVertical: 12,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
  },
  completeBtnText: { color: COLORS.bg, fontSize: 13, fontWeight: '800' },
  autoGpsRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    backgroundColor: COLORS.bgElevated,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: COLORS.border,
    paddingHorizontal: 12,
    paddingVertical: 8,
  },
  autoGpsTitle: { color: COLORS.text, fontSize: 12, fontWeight: '700' },
  autoGpsSub: { color: COLORS.textDim, fontSize: 10 },
  emptyTrip: {
    alignItems: 'center',
    paddingVertical: 18,
    gap: 8,
  },
  emptyTripText: {
    color: COLORS.textMuted,
    fontSize: 12,
    textAlign: 'center',
    lineHeight: 18,
  },
  sectionTitle: {
    color: COLORS.textMuted,
    fontSize: 11,
    fontWeight: '800',
    letterSpacing: 0.8,
  },
  listItem: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    backgroundColor: COLORS.bgElevated,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    padding: 10,
    gap: 8,
  },
  listLeft: { flex: 1 },
  listTitle: { color: COLORS.text, fontSize: 13, fontWeight: '700' },
  listSub: { color: COLORS.lime, fontSize: 11, marginTop: 2 },
  listMeta: { color: COLORS.textMuted, fontSize: 11 },
  emptyHint: { color: COLORS.textDim, fontSize: 12 },
  modalBackdrop: {
    flex: 1,
    backgroundColor: 'rgba(0,0,0,0.75)',
    justifyContent: 'flex-end',
  },
  modalCard: {
    backgroundColor: COLORS.card,
    borderTopLeftRadius: 18,
    borderTopRightRadius: 18,
    borderWidth: 1,
    borderColor: COLORS.border,
    padding: 18,
    gap: 10,
  },
  modalHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  modalTitle: { color: COLORS.text, fontSize: 16, fontWeight: '800' },
  modalDesc: { color: COLORS.textMuted, fontSize: 12 },
  inputLabel: {
    color: COLORS.textMuted,
    fontSize: 10,
    fontWeight: '700',
    marginTop: 4,
  },
  modalInput: {
    backgroundColor: COLORS.bgElevated,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 10,
    color: COLORS.text,
    fontSize: 13,
  },
  modalActions: { flexDirection: 'row', gap: 10, marginTop: 8 },
  modalCancel: {
    flex: 1,
    borderWidth: 1,
    borderColor: COLORS.border,
    backgroundColor: COLORS.cardMuted,
    borderRadius: 10,
    paddingVertical: 12,
    alignItems: 'center',
  },
  modalSubmit: {
    flex: 1,
    backgroundColor: COLORS.lime,
    borderRadius: 10,
    paddingVertical: 12,
    alignItems: 'center',
  },
});
