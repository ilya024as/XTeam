package com.xgpt.os;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.os.Build;
import android.os.IBinder;
import android.util.Log;

/**
 * Keeps the capsule process important while its loopback runtime is alive.
 *
 * The Python child is a forked process, which Android 12+ tracks as a
 * "phantom process". The moment the app becomes cached (the owner switches to
 * Chrome), ActivityManager kills every phantom of a cached app — the server
 * dies even though no lifecycle callback stopped it. A foreground service is
 * the platform's sanctioned answer: with it the process keeps
 * foreground-service importance while backgrounded, so the child keeps
 * foreground-derived oom importance and is never trimmed as a phantom.
 *
 * The service itself does nothing but exist with a silent, honest Persian
 * notification; the runtime is still owned and supervised by RuntimeInstaller.
 */
public class XgptRuntimeService extends Service {

    private static final String TAG = "XGPT";
    private static final String CHANNEL_ID = "xgpt-runtime";
    private static final int NOTIFICATION_ID = 41813;

    @Override
    public void onCreate() {
        super.onCreate();
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel channel = new NotificationChannel(
                    CHANNEL_ID,
                    "رانتایم XGPT",
                    NotificationManager.IMPORTANCE_LOW);
            channel.setShowBadge(false);
            channel.setSound(null, null);
            NotificationManager manager = getSystemService(NotificationManager.class);
            if (manager != null) {
                manager.createNotificationChannel(channel);
            }
        }
        Intent open = new Intent(this, MainActivity.class);
        open.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            flags |= PendingIntent.FLAG_IMMUTABLE;
        }
        PendingIntent intent = PendingIntent.getActivity(this, 0, open, flags);

        Notification.Builder builder;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            builder = new Notification.Builder(this, CHANNEL_ID);
        } else {
            builder = new Notification.Builder(this);
        }
        Notification notification = builder
                .setContentTitle("XGPT فعال است")
                .setContentText("رانتایم محلی در حال اجراست؛ با رفتن به برنامههای دیگر بسته نمیشود.")
                .setContentIntent(intent)
                .setSmallIcon(android.R.drawable.stat_notify_sync)
                .setOngoing(true)
                .build();
        try {
            startForeground(NOTIFICATION_ID, notification);
        } catch (Exception denied) {
            // Never let the notification bridge break the runtime itself.
            Log.w(TAG, "foreground runtime service: " + denied);
        }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        boolean alwaysOn = getSharedPreferences(RuntimeController.PREFS, MODE_PRIVATE)
                .getBoolean(RuntimeController.PREF_ALWAYS_ON, false);
        if (!alwaysOn) {
            // Default mode: when the system reclaims the process there is no
            // runtime to announce, so the notification must never outlive it.
            return START_NOT_STICKY;
        }
        // Always-on opt-in: the platform recreates this service; re-arm the
        // single application-scoped controller instead of leaving a stale FGS.
        RuntimeController controller = RuntimeController.get(this);
        if (controller.bundled() && controller.isAppOwnedMode()
                && !RuntimeController.STATE_RUNNING.equals(controller.state())) {
            controller.requestBackgroundStart("service-restart");
        }
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        stopForeground(true);
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
