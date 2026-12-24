package com.deep.phone;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** 0.45.0 (APK 0.34.0): re-schedule periodic background file sync after reboot or app update. */
public class DeepBootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        try {
            if (context != null) DeepFileJob.schedule(context.getApplicationContext());
        } catch (Throwable ignored) {
        }
    }
}
