import React, { useEffect, useState } from 'react';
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
import AsyncStorage from '@react-native-async-storage/async-storage';
import { Ionicons } from '@expo/vector-icons';
import { useDriver } from '../context/DriverContext';
import { API_BASE_URL, driverApi, normalizeBaseUrl } from '../lib/api';
import { formatIndianVehicleReg } from '../lib/geo';
import { COLORS } from '../theme';
import type { Language } from '../types/haulowl';

const SERVER_URL_STORAGE_KEY = 'haulowl.serverUrl';
const RENDER_URL = 'https://haulowl-api.onrender.com';

export function LoginScreen({
  notice,
}: {
  notice?: string;
} = {}) {
  const { signIn, signInAccount } = useDriver();

  const [vehicleId, setVehicleId] = useState('');
  const [mode, setMode] = useState<'login' | 'register' | 'tripCode'>('login');
  const [name, setName] = useState('');
  const [truckNumber, setTruckNumber] = useState('');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [tripCode, setTripCode] = useState('');
  const [language, setLanguage] = useState<Language>('en');
  const [serverUrl, setServerUrl] = useState(API_BASE_URL);
  const [serverSettingsOpen, setServerSettingsOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    AsyncStorage.getItem(SERVER_URL_STORAGE_KEY).then((saved) => {
      const normalized = normalizeBaseUrl(saved ?? '');
      if (normalized) setServerUrl(normalized);
    }).catch(() => {});
  }, []);

  const updateServerUrl = async (next: string) => {
    const normalized = normalizeBaseUrl(next) || API_BASE_URL;
    setServerUrl(normalized);
    await AsyncStorage.setItem(SERVER_URL_STORAGE_KEY, normalized).catch(() => {});
  };

  const activeBaseUrl = normalizeBaseUrl(serverUrl) || API_BASE_URL;
  const isRender = activeBaseUrl.includes('onrender.com');

  const handleLogin = async () => {
    const formattedTruck = formatIndianVehicleReg(truckNumber);
    if (
      mode === 'tripCode'
        ? !vehicleId.trim() || !tripCode.trim()
        : !username.trim() || !password || (mode === 'register' && (!name.trim() || formattedTruck.length < 4))
    ) {
      setError(
        mode === 'tripCode'
          ? 'Enter the vehicle ID and trip code from your dispatcher.'
          : mode === 'register'
          ? 'Complete all fields including a valid truck number (e.g. TN-66-AX-4307).'
          : 'Complete all sign-in fields.'
      );
      return;
    }
    if (mode !== 'tripCode' && !/^[a-zA-Z0-9_.-]{3,64}$/.test(username.trim())) {
      setError('Use at least 3 letters, numbers, dots, hyphens, or underscores in the username.');
      return;
    }
    if (mode !== 'tripCode' && password.length < 8) {
      setError('Enter a password with at least 8 characters.');
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      if (mode !== 'tripCode') {
        const result = await driverApi.authenticateAccount(
          activeBaseUrl,
          username.trim(),
          password,
          mode === 'register' ? name.trim() : undefined,
          mode === 'register' ? formattedTruck : undefined
        );
        await signInAccount({ baseUrl: activeBaseUrl, token: result.token, language });
        return;
      }
      const trip = await driverApi.redeemTripCode(activeBaseUrl, vehicleId, tripCode);
      await signIn({
        baseUrl: activeBaseUrl,
        vehicleId: trip.vehicle_id,
        token: trip.token,
        language,
        tripCodeSession: true,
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
        <View style={styles.headerRow}>
          <View style={styles.brandRow}>
            <View style={styles.logoBadge}>
              <Ionicons name="navigate-circle" size={28} color={COLORS.cyan} />
            </View>
            <View>
              <Text style={styles.brandTitle}>HAULOWL DRIVER</Text>
              <Text style={styles.brandSub}>Trips, stops and help on the road</Text>
            </View>
          </View>
          <Pressable
            accessibilityLabel="Server settings"
            onPress={() => setServerSettingsOpen((prev) => !prev)}
            style={styles.gearBtn}
          >
            <Ionicons name="settings-outline" size={20} color={serverSettingsOpen ? COLORS.cyan : COLORS.textMuted} />
          </Pressable>
        </View>

        {serverSettingsOpen && (
          <View style={styles.card}>
            <Text style={styles.sectionLabel}>BACKEND SERVER ({isRender ? 'RENDER' : 'LOCAL / CUSTOM'})</Text>
            <TextInput
              value={serverUrl}
              onChangeText={(val) => {
                setServerUrl(val);
              }}
              onEndEditing={() => updateServerUrl(serverUrl)}
              autoCapitalize="none"
              autoCorrect={false}
              keyboardType="url"
              placeholder="http://172.17.23.216:8000"
              placeholderTextColor={COLORS.textDim}
              style={styles.input}
            />
            <View style={[styles.langRow, { marginTop: 10 }]}>
              <Pressable
                style={[styles.langBtn, isRender && styles.langBtnActive]}
                onPress={() => updateServerUrl(RENDER_URL)}
              >
                <Text style={styles.langBtnText}>Render Cloud</Text>
              </Pressable>
              <Pressable
                style={[styles.langBtn, !isRender && styles.langBtnActive]}
                onPress={() => updateServerUrl('http://localhost:8000')}
              >
                <Text style={styles.langBtnText}>Localhost</Text>
              </Pressable>
            </View>
          </View>
        )}

        {notice && <Text accessibilityLiveRegion="polite" style={styles.notice}>{notice}</Text>}

        <View style={styles.card}>
          <View style={styles.langRow}>
            {(['login', 'register', 'tripCode'] as const).map((option) => (
              <Pressable key={option} disabled={submitting} style={[styles.langBtn, mode === option && styles.langBtnActive]} onPress={() => {
                setMode(option);
                setError(null);
              }}>
                <Text style={styles.langBtnText}>{option === 'login' ? 'Sign in' : option === 'register' ? 'Register' : 'Trip code'}</Text>
              </Pressable>
            ))}
          </View>

          {mode === 'tripCode' ? <>
            <Text style={styles.helpText}>Enter the vehicle ID and trip code your dispatcher shared.</Text>
            <Text style={styles.sectionLabel}>VEHICLE ID</Text>
            <TextInput
              value={vehicleId}
              onChangeText={setVehicleId}
              autoCapitalize="characters"
              autoCorrect={false}
              accessibilityLabel="Vehicle ID"
              placeholder="e.g. TN-57-DV-1042"
              placeholderTextColor={COLORS.textDim}
              style={styles.input}
            />

            <Text style={[styles.sectionLabel, { marginTop: 14 }]}>TRIP CODE</Text>
            <TextInput
              value={tripCode}
              onChangeText={setTripCode}
              autoCapitalize="characters"
              autoCorrect={false}
              maxLength={32}
              accessibilityLabel="Trip code"
              placeholderTextColor={COLORS.textDim}
              style={styles.input}
            />

          </> : <>
            {mode === 'register' && <>
              <Text style={[styles.sectionLabel, { marginTop: 14 }]}>FULL NAME</Text>
              <TextInput value={name} onChangeText={setName} maxLength={100} style={styles.input} accessibilityLabel="Full name" />
              <Text style={[styles.sectionLabel, { marginTop: 14 }]}>TRUCK NUMBER (AUTO-FORMATS TO TN-66-AX-4307)</Text>
              <TextInput
                value={truckNumber}
                onChangeText={(val) => setTruckNumber(formatIndianVehicleReg(val))}
                autoCapitalize="characters"
                autoCorrect={false}
                maxLength={24}
                placeholder="e.g. TN-66-AX-4307"
                placeholderTextColor={COLORS.textDim}
                style={styles.input}
                accessibilityLabel="Truck number"
              />
            </>}
            <Text style={[styles.sectionLabel, { marginTop: 14 }]}>USERNAME</Text>
            <TextInput value={username} onChangeText={setUsername} autoCapitalize="none" autoCorrect={false} maxLength={64} style={styles.input} accessibilityLabel="Username" />
            <Text style={[styles.sectionLabel, { marginTop: 14 }]}>PASSWORD</Text>
            <TextInput value={password} onChangeText={setPassword} secureTextEntry autoCapitalize="none" maxLength={128} placeholder={mode === 'register' ? 'At least 8 characters' : undefined} placeholderTextColor={COLORS.textDim} style={styles.input} accessibilityLabel="Password" />
          </>}

          <Text style={[styles.sectionLabel, { marginTop: 14 }]}>LANGUAGE</Text>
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
                <Text style={styles.loginBtnText}>{mode === 'register' ? 'Create driver account' : mode === 'login' ? 'Sign in' : 'Open assigned trip'}</Text>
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
  headerRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 12,
  },
  brandRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
  },
  gearBtn: {
    width: 40,
    height: 40,
    borderRadius: 20,
    backgroundColor: COLORS.card,
    borderWidth: 1,
    borderColor: COLORS.border,
    alignItems: 'center',
    justifyContent: 'center',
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
  helpText: { color: COLORS.textMuted, fontSize: 13, marginVertical: 14 },
  notice: { color: COLORS.cyan, fontSize: 14 },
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
