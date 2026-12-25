package com.deep.phone;

import android.Manifest;
import android.annotation.TargetApi;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Activity;
import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.content.ClipData;
import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.provider.MediaStore;
import android.util.Log;
import android.webkit.MimeTypeMap;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.Iterator;
import java.util.List;

/**
 * 0.44.0 (APK 0.33.0): auto-save files delivered by Deep to {{Downloads\DeepPhone}} onto the phone itself and
 * auto-open the newest new file.
 *
 * Android 10+ (API 29+): saved into the public Downloads/DeepPhone folder via MediaStore — no storage permission,
 * visible in the Files app and openable straight from Deep Phone. Android 8-9 (API 24-28): saved into the app's
 * external Downloads/DeepPhone folder and opened through DeepFileProvider (content://com.deep.phone.files/...).
 *
 * Sync is triggered while the page is open/foreground (JS polls /api/state every 3 s and calls DeepApp.syncFiles
 * on new "Files ready" notifications, plus on app resume and the Files tab), so new reports appear on the phone
 * within seconds and open automatically when "Auto-open newest" is ON.
 */
public class DeepFileSync {
    static final String TAG = "DeepFileSync";
    static final String PREFS = "deep_file_sync";
    static final String K_INDEX = "index";
    static final String K_AUTO_SAVE = "auto_save";
    static final String K_AUTO_OPEN = "auto_open";
    static final String K_LAST_AT = "last_sync_at";
    static final String K_LAST_MSG = "last_message";
    static final String K_FG_SYNC = "fg_sync";  // 0.46.0: optional 24x7 foreground-service sync toggle
    static final String K_DEVICE_ID = "device_id";  // 0.46.0: stable device id sent as X-Deep-Device (portal device management)
    static final long MAX_FILE_BYTES = 80L * 1024L * 1024L;
    static final int MAX_FILES_PER_SYNC = 30;
    public static final String PUBLIC_FOLDER = "DeepPhone";
    public static final String PROVIDER_AUTH = "com.deep.phone.files";
    private static final Object SYNC_GUARD = new Object();
    private static volatile boolean syncing = false;

    static SharedPreferences prefs(Context ctx) {
        return ctx.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static boolean autoSave(Context ctx) {
        return prefs(ctx).getBoolean(K_AUTO_SAVE, true);
    }

    static boolean autoOpen(Context ctx) {
        return prefs(ctx).getBoolean(K_AUTO_OPEN, true);
    }

    static void setAutoSave(Context ctx, boolean on) {
        prefs(ctx).edit().putBoolean(K_AUTO_SAVE, on).apply();
    }

    static void setAutoOpen(Context ctx, boolean on) {
        prefs(ctx).edit().putBoolean(K_AUTO_OPEN, on).apply();
    }

    /** 0.46.0: optional persistent foreground-service sync (default OFF; battery-friendly JobScheduler stays on). */
    static boolean fgSync(Context ctx) {
        return prefs(ctx).getBoolean(K_FG_SYNC, false);
    }

    static void setFgSync(Context ctx, boolean on) {
        prefs(ctx).edit().putBoolean(K_FG_SYNC, on).apply();
    }

    /** 0.46.0: stable random device id so the PC can list / revoke this phone. */
    static String deviceId(Context ctx) {
        SharedPreferences sp = prefs(ctx);
        String id = sp.getString(K_DEVICE_ID, "");
        if (id == null || id.length() < 8) {
            id = "dev-" + java.util.UUID.randomUUID().toString().replace("-", "").substring(0, 16);
            sp.edit().putString(K_DEVICE_ID, id).apply();
        }
        return id;
    }

    static String deviceName() {
        String m = Build.MANUFACTURER == null ? "" : Build.MANUFACTURER.trim();
        String n = Build.MODEL == null ? "Android" : Build.MODEL.trim();
        if (!m.isEmpty() && !n.toLowerCase().startsWith(m.toLowerCase())) n = m + " " + n;
        return n;
    }

    static JSONObject index(Context ctx) {
        try {
            return new JSONObject(prefs(ctx).getString(K_INDEX, "{}"));
        } catch (Throwable e) {
            return new JSONObject();
        }
    }

    static void saveIndex(Context ctx, JSONObject idx) {
        prefs(ctx).edit().putString(K_INDEX, idx.toString()).apply();
    }

    static String mimeOf(String name) {
        String n = name == null ? "" : name.toLowerCase();
        int dot = n.lastIndexOf('.');
        String ext = dot >= 0 ? n.substring(dot + 1) : "";
        switch (ext) {
            case "pdf": return "application/pdf";
            case "docx": return "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
            case "doc": return "application/msword";
            case "xlsx": return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
            case "xls": return "application/vnd.ms-excel";
            case "pptx": return "application/vnd.openxmlformats-officedocument.presentationml.presentation";
            case "ppt": return "application/vnd.ms-powerpoint";
            case "csv": return "text/csv";
            case "txt": case "md": case "log": return "text/plain";
            case "json": return "application/json";
            case "zip": return "application/zip";
            case "rtf": return "application/rtf";
            case "png": return "image/png";
            case "jpg": case "jpeg": return "image/jpeg";
            default:
                String m = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext);
                return m != null ? m : "application/octet-stream";
        }
    }

    static String safeName(String raw) {
        String base = raw == null ? "" : raw.replace('\\', '/');
        int slash = base.lastIndexOf('/');
        if (slash >= 0) base = base.substring(slash + 1);
        base = base.replaceAll("[^A-Za-z0-9._ ()\\-\\u0900-\\u097F]+", "_");
        base = base.replaceAll("\\.{2,}", ".");
        base = base.trim();
        while (base.startsWith(".")) base = base.substring(1);
        if (base.isEmpty()) base = "file.bin";
        return base.length() > 110 ? base.substring(base.length() - 110) : base;
    }

    static JSONObject settingsJson(Context ctx) {
        JSONObject o = new JSONObject();
        try {
            o.put("ok", true);
            o.put("auto_save", autoSave(ctx));
            o.put("auto_open", autoOpen(ctx));
            o.put("fg_sync", fgSync(ctx));
            o.put("device_id", deviceId(ctx));
            o.put("public_folder", Build.VERSION.SDK_INT >= 29);
            o.put("folder", Build.VERSION.SDK_INT >= 29 ? "Download/" + PUBLIC_FOLDER : "DeepPhone (app storage)");
            o.put("saved", index(ctx));
            o.put("last_sync_at", prefs(ctx).getLong(K_LAST_AT, 0L));
            o.put("last_message", prefs(ctx).getString(K_LAST_MSG, ""));
            o.put("syncing", syncing);
        } catch (Throwable ignored) {
        }
        return o;
    }

    static String statusJson(Context ctx) {
        return settingsJson(ctx).toString();
    }

    static boolean notificationAllowed(Context ctx) {
        return Build.VERSION.SDK_INT < 33
                || ctx.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED;
    }

    /** 0.46.0 sync health for the Files tab: why did a notification/sync not happen? [[0.46.0 sync diagnostics]] */
    static JSONObject diagnosticsJson(Context ctx) {
        JSONObject o = new JSONObject();
        try {
            SharedPreferences sp = prefs(ctx);
            o.put("ok", true);
            o.put("auto_save", autoSave(ctx));
            o.put("auto_open", autoOpen(ctx));
            o.put("fg_sync", fgSync(ctx));
            o.put("fg_service_running", DeepSyncService.isRunning());
            o.put("notification_allowed", notificationAllowed(ctx));
            o.put("job_scheduled", false);
            if (Build.VERSION.SDK_INT >= 24) {
                try {
                    JobScheduler js = (JobScheduler) ctx.getSystemService(Context.JOB_SCHEDULER_SERVICE);
                    o.put("job_scheduled", js != null && js.getPendingJob(DeepFileJob.JOB_ID) != null);
                } catch (Throwable ignored) {
                }
            }
            o.put("saved_count", index(ctx).length());
            o.put("last_sync_at", sp.getLong(K_LAST_AT, 0L));
            o.put("last_message", sp.getString(K_LAST_MSG, ""));
            o.put("device_id", deviceId(ctx));
            o.put("device_name", deviceName());
        } catch (Throwable ignored) {
        }
        return o;
    }

    // ------------------------------------------------------------------ network helpers
    static String readAll(InputStream in) throws Exception {
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        int n;
        while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
        return new String(bos.toByteArray(), StandardCharsets.UTF_8);
    }

    static String trimBase(String origin) {
        String o = origin == null ? "" : origin.trim();
        while (o.endsWith("/")) o = o.substring(0, o.length() - 1);
        if (!(o.startsWith("http://") || o.startsWith("https://"))) return "";
        return o;
    }

    static JSONObject fetchFiles(Context ctx, String base, String token) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(base + "/api/files").openConnection();
        c.setConnectTimeout(5000);
        c.setReadTimeout(9000);
        c.setRequestProperty("X-Deep-Token", token);
        c.setRequestProperty("X-Deep-Device", deviceId(ctx));
        c.setRequestProperty("X-Deep-Device-Name", deviceName().replaceAll("[^\\x20-\\x7E]", "?"));
        c.setRequestProperty("Accept", "application/json");
        try {
            int code = c.getResponseCode();
            if (code != 200) throw new Exception("files HTTP " + code);
            return new JSONObject(readAll(c.getInputStream()));
        } finally {
            c.disconnect();
        }
    }

    // ------------------------------------------------------------------ storage helpers
    static File legacyDir(Context ctx) {
        File base = ctx.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS);
        if (base == null) base = new File(ctx.getFilesDir(), "files");
        File d = new File(base, PUBLIC_FOLDER);
        if (!d.exists()) d.mkdirs();
        return d;
    }

    static String[] saveLegacy(Context ctx, String name, String mime, InputStream in, long expect) throws Exception {
        File dir = legacyDir(ctx);
        File target = new File(dir, name);
        File tmp = new File(dir, name + ".part");
        long total = 0;
        try (OutputStream out = new FileOutputStream(tmp)) {
            byte[] buf = new byte[16384];
            int n;
            while ((n = in.read(buf)) > 0) {
                total += n;
                if (total > MAX_FILE_BYTES + 5L) throw new Exception("file too large");
                out.write(buf, 0, n);
            }
            out.flush();
        } catch (Exception e) {
            try { tmp.delete(); } catch (Throwable ignored) {}
            throw e;
        }
        if (expect > 0 && total != expect) {
            try { tmp.delete(); } catch (Throwable ignored) {}
            throw new Exception("size mismatch (" + total + " vs " + expect + ")");
        }
        if (target.exists()) {
            try { target.delete(); } catch (Throwable ignored) {}
        }
        if (!tmp.renameTo(target)) {
            try { tmp.delete(); } catch (Throwable ignored) {}
            throw new Exception("rename failed");
        }
        String uri = "content://" + PROVIDER_AUTH + "/" + Uri.encode(name);
        return new String[]{uri, "DeepPhone (app storage)/" + name};
    }

    @TargetApi(29)
    static String[] saveMediaStore(Context ctx, String name, String mime, InputStream in, long expect) throws Exception {
        ContentResolver cr = ctx.getContentResolver();
        Uri collection = MediaStore.Downloads.EXTERNAL_CONTENT_URI;
        String rel = Environment.DIRECTORY_DOWNLOADS + "/" + PUBLIC_FOLDER + "/";
        // Remember older copies with the exact same name in our folder; delete them only after the new copy is complete.
        final List<Long> oldIds = new ArrayList<>();
        try {
            Cursor c = cr.query(collection, new String[]{MediaStore.Downloads._ID},
                    MediaStore.Downloads.DISPLAY_NAME + "=? AND " + MediaStore.Downloads.RELATIVE_PATH + "=?",
                    new String[]{name, rel}, null);
            if (c != null) {
                while (c.moveToNext()) oldIds.add(c.getLong(0));
                c.close();
            }
        } catch (Throwable ignored) {
        }
        ContentValues v = new ContentValues();
        // 0.46.0: insert under a unique temp name, then rename to the real name after old copies are deleted —
        // MediaStore no longer auto-renames the fresh copy to "Name (1).ext" when a same-name file already exists.
        String tmpName = "deep-tmp-" + System.currentTimeMillis() + "-" + name;
        v.put(MediaStore.Downloads.DISPLAY_NAME, tmpName);
        v.put(MediaStore.Downloads.MIME_TYPE, mime);
        v.put(MediaStore.Downloads.RELATIVE_PATH, rel);
        v.put(MediaStore.Downloads.IS_PENDING, 1);
        Uri item = cr.insert(collection, v);
        if (item == null) throw new Exception("MediaStore insert failed");
        long total = 0;
        try (OutputStream out = cr.openOutputStream(item, "w")) {
            if (out == null) throw new Exception("openOutputStream failed");
            byte[] buf = new byte[16384];
            int n;
            while ((n = in.read(buf)) > 0) {
                total += n;
                if (total > MAX_FILE_BYTES + 5L) throw new Exception("file too large");
                out.write(buf, 0, n);
            }
            out.flush();
        } catch (Exception e) {
            try { cr.delete(item, null, null); } catch (Throwable ignored) {}
            throw e;
        }
        if (expect > 0 && total != expect) {
            try { cr.delete(item, null, null); } catch (Throwable ignored) {}
            throw new Exception("size mismatch (" + total + " vs " + expect + ")");
        }
        ContentValues done = new ContentValues();
        done.put(MediaStore.Downloads.IS_PENDING, 0);
        try { cr.update(item, done, null, null); } catch (Throwable ignored) {}
        long newId = -1L;
        try { newId = ContentUris.parseId(item); } catch (Throwable ignored) {}
        for (Long id : oldIds) {
            if (id != null && id != newId) {
                try {
                    cr.delete(MediaStore.Downloads.EXTERNAL_CONTENT_URI.buildUpon().appendPath(String.valueOf(id)).build(),
                            null, null);
                } catch (Throwable ignored) {
                }
            }
        }
        // rename the pending-off row to the real display name (MediaProvider moves the file on disk)
        try {
            ContentValues rename = new ContentValues();
            rename.put(MediaStore.Downloads.DISPLAY_NAME, name);
            rename.put(MediaStore.Downloads.TITLE, name);
            int changed = cr.update(item, rename, null, null);
            Log.i(TAG, "media rename " + tmpName + " -> " + name + " changed=" + changed);
        } catch (Throwable e) {
            Log.w(TAG, "media rename failed: " + e.getMessage());
        }
        return new String[]{item.toString(), "Download/" + PUBLIC_FOLDER + "/" + name};
    }

    static String[] downloadAndSave(Context ctx, String base, String token, String name, long expect) throws Exception {
        String url = base + "/api/files/download?name=" + URLEncoder.encode(name, "UTF-8");
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(6000);
        c.setReadTimeout(20000);
        c.setRequestProperty("X-Deep-Token", token);
        c.setRequestProperty("X-Deep-Device", deviceId(ctx));
        try {
            int code = c.getResponseCode();
            if (code != 200) throw new Exception("download HTTP " + code);
            InputStream in = c.getInputStream();
            String mime = mimeOf(name);
            if (Build.VERSION.SDK_INT >= 29) return saveMediaStore(ctx, name, mime, in, expect);
            return saveLegacy(ctx, name, mime, in, expect);
        } finally {
            c.disconnect();
        }
    }

    // ------------------------------------------------------------------ core sync
    static JSONObject doSync(Context ctx, String origin, String token, boolean manual) {
        JSONObject out = new JSONObject();
        JSONArray saved = new JSONArray();
        JSONArray failed = new JSONArray();
        synchronized (SYNC_GUARD) {
            if (syncing) {
                try {
                    out.put("ok", true);
                    out.put("busy", true);
                    out.put("saved", saved);
                    out.put("failed", failed);
                    out.put("saved_count", 0);
                } catch (Throwable ignored) {}
                return out;
            }
            syncing = true;
        }
        try {
            String base = trimBase(origin);
            if (base.isEmpty() || token == null || token.trim().isEmpty()) {
                out.put("ok", false);
                out.put("error", "Paired PC link nahi mila.");
                out.put("saved", saved);
                out.put("failed", failed);
                return out;
            }
            if (!manual && !autoSave(ctx)) {
                out.put("ok", true);
                out.put("skipped", true);
                out.put("saved", saved);
                out.put("failed", failed);
                return out;
            }
            JSONObject resp = fetchFiles(ctx, base, token.trim());
            JSONArray files = resp.optJSONArray("files");
            List<JSONObject> items = new ArrayList<>();
            if (files != null) {
                for (int i = 0; i < files.length(); i++) {
                    JSONObject f = files.optJSONObject(i);
                    if (f != null) items.add(f);
                }
            }
            Collections.sort(items, new Comparator<JSONObject>() {
                @Override
                public int compare(JSONObject a, JSONObject b) {
                    double ma = a.optDouble("mtime", 0), mb = b.optDouble("mtime", 0);
                    return Double.compare(mb, ma);
                }
            });
            JSONObject idx = index(ctx);
            int done = 0;
            for (JSONObject f : items) {
                if (done >= MAX_FILES_PER_SYNC) break;
                String name = safeName(f.optString("name", ""));
                long size = f.optLong("size", -1);
                double mtime = f.optDouble("mtime", 0);
                JSONObject prev = idx.optJSONObject(name);
                if (prev != null) {
                    boolean same = prev.optLong("size", -1) == size && Math.abs(prev.optDouble("mtime", -9) - mtime) < 0.15;
                    if (same) continue;
                }
                if (size <= 0 || size > MAX_FILE_BYTES) {
                    JSONObject e = new JSONObject();
                    e.put("name", name);
                    e.put("error", size <= 0 ? "empty file" : "file > 80 MB");
                    failed.put(e);
                    continue;
                }
                try {
                    String[] loc = downloadAndSave(ctx, base, token.trim(), f.optString("name", name), size);
                    JSONObject entry = new JSONObject();
                    entry.put("size", size);
                    entry.put("mtime", mtime);
                    entry.put("uri", loc[0]);
                    entry.put("path", loc[1]);
                    entry.put("savedAt", System.currentTimeMillis());
                    entry.put("opened", false);
                    idx.put(name, entry);
                    JSONObject s = new JSONObject();
                    s.put("name", name);
                    s.put("size", size);
                    s.put("mtime", mtime);
                    s.put("uri", loc[0]);
                    s.put("path", loc[1]);
                    saved.put(s);
                    done++;
                } catch (Exception e) {
                    Log.w(TAG, "download failed for " + name + ": " + e.getMessage());
                    JSONObject err = new JSONObject();
                    err.put("name", name);
                    err.put("error", String.valueOf(e.getMessage()));
                    failed.put(err);
                }
            }
            // keep the index bounded
            if (idx.length() > 400) {
                JSONObject trimmed = new JSONObject();
                List<String> keys = new ArrayList<>();
                Iterator<String> it = idx.keys();
                while (it.hasNext()) keys.add(it.next());
                final JSONObject sortIdx = idx;
                Collections.sort(keys, new Comparator<String>() {
                    @Override
                    public int compare(String a, String b) {
                        return Double.compare(sortIdx.optJSONObject(b) == null ? 0 : sortIdx.optJSONObject(b).optDouble("savedAt", 0),
                                sortIdx.optJSONObject(a) == null ? 0 : sortIdx.optJSONObject(a).optDouble("savedAt", 0));
                    }
                });
                for (int i = 0; i < keys.size() && i < 300; i++) {
                    JSONObject v = idx.optJSONObject(keys.get(i));
                    if (v != null) trimmed.put(keys.get(i), v);
                }
                idx = trimmed;
            }
            saveIndex(ctx, idx);
            long now = System.currentTimeMillis();
            String msg = saved.length() > 0 ? ("Saved " + saved.length() + " new file(s) on phone")
                    : (failed.length() > 0 ? ("Failed " + failed.length() + " file(s)") : "Up to date");
            prefs(ctx).edit().putLong(K_LAST_AT, now).putString(K_LAST_MSG, msg).apply();
            out.put("ok", true);
            out.put("saved", saved);
            out.put("failed", failed);
            out.put("saved_count", saved.length());
            out.put("failed_count", failed.length());
            out.put("synced_at", now);
            out.put("last_message", msg);
            Log.i(TAG, "sync saved=" + saved.length() + " failed=" + failed.length() + " msg=" + msg);
        } catch (Exception e) {
            Log.e(TAG, "sync failed", e);
            try {
                String msg = "Sync failed: " + String.valueOf(e.getMessage());
                prefs(ctx).edit().putLong(K_LAST_AT, System.currentTimeMillis()).putString(K_LAST_MSG, msg).apply();
                out.put("ok", false);
                out.put("error", String.valueOf(e.getMessage()));
                out.put("saved", saved);
                out.put("failed", failed);
            } catch (Throwable ignored) {
            }
        } finally {
            synchronized (SYNC_GUARD) {
                syncing = false;
            }
        }
        return out;
    }

    // ------------------------------------------------------------------ open helpers
    static boolean launchOpen(Activity act, String name, String uri, JSONObject errOut) {
        try {
            Uri u = Uri.parse(uri);
            Intent i = new Intent(Intent.ACTION_VIEW);
            i.setDataAndType(u, mimeOf(name));
            i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
            try {
                i.setClipData(ClipData.newRawUri(name, u));
            } catch (Throwable ignored) {
            }
            act.startActivity(i);
            return true;
        } catch (Exception e) {
            try {
                if (errOut != null) {
                    errOut.put("error", "Koi viewer app nahi mila (" + mimeOf(name) + ") — PDF/Word viewer install karo.");
                }
            } catch (Throwable ignored) {}
            return false;
        }
    }

    static JSONObject openSavedNow(Activity act, String name) {
        JSONObject res = new JSONObject();
        try {
            String safe = safeName(name);
            JSONObject idx = index(act);
            JSONObject e = idx.optJSONObject(safe);
            if (e == null) {
                res.put("ok", false);
                res.put("error", "File phone par saved nahi hai — Sync now dabao.");
                return res;
            }
            String uri = e.optString("uri", "");
            boolean ok = launchOpen(act, safe, uri, res);
            res.put("ok", ok);
            res.put("name", safe);
            res.put("uri", uri);
            res.put("path", e.optString("path", ""));
        } catch (Exception e) {
            try {
                res.put("ok", false);
                res.put("error", String.valueOf(e.getMessage()));
            } catch (Throwable ignored) {}
        }
        return res;
    }

    static JSONObject openNewestUnopened(Activity act) {
        JSONObject res = new JSONObject();
        try {
            JSONObject idx = index(act);
            String bestName = "";
            JSONObject best = null;
            Iterator<String> it = idx.keys();
            while (it.hasNext()) {
                String k = it.next();
                JSONObject e = idx.optJSONObject(k);
                if (e == null || e.optBoolean("opened", false)) continue;
                if (best == null || e.optDouble("mtime", 0) > best.optDouble("mtime", 0)) {
                    best = e;
                    bestName = k;
                }
            }
            if (best == null) {
                res.put("ok", true);
                res.put("opened", false);
                return res;
            }
            JSONObject err = new JSONObject();
            boolean ok = launchOpen(act, bestName, best.optString("uri", ""), err);
            best.put("opened", true);
            idx.put(bestName, best);
            saveIndex(act, idx);
            res.put("ok", ok && err.optString("error", "").isEmpty());
            res.put("opened", true);
            res.put("name", bestName);
            res.put("uri", best.optString("uri", ""));
            if (!ok && err.has("error")) res.put("error", err.optString("error", ""));
        } catch (Exception e) {
            try {
                res.put("ok", false);
                res.put("error", String.valueOf(e.getMessage()));
            } catch (Throwable ignored) {}
        }
        return res;
    }

    /** 0.45.0: background sync notification (tap opens Deep Phone on the Files tab). */
    static void postSavedNotification(Context ctx, JSONArray saved) {
        if (ctx == null || saved == null || saved.length() == 0) return;
        try {
            NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm == null) return;
            final String CH = "deep_files";
            if (Build.VERSION.SDK_INT >= 26) {
                NotificationChannel ch = new NotificationChannel(CH, "Deep file auto-save", NotificationManager.IMPORTANCE_DEFAULT);
                ch.setDescription("Files delivered by Deep saved on this phone");
                nm.createNotificationChannel(ch);
            }
            StringBuilder names = new StringBuilder();
            for (int i = 0; i < saved.length() && i < 4; i++) {
                JSONObject s = saved.optJSONObject(i);
                if (s == null) continue;
                if (names.length() > 0) names.append(", ");
                names.append(s.optString("name", "file"));
            }
            if (saved.length() > 4) names.append(" +").append(saved.length() - 4).append(" more");
            Intent open = new Intent(ctx, MainActivity.class);
            open.putExtra("open_files", true);
            open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
            PendingIntent pi = PendingIntent.getActivity(ctx, 9101, open,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            Notification.Builder b;
            if (Build.VERSION.SDK_INT >= 26) b = new Notification.Builder(ctx, CH);
            else b = new Notification.Builder(ctx);
            b.setSmallIcon(android.R.drawable.stat_sys_download_done)
                    .setContentTitle(saved.length() + " new file(s) phone par saved")
                    .setContentText(names.toString())
                    .setStyle(new Notification.BigTextStyle().bigText(names + " — tap karke Files tab kholo"))
                    .setAutoCancel(true).setOnlyAlertOnce(true).setContentIntent(pi);
            /*
             * 0.46.0: make the notification actionable without opening the WebView first — “Preview latest” jumps straight into
             * FilePreviewActivity for the newest saved file, “Files tab” opens Deep on the file list (review P5).
             */
            try {
                JSONObject latest = saved.optJSONObject(0);
                String lname = latest == null ? "" : safeName(latest.optString("name", ""));
                String luri = latest == null ? "" : latest.optString("uri", "");
                if (!lname.isEmpty() && !luri.isEmpty()) {
                    Intent pv = new Intent(ctx, FilePreviewActivity.class);
                    pv.putExtra("name", lname);
                    pv.putExtra("uri", luri);
                    pv.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
                    PendingIntent pvi = PendingIntent.getActivity(ctx, 9104, pv,
                            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
                    b.addAction(new Notification.Action.Builder(android.R.drawable.ic_menu_view, "Preview latest", pvi).build());
                }
                b.addAction(new Notification.Action.Builder(android.R.drawable.ic_menu_agenda, "Files tab", pi).build());
            } catch (Throwable ignored) {
            }
            if (Build.VERSION.SDK_INT < 26) b.setPriority(Notification.PRIORITY_DEFAULT);
            nm.notify(9102, b.build());
        } catch (Throwable e) {
            Log.w(TAG, "notify failed: " + e.getMessage());
        }
    }

    /** 0.45.0: Forward a saved file via Android share sheet (WhatsApp / Telegram / Email / Drive …). */
    static JSONObject openShare(Activity act, String name, String uriStr, boolean share) {
        JSONObject res = new JSONObject();
        try {
            String safe = safeName(name);
            String uri = uriStr == null ? "" : uriStr.trim();
            if (uri.isEmpty()) {
                JSONObject e = index(act).optJSONObject(safe);
                if (e != null) uri = e.optString("uri", "");
            }
            if (uri.isEmpty()) {
                res.put("ok", false);
                res.put("error", "File phone par saved nahi hai — pehle Sync karo.");
                return res;
            }
            Uri u = Uri.parse(uri);
            String mime = mimeOf(safe);
            if (share) {
                Intent send = new Intent(Intent.ACTION_SEND);
                send.setType(mime);
                send.putExtra(Intent.EXTRA_STREAM, u);
                send.putExtra(Intent.EXTRA_SUBJECT, safe);
                send.putExtra(Intent.EXTRA_TEXT, safe + " — Deep report");
                send.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                try { send.setClipData(ClipData.newUri(act.getContentResolver(), safe, u)); } catch (Throwable ignored) {}
                act.startActivity(Intent.createChooser(send, "Share / forward " + safe));
            } else {
                Intent view = new Intent(Intent.ACTION_VIEW);
                view.setDataAndType(u, mime);
                view.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
                try { view.setClipData(ClipData.newUri(act.getContentResolver(), safe, u)); } catch (Throwable ignored) {}
                act.startActivity(Intent.createChooser(view, "Open " + safe + " with"));
            }
            res.put("ok", true);
            res.put("name", safe);
        } catch (Exception e) {
            try {
                res.put("ok", false);
                res.put("error", "Koi app nahi mila is file type ke liye — viewer/WhatsApp install karo.");
            } catch (Throwable ignored) {}
        }
        return res;
    }

    interface Callback {
        void onResult(String json);
    }

    /** Background sync; callback + auto-open happen on the UI thread. */
    static void syncAsync(final Activity act, final String origin, final String token, final boolean allowOpen,
                          final boolean manual, final Callback cb) {
        if (act == null) return;
        final Context app = act.getApplicationContext();
        Thread t = new Thread(new Runnable() {
            @Override
            public void run() {
                final JSONObject res = doSync(app, origin, token, manual);
                act.runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        try {
                            if (allowOpen && autoOpen(act) && res.optBoolean("ok", false) && !res.optBoolean("busy", false)
                                    && !res.optBoolean("skipped", false)) {
                                JSONObject op = openNewestUnopened(act);
                                if (op.optBoolean("opened", false)) {
                                    if (op.optBoolean("ok", false)) res.put("opened", op);
                                    else if (op.has("error")) res.put("open_error", op.optString("error", ""));
                                }
                            }
                            res.put("auto_save", autoSave(act));
                            res.put("auto_open", autoOpen(act));
                            res.put("folder", Build.VERSION.SDK_INT >= 29 ? "Download/" + PUBLIC_FOLDER : "DeepPhone (app storage)");
                            res.put("public_folder", Build.VERSION.SDK_INT >= 29);
                            res.put("last_sync_at", prefs(act).getLong(K_LAST_AT, 0L));
                            res.put("manual", manual);
                        } catch (Throwable ignored) {
                        }
                        if (cb != null) cb.onResult(res.toString());
                    }
                });
            }
        }, "deep-file-sync");
        t.setDaemon(true);
        t.start();
    }
}
