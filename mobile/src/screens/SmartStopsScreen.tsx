import React, { useState } from 'react';
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { useDriver } from '../context/DriverContext';
import { driverApi } from '../lib/api';
import { formatRelativeTime } from '../lib/geo';
import { COLORS } from '../theme';

const QUICK_PROMPTS = [
  { label: 'Diesel + Lunch', text: 'Need diesel and lunch stop', lang: 'en' as const },
  { label: 'EV Charge + Rest', text: 'Need fast charging and 30 min rest', lang: 'en' as const },
  { label: 'தமிழ்: டீசல் + உணவு', text: 'டீசல் மற்றும் மதிய உணவு நிறுத்தம் வேண்டும்', lang: 'ta' as const },
];

export function SmartStopsScreen() {
  const { session, overview, refreshAll, notify, setLanguage } = useDriver();
  const [queryText, setQueryText] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [confirming, setConfirming] = useState(false);

  const stopCard = overview?.stop_card ?? null;
  const lang = session?.language ?? 'en';

  const requestStop = async (textToSend?: string, overrideLang?: 'en' | 'ta') => {
    if (!session) return;
    const msg = (textToSend ?? queryText).trim();
    if (!msg) return;
    setSubmitting(true);
    try {
      const suggestion = await driverApi.requestStopsText(
        session.baseUrl,
        session.vehicleId,
        session.token,
        msg,
        overrideLang ?? lang
      );
      if (!textToSend) setQueryText('');
      if (suggestion.status === 'unavailable') {
        notify('info', suggestion.explanation);
      } else {
        notify('success', 'Your stop suggestion is ready.');
      }
      await refreshAll();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Stop request failed');
    } finally {
      setSubmitting(false);
    }
  };

  const decideStop = async (accepted: boolean) => {
    if (!session || !stopCard) return;
    setConfirming(true);
    try {
      await driverApi.confirmStop(
        session.baseUrl,
        session.vehicleId,
        session.token,
        stopCard.proposal_id,
        accepted
      );
      notify(
        'success',
        accepted ? 'Stop confirmed & sent to Route Guidance!' : 'Stop proposal declined.'
      );
      await refreshAll();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Confirmation failed');
    } finally {
      setConfirming(false);
    }
  };

  return (
    <ScrollView style={styles.container} contentContainerStyle={styles.content}>
      {!session ? (
        <View style={styles.card}>
          <Text style={styles.kicker}>NO ACTIVE VEHICLE TRIP</Text>
          <Text style={styles.desc}>
            Smart fuel, EV charging, and rest stop recommendations unlock as soon as you accept a trip offer from the Alerts or Trips tab.
          </Text>
        </View>
      ) : null}
      <View style={styles.card}>
        <View style={styles.headerRow}>
          <View style={{ flex: 1 }}>
            <Text style={styles.kicker}>AGENTS 6 &amp; 7 · CO-PILOT</Text>
            <Text style={styles.title}>Smart Fuel, Charge &amp; Rest Stops</Text>
          </View>
          <View style={styles.langToggle}>
            {(['en', 'ta'] as const).map((code) => (
              <Pressable
                key={code}
                onPress={() => setLanguage(code)}
                style={[styles.langPill, lang === code && styles.langPillActive]}
              >
                <Text
                  style={[
                    styles.langPillText,
                    lang === code && { color: COLORS.bg },
                  ]}
                >
                  {code.toUpperCase()}
                </Text>
              </Pressable>
            ))}
          </View>
        </View>

        <Text style={styles.desc}>
          Ask for diesel/EV charging, food, or verified truck parking. Requires an assigned route.
        </Text>

        <View style={styles.chipsRow}>
          {QUICK_PROMPTS.map((q) => (
            <Pressable
              key={q.label}
              style={styles.chip}
              disabled={submitting}
              onPress={() => requestStop(q.text, q.lang)}
            >
              <Text style={styles.chipText}>{q.label}</Text>
            </Pressable>
          ))}
        </View>

        <View style={styles.inputRow}>
          <TextInput
            value={queryText}
            onChangeText={setQueryText}
            placeholder={
              lang === 'ta'
                ? 'டீசல், உணவு அல்லது ஓய்வு தேவை...'
                : 'e.g. Need diesel and vegetarian lunch...'
            }
            placeholderTextColor={COLORS.textDim}
            style={styles.input}
          />
          <Pressable
            style={[styles.sendBtn, submitting && { opacity: 0.6 }]}
            disabled={submitting}
            onPress={() => requestStop()}
          >
            {submitting ? (
              <ActivityIndicator size="small" color={COLORS.bg} />
            ) : (
              <Ionicons name="send" size={18} color={COLORS.bg} />
            )}
          </Pressable>
        </View>
      </View>

      {stopCard ? (
        <View style={styles.card}>
          <View style={styles.headerRow}>
            <Text style={styles.kicker}>RECOMMENDED STOP PLAN</Text>
            <View style={styles.statusPill}>
              <Text style={styles.statusPillText}>{stopCard.status.toUpperCase()}</Text>
            </View>
          </View>

          <Text style={styles.explanation}>{stopCard.explanation}</Text>

          <View style={styles.metaGrid}>
            <View style={styles.metaCell}>
              <Text style={styles.metaLabel}>PLAN TYPE</Text>
              <Text style={styles.metaValue}>{stopCard.plan.kind.toUpperCase()}</Text>
            </View>
            <View style={styles.metaCell}>
              <Text style={styles.metaLabel}>SAFE REACH</Text>
              <Text style={[styles.metaValue, { color: COLORS.lime }]}>
                {stopCard.safe_reach_km.toFixed(0)} km
              </Text>
            </View>
            <View style={styles.metaCell}>
              <Text style={styles.metaLabel}>DETOUR</Text>
              <Text style={styles.metaValue}>
                +{stopCard.plan.detour_km.toFixed(1)} km ({Math.round(stopCard.plan.detour_minutes)}m)
              </Text>
            </View>
            <View style={styles.metaCell}>
              <Text style={styles.metaLabel}>PARKING</Text>
              <Text style={styles.metaValue}>
                {stopCard.plan.verified_parking ? 'Verified' : 'Standard'}
                {stopCard.plan.parking_staffed ? ' · Staffed' : ''}
              </Text>
            </View>
          </View>

          {stopCard.plan.waypoints.map((wp, idx) => (
            <View key={`${wp.poi_id}-${idx}`} style={styles.wpRow}>
              <View style={styles.wpIdx}>
                <Text style={styles.wpIdxText}>{idx + 1}</Text>
              </View>
              <View style={{ flex: 1 }}>
                <Text style={styles.wpName}>{wp.name}</Text>
                <Text style={styles.wpAction}>
                  {wp.action.toUpperCase()} · {wp.stay_minutes} min · {formatRelativeTime(wp.eta)}
                </Text>
              </View>
            </View>
          ))}

          {stopCard.status === 'awaiting_confirmation' ? (
            <View style={styles.actionRow}>
              <Pressable
                style={styles.declineBtn}
                disabled={confirming}
                onPress={() => decideStop(false)}
              >
                <Text style={styles.declineText}>Decline</Text>
              </Pressable>
              <Pressable
                style={styles.confirmBtn}
                disabled={confirming}
                onPress={() => decideStop(true)}
              >
                {confirming ? (
                  <ActivityIndicator size="small" color={COLORS.bg} />
                ) : (
                  <Text style={styles.confirmText}>Confirm Stop</Text>
                )}
              </Pressable>
            </View>
          ) : null}
        </View>
      ) : (
        <View style={styles.emptyCard}>
          <Ionicons name="cafe-outline" size={26} color={COLORS.textDim} />
          <Text style={styles.emptyText}>
            No active stop card. Tap a quick prompt above to get fuel, EV charger, and food stop recommendations.
          </Text>
        </View>
      )}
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
    gap: 12,
  },
  headerRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
  },
  kicker: { color: COLORS.cyan, fontSize: 10, fontWeight: '800', letterSpacing: 0.8 },
  title: { color: COLORS.text, fontSize: 16, fontWeight: '800', marginTop: 2 },
  desc: { color: COLORS.textMuted, fontSize: 12 },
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
  chipsRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: {
    backgroundColor: COLORS.bgElevated,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    paddingHorizontal: 10,
    paddingVertical: 7,
  },
  chipText: { color: COLORS.lime, fontSize: 11, fontWeight: '700' },
  inputRow: { flexDirection: 'row', gap: 8 },
  input: {
    flex: 1,
    backgroundColor: COLORS.bgElevated,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 10,
    color: COLORS.text,
    fontSize: 13,
  },
  sendBtn: {
    backgroundColor: COLORS.cyan,
    borderRadius: 10,
    width: 46,
    alignItems: 'center',
    justifyContent: 'center',
  },
  statusPill: {
    backgroundColor: 'rgba(198, 246, 78, 0.12)',
    borderWidth: 1,
    borderColor: 'rgba(198, 246, 78, 0.4)',
    borderRadius: 6,
    paddingHorizontal: 8,
    paddingVertical: 3,
  },
  statusPillText: { color: COLORS.lime, fontSize: 10, fontWeight: '800' },
  explanation: { color: COLORS.text, fontSize: 13, lineHeight: 19 },
  metaGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  metaCell: {
    width: '48%',
    backgroundColor: COLORS.bgElevated,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    padding: 8,
  },
  metaLabel: { color: COLORS.textDim, fontSize: 9, fontWeight: '700' },
  metaValue: { color: COLORS.text, fontSize: 12, fontWeight: '700', marginTop: 2 },
  wpRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    backgroundColor: COLORS.bgElevated,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    padding: 10,
  },
  wpIdx: {
    width: 24,
    height: 24,
    borderRadius: 12,
    backgroundColor: COLORS.cyan,
    alignItems: 'center',
    justifyContent: 'center',
  },
  wpIdxText: { color: COLORS.bg, fontSize: 12, fontWeight: '800' },
  wpName: { color: COLORS.text, fontSize: 13, fontWeight: '700' },
  wpAction: { color: COLORS.textMuted, fontSize: 11, marginTop: 2 },
  actionRow: { flexDirection: 'row', gap: 10, marginTop: 4 },
  declineBtn: {
    flex: 1,
    borderWidth: 1,
    borderColor: COLORS.border,
    backgroundColor: COLORS.bgElevated,
    borderRadius: 10,
    paddingVertical: 11,
    alignItems: 'center',
  },
  declineText: { color: COLORS.textMuted, fontSize: 13, fontWeight: '700' },
  confirmBtn: {
    flex: 1,
    backgroundColor: COLORS.lime,
    borderRadius: 10,
    paddingVertical: 11,
    alignItems: 'center',
  },
  confirmText: { color: COLORS.bg, fontSize: 13, fontWeight: '800' },
  emptyCard: {
    backgroundColor: COLORS.card,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: COLORS.border,
    padding: 24,
    alignItems: 'center',
    gap: 8,
  },
  emptyText: {
    color: COLORS.textMuted,
    fontSize: 12,
    textAlign: 'center',
    lineHeight: 18,
  },
});
