package com.xgpt.os;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.util.Log;

import org.json.JSONObject;

/**
 * Stores the documented Termux RUN_COMMAND result bundle for the dashboard's
 * in-app Linux setup status.
 *
 * The capsule deliberately holds no storage permission, so this PendingIntent
 * channel is the only honest way to read the setup transcript back into the
 * app: Termux owns the shared log and sends stdout, stderr and the exit code
 * here after each fixed recipe finishes. This receiver never starts a command
 * and never trusts page input; it only serialises what Termux reports into the
 * capsule's private preferences, where the WebView bridge can read it.
 */
public class SetupResultReceiver extends BroadcastReceiver {

    private static final String TAG = "XGPT";

    @Override
    public void onReceive(Context context, Intent intent) {
        String kind = intent.getStringExtra("kind");
        if (kind == null) {
            kind = "provision";
        }
        try {
            JSONObject json = new JSONObject();
            json.put("kind", kind);
            json.put("at", System.currentTimeMillis());
            Bundle result = intent.getBundleExtra("result");
            if (result == null) {
                json.put("state", "error");
                json.put("errmsg", "Termux returned no result bundle");
            } else {
                json.put("state", "done");
                json.put("exit", result.getInt("exitCode", -1));
                json.put("stdout", result.getString("stdout", ""));
                json.put("stderr", result.getString("stderr", ""));
                // Original lengths expose Termux-side truncation honestly.
                json.put("out_len",
                        result.getString("stdout_original_length", "0"));
                json.put("err_len",
                        result.getString("stderr_original_length", "0"));
                json.put("err", result.getInt("err", 0));
                json.put("errmsg", result.getString("errmsg", ""));
            }
            String key = "status".equals(kind) ? "setup_log" : "setup_result";
            context.getSharedPreferences("xgpt-capsule", Context.MODE_PRIVATE)
                    .edit()
                    .putString(key, json.toString())
                    .apply();
            Log.i(TAG, "setup result stored kind=" + kind
                    + " exit=" + json.optInt("exit", -1));
        } catch (Exception error) {
            Log.e(TAG, "setup result store failed: " + error);
        }
    }
}
