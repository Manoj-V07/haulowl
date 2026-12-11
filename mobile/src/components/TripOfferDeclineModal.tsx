import React, { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Modal,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { COLORS } from '../theme';

const QUICK_REASONS = [
  'Vehicle maintenance / breakdown',
  'Driver hours / rest limit',
  'Route / weather concern',
  'Mismatch with truck capacity',
];

export function TripOfferDeclineModal({
  visible,
  submitting,
  vehicleId,
  onClose,
  onSubmit,
}: {
  visible: boolean;
  submitting: boolean;
  vehicleId?: string;
  onClose: () => void;
  onSubmit: (reason: string) => Promise<void> | void;
}) {
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (visible) {
      setReason('');
      setError(null);
    }
  }, [visible]);

  const handleConfirm = async () => {
    const trimmed = reason.trim();
    if (!trimmed) {
      setError('Please enter a reason for declining this trip.');
      return;
    }
    setError(null);
    await onSubmit(trimmed);
  };

  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onClose}>
      <View style={styles.backdrop}>
        <View style={styles.card}>
          <View style={styles.header}>
            <Text style={styles.title}>Decline Trip Offer</Text>
            <Pressable onPress={onClose} disabled={submitting} hitSlop={8}>
              <Ionicons name="close" size={20} color={COLORS.textMuted} />
            </Pressable>
          </View>
          <Text style={styles.desc}>
            Tell your dispatcher why you are declining{vehicleId ? ` ${vehicleId}` : ' this trip'}.
          </Text>

          <View style={styles.chipWrap}>
            {QUICK_REASONS.map((item) => (
              <Pressable
                key={item}
                onPress={() => {
                  setReason(item);
                  setError(null);
                }}
                style={[styles.chip, reason === item && styles.chipActive]}
              >
                <Text style={[styles.chipText, reason === item && styles.chipTextActive]}>{item}</Text>
              </Pressable>
            ))}
          </View>

          <Text style={styles.label}>REASON *</Text>
          <TextInput
            value={reason}
            onChangeText={(val) => {
              setReason(val);
              if (error) setError(null);
            }}
            placeholder="Enter reason for declining..."
            placeholderTextColor={COLORS.textDim}
            multiline
            numberOfLines={3}
            maxLength={500}
            style={styles.input}
          />

          {error ? <Text style={styles.error}>{error}</Text> : null}

          <View style={styles.actions}>
            <Pressable style={styles.cancelBtn} onPress={onClose} disabled={submitting}>
              <Text style={styles.cancelText}>Cancel</Text>
            </Pressable>
            <Pressable style={styles.confirmBtn} onPress={handleConfirm} disabled={submitting}>
              {submitting ? (
                <ActivityIndicator size="small" color={COLORS.text} />
              ) : (
                <Text style={styles.confirmText}>Decline Trip</Text>
              )}
            </Pressable>
          </View>
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: {
    flex: 1,
    backgroundColor: 'rgba(8, 13, 20, 0.8)',
    justifyContent: 'flex-end',
  },
  card: {
    backgroundColor: COLORS.card,
    borderTopLeftRadius: 18,
    borderTopRightRadius: 18,
    borderWidth: 1,
    borderColor: COLORS.border,
    padding: 18,
    gap: 10,
  },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  title: { color: COLORS.text, fontSize: 16, fontWeight: '800' },
  desc: { color: COLORS.textMuted, fontSize: 12 },
  chipWrap: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginTop: 2 },
  chip: {
    borderWidth: 1,
    borderColor: COLORS.border,
    backgroundColor: COLORS.bgElevated,
    borderRadius: 14,
    paddingHorizontal: 10,
    paddingVertical: 6,
  },
  chipActive: {
    borderColor: COLORS.cyan,
    backgroundColor: 'rgba(0, 200, 245, 0.12)',
  },
  chipText: { color: COLORS.textMuted, fontSize: 11, fontWeight: '600' },
  chipTextActive: { color: COLORS.cyan },
  label: { color: COLORS.textMuted, fontSize: 10, fontWeight: '700', marginTop: 4 },
  input: {
    backgroundColor: COLORS.bgElevated,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 10,
    color: COLORS.text,
    fontSize: 13,
    minHeight: 74,
    textAlignVertical: 'top',
  },
  error: { color: COLORS.red, fontSize: 12 },
  actions: { flexDirection: 'row', gap: 10, marginTop: 6 },
  cancelBtn: {
    flex: 1,
    borderWidth: 1,
    borderColor: COLORS.border,
    backgroundColor: COLORS.cardMuted,
    borderRadius: 10,
    paddingVertical: 12,
    alignItems: 'center',
  },
  cancelText: { color: COLORS.textMuted, fontWeight: '700', fontSize: 13 },
  confirmBtn: {
    flex: 1,
    backgroundColor: COLORS.red,
    borderRadius: 10,
    paddingVertical: 12,
    alignItems: 'center',
  },
  confirmText: { color: COLORS.text, fontWeight: '800', fontSize: 13 },
});
