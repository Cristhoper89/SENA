import { Image } from 'expo-image';
import { StyleSheet } from 'react-native';
import { BRAND_LOGO } from '@/constants/brand';

import { ThemedView } from './themed-view';

export function WebBadge() {
  return (
    <ThemedView style={styles.container}>
      <Image
        source={BRAND_LOGO}
        style={styles.logo}
        contentFit="contain"
        accessibilityLabel="Logo de ServicioContigo"
      />
    </ThemedView>
  );
}

const styles = StyleSheet.create({
  container: {
    alignItems: 'center',
  },
  logo: {
    width: 160,
    height: 68,
  },
});
