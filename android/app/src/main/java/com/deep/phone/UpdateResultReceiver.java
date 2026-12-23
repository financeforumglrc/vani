package com.deep.phone;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Receives PackageInstaller session status for the 0.34.3 self-updater. */
public class UpdateResultReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        if (context == null || intent == null) return;
        SelfUpdater.onInstallResult(context, intent);
    }
}
