package com.deep.phone;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;

import java.util.Locale;

/**
 * 0.37.0: foreground keep-alive for long phone tasks (up to 2 hours).
 *
 * Holds a PARTIAL_WAKE_LOCK (CPU stays awake) and a high-performance WifiLock (network stays awake) while a task
 * runs, with an ongoing notification showing the remaining time and a Stop action. The screen may turn off
 * during waits; WakeManager wakes it when an action needs it (Swipe/None lock screen) — a secure PIN/pattern
 * lock cannot be automated by Android.
 */
public class DeepKeepAliveService extends Service {
    static final String CH_KEEP = "deep_keepalive";
    static final int NOTIF_ID = 47212;
    static final String EXTRA_LABEL = "label";
    static final String EXTRA_DEADLINE = "deadline_ms";
    static final String ACTION_START = "com.deep.phone.KEEPALIVE_START";
    static final String ACTION_STOP = "com.deep.phone.KEEPALIVE_STOP";
    private static volatile boolean running = false;
    private static volatile long deadlineMs = 0L;
    private static volatile String label = "Deep kaam kar raha hai";
    private PowerManager.WakeLock cpuLock;
    private WifiManager.WifiLock wifiLock;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable ticker = new Runnable() {
        @Override
        public void run() {
            try {
                updateNotification();
            } catch (Throwable ignored) {
            }
            if (running) handler.postDelayed(this, 30000L);
        }
    };

    static boolean isRunning() {
        return running;
    }

    static long remainingMs() {
        long d = deadlineMs;
        return d > 0 ? Math.max(0L, d - System.currentTimeMillis()) : 0L;
    }

    static String fmtRemaining() {
        long s = remainingMs() / 1000L;
        return String.format(Locale.US, "%d:%02d:%02d", s / 3600L, (s % 3600L) / 60L, s % 60L);
    }

    static void start(Context ctx, String lbl, long untilMs) {
        if (ctx == null) return;
        label = lbl == null || lbl.trim().isEmpty() ? "Deep kaam kar raha hai" : lbl.trim();
        deadlineMs = untilMs;
        try {
            Intent i = new Intent(ctx, DeepKeepAliveService.class);
            i.setAction(ACTION_START);
            i.putExtra(EXTRA_LABEL, label);
            i.putExtra(EXTRA_DEADLINE, deadlineMs);
            if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(i);
            else ctx.startService(i);
        } catch (Throwable e) {
            // Background FGS start blocked: AgentRunner still keeps the CPU awake with a direct partial wake lock.
            try {
                WakeManager.acquireCpuFallback(ctx);
            } catch (Throwable ignored) {
            }
        }
    }

    static void stop(Context ctx) {
        running = false;
        if (ctx == null) return;
        try {
            Intent i = new Intent(ctx, DeepKeepAliveService.class);
            i.setAction(ACTION_STOP);
            ctx.startService(i);
        } catch (Throwable ignored) {
            try {
                ctx.stopService(new Intent(ctx, DeepKeepAliveService.class));
            } catch (Throwable ignored2) {
            }
        }
    }

    @Override
    public void onCreate() {
        super.onCreate();
        running = true;
        try {
            NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
            if (nm != null && Build.VERSION.SDK_INT >= 26) {
                NotificationChannel ch = new NotificationChannel(CH_KEEP, "Deep long task",
                        NotificationManager.IMPORTANCE_LOW);
                ch.setDescription("Long phone automation task: remaining time, Stop");
                ch.setShowBadge(false);
                nm.createNotificationChannel(ch);
            }
        } catch (Throwable ignored) {
        }
        try {
            startForeground(NOTIF_ID, buildNotif());
        } catch (Throwable ignored) {
        }
        try {
            PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
            if (pm != null) {
                cpuLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "Deep:keepalive");
                cpuLock.setReferenceCounted(false);
                cpuLock.acquire(2L * 60L * 60L * 1000L + 120000L);
            }
        } catch (Throwable ignored) {
        }
        try {
            WifiManager wm = (WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE);
            if (wm != null) {
                wifiLock = wm.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "Deep:wifi");
                wifiLock.setReferenceCounted(false);
                wifiLock.acquire();
            }
        } catch (Throwable ignored) {
        }
        handler.post(ticker);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && ACTION_STOP.equals(intent.getAction())) {
            stopSelf();
            return START_NOT_STICKY;
        }
        if (intent != null) {
            if (intent.hasExtra(EXTRA_DEADLINE)) deadlineMs = intent.getLongExtra(EXTRA_DEADLINE, deadlineMs);
            String l = intent.getStringExtra(EXTRA_LABEL);
            if (l != null && !l.trim().isEmpty()) label = l.trim();
        }
        running = true;
        try {
            startForeground(NOTIF_ID, buildNotif());
        } catch (Throwable ignored) {
        }
        return START_STICKY;
    }

    private Notification buildNotif() {
        Intent open = new Intent(this, MainActivity.class);
        open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent piOpen = PendingIntent.getActivity(this, 23, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Intent stop = new Intent(this, AgentActionReceiver.class).setAction("com.deep.phone.AGENT_STOP");
        PendingIntent piStop = PendingIntent.getBroadcast(this, 24, stop,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        String left = deadlineMs > 0 ? (" · " + fmtRemaining() + " bacha") : "";
        Notification.Builder b;
        if (Build.VERSION.SDK_INT >= 26) b = new Notification.Builder(this, CH_KEEP);
        else b = new Notification.Builder(this);
        b.setSmallIcon(android.R.drawable.ic_lock_idle_lock)
                .setContentTitle(label + left)
                .setContentText("Screen off par bhi chalega · 2 ghante tak · Stop dabao rukne ke liye")
                .setStyle(new Notification.BigTextStyle().bigText(label + left
                        + "\nCPU + Wi-Fi zinda hain. Screen off ho to agle action par khud wake hoga (Swipe/None lock)."))
                .setContentIntent(piOpen)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setShowWhen(false)
                .setAutoCancel(false)
                .addAction(new Notification.Action.Builder(null, "Stop", piStop).build());
        if (Build.VERSION.SDK_INT < 26) b.setPriority(Notification.PRIORITY_LOW);
        return b.build();
    }

    private void updateNotification() {
        if (!running) return;
        try {
            NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
            if (nm != null) nm.notify(NOTIF_ID, buildNotif());
        } catch (Throwable ignored) {
        }
    }

    @Override
    public void onDestroy() {
        running = false;
        handler.removeCallbacksAndMessages(null);
        try {
            if (cpuLock != null && cpuLock.isHeld()) cpuLock.release();
        } catch (Throwable ignored) {
        }
        try {
            if (wifiLock != null && wifiLock.isHeld()) wifiLock.release();
        } catch (Throwable ignored) {
        }
        try {
            stopForeground(STOP_FOREGROUND_REMOVE);
        } catch (Throwable ignored) {
        }
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
