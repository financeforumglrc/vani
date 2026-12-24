package com.deep.phone;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.content.SharedPreferences;
import android.os.Build;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * 0.45.0 (APK 0.34.0): periodic background file sync via JobScheduler (minimum 15 min, persisted across reboots).
 * Pulls new files delivered by Deep to {{Downloads\DeepPhone}} while the app is closed and posts a notification
 * ("N new file(s) phone par saved — tap → Files tab"); auto-open still happens the next time the app is foreground.
 */
public class DeepFileJob extends JobService {
    static final String TAG = "DeepFileJob";
    static final int JOB_ID = 9100;

    static void schedule(Context ctx) {
        if (ctx == null) return;
        try {
            JobScheduler js = (JobScheduler) ctx.getSystemService(Context.JOB_SCHEDULER_SERVICE);
            if (js == null) return;
            JobInfo.Builder b = new JobInfo.Builder(JOB_ID, new ComponentName(ctx, DeepFileJob.class))
                    .setPeriodic(15L * 60L * 1000L)
                    .setPersisted(true)
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY);
            if (Build.VERSION.SDK_INT >= 24) {
                b.setPeriodic(15L * 60L * 1000L, 5L * 60L * 1000L);
            }
            js.schedule(b.build());
        } catch (Throwable e) {
            Log.w(TAG, "schedule failed: " + e.getMessage());
        }
    }

    @Override
    public boolean onStartJob(final JobParameters params) {
        final Context app = getApplicationContext();
        SharedPreferences prefs = app.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
        final String base = prefs.getString(MainActivity.K_BASE, "");
        final String token = prefs.getString(MainActivity.K_TOKEN, "");
        if (base.isEmpty() || token.isEmpty() || !DeepFileSync.autoSave(app)) {
            return false;
        }
        Thread t = new Thread(new Runnable() {
            @Override
            public void run() {
                boolean again = false;
                try {
                    JSONObject res = DeepFileSync.doSync(app, base, token, false);
                    JSONArray saved = res.optJSONArray("saved");
                    if (saved != null && saved.length() > 0) {
                        DeepFileSync.postSavedNotification(app, saved);
                    }
                    Log.i(TAG, "background sync saved=" + (saved == null ? 0 : saved.length())
                            + " ok=" + res.optBoolean("ok", false));
                } catch (Throwable e) {
                    Log.w(TAG, "background sync error: " + e.getMessage());
                    again = true;
                } finally {
                    jobFinished(params, again);
                }
            }
        }, "deep-bg-file-sync");
        t.setDaemon(true);
        t.start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        return false;
    }
}
