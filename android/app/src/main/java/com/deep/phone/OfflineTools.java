package com.deep.phone;

import android.app.AlarmManager;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraManager;
import android.net.Uri;
import android.os.BatteryManager;
import android.os.Build;
import android.provider.AlarmClock;
import android.provider.MediaStore;
import android.provider.Settings;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** 0.47.0 Offline Mode quick actions: intents + torch + notes/reminders + clock/battery info — no PC, no internet. */
final class OfflineTools {
    private static final String[][] APPS = {
            {"youtube", "com.google.android.youtube"}, {"whatsapp", "com.whatsapp"},
            {"chrome", "com.android.chrome"}, {"play store", "com.android.vending"},
            {"playstore", "com.android.vending"}, {"maps", "com.google.android.apps.maps"},
            {"google maps", "com.google.android.apps.maps"}, {"gmail", "com.google.android.gm"},
            {"photos", "com.google.android.apps.photos"}, {"instagram", "com.instagram.android"},
            {"telegram", "org.telegram.messenger"}, {"spotify", "com.spotify.music"},
            {"calculator", "com.google.android.calculator"}, {"calendar", "com.google.android.calendar"},
            {"messages", "com.google.android.apps.messaging"}, {"phone", "com.google.android.dialer"},
    };

    private OfflineTools() {
    }

    private static JSONObject res(boolean ok, String msg) {
        JSONObject o = new JSONObject();
        try {
            o.put("ok", ok);
            o.put("message", msg);
        } catch (Throwable ignored) {
        }
        return o;
    }

    private static boolean launch(Context c, Intent i, String okMsg) {
        try {
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            c.startActivity(i);
            return true;
        } catch (Throwable e) {
            return false;
        }
    }

    static JSONObject run(Context ctx, String raw) {
        String s = raw == null ? "" : raw.trim();
        String low = s.toLowerCase(Locale.ROOT);
        if (s.isEmpty()) return res(false, "Kuch bolo ya likho.");
        Context app = ctx.getApplicationContext();
        try {
            // ---- offline PDF / report creation (0.48.0) ----
            Matcher pdfm = Pattern.compile("^(?:pdf\\s+banao|pdf\\s+create|make\\s+pdf|report\\s+banao|report\\s*:|pdf\\s*:)\\s*(.+)$", Pattern.CASE_INSENSITIVE | Pattern.DOTALL).matcher(s);
            if (pdfm.find() && !pdfm.group(1).trim().isEmpty()) {
                return OfflinePdf.create(app, pdfm.group(1).trim());
            }
            // ---- offline search in notes / reminders / saved file names ----
            Matcher sm = Pattern.compile("^(?:search|dhundo|khojo|find)\\s*[:\\-]?\\s*(.+)$", Pattern.CASE_INSENSITIVE).matcher(s);
            if (sm.find()) {
                String q = sm.group(1).trim().toLowerCase(Locale.ROOT);
                StringBuilder b = new StringBuilder();
                int hits = 0;
                JSONArray notes = OfflineStore.list(app, OfflineStore.K_NOTES);
                for (int i = 0; i < notes.length(); i++) {
                    JSONObject o = notes.optJSONObject(i);
                    if (o != null && o.optString("text", "").toLowerCase(Locale.ROOT).contains(q)) {
                        hits++; if (hits <= 5) b.append("\n• Note: ").append(o.optString("text"));
                    }
                }
                JSONArray rems = OfflineStore.list(app, OfflineStore.K_REMS);
                for (int i = 0; i < rems.length(); i++) {
                    JSONObject o = rems.optJSONObject(i);
                    if (o != null && o.optString("text", "").toLowerCase(Locale.ROOT).contains(q)) {
                        hits++; if (hits <= 5) b.append("\n• Reminder: ").append(o.optString("text"));
                    }
                }
                try {
                    java.util.Iterator<String> keys = DeepFileSync.index(app).keys();
                    while (keys.hasNext()) {
                        String n = keys.next();
                        if (n.toLowerCase(Locale.ROOT).contains(q)) {
                            hits++; if (hits <= 5) b.append("\n• File: ").append(n);
                        }
                    }
                } catch (Throwable ignored) {
                }
                return hits > 0 ? res(true, "Offline search '" + q + "': " + hits + " match(es)" + b) : res(false, "Offline notes/reminders/files me '" + q + "' nahi mila.");
            }
            // ---- time / date / battery ----
            if (low.matches(".*\\b(time kya|kya time|samay kya|what time|time batao)\\b.*")) {
                return res(true, "Time: " + new SimpleDateFormat("h:mm a", Locale.ENGLISH).format(new Date()));
            }
            if (low.matches(".*\\b(date kya|aaj ki date|what date|date batao|aaj ka din)\\b.*")) {
                return res(true, "Date: " + new SimpleDateFormat("EEE, d MMM yyyy", Locale.ENGLISH).format(new Date()));
            }
            if (low.matches(".*\\b(battery|charging)\\b.*")) {
                Intent b = app.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
                int lvl = b == null ? -1 : b.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
                int st = b == null ? -1 : b.getIntExtra(BatteryManager.EXTRA_STATUS, -1);
                boolean ch = st == BatteryManager.BATTERY_STATUS_CHARGING || st == BatteryManager.BATTERY_STATUS_FULL;
                return res(lvl >= 0, lvl >= 0 ? "Battery: " + lvl + "%" + (ch ? " (charging)" : "") : "Battery info nahi mila.");
            }
            // ---- torch ----
            if (low.matches(".*\\b(torch|flashlight|batti)\\b.*")) {
                boolean on = !(low.contains("off") || low.contains("band") || low.contains("bujha"));
                try {
                    CameraManager cm = (CameraManager) app.getSystemService(Context.CAMERA_SERVICE);
                    for (String id : cm.getCameraIdList()) {
                        Boolean flash = cm.getCameraCharacteristics(id).get(CameraCharacteristics.FLASH_INFO_AVAILABLE);
                        if (flash != null && flash) {
                            cm.setTorchMode(id, on);
                            return res(true, "Torch " + (on ? "ON" : "OFF") + ".");
                        }
                    }
                } catch (Throwable e) {
                    return res(false, "Torch control nahi hua: " + e.getMessage());
                }
                return res(false, "Is phone me torch nahi mila.");
            }
            // ---- note ----
            Matcher m = Pattern.compile("^(?:note|notes?|yaad rakho|likho|save note)\\s*[:\\-]?\\s*(.+)$", Pattern.CASE_INSENSITIVE).matcher(s);
            if (m.find()) {
                String body = m.group(1).trim();
                if (body.isEmpty()) return res(false, "Note me kya likhna hai?");
                JSONObject n = OfflineStore.addNote(app, body);
                return res(true, "Note save ho gayi ✓ (" + body.length() + " chars) — Offline Notes me hai.");
            }
            // ---- reminder: "10 min baad yaad dilana chai" / "remind me in 10 minutes chai" ----
            m = Pattern.compile("(?:remind\\s+me\\s+(?:in\\s+)?|yaad\\s+dilana\\s+|yaad\\s+dilao\\s+)?(\\d{1,4})\\s*(?:min|mins|minute|minutes|मिनट)\\s*(?:baad|me|mein|after)?\\s*(?:yaad\\s+dilana|yaad\\s+dilao|remind(?:\\s+me)?)?\\s*[:\\-]?\\s*(.*)$",
                    Pattern.CASE_INSENSITIVE).matcher(s);
            if (m.find() && (low.contains("yaad") || low.contains("remind") || low.matches("^\\d+\\s*(min|minute).*"))) {
                int mins = Integer.parseInt(m.group(1));
                mins = Math.max(1, Math.min(1440, mins));
                String body = (m.group(2) == null ? "" : m.group(2)).trim();
                if (body.isEmpty()) body = "Reminder";
                long due = System.currentTimeMillis() + mins * 60000L;
                OfflineStore.addReminder(app, body, due);
                return res(true, "Reminder set ✓ " + mins + " min baad: " + body + " (" + new SimpleDateFormat("h:mm a", Locale.ENGLISH).format(new Date(due)) + ")");
            }
            // ---- timer ----
            m = Pattern.compile("(?:set\\s+)?timer\\s+(?:for\\s+)?(\\d{1,3})\\s*(min|mins|minute|minutes|sec|secs|second|seconds)", Pattern.CASE_INSENSITIVE).matcher(low);
            if (m.find()) {
                int n = Integer.parseInt(m.group(1));
                int secs = m.group(2).startsWith("s") ? n : n * 60;
                Intent i = new Intent(AlarmClock.ACTION_SET_TIMER).putExtra(AlarmClock.EXTRA_LENGTH, secs)
                        .putExtra(AlarmClock.EXTRA_MESSAGE, "Deep timer").putExtra(AlarmClock.EXTRA_SKIP_UI, false);
                return launch(app, i, "timer") ? res(true, "Timer " + secs + "s ke liye Clock app khul gaya.") : res(false, "Clock app nahi mila.");
            }
            // ---- alarm: "alarm 7 am" / "7:30 baje ka alarm" ----
            m = Pattern.compile("(\\d{1,2})(?::(\\d{2}))?\\s*(am|pm|baje)?\\s*(?:ka\\s+)?alarm", Pattern.CASE_INSENSITIVE).matcher(low);
            boolean hasAlarm = m.find();
            if (hasAlarm || low.contains("alarm")) {
                int hr = 7, mn = 0;
                if (hasAlarm) {
                    hr = Integer.parseInt(m.group(1));
                    mn = m.group(2) == null ? 0 : Integer.parseInt(m.group(2));
                    String ap = m.group(3);
                    if ("pm".equals(ap) && hr < 12) hr += 12;
                    else if ("am".equals(ap) && hr == 12) hr = 0;
                }
                if (hr > 23) hr = 23;
                if (mn > 59) mn = 59;
                Intent i = new Intent(AlarmClock.ACTION_SET_ALARM).putExtra(AlarmClock.EXTRA_HOUR, hr)
                        .putExtra(AlarmClock.EXTRA_MINUTES, mn).putExtra(AlarmClock.EXTRA_SKIP_UI, false);
                return launch(app, i, "alarm") ? res(true, String.format(Locale.ENGLISH, "Alarm %02d:%02d ke liye Clock app khul gaya.", hr, mn)) : res(false, "Clock app nahi mila.");
            }
            // ---- call / dial ----
            m = Pattern.compile("(?:call|dial|phone)\\s+(?:karo\\s+)?(\\+?[0-9][0-9\\s\\-]{5,14})", Pattern.CASE_INSENSITIVE).matcher(s);
            if (m.find()) {
                String num = m.group(1).replaceAll("[^+0-9]", "");
                return launch(app, new Intent(Intent.ACTION_DIAL, Uri.parse("tel:" + num)), "dial") ? res(true, "Dialer khul gaya: " + num + " (call aap dabao).") : res(false, "Dialer nahi mila.");
            }
            // ---- settings panels ----
            String[][] panels = {
                    {"wifi", Settings.ACTION_WIFI_SETTINGS}, {"wi-fi", Settings.ACTION_WIFI_SETTINGS},
                    {"bluetooth", Settings.ACTION_BLUETOOTH_SETTINGS}, {"airplane", Settings.ACTION_AIRPLANE_MODE_SETTINGS},
                    {"flight mode", Settings.ACTION_AIRPLANE_MODE_SETTINGS}, {"hotspot", Settings.ACTION_WIRELESS_SETTINGS},
                    {"battery", Settings.ACTION_BATTERY_SAVER_SETTINGS}, {"display", Settings.ACTION_DISPLAY_SETTINGS},
                    {"sound", Settings.ACTION_SOUND_SETTINGS}, {"location", Settings.ACTION_LOCATION_SOURCE_SETTINGS},
                    {"gps", Settings.ACTION_LOCATION_SOURCE_SETTINGS}, {"settings", Settings.ACTION_SETTINGS},
            };
            for (String[] p : panels) {
                if (low.contains(p[0]) && (low.contains("kholo") || low.contains("open") || low.contains("setting") || low.contains("jalao") || low.contains("band"))) {
                    return launch(app, new Intent(p[1]), "panel") ? res(true, p[0] + " settings khul gayi (toggle aap karo).") : res(false, "Settings panel nahi khula.");
                }
            }
            // ---- camera ----
            if (low.matches(".*\\b(camera|kaisa?mra|selfie|photo kheencho)\\b.*")) {
                return launch(app, new Intent(MediaStore.INTENT_ACTION_STILL_IMAGE_CAMERA), "cam") ? res(true, "Camera khul gaya.") : res(false, "Camera app nahi mila.");
            }
            // ---- open apps (keyword → package, then installed app label scan) ----
            if (low.startsWith("open ") || low.contains("kholo") || low.contains("khol ")) {
                String q = low.replaceAll("(?i)^(open|kholo|khol do|app kholo)\\s*", "").replaceAll("(?i)\\s*(kholo|khol do|open karo|open)$", "").trim();
                for (String[] a : APPS) {
                    if (q.equals(a[0]) || q.contains(a[0])) {
                        Intent li = app.getPackageManager().getLaunchIntentForPackage(a[1]);
                        if (li != null && launch(app, li, "app")) return res(true, a[0] + " khul gaya.");
                    }
                }
                try {
                    PackageManager pm = app.getPackageManager();
                    Intent main = new Intent(Intent.ACTION_MAIN, null).addCategory(Intent.CATEGORY_LAUNCHER);
                    List<ResolveInfo> acts = pm.queryIntentActivities(main, 0);
                    for (ResolveInfo ri : acts) {
                        String label = String.valueOf(ri.loadLabel(pm)).toLowerCase(Locale.ROOT);
                        if (!q.isEmpty() && (label.contains(q) || q.contains(label))) {
                            Intent li = pm.getLaunchIntentForPackage(ri.activityInfo.packageName);
                            if (li != null && launch(app, li, "app")) return res(true, ri.loadLabel(pm) + " khul gaya.");
                        }
                    }
                } catch (Throwable ignored) {
                }
                if (q.contains("setting")) {
                    return launch(app, new Intent(Settings.ACTION_SETTINGS), "panel") ? res(true, "Settings khul gayi.") : res(false, "Settings nahi khuli.");
                }
                return res(false, "App nahi mila: " + q + ". Installed app ka poora naam bolo (e.g. 'open WhatsApp').");
            }
            return res(false, "Offline me ye command nahi chala. Try: open YouTube, torch on, note <text>, 10 min baad yaad dilana <text>, alarm 7 am, timer 5 minutes, wifi kholo, time kya hua, battery.");
        } catch (Throwable e) {
            return res(false, "Offline command error: " + e.getMessage());
        }
    }
}
