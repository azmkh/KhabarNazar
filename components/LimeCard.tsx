import { useState } from 'react';
import { StyleSheet, View } from 'react-native';

import { AppText, AuthImage, Button, Card, useAppTheme } from '@/components/ui';
import { radius, space } from '@/constants/theme';
import { showAlert } from '@/lib/alert';
import { useSubmissions } from '@/lib/SubmissionsContext';
import type { Submission } from '@/types/submission';

/**
 * LIME for an image check: a second, independent explanation of the image-authenticity answer
 * (Grad-CAM looks inside the network; LIME hides parts of the picture and watches the answer change).
 * It is made only when asked, because it takes about half a minute, and is stored afterwards.
 */
export function LimeCard({ row }: { row: Submission }) {
  const { colors } = useAppTheme();
  const { explainWithLime } = useSubmissions();
  const [busy, setBusy] = useState(false);

  if (!row.limeStatus || row.limeStatus === 'not_run') return null;

  async function run() {
    if (busy) return;
    setBusy(true);
    try {
      await explainWithLime(row.id);
    } catch (error) {
      showAlert('LIME', error instanceof Error ? error.message : 'Could not explain this image.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Which regions mattered (LIME)">
      {row.limeStatus === 'completed' && row.limePath ? (
        <View style={[styles.imageFrame, { backgroundColor: colors.surfaceMuted }]}>
          <AuthImage uri={row.limePath} style={styles.image} resizeMode="contain" />
        </View>
      ) : null}
      {row.limeSummary ? (
        <AppText variant="caption" color={row.limeStatus === 'completed' ? 'textMuted' : 'uncertain'} style={styles.text}>
          {row.limeSummary}
        </AppText>
      ) : null}
      {row.limeStatus === 'available' ? (
        <>
          <AppText variant="caption" color="textMuted" style={styles.text}>
            LIME hides parts of the analysed centre many times and outlines the regions that most
            supported the image-authenticity answer. Compare it with the heatmap above: where both
            agree, the explanation is more trustworthy. It takes about half a minute.
          </AppText>
          <Button
            label={busy ? 'Working it out…' : 'Show LIME regions'}
            icon="scan-search"
            variant="secondary"
            size="sm"
            loading={busy}
            onPress={() => void run()}
            style={styles.button}
          />
        </>
      ) : null}
      {row.limeStatus === 'unavailable' ? (
        <AppText variant="caption" color="textMuted" style={styles.text}>
          LIME is not available on this server.
        </AppText>
      ) : null}
    </Card>
  );
}

const styles = StyleSheet.create({
  imageFrame: { borderRadius: radius.md, overflow: 'hidden', height: 240 },
  image: { width: '100%', height: '100%' },
  text: { marginTop: space.sm },
  button: { marginTop: space.md, alignSelf: 'flex-start' },
});
