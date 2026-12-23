package com.deep.phone;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;
import android.provider.Settings;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;

/**
 * 0.34.3 self-update: when the paired PC has a newer APK (reported in the idle poll or fetched on demand), the phone
 * downloads it itself from <base>/app.apk, verifies size + SHA-256 and hands it to Android's PackageInstaller.
 * DeepAgentService tries to confirm the system install dialog automatically ("Update"/"Install"); if the system blocks
 * that, the dialog stays for one tap. "Install unknown apps" permission is needed once and the app opens its settings.
 */
final class SelfUpdater {
    static final String ACTION_INSTALL_RESULT = "com.deep.phone.INSTALL_RESULT";
    private static final String TAG = "DeepAgent";
    private static final int NOTIF_ID = 47212;
    private static final String CHANNEL = "deep_agent";
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final Object LOCK = new Object();

    private static volatile boolean busy = false;
    private static volatile String status = "idle";
    private static volatile String message = "";
    private static volatile String offeredName = "";
    private static volatile int offeredCode = 0;
    private static volatile String offeredSha = "";
    private static volatile long offeredSize = 0;
    private static volatile long offeredAt = 0;
    private static volatile long autoUntil = 0;
    private static volatile int lastResult = -1;
    private static volatile long lastAttemptAt = 0;
    private static volatile int lastAttemptCode = 0;
    private static volatile long failUntil = 0;
    private static volatile int failCode = 0;
    private static volatile int lastLoggedOffer = 0;

    private SelfUpdater() {
    }

    static int installedCode(Context ctx) {
        try {
            PackageInfo pi = ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0);
            return pi.versionCode;
        } catch (Throwable e) {
            return 0;
        }
    }

    static String installedName(Context ctx) {
        try {
            PackageInfo pi = ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0);
            return pi.versionName == null ? "" : pi.versionName;
        } catch (Throwable e) {
            return "";
        }
    }

    static boolean canInstall(Context ctx) {
        try {
            return Build.VERSION.SDK_INT < 26 || ctx.getPackageManager().canRequestPackageInstalls();
        } catch (Throwable e) {
            return false;
        }
    }

    static boolean autoConfirmActive() {
        return SystemClock.uptimeMillis() < autoUntil;
    }

    static void noteAutoConfirmed() {
        status = "confirming";
        Log.i(TAG, "update dialog auto-confirmed");
        message = "System install dialog confirm ho raha hai…";
        autoUntil = Math.min(autoUntil, SystemClock.uptimeMillis() + 90000);
    }

    static JSONObject statusJson(Context ctx) {
        JSONObject o = new JSONObject();
        try {
            o.put("installed_name", installedName(ctx));
            o.put("installed_code", installedCode(ctx));
            o.put("offered_name", offeredName);
            o.put("offered_code", offeredCode);
            o.put("offered_at", offeredAt);
            o.put("busy", busy);
            o.put("status", status);
            o.put("message", message);
            o.put("can_install", canInstall(ctx));
            o.put("auto_confirm", autoConfirmActive());
            o.put("last_result", lastResult);
        } catch (Throwable ignored) {
        }
        return o;
    }

    private static void set(String st, String msg) {
        status = st;
        message = msg == null ? "" : msg;
    }

    private static void toast(final Context ctx, final String msg) {
        try {
            MAIN.post(new Runnable() {
                public void run() {
                    try {
                        Toast.makeText(ctx, msg, Toast.LENGTH_LONG).show();
                    } catch (Throwable ignored) {
                    }
                }
            });
        } catch (Throwable ignored) {
        }
    }

    static void openInstallPermissionSettings(Context ctx) {
        try {
            Intent i;
            if (Build.VERSION.SDK_INT >= 26) {
                i = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + ctx.getPackageName()));
            } else {
                i = new Intent(Settings.ACTION_SECURITY_SETTINGS);
            }
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            ctx.startActivity(i);
        } catch (Throwable e) {
            try {
                ctx.startActivity(new Intent(Settings.ACTION_SECURITY_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            } catch (Throwable ignored) {
            }
        }
    }

    /** Called from the ScreenStreamer idle poll (autoStart=true) or from a manual check. */
    static void onUpdateInfo(final Context ctx, JSONObject info, boolean autoStart) {
        if (ctx == null || info == null) return;
        try {
            int code = info.optInt("version_code", 0);
            String name = info.optString("version_name", "");
            if (code <= 0) return;
            synchronized (LOCK) {
                offeredName = name;
                offeredCode = code;
                offeredSha = info.optString("sha256", "");
                offeredSize = info.optLong("size", 0);
                offeredAt = System.currentTimeMillis();
            }
            if (code <= installedCode(ctx)) {
                if ("available".equals(status) || "need_permission".equals(status)) set("idle", "");
                return;
            }
            if (failCode != 0 && code != failCode) {
                failUntil = 0;
                failCode = 0;
            }
            if (lastLoggedOffer != code) {
                lastLoggedOffer = code;
                Log.i(TAG, "update offered: v" + name + " code=" + code + " installed=" + installedCode(ctx));
            }
            boolean push = autoStart || info.optBoolean("push", false) || info.optBoolean("auto", false);
            if (!push) {
                if (!busy) {
                    set("available", "Update v" + name + " available");
                    notifyAvailable(ctx, name, code, false);
                }
                return;
            }
            if (busy) return;
            if (!canInstall(ctx)) {
                long now = SystemClock.uptimeMillis();
                if (lastAttemptCode == code && now - lastAttemptAt < 30000) return;
                lastAttemptCode = code;
                lastAttemptAt = now;
                set("need_permission", "Update v" + name + " ke liye Deep ko 'Install unknown apps' allow karo");
                notifyAvailable(ctx, name, code, true);
                return;
            }
            long now = SystemClock.uptimeMillis();
            if (now < failUntil) return;   // cancelled / failed recently: don't pop the installer again automatically
            if (lastAttemptCode == code && now - lastAttemptAt < 60000 && !"success".equals(status)) return;
            startInstall(ctx, false);
        } catch (Throwable ignored) {
        }
    }

    private static void notifyAvailable(Context ctx, String name, int code, boolean needPermission) {
        try {
            NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm == null) return;
            if (Build.VERSION.SDK_INT >= 26) {
                NotificationChannel ch = new NotificationChannel(CHANNEL, "Deep Agent", NotificationManager.IMPORTANCE_DEFAULT);
                ch.setDescription("Deep phone agent status & app updates");
                nm.createNotificationChannel(ch);
            }
            Intent open = new Intent(ctx, MainActivity.class);
            open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
            open.putExtra("update_now", true);
            PendingIntent pi = PendingIntent.getActivity(ctx, 23, open, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            Notification.Builder b = Build.VERSION.SDK_INT >= 26 ? new Notification.Builder(ctx, CHANNEL) : new Notification.Builder(ctx);
            b.setSmallIcon(android.R.drawable.stat_sys_download)
                    .setContentTitle("Deep update v" + name + " ready")
                    .setContentText(needPermission ? "Tap karo — 'Install unknown apps' allow karke update karo"
                            : "Tap karo — Deep khud download karke install karega")
                    .setContentIntent(pi).setAutoCancel(true);
            nm.notify(NOTIF_ID, b.build());
        } catch (Throwable ignored) {
        }
    }

    /** Bridge "Update now": ask the PC for update info; if newer → download + install. */
    static String refreshAndStart(Context ctx) {
        JSONObject out = new JSONObject();
        try {
            if (!canInstall(ctx)) {
                openInstallPermissionSettings(ctx);
                set("need_permission", "Pehle 'Install unknown apps' me Deep ko allow karo, phir Update dabao");
                out.put("ok", false);
                out.put("need_permission", true);
                out.put("message", message);
                return out.toString();
            }
            JSONObject info = fetchUpdateInfo(ctx);
            if (info == null) {
                out.put("ok", false);
                out.put("message", "PC se update info nahi mili (paired + online check karo)");
                return out.toString();
            }
            int code = info.optInt("version_code", 0);
            if (code <= installedCode(ctx)) {
                set("idle", "Already latest v" + installedName(ctx));
                out.put("ok", true);
                out.put("update_available", false);
                out.put("message", "App already latest hai (v" + installedName(ctx) + ")");
                return out.toString();
            }
            onUpdateInfo(ctx, info, false);
            startInstall(ctx, true);
            out.put("ok", true);
            out.put("update_available", true);
            out.put("version_name", info.optString("version_name", ""));
            out.put("message", "Update v" + info.optString("version_name", "") + " download shuru…");
            return out.toString();
        } catch (Throwable e) {
            try {
                out.put("ok", false);
                out.put("message", "Update check fail: " + e.getClass().getSimpleName());
            } catch (Throwable ignored) {
            }
            return out.toString();
        }
    }

    static JSONObject fetchUpdateInfo(Context ctx) {
        HttpURLConnection c = null;
        try {
            String base = AgentApi.baseUrl(ctx);
            String tok = AgentApi.token(ctx);
            if (base == null || base.isEmpty() || tok == null || tok.isEmpty()) return null;
            URL u = new URL(base.replaceAll("/+$", "") + "/api/phone/update-info");
            c = (HttpURLConnection) u.openConnection();
            c.setConnectTimeout(8000);
            c.setReadTimeout(8000);
            c.setRequestMethod("GET");
            c.setRequestProperty("X-Deep-Token", tok);
            int code = c.getResponseCode();
            if (code != 200) return null;
            StringBuilder sb = new StringBuilder();
            try (BufferedReader br = new BufferedReader(new InputStreamReader(c.getInputStream(), "UTF-8"))) {
                String line;
                while ((line = br.readLine()) != null) sb.append(line);
            }
            JSONObject o = new JSONObject(sb.toString());
            return o.optBoolean("ok", false) ? o : null;
        } catch (Throwable e) {
            return null;
        } finally {
            try {
                if (c != null) c.disconnect();
            } catch (Throwable ignored) {
            }
        }
    }

    static void startInstall(final Context ctx, boolean force) {
        if (ctx == null) return;
        final Context c = ctx.getApplicationContext();
        final String name;
        final String sha;
        final long size;
        synchronized (LOCK) {
            if (busy) {
                toast(c, "Update already chal raha hai…");
                return;
            }
            if (offeredCode <= installedCode(c) || offeredName.isEmpty()) {
                toast(c, "Abhi koi naya update nahi hai");
                return;
            }
            if (!canInstall(c)) {
                set("need_permission", "Deep ko 'Install unknown apps' permission do");
                openInstallPermissionSettings(c);
                return;
            }
            busy = true;
            lastAttemptAt = SystemClock.uptimeMillis();
            lastAttemptCode = offeredCode;
            name = offeredName;
            sha = offeredSha;
            size = offeredSize;
        }
        set("downloading", "Update v" + name + " download ho raha hai…");
        Log.i(TAG, "update start: v" + name + " code=" + offeredCode);
        Thread t = new Thread(new Runnable() {
            public void run() {
                downloadAndInstall(c, name, sha, size);
            }
        }, "deep-updater");
        t.setDaemon(true);
        t.start();
    }

    private static void downloadAndInstall(Context ctx, String name, String sha, long size) {
        File tmp = new File(ctx.getCacheDir(), "deep-update.apk");
        try {
            String base = AgentApi.baseUrl(ctx);
            if (base == null || base.isEmpty()) throw new IllegalStateException("Phone paired nahi hai");
            URL u = new URL(base.replaceAll("/+$", "") + "/app.apk");
            HttpURLConnection c = (HttpURLConnection) u.openConnection();
            c.setConnectTimeout(10000);
            c.setReadTimeout(25000);
            c.setRequestProperty("Accept", "*/*");
            int code = c.getResponseCode();
            if (code != 200) throw new IllegalStateException("HTTP " + code);
            MessageDigest md = (sha != null && !sha.isEmpty()) ? MessageDigest.getInstance("SHA-256") : null;
            long total = 0;
            try (InputStream in = c.getInputStream(); FileOutputStream out = new FileOutputStream(tmp)) {
                byte[] buf = new byte[65536];
                int n;
                while ((n = in.read(buf)) > 0) {
                    out.write(buf, 0, n);
                    total += n;
                    if (md != null) md.update(buf, 0, n);
                }
            }
            c.disconnect();
            if (total < 100000) throw new IllegalStateException("APK chhota hai (" + total + " bytes)");
            if (size > 0 && total != size) throw new IllegalStateException("size mismatch " + total + " != " + size);
            if (md != null) {
                byte[] d = md.digest();
                StringBuilder sb = new StringBuilder();
                for (byte x : d) sb.append(String.format("%02x", x));
                if (!sb.toString().equalsIgnoreCase(sha)) throw new IllegalStateException("SHA-256 mismatch");
            }
            Log.i(TAG, "update downloaded " + total + " bytes, sha ok");
            PackageInstaller installer = ctx.getPackageManager().getPackageInstaller();
            PackageInstaller.SessionParams sp = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
            if (Build.VERSION.SDK_INT >= 31) {
                try {
                    sp.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_REQUIRED);
                } catch (Throwable ignored) {
                }
            }
            int sid = installer.createSession(sp);
            PackageInstaller.Session session = null;
            try {
                session = installer.openSession(sid);
                try (InputStream in = new FileInputStream(tmp); OutputStream out = session.openWrite("base.apk", 0, total)) {
                    byte[] buf = new byte[65536];
                    int n;
                    while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
                    out.flush();
                    try {
                        session.fsync(out);
                    } catch (Throwable ignored) {
                    }
                }
                Intent cb = new Intent(ctx, UpdateResultReceiver.class).setAction(ACTION_INSTALL_RESULT).putExtra("sid", sid);
                PendingIntent pi = PendingIntent.getBroadcast(ctx, 42, cb,
                        PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_MUTABLE);
                autoUntil = SystemClock.uptimeMillis() + 120000;
                set("installing", "Installer khul raha hai…");
                session.commit(pi.getIntentSender());
            } catch (Throwable e) {
                try {
                    if (session != null) session.abandon();
                } catch (Throwable ignored) {
                }
                throw e;
            } finally {
                try {
                    if (session != null) session.close();
                } catch (Throwable ignored) {
                }
            }
            Log.i(TAG, "update session committed id=" + sid);
            try {
                DeepAgentService svc = DeepAgentService.get();
                if (svc != null) svc.startInstallWatch();
            } catch (Throwable ignored) {
            }
            toast(ctx, "Update v" + name + " install ho raha hai…");
        } catch (Throwable e) {
            lastResult = -2;
            busy = false;
            autoUntil = 0;
            String why = e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage();
            set("failed", "Update fail: " + why);
            Log.i(TAG, "update failed: " + why);
            toast(ctx, "Update fail: " + why);
        } finally {
            try {
                if (tmp.exists()) tmp.delete();
            } catch (Throwable ignored) {
            }
        }
    }

    static void onInstallResult(Context ctx, Intent intent) {
        try {
            int st = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
            String msg = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
            Log.i(TAG, "update result status=" + st + " msg=" + msg);
            lastResult = st;
            if (st == PackageInstaller.STATUS_PENDING_USER_ACTION) {
                set("confirm", "Install confirm dialog…");
                Intent confirm = null;
                try {
                    confirm = intent.getParcelableExtra(Intent.EXTRA_INTENT);
                } catch (Throwable ignored) {
                }
                if (confirm != null) {
                    confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                    try {
                        ctx.startActivity(confirm);
                    } catch (Throwable ignored) {
                    }
                }
                autoUntil = SystemClock.uptimeMillis() + 120000;
                try {
                    DeepAgentService svc = DeepAgentService.get();
                    if (svc != null) svc.startInstallWatch();
                } catch (Throwable ignored) {
                }
            } else if (st == PackageInstaller.STATUS_SUCCESS) {
                set("success", "Update ho gaya");
                autoUntil = 0;
                busy = false;
                toast(ctx, "Deep update ho gaya ✓");
            } else {
                set("failed", "Install fail: " + (msg == null ? ("code " + st) : msg));
                autoUntil = 0;
                busy = false;
                if (offeredCode > 0) {
                    failCode = offeredCode;
                    failUntil = SystemClock.uptimeMillis() + 15 * 60 * 1000;
                }
                toast(ctx, "Update install nahi hua: " + (msg == null ? ("code " + st) : msg));
            }
        } catch (Throwable ignored) {
        }
    }
}
