import React, { useState } from 'react';
import {
  ActivityIndicator,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { StatusBar } from 'expo-status-bar';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { DriverProvider, useDriver } from './src/context/DriverContext';
import { LoginScreen } from './src/screens/LoginScreen';
import { ReportProblemScreen } from './src/screens/ReportProblemScreen';
import { SmartStopsScreen } from './src/screens/SmartStopsScreen';
import { TripScreen } from './src/screens/TripScreen';
import { TruckScreen } from './src/screens/TruckScreen';
import { COLORS } from './src/theme';

type TabId = 'trip' | 'stops' | 'report' | 'truck';

const TABS: {
  id: TabId;
  label: string;
  icon: keyof typeof Ionicons.glyphMap;
}[] = [
  { id: 'trip', label: 'Trip', icon: 'navigate' },
  { id: 'stops', label: 'Stops', icon: 'cafe' },
  { id: 'report', label: 'Report', icon: 'alert-circle' },
  { id: 'truck', label: 'Truck', icon: 'bus' },
];

function DriverShell() {
  const { hydrated, session, overview, wsStatus, banner, dismissBanner, incidents } = useDriver();
  const [activeTab, setActiveTab] = useState<TabId>('trip');

  if (!hydrated) {
    return (
      <View style={styles.center}>
        <ActivityIndicator size="large" color={COLORS.cyan} />
      </View>
    );
  }

  if (!session) {
    return <LoginScreen />;
  }

  const openIncidentCount = incidents.filter((i) => i.incident.status !== 'CLOSED').length;
  const wsColor =
    wsStatus === 'connected'
      ? COLORS.green
      : wsStatus === 'reconnecting'
      ? COLORS.amber
      : COLORS.textDim;

  return (
    <SafeAreaView style={styles.safe} edges={['top', 'bottom']}>
      {/* Top Status Header */}
      <View style={styles.topBar}>
        <View style={styles.topLeft}>
          <Ionicons name="navigate-circle" size={22} color={COLORS.cyan} />
          <View>
            <Text style={styles.vehicleTitle}>{session.vehicleId}</Text>
            <Text style={styles.vehicleSub}>
              {overview?.profile
                ? `${overview.profile.body_type.replace('_', ' ')} · ${overview.profile.powertrain}`
                : 'Connecting to dispatcher...'}
            </Text>
          </View>
        </View>

        <View style={styles.wsPill}>
          <View style={[styles.wsDot, { backgroundColor: wsColor }]} />
          <Text style={styles.wsText}>
            {wsStatus === 'connected' ? 'DISPATCH LIVE' : wsStatus.toUpperCase()}
          </Text>
        </View>
      </View>

      {/* Live Notification Banner */}
      {banner ? (
        <Pressable
          onPress={dismissBanner}
          style={[
            styles.banner,
            banner.tone === 'error'
              ? styles.bannerError
              : banner.tone === 'warning'
              ? styles.bannerWarn
              : banner.tone === 'success'
              ? styles.bannerSuccess
              : styles.bannerInfo,
          ]}
        >
          <Text style={styles.bannerText}>{banner.message}</Text>
          <Ionicons name="close" size={16} color={COLORS.text} />
        </Pressable>
      ) : null}

      {/* Screen Content */}
      <View style={styles.body}>
        {activeTab === 'trip' && <TripScreen />}
        {activeTab === 'stops' && <SmartStopsScreen />}
        {activeTab === 'report' && <ReportProblemScreen />}
        {activeTab === 'truck' && <TruckScreen />}
      </View>

      {/* Bottom Tab Bar */}
      <View style={styles.tabBar}>
        {TABS.map((tab) => {
          const active = activeTab === tab.id;
          const isSos = tab.id === 'report';
          const color = active
            ? isSos
              ? COLORS.red
              : COLORS.cyan
            : isSos
            ? COLORS.red
            : COLORS.textMuted;
          return (
            <Pressable
              key={tab.id}
              onPress={() => setActiveTab(tab.id)}
              style={styles.tabItem}
            >
              <View>
                <Ionicons name={tab.icon} size={22} color={color} />
                {isSos && openIncidentCount > 0 ? (
                  <View style={styles.badge}>
                    <Text style={styles.badgeText}>{openIncidentCount}</Text>
                  </View>
                ) : null}
              </View>
              <Text style={[styles.tabLabel, { color }, active && { fontWeight: '800' }]}>
                {tab.label}
              </Text>
            </Pressable>
          );
        })}
      </View>
    </SafeAreaView>
  );
}

export default function App() {
  return (
    <SafeAreaProvider>
      <DriverProvider>
        <StatusBar style="light" />
        <DriverShell />
      </DriverProvider>
    </SafeAreaProvider>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: COLORS.bg },
  center: {
    flex: 1,
    backgroundColor: COLORS.bg,
    alignItems: 'center',
    justifyContent: 'center',
  },
  topBar: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 14,
    paddingVertical: 10,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.border,
    backgroundColor: COLORS.bgElevated,
  },
  topLeft: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  vehicleTitle: { color: COLORS.text, fontSize: 15, fontWeight: '800' },
  vehicleSub: { color: COLORS.textMuted, fontSize: 11 },
  wsPill: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    backgroundColor: COLORS.card,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 20,
    paddingHorizontal: 10,
    paddingVertical: 5,
  },
  wsDot: { width: 7, height: 7, borderRadius: 4 },
  wsText: { color: COLORS.textMuted, fontSize: 10, fontWeight: '800' },
  banner: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 14,
    paddingVertical: 9,
    borderBottomWidth: 1,
  },
  bannerInfo: {
    backgroundColor: 'rgba(0, 200, 245, 0.16)',
    borderBottomColor: COLORS.cyan,
  },
  bannerSuccess: {
    backgroundColor: 'rgba(34, 197, 94, 0.16)',
    borderBottomColor: COLORS.green,
  },
  bannerWarn: {
    backgroundColor: 'rgba(245, 158, 11, 0.16)',
    borderBottomColor: COLORS.amber,
  },
  bannerError: {
    backgroundColor: 'rgba(239, 68, 68, 0.18)',
    borderBottomColor: COLORS.red,
  },
  bannerText: { color: COLORS.text, fontSize: 12, fontWeight: '700', flex: 1, marginRight: 8 },
  body: { flex: 1 },
  tabBar: {
    flexDirection: 'row',
    borderTopWidth: 1,
    borderTopColor: COLORS.border,
    backgroundColor: COLORS.bgElevated,
    paddingVertical: 6,
  },
  tabItem: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    gap: 3,
    paddingVertical: 4,
  },
  tabLabel: { fontSize: 11 },
  badge: {
    position: 'absolute',
    top: -4,
    right: -8,
    minWidth: 16,
    height: 16,
    borderRadius: 8,
    backgroundColor: COLORS.red,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 3,
  },
  badgeText: { color: '#FFFFFF', fontSize: 9, fontWeight: '800' },
});
