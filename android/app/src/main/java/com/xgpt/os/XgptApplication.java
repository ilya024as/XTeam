package com.xgpt.os;

import android.app.Application;

/**
 * XGPT application root.
 *
 * <p>The runtime lifetime belongs to the application process, not to the
 * WebView activity. Keeping the controller here means a configuration change
 * or a destroyed activity can never orphan or duplicate the loopback server.
 */
public class XgptApplication extends Application {

    @Override
    public void onCreate() {
        super.onCreate();
        // Eagerly construct the single controller so every entry point
        // (Activity, foreground service, boot receiver) shares one owner.
        RuntimeController.get(this);
    }
}
