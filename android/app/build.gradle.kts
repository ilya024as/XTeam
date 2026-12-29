plugins {
    id("com.android.application")
}

android {
    namespace = "com.xgpt.os"
    compileSdk = 34

    // One product version: read from the runtime's own module so the APK can
    // never advertise a version the Core does not report. The stale 0.3.4/104
    // pair here drifted from a 0.3.1 runtime and made verify_apk.sh fail.
    val productVersion: String = run {
        val initPy = file("../../Core/xgpt_os/__init__.py")
        val found = if (initPy.exists()) {
            Regex("__version__\\s*=\\s*\"([^\"]+)\"").find(initPy.readText())?.groupValues?.get(1)
        } else {
            null
        }
        found ?: "0.0.0"
    }

    defaultConfig {
        applicationId = "com.xgpt.os"
        minSdk = 24
        targetSdk = 34
        // Monotonic install counter. It must stay greater than the highest
        // versionCode ever installed on the owner's device (106 observed), or
        // `pm install -r` refuses the upgrade.
        versionCode = 108
        versionName = productVersion
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            // Release signing is intentionally left to the project owner;
            // only the local debug key is produced by the Termux pipeline.
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_1_8
        targetCompatibility = JavaVersion.VERSION_1_8
    }
}
