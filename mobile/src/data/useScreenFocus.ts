import { useIsFocused } from "expo-router";
import { type EffectCallback, useEffect } from "react";

/**
 * Run `effect` while the screen is in view: when it opens and each time it comes
 * back, cleaning up when it leaves. Pass a stable effect (useCallback).
 *
 * This replaces expo-router's useFocusEffect, which waits for a focus event that
 * never comes when signing in swaps the signed-out screens for the signed-in
 * ones, so the home screen stayed on its spinner until the app was restarted.
 */
export function useScreenFocus(effect: EffectCallback): void {
  const focused = useIsFocused();
  useEffect(() => (focused ? effect() : undefined), [focused, effect]);
}
