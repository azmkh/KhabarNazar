import { useRouter } from 'expo-router';
import { useRef, useState } from 'react';
import { ScrollView, StyleSheet, View, type TextInputInstance } from 'react-native';

import { AppText, Button, TextField, useAppTheme } from '@/components/ui';
import { space } from '@/constants/theme';
import { useAuth } from '@/lib/AuthContext';
import { showAlert } from '@/lib/alert';

export default function ChangePasswordScreen() {
  const { colors } = useAppTheme();
  const { changePassword } = useAuth();
  const router = useRouter();
  const newRef = useRef<TextInputInstance>(null);
  const confirmRef = useRef<TextInputInstance>(null);

  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [busy, setBusy] = useState(false);

  const tooShort = next.length > 0 && next.length < 6;
  const mismatch = confirm.length > 0 && confirm !== next;
  const ready = current.length > 0 && next.length >= 6 && confirm === next;

  async function onSubmit() {
    if (!ready || busy) return;
    try {
      setBusy(true);
      await changePassword(current, next);
      showAlert('Password changed', 'Your password was changed. Other devices have been signed out.');
      router.back();
    } catch (e) {
      showAlert('Change password', e instanceof Error ? e.message : 'Could not change the password.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <ScrollView
      style={{ backgroundColor: colors.background }}
      contentContainerStyle={styles.scroll}
      keyboardShouldPersistTaps="handled">
      <View style={styles.fields}>
        <TextField
          label="Current password"
          icon="lock"
          value={current}
          onChangeText={setCurrent}
          secureToggle
          autoComplete="current-password"
          returnKeyType="next"
          onSubmitEditing={() => newRef.current?.focus()}
        />
        <TextField
          ref={newRef}
          label="New password"
          icon="lock"
          value={next}
          onChangeText={setNext}
          secureToggle
          autoComplete="new-password"
          placeholder="At least 6 characters"
          error={tooShort ? 'Password must be at least 6 characters.' : null}
          returnKeyType="next"
          onSubmitEditing={() => confirmRef.current?.focus()}
        />
        <TextField
          ref={confirmRef}
          label="Confirm new password"
          icon="lock"
          value={confirm}
          onChangeText={setConfirm}
          secureToggle
          autoComplete="new-password"
          error={mismatch ? 'The passwords do not match.' : null}
          returnKeyType="go"
          onSubmitEditing={() => void onSubmit()}
        />
      </View>
      <AppText variant="caption" color="textSubtle">
        Changing your password signs you out on every other device. This device stays signed in.
      </AppText>
      <Button label="Change password" icon="check" onPress={() => void onSubmit()} loading={busy} disabled={!ready} />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  scroll: { padding: space.lg, gap: space.lg, paddingBottom: space.xxxl },
  fields: { gap: space.md },
});
