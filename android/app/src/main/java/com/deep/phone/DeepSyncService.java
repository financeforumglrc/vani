package com.deep.phone;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;
import android.os.IBinder;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * 0.46.0: optional 24x7 foreground sync (Tier-1 phone reliability).
 * JobScheduler (15 min, Doze/OEM-limited) stays the battery-friendly default; when the user turns
 * "24x7 Sync" ON in Files → this service keeps a low-importance persistent notification and pulls new
 * files every ~40 s even while Deep Phone is swiped away / screen is off (subject to OEM battery settings).
 */
public class DeepSyncService extends Service {
    static final String TAG = "DeepSyncService";
    static final String CH = "deep_sync";
    static final int NID = 9103;
    static final String ACTION_STOP = "com.deep.phone.action.STOP_FG_SYNC";
    private static volatile boolean running = false;
    private volatile boolean stop = false;
    private Thread worker;

    static boolean isRunning() {
        return running;
    }

    static void start(Context ctx) {
        if (ctx == null) return;
        try {
            Context app = ctx.getApplicationContext();
            Intent i = new Intent(app, DeepSyncService.class);
            if (Build.VERSION.SDK_INT >= 26) app.startForegroundService(i);
            else app.startService(i);
        } catch (Throwable e) {
            Log.w(TAG, "start failed: " + e.getMessage());
        }
    }

    static void stop(Context ctx) {
        if (ctx == null) return;
        try {
            ctx.getApplicationContext().stopService(new Intent(ctx.getApplicationContext(), DeepSyncService.class));
        } catch (Throwable ignored) {
        }
    }

    private SharedPreferences appPrefs() {
        return getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
    }

    private boolean paired() {
        SharedPreferences sp = appPrefs();
        return !sp.getString(MainActivity.K_BASE, "").isEmpty() && !sp.getString(MainActivity.K_TOKEN, "").isEmpty();
    }

    private void ensureChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null) {
                NotificationChannel ch = new NotificationChannel(CH, "Deep 24x7 sync", NotificationManager.IMPORTANCE_LOW);
                ch.setDescription("Persistent sync indicator (optional; JobScheduler works without it)");
                ch.setShowBadge(false);
                nm.createNotificationChannel(ch);
            }
        }
    }

    private Notification buildNotification() {
        Intent open = new Intent(this, MainActivity.class);
        open.putExtra("open_files", true);
        open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent pi = PendingIntent.getActivity(this, 9101, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Intent stopI = new Intent(this, DeepSyncService.class).setAction(ACTION_STOP);
        PendingIntent stopPi = PendingIntent.getService(this, 9105, stopI,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification.Builder b;
        if (Build.VERSION.SDK_INT >= 26) b = new Notification.Builder(this, CH);
        else b = new Notification.Builder(this);
        b.setSmallIcon(android.R.drawable.stat_notify_sync)
                .setContentTitle("Deep 24×7 sync is ON")
                .setContentText("Nayi files phone par auto-save hoti rahengi")
                .setOngoing(true).setShowWhen(false).setOnlyAlertOnce(true)
                .setContentIntent(pi)
                .addAction(new Notification.Action.Builder(android.R.drawable.ic_menu_close_clear_cancel, "Off", stopPi).build());
        if (Build.VERSION.SDK_INT < 26) b.setPriority(Notification.PRIORITY_LOW);
        return b.build();
    }

    @Override
    public void onCreate() {
        super.onCreate();
        running = true;
        ensureChannel();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && ACTION_STOP.equals(intent.getAction())) {
            DeepFileSync.setFgSync(getApplicationContext(), false);
            try {
                DeepSyncService.this.stopForeground(true);
            } catch (Throwable ignored) {
            }
            stopSelf();
            return START_NOT_STICKY;
        }
        try {
            startForeground(NID, buildNotification());
        } catch (Throwable e) {
            Log.w(TAG, "startForeground failed: " + e.getMessage());
            stopSelf();
            return START_NOT_STICKY;
        }
        if (!DeepFileSync.fgSync(getApplicationContext()) || !paired()) {
            stopSelf();
            return START_NOT_STICKY;
        }
        if (worker == null || !worker.isAlive()) {
            stop = false;
            worker = new Thread(new Runnable() {
                @Override
                public void run() {
                    while (!stop) {
                        try {
                            Context app = getApplicationContext();
                            if (!DeepFileSync.fgSync(app)) break;
                            SharedPreferences sp = appPrefs();
                            String base = sp.getString(MainActivity.K_BASE, "");
                            String token = sp.getString(MainActivity.K_TOKEN, "");
                            if (base.isEmpty() || token.isEmpty()) break;
                            JSONObject res = DeepFileSync.doSync(app, base, token, false);
                            JSONArray saved = res.optJSONArray("saved");
                            if (saved != null && saved.length() > 0) {
                                DeepFileSync.postSavedNotification(app, saved);
                            }
                            if (saved == null || saved.length() == 0) {
                                JSONArray failed = res.optJSONArray("failed");
                                if (failed != null && failed.length() > 0) {
                                    Log.w(TAG, "fg sync failed=" + failed.length() + " first=" + failed.optJSONObject(0));
                                }
                            }
                        } catch (Throwable e) {
                            Log.w(TAG, "fg sync loop error: " + e.getMessage());
                        }
                        long end = System.currentTimeMillis() + 40000L;
                        while (!stop && System.currentTimeMillis() < end) {
                            try {
                                Thread.sleep(Math.min(1000L, Math.max(1L, end - System.currentTimeMillis())));
                            } catch (InterruptedException ie) {
                                break;
                            }
                        }
                    }
                }
            }, "deep-fg-sync");
            worker.setDaemon(true);
            worker.start();
        }
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        stop = true;
        if (worker != null) worker.interrupt();
        running = false;
        try {
            stopForeground(true);
        } catch (Throwable ignored) {
        }
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
