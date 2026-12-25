package com.deep.phone;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONObject;

/** 0.47.0: tiny local store for Offline Mode notes + reminders (works with no PC/network). */
final class OfflineStore {
    static final String PREFS = "deep_offline";
    static final String K_NOTES = "notes";
    static final String K_REMS = "reminders";

    private OfflineStore() {
    }

    private static SharedPreferences sp(Context c) {
        return c.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static synchronized JSONArray list(Context c, String key) {
        try {
            return new JSONArray(sp(c).getString(key, "[]"));
        } catch (Throwable e) {
            return new JSONArray();
        }
    }

    private static synchronized void save(Context c, String key, JSONArray arr) {
        sp(c).edit().putString(key, arr.toString()).apply();
    }

    static synchronized JSONObject addNote(Context c, String text) {
        JSONObject o = new JSONObject();
        try {
            o.put("id", "n" + System.currentTimeMillis());
            o.put("text", text == null ? "" : text.trim());
            o.put("at", System.currentTimeMillis());
            JSONArray a = list(c, K_NOTES);
            a.put(o);
            save(c, K_NOTES, a);
        } catch (Throwable ignored) {
        }
        return o;
    }

    static synchronized boolean remove(Context c, String key, String id) {
        JSONArray a = list(c, key);
        JSONArray out = new JSONArray();
        boolean removed = false;
        for (int i = 0; i < a.length(); i++) {
            JSONObject o = a.optJSONObject(i);
            if (o == null) continue;
            if (id != null && id.equals(o.optString("id"))) {
                removed = true;
            } else {
                out.put(o);
            }
        }
        if (removed) save(c, key, out);
        return removed;
    }

    static synchronized JSONObject addReminder(Context c, String text, long dueMs) {
        JSONObject o = new JSONObject();
        try {
            long now = System.currentTimeMillis();
            long id = Math.abs((now % 100000000L) * 100 + (list(c, K_REMS).length() % 100));
            o.put("id", "r" + id);
            o.put("text", text == null ? "" : text.trim());
            o.put("due", dueMs);
            JSONArray a = list(c, K_REMS);
            a.put(o);
            save(c, K_REMS, a);
            schedule(c, id, o.optString("text"), dueMs);
        } catch (Throwable ignored) {
        }
        return o;
    }

    static synchronized boolean removeReminder(Context c, String id) {
        JSONArray a = list(c, K_REMS);
        boolean removed = false;
        for (int i = 0; i < a.length(); i++) {
            JSONObject o = a.optJSONObject(i);
            if (o != null && id != null && id.equals(o.optString("id"))) {
                try {
                    int code = Math.abs(id.hashCode());
                    Intent i2 = new Intent(c.getApplicationContext(), OfflineAlarmReceiver.class)
                            .setAction("com.deep.phone.OFFLINE_REMINDER." + id);
                    PendingIntent pi = PendingIntent.getBroadcast(c.getApplicationContext(), code, i2,
                            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
                    AlarmManager am = (AlarmManager) c.getApplicationContext().getSystemService(Context.ALARM_SERVICE);
                    if (am != null) am.cancel(pi);
                } catch (Throwable ignored) {
                }
                removed = true;
                break;
            }
        }
        if (removed) remove(c, K_REMS, id);
        return removed;
    }

    static void schedule(Context c, long code, String text, long dueMs) {
        try {
            Context app = c.getApplicationContext();
            Intent i = new Intent(app, OfflineAlarmReceiver.class)
                    .setAction("com.deep.phone.OFFLINE_REMINDER." + code)
                    .putExtra("text", text == null ? "Reminder" : text);
            PendingIntent pi = PendingIntent.getBroadcast(app, (int) (code % 2000000000L), i,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            AlarmManager am = (AlarmManager) app.getSystemService(Context.ALARM_SERVICE);
            if (am == null) return;
            long when = Math.max(System.currentTimeMillis() + 500, dueMs);
            try {
                am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, when, pi);
            } catch (Throwable e) {
                am.set(AlarmManager.RTC_WAKEUP, when, pi);  // no exact-alarm permission → inexact still fires
            }
        } catch (Throwable ignored) {
        }
    }
}
