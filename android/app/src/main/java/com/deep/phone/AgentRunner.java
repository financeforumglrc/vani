package com.deep.phone;

import android.app.KeyguardManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioTrack;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.speech.tts.TextToSpeech;
import android.speech.tts.Voice;
import android.util.Base64;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.text.SimpleDateFormat;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Date;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.regex.Pattern;

/**
 * 0.26.0 Deep Agent runner: the observe → plan (Deep PC brain) → act loop on the phone.
 *
 * Threads: every task runs on its own worker thread; the AccessibilityService executes gestures/text/search.
 * Guardrails are enforced here as well as on the PC brain: banking / UPI / password-manager packages are
 * hard-blocked, password fields are never typed into, and sensitive actions wait for user confirmation
 * ("haan" / confirm button / the same voice command repeated twice).
 */
final class AgentRunner {
    static final String TAG = "DeepAgent";
    static final String CH_AGENT = "deep_agent";
    static final int NOTIF_ID = 47211;
    // 0.37.1: no step-count cap and no time limit — run until the task is complete or the user presses Stop.
    static final String PREFS_BUBBLE = "agent_bubble_on";

    private static final Object LOCK = new Object();
    private static final ArrayDeque<String> LOG = new ArrayDeque<>();
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final SimpleDateFormat HMS = new SimpleDateFormat("HH:mm:ss", Locale.US);
    private static final ExecutorService STATUS_POOL = Executors.newSingleThreadExecutor();
    private static final Map<String, String> BLOCKED = new HashMap<>();
    private static final String PREFS_HISTORY = "agent_history";
    private static final java.util.ArrayList<JSONObject> HISTORY = new java.util.ArrayList<>();
    private static volatile boolean historyLoaded = false;

    static {
        BLOCKED.put("net.one97.paytm", "Paytm");
        BLOCKED.put("com.phonepe.app", "PhonePe");
        BLOCKED.put("com.google.android.apps.nbu.paisa.user", "Google Pay");
        BLOCKED.put("in.org.npci.upi", "BHIM UPI");
        BLOCKED.put("com.sbi.lotusintouch", "SBI YONO");
        BLOCKED.put("com.sbi.yono", "SBI YONO");
        BLOCKED.put("com.snapwork.hdfc", "HDFC Bank");
        BLOCKED.put("com.csam.icici.bank.imobile", "ICICI iMobile");
        BLOCKED.put("com.axis.mobile", "Axis Bank");
        BLOCKED.put("com.kotak.mob", "Kotak Bank");
        BLOCKED.put("com.onepassword.android", "1Password");
        BLOCKED.put("com.lastpass.ilock", "LastPass");
        BLOCKED.put("com.x8bit.bitwarden", "Bitwarden");
        BLOCKED.put("com.keepersecurity.passwordmanager", "Keeper");
        BLOCKED.put("com.dashlane", "Dashlane");
        BLOCKED.put("com.google.android.apps.authenticator2", "Authenticator");
        BLOCKED.put("com.microsoft.authenticator", "Authenticator");
        BLOCKED.put("com.authy.authy", "Authy");
    }

    private static volatile Context appCtx;
    private static volatile String state = "idle";     // idle|thinking|acting|confirm|done|error|stopped
    private static volatile String goal = "";
    private static volatile String session = "";
    private static volatile String lastSay = "";
    private static volatile String planner = "";
    private static volatile int steps = 0;
    private static volatile boolean running = false;
    private static volatile boolean stopRequested = false;
    private static volatile int runGen = 0;
    private static volatile Pending pending = null;
    private static volatile boolean heartbeatStarted = false;
    private static volatile boolean channelReady = false;
    private static TextToSpeech tts = null;
    private static volatile boolean ttsReady = false;
    private static volatile boolean quietGoal = false;   // 0.34.2: "badbada mat" -> no routine speech for this task
    // 0.35.0: phone voice = Deep's natural Gemini voice from the paired PC (/api/phone/tts), local TTS fallback
    private static final Object TTS_LOCK = new Object();
    private static volatile int speechSeq = 0;
    private static volatile long pcTtsBackoffUntil = 0L;
    private static volatile String pendingLocalText = null;
    private static final Pattern QUIET_RE = Pattern.compile(
            "\\b(?:badbada\\w*|bakwas|bakwaas|chup|shant|quiet|mat\\s+bol|bolna\\s+mat|no\\s+talk|don'?t\\s+talk|stop\\s+talking)\\b",
            Pattern.CASE_INSENSITIVE);

    private AgentRunner() {
    }

    private static final class Pending {
        final int gen;
        final String goalAtConfirm;
        final String confirmText;
        final JSONArray actions;
        final int step;
        final boolean done;

        Pending(int gen, String goalAtConfirm, String confirmText, JSONArray actions, int step, boolean done) {
            this.gen = gen;
            this.goalAtConfirm = goalAtConfirm;
            this.confirmText = confirmText;
            this.actions = actions;
            this.step = step;
            this.done = done;
        }
    }

    // ------------------------------------------------------------------ small helpers
    static String ok(String msg) {
        try {
            return new JSONObject().put("ok", true).put("msg", msg == null ? "" : msg).toString();
        } catch (Exception e) {
            return "{\"ok\":true}";
        }
    }

    static String err(String msg) {
        try {
            return new JSONObject().put("ok", false).put("msg", msg == null ? "" : msg).toString();
        } catch (Exception e) {
            return "{\"ok\":false}";
        }
    }

    static void init(Context ctx) {
        if (ctx == null) return;
        appCtx = ctx.getApplicationContext();
        if (!historyLoaded) {
            historyLoaded = true;
            loadHistory(appCtx);
        }
        if (!channelReady) {
            try {
                if (Build.VERSION.SDK_INT >= 26) {
                    NotificationManager nm = (NotificationManager) appCtx.getSystemService(Context.NOTIFICATION_SERVICE);
                    if (nm != null) {
                        NotificationChannel ch = new NotificationChannel(CH_AGENT, "Deep Agent", NotificationManager.IMPORTANCE_LOW);
                        ch.setDescription("Deep phone agent status, confirmations and Stop");
                        ch.setShowBadge(false);
                        nm.createNotificationChannel(ch);
                    }
                }
            } catch (Throwable ignored) {
            }
            channelReady = true;
        }
    }

    static void log(String line) {
        if (line == null) return;
        final String text = line.length() > 220 ? line.substring(0, 220) : line;
        Log.i(TAG, text);
        synchronized (LOCK) {
            LOG.addLast(HMS.format(new Date()) + "  " + text);
            while (LOG.size() > 40) LOG.removeFirst();
        }
        AgentOverlay.refresh();
    }

    private static JSONArray logsJson() {
        JSONArray arr = new JSONArray();
        List<String> copy;
        synchronized (LOCK) {
            copy = new ArrayList<>(LOG);
        }
        int from = Math.max(0, copy.size() - 16);
        for (int i = from; i < copy.size(); i++) {
            try {
                String s = copy.get(i);
                int cut = s.indexOf("  ");
                arr.put(new JSONObject().put("ts", cut > 0 ? s.substring(0, cut) : "").put("text", cut > 0 ? s.substring(cut + 2) : s));
            } catch (Throwable ignored) {
            }
        }
        return arr;
    }

    private static void loadHistory(Context ctx) {
        try {
            String raw = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE).getString(PREFS_HISTORY, "");
            if (raw == null || raw.isEmpty()) return;
            JSONArray arr = new JSONArray(raw);
            synchronized (HISTORY) {
                HISTORY.clear();
                for (int i = 0; i < arr.length() && HISTORY.size() < 8; i++) {
                    JSONObject o = arr.optJSONObject(i);
                    if (o != null) HISTORY.add(o);
                }
            }
        } catch (Throwable ignored) {
        }
    }

    private static void saveHistory(Context ctx) {
        try {
            JSONArray arr = new JSONArray();
            synchronized (HISTORY) {
                for (JSONObject o : HISTORY) arr.put(o);
            }
            ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE).edit()
                    .putString(PREFS_HISTORY, arr.toString()).apply();
        } catch (Throwable ignored) {
        }
    }

    private static JSONArray historyJson() {
        JSONArray arr = new JSONArray();
        synchronized (HISTORY) {
            for (JSONObject o : HISTORY) arr.put(o);
        }
        return arr;
    }

    private static void recordHistory(Context ctx, String goalText, String stateText, int stepCount) {
        if (ctx == null || goalText == null || goalText.trim().isEmpty()) return;
        String g = goalText.trim();
        JSONObject h = new JSONObject();
        try {
            h.put("goal", g);
            h.put("state", stateText);
            h.put("steps", stepCount);
            h.put("ts", System.currentTimeMillis() / 1000L);
        } catch (Throwable ignored) {
        }
        synchronized (HISTORY) {
            for (int i = HISTORY.size() - 1; i >= 0; i--) {
                if (g.equals(HISTORY.get(i).optString("goal", ""))) HISTORY.remove(i);
            }
            HISTORY.add(0, h);
            while (HISTORY.size() > 8) HISTORY.remove(HISTORY.size() - 1);
        }
        saveHistory(ctx);
    }

    static String appVersion(Context ctx) {
        try {
            return ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0).versionName;
        } catch (Throwable e) {
            return "";
        }
    }

    static boolean canOverlay(Context ctx) {
        try {
            return Build.VERSION.SDK_INT < 23 || android.provider.Settings.canDrawOverlays(ctx);
        } catch (Throwable e) {
            return false;
        }
    }

    static boolean notifEnabled(Context ctx) {
        try {
            NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            return nm != null && nm.areNotificationsEnabled();
        } catch (Throwable e) {
            return false;
        }
    }

    static String blockedLabel(String pkg) {
        if (pkg == null) return "";
        for (Map.Entry<String, String> e : BLOCKED.entrySet()) {
            if (pkg.equals(e.getKey()) || pkg.startsWith(e.getKey() + ".")) return e.getValue();
        }
        return "";
    }

    private static boolean isLocked(Context ctx) {
        try {
            KeyguardManager km = (KeyguardManager) ctx.getSystemService(Context.KEYGUARD_SERVICE);
            return km != null && km.isKeyguardLocked();
        } catch (Throwable e) {
            return false;
        }
    }

    // ------------------------------------------------------------------ state exposed to UI
    static boolean isRunning() {
        return running || pending != null;
    }

    static boolean isConfirmPending() {
        return pending != null;
    }

    static String getState() {
        return state;
    }

    static String getGoal() {
        return goal;
    }

    static String getConfirmText() {
        Pending p = pending;
        return p == null ? "" : p.confirmText;
    }

    static String getLastSay() {
        return lastSay;
    }

    static String statusJson(Context ctx) {
        JSONObject o = new JSONObject();
        try {
            o.put("native", true);
            o.put("a11y", DeepAgentService.isReady());
            o.put("overlay", canOverlay(ctx));
            o.put("notif", notifEnabled(ctx));
            o.put("bubble", AgentOverlay.isShowing());
            o.put("state", state);
            o.put("running", isRunning());
            o.put("goal", goal);
            o.put("steps", steps);
            o.put("planner", planner);
            o.put("last_say", lastSay);
            o.put("confirm", pending != null);
            o.put("confirm_text", getConfirmText());
            o.put("log", logsJson());
            o.put("history", historyJson());
            o.put("streaming", ScreenStreamer.isStreaming());
            o.put("stream", ScreenStreamer.status());
            o.put("update", SelfUpdater.statusJson(ctx));
            o.put("version", appVersion(ctx));
            o.put("battery", batteryUnrestricted(ctx));
            o.put("keepalive", DeepKeepAliveService.isRunning());
            o.put("elapsed_s", DeepKeepAliveService.elapsedMs() / 1000L);
            o.put("unlimited", true);
            JSONObject rz = resumableRecord(ctx);
            o.put("resumable", rz == null ? JSONObject.NULL : rz);
            o.put("resume_available", rz != null);
            o.put("fast", true);
            o.put("mirror", ScreenStreamer.isMirroring());
        } catch (Throwable ignored) {
        }
        return o.toString();
    }

    static boolean batteryUnrestricted(Context ctx) {
        try {
            PowerManager pm = (PowerManager) ctx.getSystemService(Context.POWER_SERVICE);
            return pm != null && pm.isIgnoringBatteryOptimizations(ctx.getPackageName());
        } catch (Throwable e) {
            return false;
        }
    }

    // ------------------------------------------------------------------ 0.38.0 crash-proof phone task resume
    private static final String PREFS_RESUME = "agent_task_resume";
    private static final long RESUME_MAX_AGE_MS = 24L * 60L * 60L * 1000L;

    private static void saveActiveRecord(Context ctx) {
        Context c = ctx == null ? appCtx : ctx.getApplicationContext();
        if (c == null) return;
        String g = goal;
        if (g == null || g.trim().isEmpty()) return;
        try {
            JSONObject o = new JSONObject();
            o.put("goal", g);
            o.put("session", session == null ? "" : session);
            o.put("steps", steps);
            o.put("updated", System.currentTimeMillis());
            c.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE).edit()
                    .putString(PREFS_RESUME, o.toString()).apply();
        } catch (Throwable ignored) {
        }
    }

    private static void touchActiveRecord(Context ctx) {
        Context c = ctx == null ? appCtx : ctx.getApplicationContext();
        if (c == null) return;
        if (!(running || pending != null)) return;
        try {
            SharedPreferences sp = c.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
            String raw = sp.getString(PREFS_RESUME, "");
            if (raw == null || raw.isEmpty()) return;
            JSONObject o = new JSONObject(raw);
            if (!goal.equals(o.optString("goal", ""))) return;
            o.put("steps", steps);
            o.put("updated", System.currentTimeMillis());
            sp.edit().putString(PREFS_RESUME, o.toString()).apply();
        } catch (Throwable ignored) {
        }
    }

    private static void clearActiveRecord(Context ctx) {
        Context c = ctx == null ? appCtx : ctx.getApplicationContext();
        if (c == null) return;
        try {
            c.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE).edit().remove(PREFS_RESUME).apply();
        } catch (Throwable ignored) {
        }
    }

    static JSONObject resumableRecord(Context ctx) {
        Context c = ctx == null ? appCtx : ctx.getApplicationContext();
        if (c == null || running || pending != null) return null;
        try {
            SharedPreferences sp = c.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
            String raw = sp.getString(PREFS_RESUME, "");
            if (raw == null || raw.isEmpty()) return null;
            JSONObject o = new JSONObject(raw);
            String g = o.optString("goal", "").trim();
            long updated = o.optLong("updated", 0L);
            if (g.isEmpty() || updated <= 0L) return null;
            long age = Math.max(0L, System.currentTimeMillis() - updated);
            if (age > RESUME_MAX_AGE_MS) {
                sp.edit().remove(PREFS_RESUME).apply();
                return null;
            }
            o.put("age_s", age / 1000L);
            return o;
        } catch (Throwable ignored) {
            return null;
        }
    }

    static String resumeTask(Context ctx) {
        if (ctx == null) return err("Context missing.");
        init(ctx);
        if (!DeepAgentService.isReady()) {
            return err("Pehle Accessibility ON karo: Settings → Accessibility → Deep Agent.");
        }
        String g, s;
        int st;
        synchronized (LOCK) {
            if (running || pending != null) return err("Ek task pehle se chal raha hai — pehle Stop karo.");
            JSONObject o = resumableRecord(ctx);
            if (o == null) return err("Koi adhura task nahi mila.");
            g = o.optString("goal", "");
            s = o.optString("session", "");
            st = Math.max(0, o.optInt("steps", 0));
        }
        log("Resume task: " + g + " (step " + st + ")");
        return startTaskInternal(ctx, g, true, s, st, true);
    }

    static String discardResumable(Context ctx) {
        init(ctx);
        clearActiveRecord(ctx);
        try {
            ScreenStreamer.taskEnd(ctx);
        } catch (Throwable ignored) {
        }
        refreshUi();
        return ok("Adhura task discard kar diya.");
    }

    private static void setState(String s) {
        state = s;
        refreshUi();
    }

    private static void refreshUi() {
        final Context ctx = appCtx;
        try {
            updateNotification(ctx);
        } catch (Throwable ignored) {
        }
        AgentOverlay.refresh();
        postStatusAsync(ctx);
    }

    // ------------------------------------------------------------------ service connect / heartbeat
    static void onServiceReady(Context ctx) {
        init(ctx);
        log("Accessibility service connected");
        if (!heartbeatStarted) {
            heartbeatStarted = true;
            MAIN.postDelayed(new Runnable() {
                public void run() {
                    postStatusAsync(appCtx);
                    MAIN.postDelayed(this, 25000);
                }
            }, 25000);
        }
        try {
            SharedPreferences sp = appCtx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
            if (sp.getBoolean(PREFS_BUBBLE, false)) {
                AgentOverlay.show(appCtx);
            }
        } catch (Throwable ignored) {
        }
        refreshUi();
    }

    static void onBubbleShown() {
        refreshUi();
    }

    static void onBubbleHidden() {
        refreshUi();
    }

    static void postStatusAsync(Context ctx) {
        final Context c = ctx == null ? appCtx : ctx.getApplicationContext();
        if (c == null) return;
        if (AgentApi.baseUrl(c).isEmpty()) return;
        final JSONObject payload = new JSONObject();
        try {
            if (running || pending != null) touchActiveRecord(c);
            payload.put("state", state);
            payload.put("goal", goal);
            payload.put("steps", steps);
            payload.put("session", session);
            payload.put("planner", planner);
            payload.put("last_say", lastSay);
            payload.put("confirm", pending != null);
            payload.put("log", logsJson());
            JSONObject rz = resumableRecord(c);
            if (rz != null) payload.put("resumable", rz);
            JSONObject dev = new JSONObject();
            dev.put("model", (Build.MANUFACTURER + " " + Build.MODEL).trim());
            dev.put("android", Build.VERSION.RELEASE);
            dev.put("app_version", appVersion(c));
            payload.put("device", dev);
        } catch (Throwable ignored) {
        }
        try {
            STATUS_POOL.execute(new Runnable() {
                public void run() {
                    try {
                        AgentApi.post(c, "/api/agent/status", payload, 6000);
                    } catch (Throwable ignored) {
                    }
                }
            });
        } catch (Throwable ignored) {
        }
    }

    // ------------------------------------------------------------------ task lifecycle
    static String startTask(Context ctx, String g, boolean fromVoice) {
        return startTaskInternal(ctx, g, fromVoice, "", 0, false);
    }

    private static String startTaskInternal(Context ctx, String g, boolean fromVoice,
                                            String resumeSession, int resumeStep, boolean resumed) {
        if (ctx == null) return err("Context missing.");
        init(ctx);
        final String text = g == null ? "" : g.trim();
        if (text.isEmpty()) return err("Kya karna hai? Task likho ya bolo.");
        if (!DeepAgentService.isReady()) {
            return err("Pehle Accessibility ON karo: Settings → Accessibility → Deep Agent.");
        }
        final String useGoal = text.length() > 500 ? text.substring(0, 500) : text;
        final int startStep = Math.max(0, resumeStep);
        int gen;
        synchronized (LOCK) {
            if (pending != null) {
                pending = null;
            }
            if (running) return err("Ek task pehle se chal raha hai — pehle Stop karo.");
            running = true;
            stopRequested = false;
            runGen++;
            gen = runGen;
            goal = useGoal;
            if (resumeSession != null && !resumeSession.trim().isEmpty()) {
                session = resumeSession.trim();
            } else {
                session = "and-" + Long.toHexString(System.nanoTime() & 0xffffffffL) + "-" + gen;
            }
            steps = startStep;
            planner = "";
            lastSay = "";
            state = "thinking";
            LOG.addLast(HMS.format(new Date()) + (resumed ? "  Resume: " : "  Task: ") + useGoal);
            while (LOG.size() > 40) LOG.removeFirst();
        }
        Log.i(TAG, (resumed ? "Task resume step " + startStep + ": " : "Task start: ") + useGoal);
        saveActiveRecord(ctx);
        try {
            ScreenStreamer.taskStart(ctx);  // 0.39.0: live task mirror ? phone screen visible on PC dashboard
        } catch (Throwable ignored) {
        }
        quietGoal = QUIET_RE.matcher(useGoal).find();   // "badbada mat" / "chup raho" -> silent run
        try {
            DeepKeepAliveService.start(ctx, "Phone task");
        } catch (Throwable ignored) {
        }
        refreshUi();
        // 0.35.0: no repeated "Theek hai..." spoken acknowledgement on every task — the final answer is spoken once.
        stopSpeaking();
        final int useGen = gen;
        final int runFrom = startStep;
        Thread t = new Thread(new Runnable() {
            public void run() {
                runLoop(appCtx, useGen, runFrom);
            }
        }, "deep-agent");
        t.setDaemon(true);
        t.start();
        return ok((resumed ? "Task resume: " : "Task start: ") + useGoal);
    }

    private static void stopKeepAlive(Context ctx) {
        try {
            DeepKeepAliveService.stop(ctx);
        } catch (Throwable ignored) {
        }
        try {
            WakeManager.releaseScreenHold();
        } catch (Throwable ignored) {
        }
    }

    static String stopTask(Context ctx) {
        init(ctx);
        boolean had;
        String g;
        int st;
        synchronized (LOCK) {
            had = running || pending != null;
            g = goal;
            st = steps;
            if (had) {
                stopRequested = true;
                pending = null;
                runGen++;
                running = false;
                state = "stopped";
                LOG.addLast(HMS.format(new Date()) + "  Stop kiya");
                while (LOG.size() > 40) LOG.removeFirst();
            }
        }
        boolean wasQuiet = quietGoal;
        quietGoal = false;
        if (had) {
            recordHistory(ctx, g, "stopped", st);
            clearActiveRecord(ctx);
            try {
                ScreenStreamer.taskEnd(ctx);
            } catch (Throwable ignored) {
            }
            stopKeepAlive(ctx);
            refreshUi();
            stopSpeaking();
            if (!wasQuiet) speak("Rok diya.");
        }
        return ok(had ? "Stopped." : "Koi task nahi chal raha.");
    }

    private static String cancelPendingInternal(Context ctx, boolean announce) {
        boolean had = false;
        String g = goal;
        int st = steps;
        synchronized (LOCK) {
            if (pending != null) {
                had = true;
                pending = null;
                stopRequested = true;
                runGen++;
                running = false;
                state = "stopped";
                LOG.addLast(HMS.format(new Date()) + "  Cancel kar diya");
                while (LOG.size() > 40) LOG.removeFirst();
            }
        }
        if (had) {
            recordHistory(ctx, g, "cancelled", st);
            clearActiveRecord(ctx);
            try {
                ScreenStreamer.taskEnd(ctx);
            } catch (Throwable ignored) {
            }
            stopKeepAlive(ctx);
            refreshUi();
            if (announce) speak("Cancel kar diya.");
        }
        return ok(had ? "Cancel kar diya." : "Koi confirm pending nahi hai.");
    }

    static String cancelPending(Context ctx) {
        init(ctx);
        return cancelPendingInternal(ctx, true);
    }

    static String confirmPending(Context ctx) {
        init(ctx);
        final Pending p;
        synchronized (LOCK) {
            p = pending;
            if (p == null) return err("Koi confirm pending nahi hai.");
            pending = null;
            if (p.gen != runGen) return err("Task badal gaya — dobara bolo.");
            if (stopRequested) return err("Task stop ho gaya.");
            state = "acting";
            LOG.addLast(HMS.format(new Date()) + "  Confirm mila — chal raha hoon");
            while (LOG.size() > 40) LOG.removeFirst();
        }
        refreshUi();
        speak("Confirm mil gaya.");
        Thread t = new Thread(new Runnable() {
            public void run() {
                Context c = appCtx;
                DeepAgentService svc = DeepAgentService.get();
                if (svc == null) {
                    finishError(c, p.gen, "Accessibility service OFF hai.");
                    return;
                }
                executeActions(c, svc, p.actions, p.gen);
                if (p.gen != runGen) return;
                sleep(350);
                if (p.done) finishDone(c, p.gen, "");
                else runLoop(c, p.gen, p.step + 1);
            }
        }, "deep-agent-confirm");
        t.setDaemon(true);
        t.start();
        return ok("Confirm — actions chal rahe hain.");
    }

    /** Bubble / notification voice command. Repeating the same command while a confirmation is pending confirms it. */
    static void onVoiceCommand(Context ctx, String raw) {
        if (ctx == null || raw == null) return;
        init(ctx);
        final String text = raw.trim();
        if (text.isEmpty()) return;
        String n = normalize(text);
        Pending p = pending;
        if (p != null) {
            if (isCancelWord(n)) {
                cancelPendingInternal(ctx, true);
                return;
            }
            if (isConfirmWord(n) || sameCommand(n, normalize(p.goalAtConfirm)) || sameCommand(n, normalize(p.confirmText))) {
                log("Voice confirm: " + text);
                confirmPending(ctx);
                return;
            }
            // a different command replaces the pending one
            cancelPendingInternal(ctx, false);
            startTask(ctx, text, true);
            return;
        }
        boolean busy;
        String g;
        synchronized (LOCK) {
            busy = running;
            g = goal;
        }
        if (busy) {
            if (sameCommand(n, normalize(g))) {
                log("Wahi command dobara — task already chal raha hai");
                speak("Ye task already chal raha hai.");
            } else {
                log("Busy — naya command ignore: " + text);
                speak("Ek kaam chal raha hai. Rukna ho to bubble tap karo.");
            }
            return;
        }
        startTask(ctx, text, true);
    }

    // ------------------------------------------------------------------ loop
    private static void runLoop(Context ctx, final int gen, int startStep) {
        int step = startStep;
        while (gen == runGen && !stopRequested) {
            if (gen != runGen || stopRequested) {
                finishStopped(ctx, gen);
                return;
            }
            if (!DeepAgentService.isReady()) {
                finishError(ctx, gen, "Accessibility service OFF ho gaya — dobara ON karo.");
                return;
            }
            if (!WakeManager.ensureScreenOn(ctx, 3000)) {
                finishError(ctx, gen, "Phone lock khula nahi (PIN/pattern) — screen-off automation ke liye lock Swipe/None rakho ya phone unlock karo.");
                return;
            }
            DeepAgentService svc = DeepAgentService.get();
            if (step == 0 && startStep == 0) {  // 0.32.0 / 0.32.2: local fast brain only for a FRESH task (never replay on resume/confirm)
                final List<LocalBrain.Step> localSteps = LocalBrain.parse(goal);
                if (localSteps != null && !localSteps.isEmpty()) {
                    runLocalFast(ctx, gen, svc, localSteps);
                    return;
                }
            }
            synchronized (LOCK) {
                if (gen != runGen) return;
                steps = step;
                state = "thinking";
            }
            refreshUi();
            JSONObject req = new JSONObject();
            String pkg = "";
            try {
                int[] sz = svc != null ? svc.screenSize() : new int[]{1080, 2400};
                JSONObject tree = svc != null ? svc.captureTreeJson() : new JSONObject();
                pkg = tree.optString("pkg", "");
                req.put("session", session);
                req.put("goal", goal);
                req.put("step", step);
                req.put("tree", tree);
                req.put("screen", new JSONArray().put(sz[0]).put(sz[1]));
                req.put("app_version", appVersion(ctx));
                JSONObject dev = new JSONObject();
                dev.put("model", (Build.MANUFACTURER + " " + Build.MODEL).trim());
                dev.put("android", Build.VERSION.RELEASE);
                req.put("device", dev);
                if (svc != null && svc.screenshotSupported()) {
                    byte[] jpg = svc.screenshotJpeg(640, 55);
                    if (jpg != null && jpg.length > 100) {
                        req.put("screenshot_b64", Base64.encodeToString(jpg, Base64.NO_WRAP));
                        if (step == 0) log("Screenshot " + (jpg.length / 1024) + " KB");
                    } else if (step == 0) {
                        log("Screenshot unavailable — UI tree only");
                    }
                }
            } catch (Throwable e) {
                log("Observation error: " + e.getClass().getSimpleName());
            }
            String blocked = blockedLabel(pkg);
            if (!blocked.isEmpty()) {
                finishError(ctx, gen, blocked + " blocked app hai — agent banking/UPI/password apps operate nahi karta.");
                return;
            }
            if (gen != runGen || stopRequested) {
                finishStopped(ctx, gen);
                return;
            }
            JSONObject resp = AgentApi.post(ctx, "/api/agent/step", req, 45000);
            if (gen != runGen || stopRequested) {
                finishStopped(ctx, gen);
                return;
            }
            if (!resp.optBoolean("ok", false)) {
                String e = resp.optString("error", "brain error");
                if (resp.optInt("http", 0) == 403 || e.toLowerCase(Locale.ROOT).contains("feature off")) {
                    finishError(ctx, gen, "Android agent feature PC par OFF hai (Settings → Features → Android agent).");
                } else {
                    finishError(ctx, gen, "PC brain error: " + e);
                }
                return;
            }
            planner = resp.optString("planner", "");
            String say = resp.optString("say", "").trim();
            if (!say.isEmpty()) {
                lastSay = say.length() > 400 ? say.substring(0, 400) : say;
                log("Deep: " + lastSay);
                // 0.34.2: no step-by-step voice narration ("badbada") — intermediate lines stay in the log only
            }
            JSONArray actions = resp.optJSONArray("actions");
            boolean done = resp.optBoolean("done", false);
            boolean confirm = resp.optBoolean("needs_confirm", false) && actions != null && actions.length() > 0;
            if (confirm) {
                enterConfirm(ctx, gen, actions, resp.optString("confirm_text", "Confirm karo?"), step, done);
                return;
            }
            if (actions != null && actions.length() > 0) {
                synchronized (LOCK) {
                    if (gen == runGen) state = "acting";
                }
                refreshUi();
                if (!WakeManager.ensureScreenOn(ctx, 3000)) {
                    finishError(ctx, gen, "Phone lock khula nahi (PIN/pattern) — lock Swipe/None rakho ya phone unlock karo.");
                    return;
                }
                executeActions(ctx, svc, actions, gen);
                if (gen != runGen || stopRequested) {
                    finishStopped(ctx, gen);
                    return;
                }
                sleep(70);
            }
            int extraPause = Math.max(0, Math.min(8000, resp.optInt("pause_ms", 0)));
            if (extraPause > 0) {
                sleep(extraPause);
                if (gen != runGen || stopRequested) {
                    finishStopped(ctx, gen);
                    return;
                }
            }
            if (done || actions == null || actions.length() == 0) {
                if (!say.isEmpty()) speak(say.length() > 200 ? say.substring(0, 200) : say);
                finishDone(ctx, gen, say);
                return;
            }
            sleep(50);
            step++;
            if (gen == runGen) saveActiveRecord(ctx);
        }
        if (gen == runGen) finishStopped(ctx, gen);
    }

    private static void enterConfirm(Context ctx, final int gen, JSONArray actions, String ctext, int step, boolean done) {
        String ct = ctext == null || ctext.trim().isEmpty() ? "Confirm karo?" : ctext.trim();
        synchronized (LOCK) {
            if (gen != runGen) return;
            pending = new Pending(gen, goal, ct, actions, step, done);
            state = "confirm";
            LOG.addLast(HMS.format(new Date()) + "  Confirm chahiye: " + ct);
            while (LOG.size() > 40) LOG.removeFirst();
        }
        saveActiveRecord(ctx);
        refreshUi();
        speakForce(ct + ". Confirm ke liye haan bolo, ya wahi command dobara bolo.");
    }

    private static void finishDone(Context ctx, int gen, String say) {
        String g;
        int st;
        synchronized (LOCK) {
            if (gen != runGen) return;
            pending = null;
            running = false;
            state = "done";
            g = goal;
            st = steps;
            if (say != null && !say.trim().isEmpty()) lastSay = say.trim();
            LOG.addLast(HMS.format(new Date()) + "  Done" + (lastSay.isEmpty() ? "" : ": " + lastSay));
            while (LOG.size() > 40) LOG.removeFirst();
        }
        recordHistory(ctx, g, "done", st);
        clearActiveRecord(ctx);
        try {
            ScreenStreamer.taskEnd(ctx);
        } catch (Throwable ignored) {
        }
        stopKeepAlive(ctx);
        refreshUi();
        quietGoal = false;
    }

    private static void finishError(Context ctx, int gen, String msg) {
        String g;
        int st;
        synchronized (LOCK) {
            if (gen != runGen) return;
            pending = null;
            running = false;
            state = "error";
            g = goal;
            st = steps;
            lastSay = msg == null ? "" : msg;
            LOG.addLast(HMS.format(new Date()) + "  Error: " + lastSay);
            while (LOG.size() > 40) LOG.removeFirst();
        }
        recordHistory(ctx, g, "error", st);
        clearActiveRecord(ctx);
        try {
            ScreenStreamer.taskEnd(ctx);
        } catch (Throwable ignored) {
        }
        stopKeepAlive(ctx);
        Log.i(TAG, "Error: " + msg);
        refreshUi();
        speakForce(msg);
        quietGoal = false;
    }

    private static void finishStopped(Context ctx, int gen) {
        String g;
        int st;
        synchronized (LOCK) {
            if (gen != runGen) return;
            pending = null;
            running = false;
            state = "stopped";
            g = goal;
            st = steps;
        }
        recordHistory(ctx, g, "stopped", st);
        clearActiveRecord(ctx);
        try {
            ScreenStreamer.taskEnd(ctx);
        } catch (Throwable ignored) {
        }
        stopKeepAlive(ctx);
        refreshUi();
        quietGoal = false;
    }

    // ------------------------------------------------------------------ action execution
    private static void sleep(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }


    // ------------------------------------------------------------------ 0.33.0 local fast brain + game loops (no PC)
    private static void runLocalFast(Context ctx, final int gen, DeepAgentService svc, List<LocalBrain.Step> plan) {
        synchronized (LOCK) {
            if (gen != runGen) return;
            state = "acting";
            planner = "local";
        }
        refreshUi();
        if (!WakeManager.ensureScreenOn(ctx, 3000)) {
            finishError(ctx, gen, "Phone lock khula nahi (PIN/pattern) — lock Swipe/None rakho ya phone unlock karo.");
            return;
        }
        try {
            WakeManager.holdScreen(ctx);
        } catch (Throwable ignored) {
        }
        log("\u26a1 Local fast mode \u2014 PC round-trip ke bina, seedha phone par");
        int[] sc = svc != null ? svc.screenSize() : new int[]{1080, 2400};
        String[] opened = new String[1];
        String say;
        if (plan.size() == 1 && "loop".equals(plan.get(0).type)) {
            say = runLocalLoop(ctx, gen, svc, plan.get(0), sc, opened);
        } else if (plan.size() == 1 && "gameplay".equals(plan.get(0).type)) {
            say = runGameplay(ctx, gen, svc, plan.get(0), sc);
        } else {
            String[] holder = new String[1];
            boolean ok = execLocalSteps(ctx, gen, svc, plan, sc, holder, opened);
            say = !ok ? null : ((holder[0] != null && !holder[0].trim().isEmpty()) ? holder[0] : "Ho gaya (fast mode).");
        }
        if (gen != runGen || stopRequested) {
            finishStopped(ctx, gen);
            return;
        }
        if (say == null || say.trim().isEmpty()) say = "Ho gaya (fast mode).";
        lastSay = say;
        log("Done: " + say);
        speak(say);
        finishDone(ctx, gen, say);
    }

    private static String runGameplay(Context ctx, final int gen, DeepAgentService svc, LocalBrain.Step gs, int[] sc) {
        String macro = "";
        try {
            macro = appCtx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE).getString("agent_last_macro", "");
        } catch (Throwable ignored) {
        }
        if (gs.text != null && !gs.text.trim().isEmpty()) {
            boolean ok = openApp(ctx, gs.text);
            log((ok ? "\u2713 " : "\u2717 ") + "open " + gs.text + " (gameplay)");
            if (ok) sleep(1050);
        }
        macro = macro == null ? "" : macro.trim();
        if (macro.isEmpty()) {
            log("Gameplay: koi macro saved nahi");
            return "Game khelne ke liye pehle notification \u2192 \ud83c\udfaf Game tap picker se buttons record karo (Done dabao), phir 'game khelo' bolo.";
        }
        String loopGoal = "loop: " + macro + (gs.ms > 0 ? (" for " + Math.max(1, gs.ms / 1000) + " seconds") : " jab tak main na rokun");
        List<LocalBrain.Step> plan = LocalBrain.parse(loopGoal);
        if (plan == null || plan.isEmpty() || !"loop".equals(plan.get(0).type)) {
            return "Saved macro sahi nahi lag raha \u2014 Game tap picker se dobara record karo.";
        }
        log("\ud83c\udfae Game auto-play (local) \u2014 " + (gs.ms > 0 ? ((gs.ms / 1000) + "s") : "jab tak main na rokun"));
        String[] opened = new String[1];
        String res = runLocalLoop(ctx, gen, svc, plan.get(0), sc, opened);
        return (res == null || res.trim().isEmpty()) ? "Game loop band." : res;
    }

    private static String runLocalLoop(Context ctx, final int gen, DeepAgentService svc, LocalBrain.Step loop, int[] sc, String[] opened) {
        long start = System.currentTimeMillis();
        long maxMs = loop.ms > 0 ? loop.ms : 0;      // 0 + count 0 → jab tak user na roke
        int maxCount = loop.count > 0 ? loop.count : 0;
        int done = 0;
        String last = "";
        long nextLog = 0;
        while (gen == runGen && !stopRequested) {
            if (maxCount > 0 && done >= maxCount) break;
            if (maxMs > 0 && System.currentTimeMillis() - start >= maxMs) break;
            String[] holder = new String[1];
            if (!execLocalSteps(ctx, gen, svc, loop.sub, sc, holder, opened)) break;
            if (holder[0] != null && !holder[0].trim().isEmpty()) last = holder[0];
            done++;
            long now = System.currentTimeMillis();
            if (now >= nextLog) {
                nextLog = now + 30000;
                log("Loop chal raha hai \u2014 " + done + " baar, " + ((now - start) / 1000) + "s");
            }
            sleep(40);
        }
        long secs = Math.max(1, (System.currentTimeMillis() - start) / 1000);
        if (gen != runGen || stopRequested) return last;  // finishStopped called by runLocalFast
        if (maxCount > 0) return "Loop khatam \u2014 " + done + " baar (" + secs + "s).";
        return "Loop khatam \u2014 " + done + " baar, " + secs + " second.";
    }

    private static boolean execLocalSteps(Context ctx, final int gen, DeepAgentService svc, List<LocalBrain.Step> plan, int[] sc, String[] sayOut, String[] opened) {
        for (LocalBrain.Step s : plan) {
            if (gen != runGen || stopRequested) return false;
            if (svc == null) {
                sayOut[0] = "Accessibility service OFF hai.";
                return false;
            }
            String t = s.type;
            if ("open".equals(t)) {
                boolean ok = openApp(ctx, s.text);
                log((ok ? "\u2713 " : "\u2717 ") + "open " + s.text + " (local)");
                if (ok) opened[0] = s.text;
                if (!ok) sayOut[0] = "App nahi mila: " + s.text;
                sleep(650);
            } else if ("tap".equals(t)) {
                for (int i = 0; i < s.count; i++) {
                    svc.gestureTap(s.x1, s.y1);
                    sleep(30);
                }
                log("\u2713 tap " + (int) s.x1 + "," + (int) s.y1 + " x" + s.count + " (local)");
                sleep(50);
            } else if ("swipe".equals(t)) {
                if ("scrolldown".equals(s.text) || "scrollup".equals(s.text)) {
                    float cx = sc[0] / 2f;
                    float top = sc[1] * 0.28f;
                    float bot = sc[1] * 0.74f;
                    boolean up = "scrollup".equals(s.text);
                    int n = Math.max(1, s.count);
                    for (int i = 0; i < n; i++) {
                        if (gen != runGen || stopRequested) return false;
                        if (up) svc.gestureSwipe(cx, top, cx, bot, 180);
                        else svc.gestureSwipe(cx, bot, cx, top, 180);
                        sleep(110);
                    }
                    log("\u2713 scroll " + (up ? "up" : "down") + " x" + n + " (local)");
                    sayOut[0] = n > 1 ? ("Ho gaya \u2014 " + n + " baar scroll kar diya (fast).") : "Scroll kar diya (fast).";
                } else {
                    for (int i = 0; i < s.count; i++) {
                        svc.gestureSwipe(s.x1, s.y1, s.x2, s.y2, s.ms);
                        sleep(50);
                    }
                    log("\u2713 swipe " + (int) s.x1 + "," + (int) s.y1 + " to " + (int) s.x2 + "," + (int) s.y2 + " x" + s.count + " (local)");
                }
                sleep(40);
            } else if ("wait".equals(t)) {
                long end = System.currentTimeMillis() + Math.max(0, s.ms);
                while (System.currentTimeMillis() < end) {
                    if (gen != runGen || stopRequested) return false;
                    sleep(Math.min(200, Math.max(10, end - System.currentTimeMillis())));
                }
            } else if ("key".equals(t)) {
                boolean ok = svc.key(s.text);
                log((ok ? "\u2713 " : "\u2717 ") + "key " + s.text + " (local)");
                sleep(150);
            } else if ("type".equals(t)) {
                String err = svc.typeText(s.text);
                boolean ok = err == null || err.isEmpty();
                if (!ok) log("Type: " + err);
                log((ok ? "\u2713 " : "\u2717 ") + "type " + s.text.length() + " chars (local)");
                sleep(90);
            } else if ("tap_text".equals(t)) {
                boolean ok = svc.clickByText(s.text);
                log((ok ? "\u2713 tap '" : "\u2717 tap '") + s.text + "' (local)");
                sayOut[0] = ok ? ("'" + s.text + "' par tap kar diya (fast).") : ("Screen par '" + s.text + "' nahi mila.");
                sleep(170);
            } else if ("watch".equals(t)) {
                boolean ok = ScreenStreamer.localStart(ctx);
                log((ok ? "\u2713 " : "\u2717 ") + "screen stream ON (local)" + (ok ? "" : " — " + ScreenStreamer.errorText()));
                sayOut[0] = ok ? "Theek hai — phone ki screen PC par live bhej raha hoon."
                        : "Screen stream start nahi hua — Accessibility ON + phone paired hona chahiye (Android 11+).";
            } else if ("unwatch".equals(t)) {
                ScreenStreamer.localStop(ctx);
                log("\u2713 screen stream OFF (local)");
                sayOut[0] = "Phone screen stream band kar diya.";
            } else if ("read".equals(t)) {
                sayOut[0] = localReadScreen(svc);
                log("\u2713 screen read (local)");
            } else if ("reels".equals(t)) {
                boolean ok = true;
                if (!s.text.equals(opened[0])) {  // 0.33.0: launch once, not on every loop iteration
                    ok = openApp(ctx, s.text);
                    log((ok ? "\u2713 " : "\u2717 ") + "open " + s.text + " (local)");
                    opened[0] = s.text;
                    sleep(ok ? 750 : 100);
                }
                int n = Math.max(1, s.count);
                float cx = sc[0] / 2f;
                float top = sc[1] * 0.25f;
                float bot = sc[1] * 0.76f;
                for (int i = 0; i < n; i++) {
                    if (gen != runGen || stopRequested) return false;
                    svc.gestureSwipe(cx, bot, cx, top, 170);
                    sleep(Math.max(150, s.ms));
                }
                log("\u2713 reels x" + n + " (local, " + s.ms + " ms dwell)");
                sayOut[0] = "Ho gaya \u2014 " + n + " baar scroll kar diya (fast mode).";
            }
        }
        return true;
    }

    private static String localReadScreen(DeepAgentService svc) {
        try {
            JSONObject tree = svc.captureTreeJson();
            JSONArray nodes = tree.optJSONArray("nodes");
            StringBuilder sb = new StringBuilder();
            if (nodes != null) {
                java.util.HashSet<String> seen = new java.util.HashSet<>();
                for (int i = 0; i < nodes.length(); i++) {
                    JSONObject n = nodes.optJSONObject(i);
                    if (n == null || n.optBoolean("pw", false)) continue;
                    String tx = n.optString("t", "").trim();
                    if (tx.isEmpty()) tx = n.optString("d", "").trim();
                    if (tx.length() < 2 || !seen.add(tx)) continue;
                    if (sb.length() > 0) sb.append(" | ");
                    sb.append(tx.length() > 70 ? tx.substring(0, 70) : tx);
                    if (sb.length() > 420) break;
                }
            }
            return sb.length() > 0 ? ("Screen par: " + sb) : "Screen par koi readable text nahi mila.";
        } catch (Throwable e) {
            return "Screen read failed: " + e.getClass().getSimpleName();
        }
    }

    private static void executeActions(Context ctx, DeepAgentService svc, JSONArray actions, int gen) {
        if (actions == null || svc == null) return;
        if (gen != runGen || stopRequested) return;
        if (!WakeManager.ensureScreenOn(ctx, 3000)) {
            finishError(ctx, gen, "Phone lock khula nahi (PIN/pattern) — lock Swipe/None rakho ya phone unlock karo.");
            return;
        }
        for (int i = 0; i < actions.length(); i++) {
            if (gen != runGen || stopRequested) return;
            JSONObject a = actions.optJSONObject(i);
            if (a == null) continue;
            String type = a.optString("type", "");
            boolean ok;
            try {
                ok = executeAction(ctx, svc, a);
            } catch (Throwable e) {
                ok = false;
                log("Action error: " + e.getClass().getSimpleName());
            }
            log((ok ? "✓ " : "✗ ") + describe(a));
            long pause = 160;
            if ("open_app".equals(type)) pause = 1150;
            else if ("wait".equals(type)) pause = 0;
            else if ("scroll".equals(type)) pause = 270;
            else if ("swipe".equals(type)) pause = 220;
            else if ("key".equals(type)) pause = 200;
            else if ("type".equals(type)) pause = 220;
            else if ("set_text".equals(type)) pause = 200;
            else if ("tap_text".equals(type)) pause = 230;
            if (pause > 0) sleep(pause);
        }
    }

    private static String describe(JSONObject a) {
        String t = a.optString("type", "?");
        try {
            if ("tap".equals(t) || "long_press".equals(t)) return t + " " + a.optInt("x") + "," + a.optInt("y");
            if ("tap_text".equals(t)) return "tap '" + a.optString("text") + "'";
            if ("open_app".equals(t)) return "open " + a.optString("app");
            if ("open_url".equals(t)) return "open_url " + a.optString("url").length() + " chars";
            if ("scroll".equals(t)) return "scroll " + a.optString("dir", "down");
            if ("key".equals(t)) return "key " + a.optString("key");
            if ("type".equals(t)) return "type " + a.optString("text").length() + " chars";
            if ("set_text".equals(t)) return "set_text '" + a.optString("target") + "'";
            if ("wait".equals(t)) return "wait " + a.optInt("ms");
            return t;
        } catch (Throwable e) {
            return t;
        }
    }

    private static boolean executeAction(Context ctx, DeepAgentService svc, JSONObject a) {
        String type = a.optString("type", "");
        int[] sc = svc.screenSize();
        if ("tap".equals(type)) return svc.gestureTap(a.optInt("x"), a.optInt("y"));
        if ("long_press".equals(type)) return svc.gestureLongPress(a.optInt("x"), a.optInt("y"));
        if ("swipe".equals(type) || "drag".equals(type)) {
            return svc.gestureSwipe((float) a.optDouble("x1", 0), (float) a.optDouble("y1", 0), (float) a.optDouble("x2", 0), (float) a.optDouble("y2", 0),
                    (long) a.optDouble("duration", "drag".equals(type) ? 600 : 300));
        }
        if ("scroll".equals(type)) {
            float cx = sc[0] / 2f;
            float top = sc[1] * 0.28f;
            float bot = sc[1] * 0.74f;
            if ("up".equalsIgnoreCase(a.optString("dir", "down"))) return svc.gestureSwipe(cx, top, cx, bot, 260);
            return svc.gestureSwipe(cx, bot, cx, top, 260);
        }
        if ("pinch".equals(type)) {
            return svc.gesturePinch((float) a.optDouble("cx", sc[0] / 2.0), (float) a.optDouble("cy", sc[1] / 2.0), a.optString("dir", "in"));
        }
        if ("tap_text".equals(type)) return svc.clickByText(a.optString("text", ""));
        if ("type".equals(type)) {
            String e = svc.typeText(a.optString("text", ""));
            if (e != null && !e.isEmpty()) {
                log("Type: " + e);
                return false;
            }
            return true;
        }
        if ("set_text".equals(type)) return svc.setText(a.optString("target", ""), a.optString("text", ""));
        if ("key".equals(type)) return svc.key(a.optString("key", ""));
        if ("open_app".equals(type)) return openApp(ctx, a.optString("app", ""));
        if ("open_url".equals(type)) return openUrl(ctx, a.optString("url", ""));
        if ("wait".equals(type)) {
            long ms = Math.max(100, Math.min(5000, a.optInt("ms", 600)));
            sleep(ms);
            return true;
        }
        return false;
    }

    // ------------------------------------------------------------------ open apps
    private static String[] aliasPackages(String name) {
        String n = name == null ? "" : name.trim().toLowerCase(Locale.ROOT);
        if (n.equals("instagram") || n.equals("insta") || n.equals("reels")) return new String[]{"com.instagram.android"};
        if (n.equals("whatsapp")) return new String[]{"com.whatsapp", "com.whatsapp.w4b"};
        if (n.equals("youtube") || n.equals("shorts")) return new String[]{"com.google.android.youtube"};
        if (n.equals("chrome") || n.equals("browser")) return new String[]{"com.android.chrome", "com.chrome.beta"};
        if (n.equals("settings")) return new String[]{"com.android.settings"};
        if (n.equals("camera")) return new String[]{"com.android.camera2", "com.google.android.GoogleCamera", "com.samsung.android.camera"};
        if (n.equals("gallery") || n.equals("photos")) return new String[]{"com.google.android.apps.photos", "com.sec.android.gallery3d", "com.miui.gallery", "com.coloros.gallery3d"};
        if (n.equals("spotify")) return new String[]{"com.spotify.music"};
        if (n.equals("telegram")) return new String[]{"org.telegram.messenger"};
        if (n.equals("gmail")) return new String[]{"com.google.android.gm"};
        if (n.equals("maps")) return new String[]{"com.google.android.apps.maps"};
        if (n.equals("play store") || n.equals("playstore") || n.equals("play")) return new String[]{"com.android.vending"};
        if (n.equals("clock")) return new String[]{"com.google.android.deskclock", "com.android.deskclock", "com.sec.android.app.clockpackage"};
        if (n.equals("calculator")) return new String[]{"com.google.android.calculator", "com.android.calculator2", "com.miui.calculator"};
        if (n.equals("files")) return new String[]{"com.google.android.documentsui", "com.android.documentsui", "com.mi.android.globalFileexplorer"};
        if (n.equals("phone") || n.equals("dialer")) return new String[]{"com.google.android.dialer", "com.android.dialer", "com.samsung.android.dialer"};
        if (n.equals("messages") || n.equals("sms")) return new String[]{"com.google.android.apps.messaging", "com.samsung.android.messaging", "com.android.mms"};
        if (n.equals("facebook")) return new String[]{"com.facebook.katana"};
        if (n.equals("snapchat")) return new String[]{"com.snapchat.android"};
        if (n.equals("twitter") || n.equals("x")) return new String[]{"com.twitter.android"};
        if (n.equals("linkedin")) return new String[]{"com.linkedin.android"};
        if (n.equals("flipkart")) return new String[]{"com.flipkart.android"};
        if (n.equals("amazon")) return new String[]{"in.amazon.mShop.android.shopping", "com.amazon.mShop.android.shopping"};
        if (n.equals("netflix")) return new String[]{"com.netflix.mediaclient"};
        if (n.equals("zoom")) return new String[]{"us.zoom.videomeetings"};
        if (n.equals("meet")) return new String[]{"com.google.android.apps.meetings", "com.google.android.apps.tachyon"};
        if (n.equals("coc") || n.equals("clash of clans") || n.equals("clash of clan") || n.equals("clashofclans") || n.equals("clash"))
            return new String[]{"com.supercell.clashofclans", "com.supercell.clashofclans.huawei"};
        if (n.equals("clash royale") || n.equals("clashroyale") || n.equals("clash royal") || n.equals("cr"))
            return new String[]{"com.supercell.clashroyale", "com.supercell.clashroyale.huawei"};
        if (n.equals("bgmi") || n.equals("pubg") || n.equals("battlegrounds"))
            return new String[]{"com.pubg.imobile", "com.pubg.krmobile", "com.tencent.ig", "com.rekoo.pubgm"};
        if (n.equals("free fire") || n.equals("freefire") || n.equals("ff"))
            return new String[]{"com.dts.freefireth", "com.dts.freefiremax"};
        if (n.equals("subway surfers") || n.equals("subway surfer") || n.equals("subway"))
            return new String[]{"com.kiloo.subwaysurf"};
        if (n.equals("candy crush")) return new String[]{"com.king.candycrushsaga", "com.king.candycrushsodasaga"};
        if (n.equals("among us")) return new String[]{"com.innersloth.spacemafia"};
        if (n.equals("minecraft")) return new String[]{"com.mojang.minecraftpe"};
        if (n.equals("call of duty") || n.equals("cod") || n.equals("codm"))
            return new String[]{"com.activision.callofduty.shooter", "com.activision.callofduty.shooter.kr", "com.garena.game.codm"};
        if (n.equals("roblox")) return new String[]{"com.roblox.client"};
        if (n.equals("8 ball pool") || n.equals("8ballpool") || n.equals("8 ball"))
            return new String[]{"com.miniclip.eightballpool"};
        if (n.equals("genshin") || n.equals("genshin impact")) return new String[]{"com.miHoYo.GenshinImpact"};
        if (n.equals("pokemon go")) return new String[]{"com.nianticlabs.pokemongo"};
        if (n.equals("asphalt")) return new String[]{"com.gameloft.android.ANMP.GloftA9HM", "com.gameloft.android.ANMP.GloftA8HM"};
        if (n.equals("chess")) return new String[]{"com.chess", "com.chessking.android.chess"};
        return null;
    }

    private static boolean openUrl(Context ctx, String raw) {
        String u = raw == null ? "" : raw.trim();
        String low = u.toLowerCase(Locale.ROOT);
        if (!(low.startsWith("http://") || low.startsWith("https://") || low.startsWith("market://") || low.startsWith("geo:"))) {
            log("Blocked URL scheme");
            return false;
        }
        try {
            Intent i = new Intent(Intent.ACTION_VIEW, Uri.parse(u));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            ctx.startActivity(i);
            return true;
        } catch (Throwable e) {
            log("open_url failed: " + e.getClass().getSimpleName());
            return false;
        }
    }

    private static boolean launch(Context ctx, Intent li) {
        try {
            li.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            ctx.startActivity(li);
            return true;
        } catch (Throwable e) {
            return false;
        }
    }

    private static boolean openApp(Context ctx, String rawName) {
        String name = rawName == null ? "" : rawName.trim();
        if (name.isEmpty()) return false;
        PackageManager pm = ctx.getPackageManager();
        String lower = name.toLowerCase(Locale.ROOT);
        // never open blocked apps (banking / UPI / password managers)
        if (!blockedLabel(lower).isEmpty() || lower.contains("paytm") || lower.contains("phonepe") || lower.contains("gpay")) {
            log("Blocked app open refused: " + name);
            return false;
        }
        String[] aliases = aliasPackages(name);
        if (aliases != null) {
            for (String p : aliases) {
                Intent li = null;
                try {
                    li = pm.getLaunchIntentForPackage(p);
                } catch (Throwable ignored) {
                }
                if (li != null) return launch(ctx, li);
            }
        }
        if (name.contains(".")) {
            try {
                Intent li = pm.getLaunchIntentForPackage(name);
                if (li != null) return launch(ctx, li);
            } catch (Throwable ignored) {
            }
        }
        // resolve by app label among launcher apps
        try {
            Intent q = new Intent(Intent.ACTION_MAIN);
            q.addCategory(Intent.CATEGORY_LAUNCHER);
            List<ResolveInfo> ris = pm.queryIntentActivities(q, 0);
            String key = lower.replace(" app", "").trim();
            for (ResolveInfo ri : ris) {
                if (ri == null || ri.activityInfo == null) continue;
                CharSequence lb = ri.loadLabel(pm);
                String label = lb == null ? "" : lb.toString().toLowerCase(Locale.ROOT);
                String pn = ri.activityInfo.packageName.toLowerCase(Locale.ROOT);
                if (label.equals(key) || label.contains(key) || pn.contains(key.replace(" ", ""))) {
                    if (!blockedLabel(ri.activityInfo.packageName).isEmpty()) return false;
                    // 0.30.1: launch the MATCHED launcher activity (apps with several launcher entries, e.g. GameSim COC/CR)
                    Intent li = new Intent(Intent.ACTION_MAIN);
                    li.addCategory(Intent.CATEGORY_LAUNCHER);
                    li.setClassName(ri.activityInfo.packageName, ri.activityInfo.name);
                    return launch(ctx, li);
                }
            }
        } catch (Throwable ignored) {
        }
        return false;
    }

    // ------------------------------------------------------------------ confirmation words / same-command detection
    private static String normalize(String s) {
        if (s == null) return "";
        String n = s.toLowerCase(Locale.ROOT).replaceAll("[\\p{Punct}]+", " ").replaceAll("\\s+", " ").trim();
        return n;
    }

    private static boolean isConfirmWord(String n) {
        if (n.isEmpty()) return false;
        String[] words = {"haan", "han", "ha", "yes", "yeah", "yep", "ok", "okay", "confirm", "confirmed", "send",
                "send it", "bhej do", "bhejdo", "kar do", "kardo", "theek hai", "thik hai", "sahi hai", "bilkul",
                "go ahead", "proceed", "done", "chal do", "chala do", "allow", "karo"};
        for (String w : words) {
            if (n.equals(w)) return true;
        }
        return n.length() <= 28 && (n.contains("haan") || n.contains("confirm") || n.contains("send it"));
    }

    private static boolean isCancelWord(String n) {
        if (n.isEmpty()) return false;
        String[] words = {"cancel", "no", "nope", "nahi", "nahin", "na", "ruko", "stop", "mat karo", "rehne do", "chhodo", "chodo", "abort", "band karo"};
        for (String w : words) {
            if (n.equals(w)) return true;
        }
        return n.length() <= 24 && (n.equals("nahi karo") || n.equals("cancel karo"));
    }

    private static int editDistance(String a, String b) {
        int n = a.length(), m = b.length();
        int[] prev = new int[m + 1];
        int[] cur = new int[m + 1];
        for (int j = 0; j <= m; j++) prev[j] = j;
        for (int i = 1; i <= n; i++) {
            cur[0] = i;
            for (int j = 1; j <= m; j++) {
                int cost = a.charAt(i - 1) == b.charAt(j - 1) ? 0 : 1;
                cur[j] = Math.min(Math.min(cur[j - 1] + 1, prev[j] + 1), prev[j - 1] + cost);
            }
            int[] tmp = prev;
            prev = cur;
            cur = tmp;
        }
        return prev[m];
    }

    static boolean sameCommand(String a, String b) {
        if (a == null || b == null) return false;
        if (a.isEmpty() || b.isEmpty()) return false;
        if (a.equals(b)) return true;
        if (a.contains(b) || b.contains(a)) return true;
        int maxLen = Math.max(a.length(), b.length());
        return editDistance(a, b) <= Math.max(2, maxLen / 5);
    }

    // ------------------------------------------------------------------ speech (TTS)
    private static boolean hasDevanagari(String s) {
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c >= 0x0900 && c <= 0x097F) return true;
        }
        return false;
    }

    private static void speak(final String text) {
        if (quietGoal) return;   // "badbada mat" / quiet run: routine speech skipped (confirm/error use speakForce)
        speakForce(text);
    }

    private static void speakForce(final String text) {
        if (text == null) return;
        final String t = text.trim();
        if (t.isEmpty()) return;
        final Context ctx = appCtx;
        if (ctx == null) return;
        final int seq;
        synchronized (TTS_LOCK) {
            speechSeq++;
            seq = speechSeq;
        }
        Thread th = new Thread(new Runnable() {
            public void run() {
                // 1) Deep's own natural Gemini voice from the paired PC (same voice/style as the PC app)
                byte[] wav = fetchPcTts(ctx, t);
                if (seq != speechSeq) return;
                if (wav != null && playPcmWav(wav, seq)) return;
                if (seq != speechSeq) return;
                // 2) Fallback: high-quality local TTS voice (only when the PC voice is unavailable)
                speakLocal(ctx, t, seq);
            }
        }, "deep-agent-tts");
        th.setDaemon(true);
        th.start();
    }

    private static void stopSpeaking() {
        synchronized (TTS_LOCK) {
            speechSeq++;
        }
        pendingLocalText = null;
        MAIN.post(new Runnable() {
            public void run() {
                try {
                    if (tts != null && ttsReady) tts.stop();
                } catch (Throwable ignored) {
                }
            }
        });
    }

    private static byte[] fetchPcTts(Context ctx, String text) {
        if (System.currentTimeMillis() < pcTtsBackoffUntil) return null;
        HttpURLConnection c = null;
        try {
            String base = AgentApi.baseUrl(ctx);
            String tok = AgentApi.token(ctx);
            if (base == null || base.isEmpty() || tok == null || tok.isEmpty()) return null;
            String url = base.replaceAll("/+$", "") + "/api/phone/tts?text=" + URLEncoder.encode(text, "UTF-8");
            c = (HttpURLConnection) new URL(url).openConnection();
            c.setConnectTimeout(2500);
            c.setReadTimeout(20000);
            c.setRequestMethod("GET");
            c.setUseCaches(false);
            c.setRequestProperty("X-Deep-Token", tok);
            c.setRequestProperty("Accept", "audio/wav");
            int code = c.getResponseCode();
            String ctype = c.getContentType() == null ? "" : c.getContentType();
            if (code != 200 || !ctype.startsWith("audio/")) {
                if (code == 503 || code == 401 || code == 404) {
                    pcTtsBackoffUntil = System.currentTimeMillis() + 60000L;
                }
                return null;
            }
            InputStream in = c.getInputStream();
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) {
                bos.write(buf, 0, n);
                if (bos.size() > 4_000_000) break;
            }
            in.close();
            byte[] wav = bos.toByteArray();
            if (wav.length < 100 || wav[0] != 'R' || wav[1] != 'I' || wav[2] != 'F' || wav[3] != 'F') return null;
            return wav;
        } catch (Throwable e) {
            pcTtsBackoffUntil = System.currentTimeMillis() + 15000L;
            return null;
        } finally {
            if (c != null) {
                try {
                    c.disconnect();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private static int le32(byte[] b, int o) {
        return (b[o] & 0xff) | ((b[o + 1] & 0xff) << 8) | ((b[o + 2] & 0xff) << 16) | ((b[o + 3] & 0xff) << 24);
    }

    private static int le16(byte[] b, int o) {
        return (b[o] & 0xff) | ((b[o + 1] & 0xff) << 8);
    }

    private static boolean playPcmWav(byte[] wav, int seq) {
        AudioTrack track = null;
        try {
            int rate = 24000, ch = 1, bits = 16, off = -1, len = 0;
            int pos = 12;
            while (pos + 8 <= wav.length) {
                String id = new String(wav, pos, 4, "ISO-8859-1");
                int size = le32(wav, pos + 4);
                if (id.equals("fmt ") && pos + 8 + 16 <= wav.length) {
                    ch = le16(wav, pos + 10);
                    rate = le32(wav, pos + 12);
                    bits = le16(wav, pos + 22);
                } else if (id.equals("data")) {
                    off = pos + 8;
                    int avail = wav.length - off;
                    len = Math.min(size > 0 ? Math.min(size, avail) : avail, avail);
                    break;
                }
                pos += 8 + Math.max(0, size) + (Math.max(0, size) & 1);
            }
            if (off < 0 || len <= 1 || bits != 16 || ch < 1 || ch > 2 || rate < 8000 || rate > 96000) return false;
            int mask = ch == 2 ? AudioFormat.CHANNEL_OUT_STEREO : AudioFormat.CHANNEL_OUT_MONO;
            int min = AudioTrack.getMinBufferSize(rate, mask, AudioFormat.ENCODING_PCM_16BIT);
            int bufSize = Math.max(min > 0 ? min : 4096, 8192);
            track = new AudioTrack(AudioManager.STREAM_MUSIC, rate, mask, AudioFormat.ENCODING_PCM_16BIT,
                    bufSize, AudioTrack.MODE_STREAM);
            track.play();
            int chunk = 4096;
            for (int p = off; p + 1 < off + len; p += chunk) {
                if (seq != speechSeq) break;
                int n = Math.min(chunk, off + len - p);
                if ((n & 1) == 1) n--;
                if (n <= 0) break;
                track.write(wav, p, n);
            }
            try {
                track.stop();
            } catch (Throwable ignored) {
            }
            return true;
        } catch (Throwable e) {
            return false;
        } finally {
            if (track != null) {
                try {
                    track.release();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private static void speakLocal(final Context ctx, final String t, final int seq) {
        MAIN.post(new Runnable() {
            public void run() {
                try {
                    if (seq != speechSeq) return;
                    if (tts == null) {
                        pendingLocalText = t;
                        tts = new TextToSpeech(ctx.getApplicationContext(), new TextToSpeech.OnInitListener() {
                            public void onInit(int status) {
                                ttsReady = status == TextToSpeech.SUCCESS;
                                if (!ttsReady) return;
                                String p = pendingLocalText;
                                pendingLocalText = null;
                                if (p != null && !p.isEmpty()) {
                                    applyTtsVoice(tts, p);
                                    tts.speak(p, TextToSpeech.QUEUE_FLUSH, ttsBundle(), "deep-agent");
                                }
                            }
                        });
                    } else if (ttsReady) {
                        applyTtsVoice(tts, t);
                        tts.speak(t, TextToSpeech.QUEUE_FLUSH, ttsBundle(), "deep-agent");
                    } else {
                        pendingLocalText = t;
                    }
                } catch (Throwable ignored) {
                }
            }
        });
    }

    private static Bundle ttsBundle() {
        Bundle b = new Bundle();
        b.putInt(TextToSpeech.Engine.KEY_PARAM_STREAM, AudioManager.STREAM_MUSIC);
        return b;
    }

    private static void applyTtsVoice(TextToSpeech t, String text) {
        try {
            Locale want = hasDevanagari(text) ? new Locale("hi", "IN") : new Locale("en", "IN");
            int r = t.setLanguage(want);
            if (r == TextToSpeech.LANG_MISSING_DATA || r == TextToSpeech.LANG_NOT_SUPPORTED) {
                want = new Locale("en", "IN");
                r = t.setLanguage(want);
                if (r == TextToSpeech.LANG_MISSING_DATA || r == TextToSpeech.LANG_NOT_SUPPORTED) {
                    want = Locale.US;
                    t.setLanguage(want);
                }
            }
            Voice best = null;
            int bestScore = Integer.MIN_VALUE;
            try {
                for (Voice v : t.getVoices()) {
                    if (v == null || v.getLocale() == null) continue;
                    if (!want.getLanguage().equals(v.getLocale().getLanguage())) continue;
                    String cc = v.getLocale().getCountry();
                    if (cc != null && !cc.isEmpty() && !"IN".equals(cc)) continue;
                    int score = v.getQuality();  // higher is better (VERY_LOW=100 .. VERY_HIGH=500)
                    String nm = v.getName() == null ? "" : v.getName().toLowerCase(Locale.US);
                    if (nm.contains("network")) score += 300;
                    if (v.isNetworkConnectionRequired()) score += 100;
                    if (nm.contains("local")) score -= 50;
                    if (score > bestScore) {
                        bestScore = score;
                        best = v;
                    }
                }
                if (best != null) t.setVoice(best);
            } catch (Throwable ignored) {
            }
            t.setPitch(1.0f);
            t.setSpeechRate(0.97f);
        } catch (Throwable ignored) {
        }
    }

    // ------------------------------------------------------------------ notification
    static void updateNotification(Context ctx) {
        if (ctx == null) return;
        Context c = ctx.getApplicationContext();
        NotificationManager nm = (NotificationManager) c.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return;
        boolean show = running || pending != null || AgentOverlay.isShowing() || resumableRecord(c) != null;
        if (!show) {
            try {
                nm.cancel(NOTIF_ID);
            } catch (Throwable ignored) {
            }
            return;
        }
        init(c);
        try {
            Intent open = new Intent(c, AgentActionReceiver.class).setAction("com.deep.phone.AGENT_PANEL");
            PendingIntent content = PendingIntent.getBroadcast(c, 10, open,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            PendingIntent voice = PendingIntent.getActivity(c, 11, new Intent(c, AgentVoiceActivity.class),
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            Notification.Builder b;
            if (Build.VERSION.SDK_INT >= 26) {
                b = new Notification.Builder(c, CH_AGENT);
            } else {
                b = new Notification.Builder(c);
            }
            String title = "Deep Agent";
            String textLine;
            Pending p = pending;
            JSONObject rz = (running || pending != null) ? null : resumableRecord(c);
            if (p != null) {
                title = "Deep Agent — confirm chahiye";
                textLine = p.confirmText + " · haan bolo ya wahi command dobara bolo";
            } else if (running) {
                String g = goal == null ? "" : goal;
                if (g.length() > 70) g = g.substring(0, 70) + "…";
                title = "Deep Agent — " + ("thinking".equals(state) ? "soch raha hoon…" : "kar raha hoon…");
                textLine = g;
            } else if (rz != null) {
                String g = rz.optString("goal", "");
                if (g.length() > 70) g = g.substring(0, 70) + "…";
                title = "Deep Agent — task adhura tha (step " + rz.optInt("steps", 0) + ")";
                textLine = g + " · Resume dabao ya discard karo";
            } else {
                textLine = "Ready — bubble tap karke bolo";
            }
            b.setSmallIcon(android.R.drawable.ic_btn_speak_now)
                    .setContentTitle(title)
                    .setContentText(textLine)
                    .setStyle(new Notification.BigTextStyle().bigText(textLine))
                    .setContentIntent(content)
                    .setOnlyAlertOnce(true)
                    .setShowWhen(false)
                    .setOngoing(running || pending != null)
                    .setAutoCancel(false);
            if (Build.VERSION.SDK_INT < 26) {
                b.setPriority(Notification.PRIORITY_LOW);
            }
            if (p != null) {
                Intent ci = new Intent(c, AgentActionReceiver.class).setAction("com.deep.phone.AGENT_CONFIRM");
                Intent xi = new Intent(c, AgentActionReceiver.class).setAction("com.deep.phone.AGENT_CANCEL");
                b.addAction(new Notification.Action.Builder(null, "Haan, karo",
                        PendingIntent.getBroadcast(c, 12, ci, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE)).build());
                b.addAction(new Notification.Action.Builder(null, "Cancel",
                        PendingIntent.getBroadcast(c, 13, xi, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE)).build());
            } else if (running) {
                Intent si = new Intent(c, AgentActionReceiver.class).setAction("com.deep.phone.AGENT_STOP");
                b.addAction(new Notification.Action.Builder(null, "Stop",
                        PendingIntent.getBroadcast(c, 14, si, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE)).build());
            } else if (rz != null) {
                Intent ri = new Intent(c, AgentActionReceiver.class).setAction("com.deep.phone.AGENT_RESUME");
                Intent di = new Intent(c, AgentActionReceiver.class).setAction("com.deep.phone.AGENT_DISCARD");
                b.addAction(new Notification.Action.Builder(null, "▶ Resume",
                        PendingIntent.getBroadcast(c, 15, ri, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE)).build());
                b.addAction(new Notification.Action.Builder(null, "Discard",
                        PendingIntent.getBroadcast(c, 16, di, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE)).build());
            } else {
                b.addAction(new Notification.Action.Builder(null, "Bolo", voice).build());
            }
            nm.notify(NOTIF_ID, b.build());
        } catch (Throwable e) {
            // POST_NOTIFICATIONS not granted or similar: the bubble still works
        }
    }
}
