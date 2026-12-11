import React, { useState } from 'react';
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  Switch,
  Text,
  TextInput,
  View,
} from 'react-native';
import * as Location from 'expo-location';
import { Ionicons } from '@expo/vector-icons';
import { useDriver } from '../context/DriverContext';
import { driverApi } from '../lib/api';
import { formatRelativeTime } from '../lib/geo';
import { COLORS } from '../theme';
import type { GeoLocation, IncidentDomain, UrgencyTier } from '../types/haulowl';

const PROBLEM_DOMAINS: {
  id: IncidentDomain;
  label: string;
  sample: string;
  icon: keyof typeof Ionicons.glyphMap;
}[] = [
  {
    id: 'MECHANICAL_BREAKDOWN',
    label: 'Mechanical / Tire',
    sample: "Engine won't restart on highway shoulder",
    icon: 'construct',
  },
  {
    id: 'CARGO_THERMAL_FAULT',
    label: 'Reefer / Temp',
    sample: 'Reefer cooling stopped and cargo temp rising',
    icon: 'thermometer',
  },
  {
    id: 'ENERGY_RANGE_RISK',
    label: 'Fuel / EV Range',
    sample: 'Low battery range drop before next charger',
    icon: 'battery-dead',
  },
  {
    id: 'SECURITY_TAMPER',
    label: 'Security / Seal',
    sample: 'Rear cargo seal broken / tamper suspected',
    icon: 'lock-open',
  },
  {
    id: 'ROUTE_SAFETY_DELAY',
    label: 'Road / Traffic',
    sample: 'Road blocked due to accident ahead',
    icon: 'warning',
  },
];

function tierColor(tier?: UrgencyTier): string {
  switch (tier) {
    case 'URGENT':
      return COLORS.red;
    case 'HIGH':
      return COLORS.amber;
    case 'MEDIUM':
      return COLORS.cyan;
    default:
      return COLORS.green;
  }
}

export function ReportProblemScreen() {
  const { session, incidents, refreshAll, notify } = useDriver();

  const [domain, setDomain] = useState<IncidentDomain>('MECHANICAL_BREAKDOWN');
  const [text, setText] = useState('');
  const [immobilized, setImmobilized] = useState(true);
  const [roadsideHazard, setRoadsideHazard] = useState(true);
  const [sending, setSending] = useState(false);
  const [resolvingId, setResolvingId] = useState<string | null>(null);

  const handleResolve = async (incidentId: string) => {
    if (!session) return;
    setResolvingId(incidentId);
    try {
      const res = await driverApi.resolveIncident(
        session.baseUrl,
        session.vehicleId,
        session.token,
        incidentId,
        'Resolved by driver'
      );
      notify(
        'success',
        res.resumed
          ? 'Issue marked resolved — truck is moving again.'
          : 'Issue marked resolved.'
      );
      await refreshAll();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Unable to resolve issue');
    } finally {
      setResolvingId(null);
    }
  };

  const resolveLocation = async (): Promise<GeoLocation | undefined> => {
    try {
      const perm = await Location.requestForegroundPermissionsAsync();
      if (perm.status === 'granted') {
        const pos = await Location.getCurrentPositionAsync({
          accuracy: Location.Accuracy.Balanced,
        });
        return {
          latitude: pos.coords.latitude,
          longitude: pos.coords.longitude,
          speed_kmh: immobilized ? 0 : 20,
        };
      }
    } catch {
      // The server can use the last vehicle GPS fix when the phone has none.
    }
    return undefined;
  };

  const handleSubmit = async () => {
    if (!session) return;
    if (!text.trim()) {
      notify('error', 'Describe the problem or tap a quick template.');
      return;
    }
    setSending(true);
    try {
      const location = await resolveLocation();
      await driverApi.submitProblemReport(
        session.baseUrl,
        session.vehicleId,
        session.token,
        {
          text: text.trim(),
          language: session.language,
          reported_domain: domain,
          immobilized,
          roadside_hazard: roadsideHazard,
          location,
        }
      );
      setText('');
      notify('success', 'Problem reported to your dispatcher.');
      await refreshAll();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to send report');
    } finally {
      setSending(false);
    }
  };

  return (
    <ScrollView style={styles.container} contentContainerStyle={styles.content}>
      {!session ? (
        <View style={styles.card}>
          <Text style={styles.sectionTitle}>VEHICLE TRIP REQUIRED FOR SOS</Text>
          <Text style={styles.emptyText}>
            Emergency &amp; breakdown reporting attaches to your active assigned truck. Accept a trip offer from the Alerts or Trips tab first.
          </Text>
        </View>
      ) : null}
      <View style={styles.sosCard}>
        <View style={styles.headerRow}>
          <Ionicons name="alert-circle" size={22} color={COLORS.red} />
          <View style={{ flex: 1 }}>
            <Text style={styles.kicker}>CONTACT DISPATCH</Text>
            <Text style={styles.title}>Report Breakdown or Road Problem</Text>
          </View>
        </View>

        <Text style={styles.label}>PROBLEM CATEGORY</Text>
        <View style={styles.domainGrid}>
          {PROBLEM_DOMAINS.map((item) => {
            const active = domain === item.id;
            return (
              <Pressable
                key={item.id}
                onPress={() => {
                  setDomain(item.id);
                  if (!text.trim()) setText(item.sample);
                }}
                style={[styles.domainChip, active && styles.domainChipActive]}
              >
                <Ionicons
                  name={item.icon}
                  size={15}
                  color={active ? COLORS.bg : COLORS.textMuted}
                />
                <Text
                  style={[
                    styles.domainText,
                    active && { color: COLORS.bg, fontWeight: '800' },
                  ]}
                >
                  {item.label}
                </Text>
              </Pressable>
            );
          })}
        </View>

        <Text style={styles.label}>QUICK SYMPTOM TEMPLATE</Text>
        <Pressable
          style={styles.templateBtn}
          onPress={() => {
            const found = PROBLEM_DOMAINS.find((d) => d.id === domain);
            if (found) setText(found.sample);
          }}
        >
          <Text style={styles.templateText}>
            Tap to fill: “{PROBLEM_DOMAINS.find((d) => d.id === domain)?.sample}”
          </Text>
        </Pressable>

        <Text style={styles.label}>DETAILS (ENGLISH OR TAMIL)</Text>
        <TextInput
          value={text}
          onChangeText={setText}
          multiline
          numberOfLines={3}
          placeholder="Describe issue, milestone, or assistance needed..."
          placeholderTextColor={COLORS.textDim}
          style={styles.textArea}
        />

        <View style={styles.switchRow}>
          <View style={{ flex: 1 }}>
            <Text style={styles.switchTitle}>Vehicle Immobilized</Text>
            <Text style={styles.switchSub}>Truck cannot move safely</Text>
          </View>
          <Switch
            value={immobilized}
            onValueChange={setImmobilized}
            trackColor={{ false: COLORS.border, true: 'rgba(239,68,68,0.45)' }}
            thumbColor={immobilized ? COLORS.red : COLORS.textDim}
          />
        </View>

        <View style={styles.switchRow}>
          <View style={{ flex: 1 }}>
            <Text style={styles.switchTitle}>Roadside / Shoulder Hazard</Text>
            <Text style={styles.switchSub}>Exposed to live highway traffic</Text>
          </View>
          <Switch
            value={roadsideHazard}
            onValueChange={setRoadsideHazard}
            trackColor={{ false: COLORS.border, true: 'rgba(245,158,11,0.45)' }}
            thumbColor={roadsideHazard ? COLORS.amber : COLORS.textDim}
          />
        </View>

        <Pressable
          style={[styles.submitBtn, sending && { opacity: 0.6 }]}
          disabled={sending}
          onPress={handleSubmit}
        >
          {sending ? (
            <ActivityIndicator color="#FFFFFF" />
          ) : (
            <>
              <Ionicons name="megaphone" size={18} color="#FFFFFF" />
              <Text style={styles.submitText}>Send Report to Dispatcher</Text>
            </>
          )}
        </Pressable>
      </View>

      {/* Live Incident & Dispatcher Rescue Status */}
      <View style={styles.card}>
        <Text style={styles.sectionTitle}>
          MY INCIDENTS &amp; DISPATCHER RESCUE ({incidents.length})
        </Text>
        {incidents.length === 0 ? (
          <Text style={styles.emptyText}>
            No incidents reported for {session?.vehicleId}. Any submitted problem will track Dispatcher recovery status live here.
          </Text>
        ) : (
          incidents.map((item) => {
            const { incident, risk, planning, execution } = item;
            const color = tierColor(risk?.urgency_tier);
            return (
              <View key={incident.incident_id} style={styles.incBox}>
                <View style={styles.incTop}>
                  <View style={[styles.tierPill, { borderColor: color }]}>
                    <Text style={[styles.tierText, { color }]}>
                      {risk?.urgency_tier ?? 'ASSESSING'}
                    </Text>
                  </View>
                  <Text style={styles.incStatus}>{incident.status}</Text>
                </View>

                <Text style={styles.incDomain}>
                  {incident.incident_domain.replace(/_/g, ' ')}
                </Text>
                <Text style={styles.incSummary}>{incident.summary}</Text>

                {execution ? (
                  <View style={styles.rescueBox}>
                    <Ionicons name="shield-checkmark" size={15} color={COLORS.lime} />
                    <Text style={styles.rescueText}>
                      Rescue {execution.state}: {execution.workflow_type.replace(/_/g, ' ')} · ETA{' '}
                      {execution.option.estimated_arrival_min}m
                    </Text>
                  </View>
                ) : planning.recommendation ? (
                  <View style={styles.planBox}>
                    <Ionicons name="hourglass-outline" size={15} color={COLORS.cyan} />
                    <Text style={styles.planText}>
                      Plan ready ({planning.recommendation.workflow_type.replace(/_/g, ' ')}) — awaiting dispatcher approval
                    </Text>
                  </View>
                ) : planning.escalation ? (
                  <Text style={styles.escalateText}>
                    Escalated: {planning.escalation.bottleneck_summary}
                  </Text>
                ) : null}

                <Text style={styles.incTime}>
                  Updated {formatRelativeTime(incident.updated_at)}
                </Text>

                {incident.status !== 'CLOSED' ? (
                  <Pressable
                    style={[styles.resolveBtn, resolvingId === incident.incident_id && { opacity: 0.6 }]}
                    disabled={resolvingId === incident.incident_id}
                    onPress={() => handleResolve(incident.incident_id)}
                  >
                    {resolvingId === incident.incident_id ? (
                      <ActivityIndicator size="small" color={COLORS.bg} />
                    ) : (
                      <>
                        <Ionicons name="checkmark-circle" size={16} color={COLORS.bg} />
                        <Text style={styles.resolveBtnText}>Mark Issue Resolved</Text>
                      </>
                    )}
                  </Pressable>
                ) : null}
              </View>
            );
          })
        )}
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: COLORS.bg },
  content: { padding: 14, gap: 12, paddingBottom: 28 },
  sosCard: {
    backgroundColor: COLORS.card,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: 'rgba(239, 68, 68, 0.45)',
    padding: 14,
    gap: 10,
  },
  card: {
    backgroundColor: COLORS.card,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: COLORS.border,
    padding: 14,
    gap: 10,
  },
  headerRow: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  kicker: { color: COLORS.red, fontSize: 10, fontWeight: '800', letterSpacing: 0.8 },
  title: { color: COLORS.text, fontSize: 16, fontWeight: '800' },
  label: { color: COLORS.textMuted, fontSize: 10, fontWeight: '700', marginTop: 4 },
  domainGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  domainChip: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    backgroundColor: COLORS.bgElevated,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    paddingHorizontal: 10,
    paddingVertical: 8,
  },
  domainChipActive: {
    backgroundColor: COLORS.red,
    borderColor: COLORS.red,
  },
  domainText: { color: COLORS.textMuted, fontSize: 12, fontWeight: '600' },
  templateBtn: {
    backgroundColor: COLORS.bgElevated,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    padding: 9,
  },
  templateText: { color: COLORS.cyan, fontSize: 11 },
  textArea: {
    backgroundColor: COLORS.bgElevated,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 10,
    color: COLORS.text,
    fontSize: 13,
    minHeight: 78,
    textAlignVertical: 'top',
  },
  switchRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    backgroundColor: COLORS.bgElevated,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    paddingHorizontal: 12,
    paddingVertical: 8,
  },
  switchTitle: { color: COLORS.text, fontSize: 12, fontWeight: '700' },
  switchSub: { color: COLORS.textDim, fontSize: 10 },
  submitBtn: {
    marginTop: 4,
    backgroundColor: COLORS.red,
    borderRadius: 10,
    paddingVertical: 13,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
  },
  submitText: { color: '#FFFFFF', fontSize: 14, fontWeight: '800' },
  sectionTitle: {
    color: COLORS.textMuted,
    fontSize: 11,
    fontWeight: '800',
    letterSpacing: 0.8,
  },
  emptyText: { color: COLORS.textDim, fontSize: 12, lineHeight: 18 },
  incBox: {
    backgroundColor: COLORS.bgElevated,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 10,
    padding: 12,
    gap: 6,
  },
  incTop: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  tierPill: {
    borderWidth: 1,
    borderRadius: 6,
    paddingHorizontal: 7,
    paddingVertical: 2,
  },
  tierText: { fontSize: 10, fontWeight: '800' },
  incStatus: { color: COLORS.cyan, fontSize: 11, fontWeight: '800' },
  incDomain: { color: COLORS.textMuted, fontSize: 10, fontWeight: '700' },
  incSummary: { color: COLORS.text, fontSize: 13, fontWeight: '600' },
  rescueBox: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    backgroundColor: 'rgba(198, 246, 78, 0.1)',
    borderRadius: 6,
    padding: 8,
  },
  rescueText: { color: COLORS.lime, fontSize: 11, fontWeight: '700', flex: 1 },
  planBox: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    backgroundColor: 'rgba(0, 200, 245, 0.1)',
    borderRadius: 6,
    padding: 8,
  },
  planText: { color: COLORS.cyan, fontSize: 11, fontWeight: '600', flex: 1 },
  escalateText: { color: COLORS.amber, fontSize: 11 },
  incTime: { color: COLORS.textDim, fontSize: 10 },
  resolveBtn: {
    marginTop: 6,
    backgroundColor: COLORS.lime,
    borderRadius: 8,
    paddingVertical: 9,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
  },
  resolveBtnText: { color: COLORS.bg, fontSize: 12, fontWeight: '800' },
});
