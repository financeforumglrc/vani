package com.deep.phone;

import android.app.KeyguardManager;
import android.content.Context;
import android.content.Intent;
import android.os.PowerManager;

/**
 * 0.37.0: screen-off tolerant helpers for long phone tasks.
 *
 * - ensureScreenOn(): wakes the display (ACQUIRE_CAUSES_WAKEUP) and launches WakeActivity to dismiss a
 *   non-secure (Swipe/None) keyguard. A secure PIN/pattern lock cannot be dismissed by Android automation;
 *   callers get false and report exactly that.
 * - holdScreen()/releaseScreenHold(): while an active local loop (reels, game macro) runs, keep the screen
 *   interactive so taps/swipes keep landing even if the display timed out.
 * - acquireCpuFallback(): PARTIAL_WAKE_LOCK fallback if the foreground keep-alive service cannot start.
 */
final class WakeManager {
    private static final Object LOCK = new Object();
    private static PowerManager.WakeLock screenLock;
    private static PowerManager.WakeLock screenHold;
    private static PowerManager.WakeLock cpuFallback;

    private WakeManager() {
    }

    static boolean isInteractive(Context ctx) {
        try {
            PowerManager pm = (PowerManager) ctx.getSystemService(Context.POWER_SERVICE);
            if (pm == null) return true;
            if (!pm.isInteractive()) return false;
            KeyguardManager km = (KeyguardManager) ctx.getSystemService(Context.KEYGUARD_SERVICE);
            return km == null || !km.isKeyguardLocked();
        } catch (Throwable e) {
            return false;
        }
    }

    static boolean ensureScreenOn(Context ctx, long waitMs) {
        if (ctx == null) return false;
        try {
            if (isInteractive(ctx)) return true;
            PowerManager pm = (PowerManager) ctx.getSystemService(Context.POWER_SERVICE);
            KeyguardManager km = (KeyguardManager) ctx.getSystemService(Context.KEYGUARD_SERVICE);
            if (pm != null) {
                synchronized (LOCK) {
                    if (screenLock == null) {
                        screenLock = pm.newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK
                                | PowerManager.ACQUIRE_CAUSES_WAKEUP | PowerManager.ON_AFTER_RELEASE, "Deep:screen");
                        screenLock.setReferenceCounted(false);
                    }
                    screenLock.acquire(25000L);
                }
            }
            boolean locked = false;
            try {
                locked = km != null && km.isKeyguardLocked();
            } catch (Throwable ignored) {
            }
            if (locked) {
                try {
                    Intent i = new Intent(ctx, WakeActivity.class);
                    i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_ANIMATION
                            | Intent.FLAG_ACTIVITY_EXCLUDE_FROM_RECENTS);
                    ctx.startActivity(i);
                } catch (Throwable ignored) {
                }
            }
            long end = System.currentTimeMillis() + Math.max(600L, Math.min(waitMs, 5000L));
            while (System.currentTimeMillis() < end) {
                if (isInteractive(ctx)) return true;
                try {
                    Thread.sleep(200L);
                } catch (InterruptedException ie) {
                    Thread.currentThread().interrupt();
                    return false;
                }
            }
            return isInteractive(ctx);
        } catch (Throwable e) {
            return false;
        }
    }

    static void holdScreen(Context ctx, long durationMs) {
        if (ctx == null) return;
        try {
            PowerManager pm = (PowerManager) ctx.getSystemService(Context.POWER_SERVICE);
            if (pm == null) return;
            long ms = Math.max(5000L, Math.min(durationMs, 2L * 60L * 60L * 1000L + 60000L));
            synchronized (LOCK) {
                if (screenHold == null) {
                    screenHold = pm.newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK
                            | PowerManager.ACQUIRE_CAUSES_WAKEUP, "Deep:screenhold");
                    screenHold.setReferenceCounted(false);
                }
                try {
                    if (screenHold.isHeld()) screenHold.release();
                } catch (Throwable ignored) {
                }
                screenHold.acquire(ms);
            }
        } catch (Throwable ignored) {
        }
    }

    static void releaseScreenHold() {
        try {
            synchronized (LOCK) {
                if (screenHold != null && screenHold.isHeld()) screenHold.release();
            }
        } catch (Throwable ignored) {
        }
    }

    static void acquireCpuFallback(Context ctx) {
        if (ctx == null) return;
        try {
            PowerManager pm = (PowerManager) ctx.getSystemService(Context.POWER_SERVICE);
            if (pm == null) return;
            synchronized (LOCK) {
                if (cpuFallback == null) {
                    cpuFallback = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "Deep:cpu");
                    cpuFallback.setReferenceCounted(false);
                }
                cpuFallback.acquire(2L * 60L * 60L * 1000L + 120000L);
            }
        } catch (Throwable ignored) {
        }
    }
}
