import React, { useState } from 'react';
import {
  ActivityIndicator,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { TripOfferDeclineModal } from '../components/TripOfferDeclineModal';
import { useDriver } from '../context/DriverContext';
import { formatRelativeTime, formatShortTime } from '../lib/geo';
import { driverApi } from '../lib/api';
import { COLORS } from '../theme';

export function NotificationsScreen({
  onOpenTripTab,
}: {
  onOpenTripTab?: () => void;
}) {
  const {
    accountSession,
    accountData,
    accountError,
    overview,
    respondToOffer,
    refreshAccount,
    refreshAll,
    notify,
  } = useDriver();

  const [refreshing, setRefreshing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [declineTripId, setDeclineTripId] = useState<string | null>(null);

  const offer = accountData?.offer ?? null;
  const notifications = accountData?.notifications ?? [];
  const safetyAlerts = overview?.navigation?.alerts ?? [];

  const handleDecision = async (tripId: string, accepted: boolean, reason?: string) => {
    setBusy(true);
    try {
      await respondToOffer(tripId, accepted, reason);
      if (!accepted) setDeclineTripId(null);
      if (accepted && onOpenTripTab) {
        onOpenTripTab();
      }
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Unable to respond to trip offer');
    } finally {
      setBusy(false);
    }
  };

  const onRefresh = async () => {
    setRefreshing(true);
    await Promise.all([refreshAccount(), refreshAll()]);
    setRefreshing(false);
  };

  return (
    <ScrollView
      style={styles.container}
      contentContainerStyle={styles.content}
      refreshControl={
        <RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={COLORS.cyan} />
      }
    >
      {overview?.transfer_helpers?.map(helper => (
        <View key={helper.incident_id} style={styles.card}>
          <Text style={styles.sectionTitle}>Your transfer pickup</Text>
          <Text style={styles.offerMeta}>{helper.name} ? {helper.vehicle_id} ? {helper.status}</Text>
        </View>
      ))}
      {accountSession && accountData?.nearby_transfers?.map(item => (
        <View style={styles.card} key={item.incident_id}>
          <Text style={styles.sectionTitle}>Transfer pickup requested</Text>
          <Text style={styles.offerMeta}>{item.vehicle_id} ? {item.distance_km} km away</Text>
          <Pressable accessibilityRole="button" disabled={busy} style={styles.acceptBtn} onPress={async () => {
            setBusy(true);
            try {
              await driverApi.volunteerTransfer(accountSession, item.incident_id);
              await refreshAccount();
            } catch (err) {
              notify('error', err instanceof Error ? err.message : 'Unable to volunteer');
            } finally {
              setBusy(false);
            }
          }}><Text style={styles.acceptText}>Volunteer for pickup</Text></Pressable>
        </View>
      ))}
      {/* Dispatcher Trip Offer */}
      <View style={styles.card}>
        <View style={styles.cardHeader}>
          <Text style={styles.sectionTitle}>DISPATCHER TRIP OFFERS</Text>
          {offer?.status === 'PENDING' ? (
            <View style={styles.pendingPill}>
              <Text style={styles.pendingText}>ACTION REQUIRED</Text>
            </View>
          ) : null}
        </View>

        {!accountSession ? (
          <Text style={styles.emptyText}>
            Signed in with a one-time trip code. Sign in with your driver account to receive dispatcher offers.
          </Text>
        ) : !offer ? (
          <Text style={styles.emptyText}>
            No pending trip offers from the dispatcher right now. Pull down to refresh.
          </Text>
        ) : (
          <View style={styles.offerBox}>
            <View style={styles.offerTop}>
              <Text style={styles.offerRoute}>
                {offer.origin_label} → {offer.destination_label}
              </Text>
              <Text style={styles.offerStatus}>{offer.status}</Text>
            </View>
            <Text style={styles.offerMeta}>
              Vehicle {offer.vehicle_id} · Trip {offer.trip_id}
            </Text>
            {offer.driver_notes ? (
              <Text style={styles.offerNotes}>Note: {offer.driver_notes}</Text>
            ) : null}

            {offer.status === 'PENDING' ? (
              <View style={styles.actions}>
                <Pressable
                  accessibilityRole="button"
                  disabled={busy}
                  style={styles.declineBtn}
                  onPress={() => setDeclineTripId(offer.trip_id)}
                >
                  <Text style={styles.declineText}>Decline</Text>
                </Pressable>
                <Pressable
                  accessibilityRole="button"
                  disabled={busy}
                  style={styles.acceptBtn}
                  onPress={() => handleDecision(offer.trip_id, true)}
                >
                  {busy ? (
                    <ActivityIndicator size="small" color={COLORS.bg} />
                  ) : (
                    <>
                      <Ionicons name="checkmark-circle" size={16} color={COLORS.bg} />
                      <Text style={styles.acceptText}>Accept Trip</Text>
                    </>
                  )}
                </Pressable>
              </View>
            ) : offer.status === 'DECLINED' && offer.decline_reason ? (
              <Text style={styles.offerNotes}>Declined reason: {offer.decline_reason}</Text>
            ) : null}
          </View>
        )}

        {accountError ? <Text style={styles.errorText}>{accountError}</Text> : null}
      </View>

      {/* Active Route & Safety Alerts */}
      {safetyAlerts.length > 0 ? (
        <View style={styles.card}>
          <Text style={styles.sectionTitle}>ROUTE &amp; SAFETY ALERTS ({safetyAlerts.length})</Text>
          {safetyAlerts
            .slice(-6)
            .reverse()
            .map((a) => (
              <View key={a.alert_id} style={styles.alertRow}>
                <Ionicons name="warning" size={16} color={COLORS.amber} />
                <View style={{ flex: 1 }}>
                  <Text style={styles.alertTitle}>{a.kind.toUpperCase()} ALERT</Text>
                  <Text style={styles.alertBody}>{a.text}</Text>
                </View>
              </View>
            ))}
        </View>
      ) : null}

      {/* Dispatcher Activity Feed */}
      <View style={styles.card}>
        <Text style={styles.sectionTitle}>NOTIFICATIONS FROM DISPATCHER ({notifications.length})</Text>
        {notifications.length === 0 ? (
          <Text style={styles.emptyText}>
            Dispatcher assignments, route updates, and recovery alerts will appear here.
          </Text>
        ) : (
          notifications.map((item) => (
            <View key={item.id} style={styles.notifRow}>
              <Ionicons
                name={item.kind === 'trip_offer' ? 'paper-plane' : 'notifications-outline'}
                size={16}
                color={item.status === 'PENDING' ? COLORS.lime : COLORS.cyan}
              />
              <View style={{ flex: 1 }}>
                <View style={styles.notifHeader}>
                  <Text style={styles.notifTitle}>{item.title}</Text>
                  {item.created_at ? (
                    <Text style={styles.notifTime}>
                      {formatShortTime(item.created_at)} · {formatRelativeTime(item.created_at)}
                    </Text>
                  ) : null}
                </View>
                <Text style={styles.notifBody}>{item.message}</Text>
              </View>
            </View>
          ))
        )}
      </View>
      <TripOfferDeclineModal
        visible={Boolean(declineTripId)}
        submitting={busy}
        vehicleId={offer?.vehicle_id}
        onClose={() => setDeclineTripId(null)}
        onSubmit={(reason) => {
          if (declineTripId) return handleDecision(declineTripId, false, reason);
        }}
      />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: COLORS.bg },
  content: { padding: 14, gap: 12, paddingBottom: 28 },
  card: {
    backgroundColor: COLORS.card,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: COLORS.border,
    padding: 14,
    gap: 10,
  },
  cardHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
  },
  sectionTitle: {
    color: COLORS.textMuted,
    fontSize: 11,
    fontWeight: '800',
    letterSpacing: 0.8,
  },
  pendingPill: {
    backgroundColor: 'rgba(198, 246, 78, 0.16)',
    borderColor: COLORS.lime,
    borderWidth: 1,
    borderRadius: 10,
    paddingHorizontal: 8,
    paddingVertical: 3,
  },
  pendingText: { color: COLORS.lime, fontSize: 10, fontWeight: '800' },
  emptyText: { color: COLORS.textDim, fontSize: 12, lineHeight: 18 },
  offerBox: {
    backgroundColor: COLORS.bgElevated,
    borderColor: COLORS.border,
    borderWidth: 1,
    borderRadius: 10,
    padding: 12,
    gap: 6,
  },
  offerTop: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
  },
  offerRoute: { color: COLORS.text, fontSize: 15, fontWeight: '800', flex: 1 },
  offerStatus: { color: COLORS.cyan, fontSize: 11, fontWeight: '800' },
  offerMeta: { color: COLORS.textMuted, fontSize: 12 },
  offerNotes: { color: COLORS.text, fontSize: 12, marginTop: 2 },
  actions: { flexDirection: 'row', gap: 10, marginTop: 8 },
  declineBtn: {
    flex: 1,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    paddingVertical: 10,
    alignItems: 'center',
  },
  declineText: { color: COLORS.textMuted, fontWeight: '700', fontSize: 13 },
  acceptBtn: {
    flex: 2,
    backgroundColor: COLORS.lime,
    borderRadius: 8,
    paddingVertical: 10,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
  },
  acceptText: { color: COLORS.bg, fontWeight: '800', fontSize: 13 },
  alertRow: {
    flexDirection: 'row',
    gap: 8,
    backgroundColor: 'rgba(245, 158, 11, 0.1)',
    borderWidth: 1,
    borderColor: 'rgba(245, 158, 11, 0.35)',
    borderRadius: 8,
    padding: 10,
  },
  alertTitle: { color: COLORS.amber, fontSize: 10, fontWeight: '800' },
  alertBody: { color: COLORS.text, fontSize: 12, marginTop: 2 },
  notifRow: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: 10,
    paddingVertical: 8,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.border,
  },
  notifHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    gap: 8,
  },
  notifTitle: { color: COLORS.text, fontSize: 13, fontWeight: '700', flex: 1 },
  notifTime: { color: COLORS.textDim, fontSize: 10 },
  notifBody: { color: COLORS.textMuted, fontSize: 12, marginTop: 2 },
  errorText: { color: COLORS.red, fontSize: 12 },
});
