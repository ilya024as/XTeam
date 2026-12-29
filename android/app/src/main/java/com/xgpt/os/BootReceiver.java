package com.xgpt.os;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.util.Log;

/**
 * Re-arms the app-owned runtime after reboot / app update, but ONLY when the
 * owner explicitly enabled always-on mode and the app is not configured for an
 * external (Termux) runtime. Default installs never start themselves at boot.
 */
public class BootReceiver extends BroadcastReceiver {

    private static final String TAG = "XGPT";

    @Override
    public void onReceive(Context context, Intent intent) {
        String action = intent == null ? null : intent.getAction();
        if (!Intent.ACTION_BOOT_COMPLETED.equals(action)
                && !Intent.ACTION_MY_PACKAGE_REPLACED.equals(action)) {
            return;
        }
        try {
            RuntimeController controller = RuntimeController.get(context);
            if (!controller.alwaysOn() || !controller.bundled() || !controller.isAppOwnedMode()) {
                return;
            }
            controller.requestBackgroundStart("boot");
        } catch (Exception error) {
            Log.w(TAG, "boot runtime start skipped: " + error);
        }
    }
}
