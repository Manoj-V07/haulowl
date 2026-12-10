import React, { useEffect, useState } from 'react';
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useDriver } from '../context/DriverContext';
import { ApiError, driverApi, type DriverAccount, type DriverAccountSession } from '../lib/api';
import { COLORS } from '../theme';

type Props = {
  session: DriverAccountSession;
  onExpired: () => Promise<void>;
  onSignOut: () => Promise<void>;
};

export function DriverAccountScreen({ session, onExpired, onSignOut }: Props) {
  const { signIn } = useDriver();
  const [account, setAccount] = useState<DriverAccount | null>(null);
  const [connectionError, setConnectionError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const offer = account?.offer;

  useEffect(() => {
    if (busy) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      try {
        const next = await driverApi.getAccount(session);
        if (!cancelled) {
          setAccount(next);
          setConnectionError(null);
        }
      } catch (err) {
        if (!cancelled) {
          if (err instanceof ApiError && err.status === 401) await onExpired();
          else setConnectionError(err instanceof Error ? err.message : 'Unable to check for trip offers');
        }
      } finally {
        if (!cancelled) timer = setTimeout(refresh, 5000);
      }
    };
    void refresh();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [busy, onExpired, session]);

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to update trip');
    } finally {
      setBusy(false);
    }
  };

  return (
    <SafeAreaView style={styles.safe}>
      <ScrollView contentContainerStyle={styles.content}>
        <Text style={styles.title}>{account ? account.name : 'Driver account'}</Text>
        <Text style={styles.label}>Trip notifications</Text>
        {!account && !connectionError && <ActivityIndicator color={COLORS.cyan} />}
        {account && !offer && <Text style={styles.body}>Your dispatcher’s trip offers will appear here.</Text>}
        {offer && (
          <View style={styles.card}>
            <Text accessibilityLiveRegion="polite" style={styles.label}>
              {offer.status === 'PENDING' ? 'New trip offer' : offer.status === 'ACCEPTED' ? (account.can_open_trip ? 'Trip accepted' : 'Trip finished') : 'Trip declined'}
            </Text>
            <Text style={styles.body}>{offer.origin_label} → {offer.destination_label}</Text>
            <Text style={styles.body}>Vehicle {offer.vehicle_id}</Text>
            {offer.driver_notes && <Text style={styles.body}>{offer.driver_notes}</Text>}
            {offer.status === 'PENDING' && (
              <View style={styles.buttons}>
                <Pressable accessibilityRole="button" disabled={busy} style={styles.primary} onPress={() => run(async () => {
                  setAccount(await driverApi.respondToOffer(session, offer.trip_id, true));
                })}>
                  <Text style={styles.primaryText}>Accept trip</Text>
                </Pressable>
                <Pressable accessibilityRole="button" disabled={busy} style={styles.secondary} onPress={() => run(async () => {
                  setAccount(await driverApi.respondToOffer(session, offer.trip_id, false));
                })}>
                  <Text style={styles.body}>Decline trip</Text>
                </Pressable>
              </View>
            )}
            {account.can_open_trip && (
              <Pressable accessibilityRole="button" disabled={busy} style={styles.primary} onPress={() => run(() =>
                signIn({ ...session, vehicleId: offer.vehicle_id, persist: false })
              )}>
                <Text style={styles.primaryText}>Open trip</Text>
              </Pressable>
            )}
          </View>
        )}
        {(error || connectionError) && <Text accessibilityLiveRegion="polite" style={styles.error}>{error || connectionError}</Text>}
        <Pressable accessibilityRole="button" disabled={busy} style={styles.secondary} onPress={() => run(onSignOut)}>
          <Text style={styles.body}>Sign out</Text>
        </Pressable>
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: COLORS.bg },
  content: { padding: 20, gap: 16 },
  title: { color: COLORS.text, fontSize: 24, fontWeight: '800' },
  label: { color: COLORS.text, fontSize: 16, fontWeight: '700' },
  body: { color: COLORS.textMuted, fontSize: 14 },
  card: { backgroundColor: COLORS.card, borderColor: COLORS.border, borderWidth: 1, borderRadius: 12, padding: 16, gap: 12 },
  buttons: { flexDirection: 'row', gap: 10, flexWrap: 'wrap' },
  primary: { backgroundColor: COLORS.lime, borderRadius: 8, padding: 12 },
  primaryText: { color: COLORS.bg, fontWeight: '700' },
  secondary: { borderColor: COLORS.border, borderWidth: 1, borderRadius: 8, padding: 12, alignSelf: 'flex-start' },
  error: { color: COLORS.red },
});
