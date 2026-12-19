import * as Notifications from "expo-notifications";
import { useRouter } from "expo-router";
import { useEffect } from "react";

import { markNotificationRead } from "../api/notifications";
import { pushConfigured, takeLaunchResponse } from "./push";
import { notificationIdOf, targetFor } from "./targets";

/** Pushes already opened in this app run, so none opens twice. */
const handled = new Set<string>();

/**
 * Opens the screen a tapped push points to, from the ids in its data only,
 * and marks its notification read. Covers a recent tap that launched the app
 * and taps while it runs. Mounted only while signed in.
 */
export function usePushResponses(): void {
  const router = useRouter();

  useEffect(() => {
    if (!pushConfigured()) return;

    function open(response: Notifications.NotificationResponse) {
      if (response.actionIdentifier !== Notifications.DEFAULT_ACTION_IDENTIFIER) return;
      const key = response.notification.request.identifier;
      if (handled.has(key)) return;
      handled.add(key);
      Notifications.clearLastNotificationResponse();
      const data: unknown = response.notification.request.content.data;
      const notificationId = notificationIdOf(data);
      if (notificationId) void markNotificationRead(notificationId).catch(() => undefined);
      router.push(targetFor(typeof data === "object" && data !== null ? data : null));
    }

    // Only a recent tap counts; one from while nobody was signed in is gone.
    const last = takeLaunchResponse();
    if (last) open(last);
    const subscription = Notifications.addNotificationResponseReceivedListener(open);
    return () => subscription.remove();
  }, [router]);
}
