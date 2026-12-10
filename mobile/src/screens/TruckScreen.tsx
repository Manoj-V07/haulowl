import React from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { useDriver } from '../context/DriverContext';
import { formatRelativeTime } from '../lib/geo';
import { COLORS } from '../theme';

export function TruckScreen({ accountTrip = false }: { accountTrip?: boolean }) {
  const {
    session,
    accountSession,
    accountData,
    overview,
    signOut,
    signOutAccount,
    setLanguage,
  } = useDriver();

  const currentLanguage = session?.language ?? accountSession?.language ?? 'en';
  const completedCount = (accountData?.trip_history ?? overview?.recent_trips ?? []).filter(
    (t) => t.status === 'COMPLETED'
  ).length;
  const driverStatus = session
    ? 'On Active Trip'
    : accountData?.offer?.status === 'PENDING'
    ? 'Trip Offer Pending'
    : 'Ready for Dispatch';

  const profile = overview?.profile ?? null;
  const telemetry = overview?.telemetry ?? null;
  const alerts = overview?.navigation?.alerts ?? [];
  const isBEV = profile?.powertrain === 'BEV';
  const isReefer = overview?.policy.requires_cargo_ttb_check ?? false;

  const fuelOrSoc = isBEV
    ? telemetry?.readings.battery_soc_pct?.value != null
      ? `${telemetry.readings.battery_soc_pct.value}%`
      : '—'
    : telemetry?.readings.fuel_level_liters?.value != null
    ? `${telemetry.readings.fuel_level_liters.value} L`
    : '—';

  const estRange =
    telemetry?.readings.estimated_range_km?.value != null
      ? `${telemetry.readings.estimated_range_km.value} km`
      : '—';

  const cargoTemp =
    telemetry?.readings.cargo_temp_c?.value != null
      ? `${telemetry.readings.cargo_temp_c.value}°C`
      : '—';

  const speed = telemetry?.gps?.speed_kmh != null ? `${Math.round(telemetry.gps.speed_kmh)} km/h` : '—';

  return (
    <ScrollView style={styles.container} contentContainerStyle={styles.content}>
      {/* Driver Account Profile */}
      {(accountData || accountSession) ? (
        <View style={styles.card}>
          <View style={styles.headerRow}>
            <View>
              <Text style={styles.kicker}>DRIVER PROFILE</Text>
              <Text style={styles.title}>{accountData?.name ?? 'Driver Account'}</Text>
            </View>
            <Text style={[styles.freshness, { color: session ? COLORS.lime : COLORS.cyan }]}>
              {driverStatus}
            </Text>
          </View>
          <View style={styles.specRow}>
            <Text style={styles.specKey}>Username</Text>
            <Text style={styles.specVal}>
              {accountData?.username ? `@${accountData.username}` : '—'}
            </Text>
          </View>
          <View style={styles.specRow}>
            <Text style={styles.specKey}>Assigned Vehicle</Text>
            <Text style={styles.specVal}>
              {session?.vehicleId ?? accountData?.offer?.vehicle_id ?? 'Unassigned'}
            </Text>
          </View>
          <View style={styles.specRow}>
            <Text style={styles.specKey}>Completed Trips</Text>
            <Text style={styles.specVal}>{completedCount}</Text>
          </View>
        </View>
      ) : null}

      {/* Live Telemetry */}
      {session ? (
      <View style={styles.card}>
        <View style={styles.headerRow}>
          <View>
            <Text style={styles.kicker}>VEHICLE STATUS</Text>
            <Text style={styles.title}>{profile?.vehicle_id ?? session?.vehicleId}</Text>
          </View>
          <Text style={styles.freshness}>
            Updated {formatRelativeTime(telemetry?.last_tick)}
          </Text>
        </View>

        <View style={styles.grid}>
          <View style={styles.cell}>
            <Text style={styles.cellLabel}>SPEED</Text>
            <Text style={[styles.cellValue, { color: COLORS.cyan }]}>{speed}</Text>
          </View>
          <View style={styles.cell}>
            <Text style={styles.cellLabel}>{isBEV ? 'BATTERY LEVEL' : 'FUEL LEVEL'}</Text>
            <Text style={styles.cellValue}>{fuelOrSoc}</Text>
          </View>
          <View style={styles.cell}>
            <Text style={styles.cellLabel}>EST. RANGE</Text>
            <Text style={[styles.cellValue, { color: COLORS.lime }]}>{estRange}</Text>
          </View>
          <View style={styles.cell}>
            <Text style={styles.cellLabel}>{isReefer ? 'CARGO TEMP' : 'GVW / AXLES'}</Text>
            <Text style={styles.cellValue}>
              {isReefer
                ? cargoTemp
                : profile
                ? `${(profile.dimensions_weight.loaded_gvw_kg / 1000).toFixed(1)}t · ${
                    profile.dimensions_weight.axle_count
                  }ax`
                : '—'}
            </Text>
          </View>
        </View>
      </View>
      ) : null}

      {/* Active Alerts */}
      {session ? (
      <View style={styles.card}>
        <Text style={styles.sectionTitle}>CORRIDOR &amp; SAFETY ALERTS ({alerts.length})</Text>
        {alerts.length === 0 ? (
          <Text style={styles.emptyText}>No active route deviation or hazard alerts.</Text>
        ) : (
          alerts
            .slice(-6)
            .reverse()
            .map((a) => (
              <View key={a.alert_id} style={styles.alertRow}>
                <Ionicons name="warning" size={16} color={COLORS.amber} />
                <View style={{ flex: 1 }}>
                  <Text style={styles.alertKind}>{a.kind.toUpperCase()} ALERT</Text>
                  <Text style={styles.alertText}>{a.text}</Text>
                </View>
              </View>
            ))
        )}
      </View>
      ) : null}

      {/* Shipment Profile */}
      {profile ? (
        <View style={styles.card}>
          <Text style={styles.sectionTitle}>SHIPMENT PROFILE</Text>
          <View style={styles.specRow}>
            <Text style={styles.specKey}>Body / Powertrain</Text>
            <Text style={styles.specVal}>
              {profile.body_type} · {profile.powertrain}
            </Text>
          </View>
          <View style={styles.specRow}>
            <Text style={styles.specKey}>Cargo</Text>
            <Text style={styles.specVal}>
              {profile.cargo.description} ({(profile.cargo.payload_weight_kg / 1000).toFixed(1)}t)
            </Text>
          </View>
          <View style={styles.specRow}>
            <Text style={styles.specKey}>Safety Range Reserve</Text>
            <Text style={styles.specVal}>{profile.safety_reserve.min_range_reserve_km} km</Text>
          </View>
          <View style={styles.specRow}>
            <Text style={styles.specKey}>Dimensions (H × W × L)</Text>
            <Text style={styles.specVal}>
              {profile.dimensions_weight.height_m}m × {profile.dimensions_weight.width_m}m ×{' '}
              {profile.dimensions_weight.length_m}m
            </Text>
          </View>
        </View>
      ) : null}

      {/* Settings & Connection */}
      <View style={styles.card}>
        <Text style={styles.sectionTitle}>PREFERENCES</Text>

        <View style={styles.langRow}>
          <Text style={styles.specKey}>Preferred Language</Text>
          <View style={styles.langToggle}>
            {(['en', 'ta'] as const).map((code) => (
              <Pressable
                key={code}
                onPress={() => setLanguage(code)}
                style={[
                  styles.langPill,
                  currentLanguage === code && styles.langPillActive,
                ]}
              >
                <Text
                  style={[
                    styles.langPillText,
                    currentLanguage === code && { color: COLORS.bg },
                  ]}
                >
                  {code === 'en' ? 'EN' : 'தமிழ்'}
                </Text>
              </Pressable>
            ))}
          </View>
        </View>

        <Pressable
          style={styles.logoutBtn}
          onPress={accountTrip || accountSession ? signOutAccount : signOut}
        >
          <Ionicons name="log-out-outline" size={18} color={COLORS.red} />
          <Text style={styles.logoutText}>Sign out</Text>
        </Pressable>
      </View>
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
  headerRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  kicker: { color: COLORS.cyan, fontSize: 10, fontWeight: '800', letterSpacing: 0.8 },
  title: { color: COLORS.text, fontSize: 17, fontWeight: '800', marginTop: 2 },
  freshness: { color: COLORS.textMuted, fontSize: 11 },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  cell: {
    width: '48%',
    backgroundColor: COLORS.bgElevated,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    padding: 10,
  },
  cellLabel: { color: COLORS.textDim, fontSize: 9, fontWeight: '700' },
  cellValue: { color: COLORS.text, fontSize: 15, fontWeight: '800', marginTop: 3 },
  sectionTitle: {
    color: COLORS.textMuted,
    fontSize: 11,
    fontWeight: '800',
    letterSpacing: 0.8,
  },
  emptyText: { color: COLORS.textDim, fontSize: 12 },
  alertRow: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: 8,
    backgroundColor: 'rgba(245, 158, 11, 0.1)',
    borderWidth: 1,
    borderColor: 'rgba(245, 158, 11, 0.35)',
    borderRadius: 8,
    padding: 10,
  },
  alertKind: { color: COLORS.amber, fontSize: 10, fontWeight: '800' },
  alertText: { color: COLORS.text, fontSize: 12, marginTop: 2 },
  specRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    gap: 12,
    paddingVertical: 4,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.border,
  },
  specKey: { color: COLORS.textMuted, fontSize: 12 },
  specVal: { color: COLORS.text, fontSize: 12, fontWeight: '700', flexShrink: 1, textAlign: 'right' },
  langRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    paddingVertical: 4,
  },
  langToggle: {
    flexDirection: 'row',
    backgroundColor: COLORS.bgElevated,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: COLORS.border,
    padding: 2,
  },
  langPill: { paddingHorizontal: 10, paddingVertical: 5, borderRadius: 6 },
  langPillActive: { backgroundColor: COLORS.cyan },
  langPillText: { color: COLORS.textMuted, fontSize: 11, fontWeight: '800' },
  logoutBtn: {
    marginTop: 6,
    borderWidth: 1,
    borderColor: 'rgba(239, 68, 68, 0.45)',
    backgroundColor: 'rgba(239, 68, 68, 0.1)',
    borderRadius: 10,
    paddingVertical: 12,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
  },
  logoutText: { color: COLORS.red, fontSize: 13, fontWeight: '800' },
});
