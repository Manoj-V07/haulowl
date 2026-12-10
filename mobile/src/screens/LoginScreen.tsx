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
import { driverApi, normalizeBaseUrl, type DriverAccountSession } from '../lib/api';
import { COLORS } from '../theme';
import type { Language } from '../types/haulowl';

export function LoginScreen({
  notice,
}: {
  notice?: string;
} = {}) {
  const { draftBaseUrl, signIn, signInAccount } = useDriver();

  const [serverUrl, setServerUrl] = useState(draftBaseUrl);
  const [vehicleId, setVehicleId] = useState('');
  const [mode, setMode] = useState<'login' | 'register' | 'tripCode'>('login');
  const [name, setName] = useState('');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [tripCode, setTripCode] = useState('');
  const [language, setLanguage] = useState<Language>('en');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleLogin = async () => {
    const baseUrl = normalizeBaseUrl(serverUrl);
    if (!baseUrl) {
      setError('HaulOwl is unavailable. Contact your dispatcher for help.');
      return;
    }
    if (mode === 'tripCode' ? !vehicleId.trim() || !tripCode.trim() : !username.trim() || !password || (mode === 'register' && !name.trim())) {
      setError(mode === 'tripCode' ? 'Enter the vehicle ID and trip code from your dispatcher.' : 'Complete all sign-in fields.');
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
        const result = await driverApi.authenticateAccount(baseUrl, username.trim(), password, mode === 'register' ? name.trim() : undefined);
        await signInAccount({ baseUrl, token: result.token, language });
        return;
      }
      const trip = await driverApi.redeemTripCode(baseUrl, vehicleId, tripCode);
      await signIn({
        baseUrl,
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
        <View style={styles.brandRow}>
          <View style={styles.logoBadge}>
            <Ionicons name="navigate-circle" size={28} color={COLORS.cyan} />
          </View>
          <View>
            <Text style={styles.brandTitle}>HAULOWL DRIVER</Text>
            <Text style={styles.brandSub}>Trips, stops and help on the road</Text>
          </View>
        </View>

        {notice && <Text accessibilityLiveRegion="polite" style={styles.notice}>{notice}</Text>}

        <View style={styles.card}>
          {__DEV__ && (
            <View style={styles.developmentSettings}>
              <Text style={styles.sectionLabel}>Development server</Text>
              <TextInput
                value={serverUrl}
                onChangeText={setServerUrl}
                autoCapitalize="none"
                autoCorrect={false}
                keyboardType="url"
                accessibilityLabel="Development server"
                style={styles.input}
              />
            </View>
          )}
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
  developmentSettings: { marginBottom: 14 },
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
