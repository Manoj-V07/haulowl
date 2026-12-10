import React, { useState } from 'react';
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { useDriver } from '../context/DriverContext';
import { driverApi, normalizeBaseUrl } from '../lib/api';
import { COLORS } from '../theme';
import type { Language } from '../types/haulowl';

export function LoginScreen() {
  const { draftBaseUrl, setDraftBaseUrl, signIn } = useDriver();

  const [serverUrl, setServerUrl] = useState(draftBaseUrl);
  const [vehicleId, setVehicleId] = useState('TN-57-DV-1042');
  const [token, setToken] = useState('');
  const [language, setLanguage] = useState<Language>('en');
  const [enrolledVehicles, setEnrolledVehicles] = useState<string[]>([]);
  const [checkingServer, setCheckingServer] = useState(false);
  const [serverInfo, setServerInfo] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const checkServer = async () => {
    setCheckingServer(true);
    setError(null);
    setServerInfo(null);
    try {
      const clean = normalizeBaseUrl(serverUrl);
      const cfg = await driverApi.getAuthConfig(clean);
      setDraftBaseUrl(clean);
      setEnrolledVehicles(cfg.enrolled_driver_vehicles || []);
      if (cfg.enrolled_driver_vehicles?.length) {
        setVehicleId(cfg.enrolled_driver_vehicles[0]);
      }
      setServerInfo(
        `Connected (${cfg.storage_backend}) · ${cfg.driver_vehicles_count} enrolled vehicle(s)`
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to reach HaulOwl backend');
    } finally {
      setCheckingServer(false);
    }
  };

  const handleLogin = async () => {
    if (!serverUrl.trim() || !vehicleId.trim() || !token.trim()) {
      setError('Enter Server URL, Vehicle ID, and Driver Token.');
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await signIn({
        baseUrl: serverUrl,
        vehicleId,
        token,
        language,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign-in failed');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <KeyboardAvoidingView
      style={styles.flex}
      behavior={Platform.OS === 'ios' ? 'padding' : undefined}
    >
      <ScrollView
        contentContainerStyle={styles.scroll}
        keyboardShouldPersistTaps="handled"
      >
        <View style={styles.brandRow}>
          <View style={styles.logoBadge}>
            <Ionicons name="navigate-circle" size={28} color={COLORS.cyan} />
          </View>
          <View>
            <Text style={styles.brandTitle}>HAULOWL DRIVER</Text>
            <Text style={styles.brandSub}>Connected Dispatcher &amp; Co-Pilot App</Text>
          </View>
        </View>

        <View style={styles.card}>
          <Text style={styles.sectionLabel}>1. DISPATCHER BACKEND URL</Text>
          <TextInput
            value={serverUrl}
            onChangeText={setServerUrl}
            autoCapitalize="none"
            autoCorrect={false}
            placeholder="http://192.168.1.50:8000"
            placeholderTextColor={COLORS.textDim}
            style={styles.input}
          />
          <View style={styles.presetRow}>
            <Pressable
              style={styles.presetChip}
              onPress={() => setServerUrl('http://10.0.2.2:8000')}
            >
              <Text style={styles.presetText}>Android Emu (10.0.2.2)</Text>
            </Pressable>
            <Pressable
              style={styles.presetChip}
              onPress={() => setServerUrl('http://localhost:8000')}
            >
              <Text style={styles.presetText}>Localhost (8000)</Text>
            </Pressable>
            <Pressable
              style={[styles.presetChip, styles.checkChip]}
              onPress={checkServer}
              disabled={checkingServer}
            >
              {checkingServer ? (
                <ActivityIndicator size="small" color={COLORS.cyan} />
              ) : (
                <Text style={[styles.presetText, { color: COLORS.cyan }]}>
                  Test &amp; Fetch Trucks
                </Text>
              )}
            </Pressable>
          </View>

          {serverInfo ? (
            <View style={styles.infoBox}>
              <Ionicons name="checkmark-circle" size={16} color={COLORS.green} />
              <Text style={styles.infoText}>{serverInfo}</Text>
            </View>
          ) : null}

          {enrolledVehicles.length > 0 ? (
            <View style={styles.enrolledWrap}>
              <Text style={styles.miniLabel}>ENROLLED VEHICLES</Text>
              <View style={styles.presetRow}>
                {enrolledVehicles.map((vid) => (
                  <Pressable
                    key={vid}
                    onPress={() => setVehicleId(vid)}
                    style={[
                      styles.vehicleChip,
                      vehicleId === vid && styles.vehicleChipActive,
                    ]}
                  >
                    <Text
                      style={[
                        styles.vehicleChipText,
                        vehicleId === vid && { color: COLORS.bg },
                      ]}
                    >
                      {vid}
                    </Text>
                  </Pressable>
                ))}
              </View>
            </View>
          ) : null}

          <Text style={[styles.sectionLabel, { marginTop: 14 }]}>2. VEHICLE ID</Text>
          <TextInput
            value={vehicleId}
            onChangeText={setVehicleId}
            autoCapitalize="characters"
            autoCorrect={false}
            placeholder="TN-57-DV-1042"
            placeholderTextColor={COLORS.textDim}
            style={styles.input}
          />

          <Text style={[styles.sectionLabel, { marginTop: 14 }]}>3. DRIVER ACCESS TOKEN</Text>
          <TextInput
            value={token}
            onChangeText={setToken}
            autoCapitalize="none"
            autoCorrect={false}
            secureTextEntry
            placeholder="Token from Dispatcher (Trips -> Driver Key)"
            placeholderTextColor={COLORS.textDim}
            style={styles.input}
          />

          <Text style={[styles.sectionLabel, { marginTop: 14 }]}>4. CAB LANGUAGE</Text>
          <View style={styles.langRow}>
            {(
              [
                { id: 'en', label: 'English' },
                { id: 'ta', label: 'தமிழ் (Tamil)' },
              ] as const
            ).map((opt) => (
              <Pressable
                key={opt.id}
                onPress={() => setLanguage(opt.id)}
                style={[
                  styles.langBtn,
                  language === opt.id && styles.langBtnActive,
                ]}
              >
                <Text
                  style={[
                    styles.langBtnText,
                    language === opt.id && { color: COLORS.cyan, fontWeight: '700' },
                  ]}
                >
                  {opt.label}
                </Text>
              </Pressable>
            ))}
          </View>

          {error ? (
            <View style={styles.errorBox}>
              <Ionicons name="alert-circle" size={16} color={COLORS.red} />
              <Text style={styles.errorText}>{error}</Text>
            </View>
          ) : null}

          <Pressable
            onPress={handleLogin}
            disabled={submitting}
            style={[styles.loginBtn, submitting && { opacity: 0.6 }]}
          >
            {submitting ? (
              <ActivityIndicator color={COLORS.bg} />
            ) : (
              <>
                <Ionicons name="log-in-outline" size={18} color={COLORS.bg} />
                <Text style={styles.loginBtnText}>Connect to Dispatcher</Text>
              </>
            )}
          </Pressable>
        </View>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  flex: { flex: 1, backgroundColor: COLORS.bg },
  scroll: {
    flexGrow: 1,
    justifyContent: 'center',
    padding: 20,
    gap: 18,
  },
  brandRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
  },
  logoBadge: {
    width: 48,
    height: 48,
    borderRadius: 12,
    backgroundColor: 'rgba(0, 200, 245, 0.12)',
    borderWidth: 1,
    borderColor: 'rgba(0, 200, 245, 0.35)',
    alignItems: 'center',
    justifyContent: 'center',
  },
  brandTitle: {
    color: COLORS.text,
    fontSize: 20,
    fontWeight: '800',
    letterSpacing: 0.8,
  },
  brandSub: {
    color: COLORS.textMuted,
    fontSize: 12,
    marginTop: 2,
  },
  card: {
    backgroundColor: COLORS.card,
    borderRadius: 14,
    borderWidth: 1,
    borderColor: COLORS.border,
    padding: 16,
  },
  sectionLabel: {
    color: COLORS.textMuted,
    fontSize: 11,
    fontWeight: '700',
    letterSpacing: 0.8,
    marginBottom: 6,
  },
  miniLabel: {
    color: COLORS.textDim,
    fontSize: 10,
    fontWeight: '700',
    marginBottom: 6,
  },
  input: {
    backgroundColor: COLORS.bgElevated,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 11,
    color: COLORS.text,
    fontSize: 14,
  },
  presetRow: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
    marginTop: 8,
  },
  presetChip: {
    backgroundColor: COLORS.cardMuted,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    paddingHorizontal: 10,
    paddingVertical: 6,
  },
  checkChip: {
    borderColor: 'rgba(0, 200, 245, 0.45)',
  },
  presetText: {
    color: COLORS.textMuted,
    fontSize: 11,
    fontWeight: '600',
  },
  enrolledWrap: {
    marginTop: 12,
  },
  vehicleChip: {
    backgroundColor: COLORS.bgElevated,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    paddingHorizontal: 10,
    paddingVertical: 6,
  },
  vehicleChipActive: {
    backgroundColor: COLORS.lime,
    borderColor: COLORS.lime,
  },
  vehicleChipText: {
    color: COLORS.text,
    fontSize: 11,
    fontWeight: '700',
  },
  langRow: {
    flexDirection: 'row',
    gap: 10,
  },
  langBtn: {
    flex: 1,
    backgroundColor: COLORS.bgElevated,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 10,
    paddingVertical: 10,
    alignItems: 'center',
  },
  langBtnActive: {
    borderColor: COLORS.cyan,
    backgroundColor: 'rgba(0, 200, 245, 0.1)',
  },
  langBtnText: {
    color: COLORS.textMuted,
    fontSize: 13,
  },
  infoBox: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    marginTop: 10,
    backgroundColor: 'rgba(34, 197, 94, 0.1)',
    borderRadius: 8,
    padding: 8,
  },
  infoText: {
    color: COLORS.green,
    fontSize: 12,
    flex: 1,
  },
  errorBox: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    marginTop: 12,
    backgroundColor: 'rgba(239, 68, 68, 0.12)',
    borderWidth: 1,
    borderColor: 'rgba(239, 68, 68, 0.35)',
    borderRadius: 8,
    padding: 10,
  },
  errorText: {
    color: COLORS.red,
    fontSize: 12,
    flex: 1,
  },
  loginBtn: {
    marginTop: 18,
    backgroundColor: COLORS.lime,
    borderRadius: 10,
    paddingVertical: 13,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
  },
  loginBtnText: {
    color: COLORS.bg,
    fontSize: 15,
    fontWeight: '800',
  },
});
