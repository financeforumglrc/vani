package com.deep.phone;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.util.Base64;
import android.widget.Toast;

import org.json.JSONObject;

/**
 * 0.34.0 Phone Live Watch: streams small JPEG frames of the phone screen to the paired PC while the PC (or the user,
 * via bubble voice / quick panel / Agent tab) asks for it.
 *
 * Idle mode only polls the PC every ~2s for a watch request (tiny JSON, no screen data is sent). When the PC says
 * watch=true the loop captures the screen through AccessibilityService.takeScreenshot (Android 11+, no
 * MediaProjection dialog) and POSTs frames to /api/phone/screen. Frames stay in PC memory only (never saved).
 * Secure windows (banks/passwords) are protected by Android and come back blank/failed; nothing is bypassed.
 */
final class ScreenStreamer {
    private static final long IDLE_POLL_MS = 2000;
    private static final Object LOCK = new Object();
    private static volatile Context appCtx;
    private static Thread thread;
    private static volatile boolean running = false;
    private static volatile boolean streaming = false;
    private static volatile boolean localWant = false;   // user started from the phone (voice / panel / tab)
    private static volatile boolean pcWatch = false;     // PC asked for the stream
    private static volatile boolean localStart = false;  // first frames carry local=true so the PC auto-enables watch
    private static volatile boolean stopPending = false; // local stop: tell the PC before polling again
    private static volatile boolean wake = false;
    private static volatile boolean autoWant = false;    // 0.39.0: task mirror auto-started with an AgentRunner task
    private static volatile boolean autoOwned = false;   // we started the mirror (not the user/PC) → task end stops it
    private static volatile long autoSince = 0L;
    private static PowerManager.WakeLock mirrorLock = null;
    private static volatile int pcInterval = 1000;
    private static volatile int width = 480;
    private static volatile int quality = 50;
    private static volatile long lastOk = 0;
    private static volatile long lastPollOk = 0;
    private static volatile long lastFrameAt = 0;
    private static volatile int frames = 0;
    private static volatile int seq = 0;
    private static volatile int fails = 0;
    private static volatile String lastError = "";

    private ScreenStreamer() {
    }

    static void onServiceReady(Context ctx) {
        if (ctx == null) return;
        appCtx = ctx.getApplicationContext();
        ensureThread();
    }

    static void onServiceLost() {
        running = false;
        pcWatch = false;
        localWant = false;
        localStart = false;
        autoWant = false;
        autoOwned = false;
        autoSince = 0L;
        releaseMirrorLock();
        streaming = false;
        wake = true;
    }

    static boolean isMirroring() {
        return autoWant || autoOwned;
    }

    private static void ensureThread() {
        synchronized (LOCK) {
            running = true;
            if (thread != null && thread.isAlive()) {
                wake = true;
                return;
            }
            thread = new Thread(new Runnable() {
                public void run() {
                    loop();
                }
            }, "deep-screen-stream");
            thread.setDaemon(true);
            thread.start();
        }
    }

    static boolean isStreaming() {
        return streaming;
    }

    static String errorText() {
        return lastError == null ? "" : lastError;
    }

    /** Start streaming from the phone side (bubble voice "phone ki screen dekhta raho", quick panel, Agent tab). */
    static boolean localStart(Context ctx) {
        if (ctx != null) appCtx = ctx.getApplicationContext();
        Context c = appCtx;
        if (c == null) return false;
        DeepAgentService svc = DeepAgentService.get();
        if (svc == null || !svc.screenshotSupported()) {
            lastError = "Accessibility ON + Android 11+ chahiye";
            return false;
        }
        if (AgentApi.baseUrl(c).isEmpty() || AgentApi.token(c).isEmpty()) {
            lastError = "Phone paired nahi hai";
            return false;
        }
        // 0.39.0: user explicitly starts watching → manual watch owns the stream (not task mirror)
        autoWant = false;
        autoOwned = false;
        autoSince = 0L;
        releaseMirrorLock();
        pcWatch = true;
        localWant = true;
        localStart = true;
        stopPending = false;
        fails = 0;
        wake = true;
        ensureThread();
        return true;
    }

    /**
     * 0.39.0: called when an AgentRunner task starts — automatically mirror the phone display to the paired PC's
     * dashboard (Phone tab) and keep the screen awake so the user can see the live work. No-op when already watching
     * from PC/user (existing watch keeps ownership) or when the phone is not paired / screenshot unsupported.
     */
    static void taskStart(Context ctx) {
        if (ctx != null) appCtx = ctx.getApplicationContext();
        Context c = appCtx;
        if (c == null) return;
        if (pcWatch || localWant || autoWant) return;  // already watching — don't steal ownership
        DeepAgentService svc = DeepAgentService.get();
        if (svc == null || !svc.screenshotSupported()) return;
        if (AgentApi.baseUrl(c).isEmpty() || AgentApi.token(c).isEmpty()) return;
        autoWant = true;
        autoOwned = true;
        autoSince = System.currentTimeMillis();
        localStart = true;
        stopPending = false;
        fails = 0;
        wake = true;
        acquireMirrorLock(c);
        ensureThread();
    }

    /** 0.39.0: task finished/stopped — close the auto mirror (unless the user took over manual watch). */
    static void taskEnd(Context ctx) {
        if (!autoOwned) return;
        autoOwned = false;
        autoWant = false;
        autoSince = 0L;
        releaseMirrorLock();
        if (localWant) return;  // user started manual continuous watch meanwhile → keep it
        if (streaming || pcWatch) {
            pcWatch = false;
            localStart = false;
            stopPending = true;
            wake = true;
        } else {
            localStart = false;
            stopPending = false;
        }
    }

    private static void acquireMirrorLock(Context ctx) {
        try {
            if (mirrorLock == null) {
                PowerManager pm = (PowerManager) ctx.getSystemService(Context.POWER_SERVICE);
                if (pm != null) {
                    mirrorLock = pm.newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK
                            | PowerManager.ACQUIRE_CAUSES_WAKEUP, "Deep:mirror");
                    mirrorLock.setReferenceCounted(false);
                }
            }
            if (mirrorLock != null) {
                try {
                    if (mirrorLock.isHeld()) mirrorLock.release();
                } catch (Throwable ignored) {
                }
                mirrorLock.acquire();
            }
        } catch (Throwable ignored) {
        }
    }

    private static void releaseMirrorLock() {
        try {
            if (mirrorLock != null && mirrorLock.isHeld()) mirrorLock.release();
        } catch (Throwable ignored) {
        }
    }

    /** Stop streaming (phone side). The stream thread tells the PC (watch off) before it polls again. */
    static void localStop(Context ctx) {
        if (ctx != null) appCtx = ctx.getApplicationContext();
        localWant = false;
        pcWatch = false;
        autoWant = false;
        autoOwned = false;
        autoSince = 0L;
        releaseMirrorLock();
        localStart = false;
        stopPending = true;
        wake = true;
    }

    static JSONObject status() {
        JSONObject o = new JSONObject();
        try {
            o.put("streaming", streaming);
            o.put("watch", pcWatch || localWant || autoWant);
            o.put("local", localWant);
            o.put("mirror", autoOwned);
            o.put("mirror_since", autoSince);
            o.put("frames", frames);
            o.put("seq", seq);
            o.put("interval_ms", pcInterval);
            o.put("width", width);
            o.put("quality", quality);
            o.put("last_ok", lastOk);
            o.put("last_poll_ok", lastPollOk);
            o.put("last_frame_at", lastFrameAt);
            o.put("error", lastError == null ? "" : lastError);
            DeepAgentService svc = DeepAgentService.get();
            o.put("supported", svc != null && svc.screenshotSupported());
        } catch (Throwable ignored) {
        }
        return o;
    }

    private static void loop() {
        try {
            while (running) {
                Context ctx = appCtx;
                if (ctx == null) {
                    pause(400);
                    continue;
                }
                if (stopPending) {
                    stopPending = false;
                    stopStreaming(ctx, true);
                }
                if (pcWatch || localWant || autoWant) {
                    runOneFrame(ctx);
                    continue;
                }
                if (streaming) stopStreaming(ctx, false);
                idlePoll(ctx);
                if (pcWatch || localWant || autoWant || stopPending || !running) continue;
                pause(IDLE_POLL_MS);
            }
        } catch (Throwable ignored) {
        } finally {
            streaming = false;
            synchronized (LOCK) {
                if (Thread.currentThread() == thread) thread = null;
            }
        }
    }

    private static void runOneFrame(Context ctx) {
        if (!streaming) {
            streaming = true;
            frames = 0;
            seq = 0;
            fails = 0;
            lastError = "";
            lastFrameAt = 0;
            try {
                toast("📺 Phone screen PC par live ja rahi hai");
            } catch (Throwable ignored) {
            }
        }
        long t0 = SystemClock.elapsedRealtime();
        DeepAgentService svc = DeepAgentService.get();
        byte[] jpg = null;
        if (svc != null && svc.screenshotSupported()) {
            try {
                jpg = svc.screenshotJpeg(width, quality);
            } catch (Throwable ignored) {
            }
        }
        if (jpg != null && jpg.length > 200) {
            frames++;
            seq++;
            lastFrameAt = System.currentTimeMillis();
            JSONObject body = new JSONObject();
            try {
                body.put("jpeg_b64", Base64.encodeToString(jpg, Base64.NO_WRAP));
                body.put("seq", seq);
                body.put("ts", lastFrameAt);
                body.put("frames", frames);
                if (localStart) body.put("local", true);
                if (autoOwned) body.put("mirror", true);
            } catch (Throwable ignored) {
            }
            JSONObject res = AgentApi.post(ctx, "/api/phone/screen", body, 8000);
            boolean ok = res.optBoolean("ok", false);
            if (ok) {
                fails = 0;
                lastError = "";
                lastOk = System.currentTimeMillis();
                try {
                    if (res.has("interval_ms")) pcInterval = Math.max(350, Math.min(4000, res.optInt("interval_ms", pcInterval)));
                    if (res.has("width")) width = Math.max(240, Math.min(900, res.optInt("width", width)));
                    if (res.has("quality")) quality = Math.max(30, Math.min(80, res.optInt("quality", quality)));
                } catch (Throwable ignored) {
                }
                boolean w = res.optBoolean("watch", true);
                localStart = false;
                String src = res.optString("source", "");
                if (autoOwned && !src.isEmpty() && !"phone_task".equals(src) && !"phone".equals(src)) {
                    // 0.39.0: user/PC took over the watch (dashboard start) → task mirror releases ownership + screen lock
                    autoOwned = false;
                    autoWant = false;
                    autoSince = 0L;
                    releaseMirrorLock();
                }
                if (!w) {
                    autoOwned = false;
                    autoWant = false;
                    autoSince = 0L;
                    releaseMirrorLock();
                    localWant = false;
                    pcWatch = false;
                    stopStreaming(ctx, false);
                    return;
                }
                localWant = false;
                pcWatch = true;
            } else {
                fails++;
                lastError = res.optString("error", "send failed");
                int http = res.optInt("http", 0);
                if (http == 401 || http == 403) {
                    pcWatch = false;
                    localWant = false;
                    localStart = false;
                    autoWant = false;
                    autoOwned = false;
                    releaseMirrorLock();
                    stopStreaming(ctx, false);
                    return;
                }
                if (fails >= 4) {
                    pcWatch = false;
                    localWant = false;
                    localStart = false;
                    autoWant = false;
                    autoOwned = false;
                    releaseMirrorLock();
                    stopStreaming(ctx, false);
                    return;
                }
                pause(600);
                return;
            }
        } else {
            fails++;
            lastError = svc == null ? "Accessibility service off"
                    : (!svc.screenshotSupported() ? "Android 11+ chahiye" : "Screenshot fail");
            if (fails >= 3) {
                fails = 0;
                postState(ctx, true, lastError, false);
            }
            pause(450);
            return;
        }
        long elapsed = SystemClock.elapsedRealtime() - t0;
        long wait = Math.max(150, pcInterval - elapsed);
        pause(wait);
    }

    private static void stopStreaming(Context ctx, boolean notifyStop) {
        boolean was = streaming;
        streaming = false;
        if (was) {
            try {
                toast("⏹ Phone screen stream band");
            } catch (Throwable ignored) {
            }
        }
        if (was || notifyStop) postState(ctx, false, "", notifyStop);
    }

    private static void idlePoll(Context ctx) {
        if (!running || pcWatch || localWant || autoWant || stopPending) return;
        if (AgentApi.baseUrl(ctx).isEmpty() || AgentApi.token(ctx).isEmpty()) return;
        try {
            PowerManager pm = (PowerManager) ctx.getSystemService(Context.POWER_SERVICE);
            if (pm != null && !pm.isInteractive()) return;  // screen off: don't waste battery
        } catch (Throwable ignored) {
        }
        JSONObject poll = new JSONObject();
        try {  // 0.34.3: tell the PC our app version so it can push a newer APK through this poll response
            poll.put("device", (android.os.Build.MANUFACTURER + " " + android.os.Build.MODEL).trim());
            poll.put("app_version", SelfUpdater.installedName(ctx));
            poll.put("app_code", SelfUpdater.installedCode(ctx));
        } catch (Throwable ignored) {
        }
        JSONObject res = AgentApi.post(ctx, "/api/phone/screen/poll", poll, 5000);
        if (res.optBoolean("ok", false)) {
            lastPollOk = System.currentTimeMillis();
            JSONObject upd = res.optJSONObject("update");
            if (upd != null) {
                try {
                    SelfUpdater.onUpdateInfo(ctx, upd, true);
                } catch (Throwable ignored) {
                }
            }
            try {
                if (res.has("interval_ms")) pcInterval = Math.max(350, Math.min(4000, res.optInt("interval_ms", pcInterval)));
                if (res.has("width")) width = Math.max(240, Math.min(900, res.optInt("width", width)));
                if (res.has("quality")) quality = Math.max(30, Math.min(80, res.optInt("quality", quality)));
            } catch (Throwable ignored) {
            }
            if (res.optBoolean("watch", false)) {
                pcWatch = true;
                wake = true;
            }
        }
    }

    private static void postState(Context ctx, boolean on, String err, boolean stop) {
        if (ctx == null) return;
        try {
            JSONObject b = new JSONObject();
            b.put("streaming", on);
            if (stop) b.put("stop", true);
            b.put("device", (android.os.Build.MANUFACTURER + " " + android.os.Build.MODEL).trim());
            if (err != null && !err.isEmpty()) b.put("error", err);
            AgentApi.post(ctx, "/api/phone/screen/state", b, 6000);
        } catch (Throwable ignored) {
        }
    }

    private static void pause(long ms) {
        long end = SystemClock.elapsedRealtime() + Math.max(0, ms);
        while (running && SystemClock.elapsedRealtime() < end && !wake) {
            long left = end - SystemClock.elapsedRealtime();
            try {
                Thread.sleep(Math.min(120, Math.max(10, left)));
            } catch (InterruptedException ignored) {
            }
        }
        wake = false;
    }

    private static void toast(final String msg) {
        final Context c = appCtx;
        if (c == null) return;
        try {
            new Handler(Looper.getMainLooper()).post(new Runnable() {
                public void run() {
                    try {
                        Toast.makeText(c, msg, Toast.LENGTH_SHORT).show();
                    } catch (Throwable ignored) {
                    }
                }
            });
        } catch (Throwable ignored) {
        }
    }
}
