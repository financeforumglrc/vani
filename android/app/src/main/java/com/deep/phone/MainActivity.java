package com.deep.phone;

import android.Manifest;
import android.app.Activity;
import android.app.KeyguardManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Looper;
import android.provider.Settings;
import android.speech.RecognizerIntent;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.view.ViewGroup;
import android.view.Window;
import android.webkit.JavascriptInterface;
import android.webkit.DownloadListener;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** Native Android wrapper for Deep Phone: loads the paired PC phone server in a WebView. */
public class MainActivity extends Activity {
    static final String PREFS = "deep_phone";
    static final String K_BASE = "base_url";
    static final String K_TOKEN = "token";
    static final String K_SHARE = "pending_share";
    static final String K_OFFLINE_MODE = "offline_mode";  // 0.47.0: manual offline/standalone mode
    private static final int REQ_VOICE = 51;
    private static final int REQ_NOTIF = 52;
    private static final int REQ_UNLOCK = 53;
    private static final String K_LOCK_HASH = "app_lock_hash";
    private static final String K_LOCK_SALT = "app_lock_salt";
    private static boolean sessionUnlocked = false;  // 0.46.0: app lock stays unlocked for this process session
    private boolean jsFullscreen = false;

    private WebView web;
    private ProgressBar bar;
    private SharedPreferences prefs;
    private FrameLayout rootView;
    private View lockView;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        if (prefs.getBoolean(K_OFFLINE_MODE, false)) {  // 0.47.0: Deep Phone Offline Mode (no PC/network needed)
            try {
                startActivity(new Intent(this, OfflineActivity.class));
                finish();
                return;
            } catch (Throwable ignored) {
            }
        }
        Window w = getWindow();
        w.setStatusBarColor(Color.parseColor("#0f1729"));
        w.setNavigationBarColor(Color.parseColor("#0b1220"));

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#0b1220"));
        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#0b1220"));
        root.addView(web, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        bar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        bar.setIndeterminate(true);
        root.addView(bar, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(3)));
        setContentView(root);
        rootView = root;
        if (lockEnabled() && !sessionUnlocked) showLockOverlay();  // 0.46.0: native app-lock gate over everything

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        s.setUserAgentString(s.getUserAgentString() + " DeepPhoneApp/1.0");
        web.addJavascriptInterface(new Bridge(), "DeepApp");
        web.setWebChromeClient(new WebChromeClient());
        web.setDownloadListener(new DownloadListener() {
            @Override
            public void onDownloadStart(String url, String userAgent, String contentDisposition, String mimetype, long contentLength) {
                try {  // APK updates + phone file downloads: hand to the system browser/download manager
                    startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
                } catch (Exception ignored) {
                }
            }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageFinished(WebView v, String url) {
                bar.setVisibility(View.GONE);
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest req) {
                Uri u = req.getUrl();
                String sc = u.getScheme() == null ? "" : u.getScheme().toLowerCase();
                if (sc.equals("http") || sc.equals("https")) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, u));
                } catch (Exception ignored) {
                }
                return true;
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest req, WebResourceError err) {
                if (req != null && req.isForMainFrame()) {
                    // 0.48.0: PC unreachable → auto-fallback to Deep Phone Offline Mode (standalone) when paired
                    try {
                        if (paired() && prefs.getBoolean("auto_offline", true)) {
                            startActivity(new Intent(MainActivity.this, OfflineActivity.class));
                            finish();
                            return;
                        }
                    } catch (Throwable ignored) {
                    }
                    showOffline();
                }
            }
        });

        try { DeepFileJob.schedule(this); } catch (Throwable ignored) {}
        try {  // 0.45.0: Android 13+ runtime permission so background saved-file notifications are actually posted (not blocked)
            if (Build.VERSION.SDK_INT >= 33
                    && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIF);
            }
        } catch (Throwable ignored) {
        }
        if (!paired()) {
            goPair();
            return;
        }
        openApp(getIntent());
    }

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density);
    }

    private boolean paired() {
        return prefs.getString(K_BASE, "").length() > 0 && prefs.getString(K_TOKEN, "").length() > 0;
    }

    private String buildUrl(String extraText) {
        return buildUrl(extraText, false, false);
    }

    private String buildUrl(String extraText, boolean openAgent) {
        return buildUrl(extraText, openAgent, false);
    }

    private String buildUrl(String extraText, boolean openAgent, boolean openFiles) {
        String base = prefs.getString(K_BASE, "");
        String token = prefs.getString(K_TOKEN, "");
        if (base.isEmpty() || token.isEmpty()) return "";
        StringBuilder sb = new StringBuilder(base);
        sb.append(base.contains("?") ? "&" : "?").append("token=").append(Uri.encode(token));
        String sh = extraText == null ? "" : extraText.trim();
        if (!sh.isEmpty()) sb.append("&text=").append(Uri.encode(sh.length() > 900 ? sh.substring(0, 900) : sh));
        sb.append("&app=android");
        if (openAgent) sb.append("&tab=agent");
        if (openFiles) sb.append("&tab=files");
        return sb.toString();
    }

    private String shareText(Intent in) {
        if (in == null || !Intent.ACTION_SEND.equals(in.getAction())) return "";
        if (in.getType() != null && !in.getType().startsWith("text/")) return "";
        String t = in.getStringExtra(Intent.EXTRA_TEXT);
        if (t == null) return "";
        String subj = in.getStringExtra(Intent.EXTRA_SUBJECT);
        String s = (subj != null && !subj.trim().isEmpty()) ? (subj.trim() + "\n" + t.trim()) : t.trim();
        return s.length() > 900 ? s.substring(0, 900) : s;
    }

    private void openApp(Intent intent) {
        if (intent != null && intent.getBooleanExtra("update_now", false)) {  // 0.34.3 update notification tap
            intent.removeExtra("update_now");
            try {
                SelfUpdater.refreshAndStart(getApplicationContext());
            } catch (Throwable ignored) {
            }
        }
        if (intent != null && intent.getBooleanExtra("open_files", false)) {  // 0.45.0 background sync notification tap
            intent.removeExtra("open_files");
            if (!paired()) {
                goPair();
                return;
            }
            loadWith("", false, true);
            return;
        }
        if (intent != null && intent.getBooleanExtra("open_agent", false)) {  // bubble long-press / agent notification
            intent.removeExtra("open_agent");
            if (!paired()) {
                goPair();
                return;
            }
            loadWith("", true);
            return;
        }
        String shared = shareText(intent);
        if (!shared.isEmpty()) {
            if (!paired()) {
                prefs.edit().putString(K_SHARE, shared).apply();
                goPair();
                return;
            }
            prefs.edit().remove(K_SHARE).apply();
            loadWith(shared);
            return;
        }
        String pending = prefs.getString(K_SHARE, "");
        if (!pending.isEmpty()) {
            prefs.edit().remove(K_SHARE).apply();
            loadWith(pending);
            return;
        }
        loadWith("");
    }

    private void loadWith(String share) {
        loadWith(share, false, false);
    }

    private void loadWith(String share, boolean openAgent) {
        loadWith(share, openAgent, false);
    }

    private void loadWith(String share, boolean openAgent, boolean openFiles) {
        String core = buildUrl(share, openAgent, openFiles);
        if (!core.isEmpty()) {
            bar.setVisibility(View.VISIBLE);
            web.loadUrl(core);
        }
    }

    private boolean uiWait(Runnable r, long ms) {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            r.run();
            return true;
        }
        final CountDownLatch l = new CountDownLatch(1);
        runOnUiThread(new Runnable() {
            public void run() {
                try {
                    r.run();
                } finally {
                    l.countDown();
                }
            }
        });
        try {
            return l.await(ms, TimeUnit.MILLISECONDS);
        } catch (InterruptedException e) {
            return false;
        }
    }

    private void goPair() {
        startActivity(new Intent(this, PairActivity.class));
        finish();
    }

    private void showOffline() {
        bar.setVisibility(View.GONE);
        String html = "<!doctype html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
                + "<style>body{background:#0b1220;color:#e5e7eb;font:16px/1.55 system-ui,sans-serif;padding:28px}"
                + ".c{background:#111a2e;border:1px solid #22304d;border-radius:16px;padding:18px;max-width:520px;margin:auto}"
                + "button{display:inline-block;margin-top:12px;padding:11px 14px;border-radius:12px;border:0;background:#4f46e5;"
                + "color:#fff;font-weight:600;font-size:15px}button.g{background:#26344b;margin-left:8px}</style></head><body>"
                + "<div class='c'><h2>Deep PC connect nahi ho raha</h2>"
                + "<p>PC par Deep chalu ho, phone aur PC same Wi-Fi par ho. Phir Retry dabao.</p>"
                + "<button onclick=\"DeepApp.reload()\">Retry</button>"
                + "<button class='g' onclick=\"DeepApp.openOfflineMode()\">Offline Mode</button>"
                + "<button class='g' onclick=\"DeepApp.repair()\">Change link</button></div></body></html>";
        web.loadDataWithBaseURL(null, html, "text/html", "utf-8", null);
    }

    private void callVoiceResult(String text, String error) {
        String arg = JSONObject.quote(text == null ? "" : text);
        String err = JSONObject.quote(error == null ? "" : error);
        web.evaluateJavascript("window.__voiceResult && window.__voiceResult(" + arg + "," + err + ")", null);
    }

    // 0.44.0 (APK 0.33.0): native file auto-save callback into the phone page
    private void callFileSyncResult(String json) {
        if (web == null) return;
        web.evaluateJavascript("window.__fileSyncResult && window.__fileSyncResult(" + JSONObject.quote(json == null ? "{}" : json) + ")", null);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_VOICE) {
            String text = "";
            String err = "";
            if (data != null) {
                try {
                    String t = data.getStringExtra(AgentVoiceActivity.EXTRA_TEXT);
                    if (t != null) text = t;
                    String e = data.getStringExtra(AgentVoiceActivity.EXTRA_ERROR);
                    if (e != null) err = e;
                } catch (Throwable ignored) {
                }
                if (text.isEmpty() && resultCode == RESULT_OK) {
                    try {
                        ArrayList<String> results = data.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS);
                        if (results != null && !results.isEmpty() && results.get(0) != null) text = results.get(0);
                    } catch (Throwable ignored) {
                    }
                }
            }
            callVoiceResult(text, err);
        } else if (requestCode == REQ_UNLOCK && resultCode == RESULT_OK) {
            unlockNow();  // 0.46.0: phone fingerprint / screen-lock unlock for the app lock
        }
    }

    /** Immersive full-screen for the phone's Full-screen remote desktop mode (hides status + navigation bars). */
    private void applyImmersive(boolean on) {
        Window w = getWindow();
        View decor = w.getDecorView();
        if (on) {
            w.addFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN);
            if (Build.VERSION.SDK_INT >= 30) w.setDecorFitsSystemWindows(false);
            decor.setSystemUiVisibility(View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                    | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                    | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
        } else {
            w.clearFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN);
            if (Build.VERSION.SDK_INT >= 30) w.setDecorFitsSystemWindows(true);
            decor.setSystemUiVisibility(View.SYSTEM_UI_FLAG_VISIBLE);
            w.setStatusBarColor(Color.parseColor("#0f1729"));
            w.setNavigationBarColor(Color.parseColor("#0b1220"));
        }
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus && jsFullscreen) applyImmersive(true);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (paired()) openApp(intent);
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) web.onResume();
        // 0.44.0: catch up PC-delivered files whenever the app comes to the foreground (auto-save + auto-open newest)
        try {
            if (paired() && DeepFileSync.autoSave(this)) {
                DeepFileSync.syncAsync(this, prefs.getString(K_BASE, ""), prefs.getString(K_TOKEN, ""), true, false,
                        new DeepFileSync.Callback() {
                            @Override
                            public void onResult(String json) {
                                callFileSyncResult(json);
                            }
                        });
                DeepFileJob.schedule(this);  // 0.45.0: periodic background sync stays scheduled
                // 0.46.0: optional 24x7 sync runs in a foreground service only while the toggle is ON
                if (DeepFileSync.fgSync(this)) DeepSyncService.start(this);
                else DeepSyncService.stop(this);
            } else {
                DeepSyncService.stop(this);
            }
            if (lockEnabled() && !sessionUnlocked && lockView == null) showLockOverlay();
        } catch (Throwable ignored) {
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (web != null) web.onPause();
    }

    @Override
    public void onBackPressed() {
        if (jsFullscreen) {  // Back exits the phone's full-screen remote display first
            if (web != null) web.evaluateJavascript("window.__exitFullscreen && window.__exitFullscreen()", null);
            return;
        }
        if (web != null && web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            try {
                web.removeJavascriptInterface("DeepApp");
                web.destroy();
            } catch (Exception ignored) {
            }
        }
        super.onDestroy();
    }

    // ---------------- 0.46.0: app lock (PIN + device lock / fingerprint) ----------------
    private boolean lockEnabled() {
        return prefs != null && !prefs.getString(K_LOCK_HASH, "").isEmpty();
    }

    static String lockHash(String salt, String pin) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] b = md.digest((salt + ":" + pin).getBytes("UTF-8"));
            StringBuilder sb = new StringBuilder();
            for (byte x : b) sb.append(String.format("%02x", x));
            return sb.toString();
        } catch (Throwable e) {
            return "";
        }
    }

    private boolean verifyAppLock(String pin) {
        String salt = prefs.getString(K_LOCK_SALT, "");
        String hash = prefs.getString(K_LOCK_HASH, "");
        if (salt.isEmpty() || hash.isEmpty() || pin == null) return false;
        return lockHash(salt, pin.trim()).equalsIgnoreCase(hash);
    }

    private boolean setAppLockPin(String pin) {
        String p = pin == null ? "" : pin.trim();
        if (!p.matches("\\d{4,8}")) return false;
        String salt = UUID.randomUUID().toString().replace("-", "").substring(0, 12);
        prefs.edit().putString(K_LOCK_SALT, salt).putString(K_LOCK_HASH, lockHash(salt, p)).apply();
        sessionUnlocked = true;  // current session stays open; next cold start asks for PIN / device lock
        return true;
    }

    private boolean clearAppLockPin(String pin) {
        if (!verifyAppLock(pin)) return false;
        prefs.edit().remove(K_LOCK_HASH).remove(K_LOCK_SALT).apply();
        if (lockView != null && rootView != null) {
            try { rootView.removeView(lockView); } catch (Throwable ignored) {}
            lockView = null;
        }
        return true;
    }

    private void showLockOverlay() {
        if (rootView == null || lockView != null) return;
        if (prefs.getString(K_LOCK_HASH, "").isEmpty()) {
            unlockNow();
            return;
        }
        final float d = getResources().getDisplayMetrics().density;
        FrameLayout layer = new FrameLayout(this);
        layer.setBackgroundColor(Color.parseColor("#0b1220"));
        layer.setClickable(true);  // swallow touches to the WebView behind
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setGravity(Gravity.CENTER_HORIZONTAL);
        col.setPadding((int) (d * 28), 0, (int) (d * 28), 0);
        TextView title = new TextView(this);
        title.setText("Deep locked");
        title.setTextColor(Color.parseColor("#f8fafc"));
        title.setTextSize(26);
        title.setGravity(Gravity.CENTER);
        col.addView(title);
        TextView sub = new TextView(this);
        sub.setText("App PIN daalo, ya phone ke fingerprint / screen lock se kholo.");
        sub.setTextColor(Color.parseColor("#94a3b8"));
        sub.setTextSize(13.5f);
        sub.setGravity(Gravity.CENTER);
        sub.setPadding(0, (int) (d * 8), 0, (int) (d * 20));
        col.addView(sub);
        final EditText pin = new EditText(this);
        pin.setInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_VARIATION_PASSWORD);
        pin.setHint("App PIN (4–8 digits)");
        pin.setTextColor(Color.parseColor("#f8fafc"));
        pin.setHintTextColor(Color.parseColor("#64748b"));
        pin.setGravity(Gravity.CENTER);
        pin.setSingleLine(true);
        col.addView(pin, new LinearLayout.LayoutParams((int) (d * 220), ViewGroup.LayoutParams.WRAP_CONTENT));
        final TextView msg = new TextView(this);
        msg.setTextColor(Color.parseColor("#f87171"));
        msg.setTextSize(12.5f);
        msg.setPadding(0, (int) (d * 6), 0, (int) (d * 8));
        col.addView(msg);
        Button unlock = new Button(this);
        unlock.setText("Unlock with PIN");
        unlock.setAllCaps(false);
        unlock.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                if (verifyAppLock(pin.getText().toString())) {
                    unlockNow();
                } else {
                    msg.setText("Galat PIN — dobara try karo.");
                    pin.setText("");
                }
            }
        });
        col.addView(unlock);
        try {
            KeyguardManager km = (KeyguardManager) getSystemService(Context.KEYGUARD_SERVICE);
            if (km != null && km.isDeviceSecure()) {
                Button dev = new Button(this);
                dev.setText("Unlock with fingerprint / device lock");
                dev.setAllCaps(false);
                dev.setOnClickListener(new View.OnClickListener() {
                    public void onClick(View v) {
                        try {
                            KeyguardManager km2 = (KeyguardManager) getSystemService(Context.KEYGUARD_SERVICE);
                            Intent i = km2 == null ? null : km2.createConfirmDeviceCredentialIntent(
                                    "Unlock Deep", "Confirm phone lock (PIN / pattern / fingerprint / face)");
                            if (i != null) startActivityForResult(i, REQ_UNLOCK);
                        } catch (Throwable e) {
                            msg.setText("Device lock khul nahi raha: " + e.getMessage());
                        }
                    }
                });
                col.addView(dev);
            }
        } catch (Throwable ignored) {
        }
        layer.addView(col, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        rootView.addView(layer, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        lockView = layer;
    }

    private void unlockNow() {
        sessionUnlocked = true;
        if (lockView != null && rootView != null) {
            try { rootView.removeView(lockView); } catch (Throwable ignored) {}
        }
        lockView = null;
    }

    private class Bridge {
        @JavascriptInterface
        public boolean isNative() {
            return true;
        }

        @JavascriptInterface
        public String appVersion() {
            try {
                return getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
            } catch (Exception e) {
                return "";
            }
        }

        @JavascriptInterface
        public void reload() {
            runOnUiThread(new Runnable() {
                public void run() {
                    loadWith("");
                }
            });
        }

        @JavascriptInterface
        public void setFullscreen(final boolean on) {
            jsFullscreen = on;
            runOnUiThread(new Runnable() {
                public void run() {
                    applyImmersive(on);
                }
            });
        }

        @JavascriptInterface
        public void startVoice() {
            runOnUiThread(new Runnable() {
                public void run() {
                    try {
                        // 0.35.0: small in-app voice card (SpeechRecognizer), not Google's full-screen dialog
                        Intent i = new Intent(MainActivity.this, AgentVoiceActivity.class);
                        i.putExtra(AgentVoiceActivity.EXTRA_RETURN, true);
                        startActivityForResult(i, REQ_VOICE);
                    } catch (Exception e) {
                        Toast.makeText(MainActivity.this, "Voice card start nahi hua — keyboard mic use karo.",
                                Toast.LENGTH_LONG).show();
                        callVoiceResult("", "Voice card start nahi hua — keyboard mic use karo.");
                    }
                }
            });
        }

        @JavascriptInterface
        public void repair() {
            runOnUiThread(new Runnable() {
                public void run() {
                    prefs.edit().remove(K_BASE).remove(K_TOKEN).apply();
                    goPair();
                }
            });
        }

        // ---------------- 0.26.0: Deep Agent (phone control) ----------------
        @JavascriptInterface
        public String agentStatus() {
            return AgentRunner.statusJson(getApplicationContext());
        }

        @JavascriptInterface
        public void openAccessibilitySettings() {
            runOnUiThread(new Runnable() {
                public void run() {
                    try {
                        Intent i = new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS);
                        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                        startActivity(i);
                    } catch (Exception e) {
                        Toast.makeText(MainActivity.this, "Accessibility settings nahi khuli: " + e, Toast.LENGTH_LONG).show();
                    }
                }
            });
        }

        @JavascriptInterface
        public void openOverlaySettings() {
            runOnUiThread(new Runnable() {
                public void run() {
                    try {
                        Intent i = new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + getPackageName()));
                        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                        startActivity(i);
                    } catch (Exception e) {
                        Toast.makeText(MainActivity.this, "Overlay settings nahi khuli: " + e, Toast.LENGTH_LONG).show();
                    }
                }
            });
        }

        @JavascriptInterface
        public void requestNotifications() {
            runOnUiThread(new Runnable() {
                public void run() {
                    try {
                        if (Build.VERSION.SDK_INT >= 33
                                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIF);
                        } else if (!AgentRunner.notifEnabled(getApplicationContext())) {
                            Intent i = new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS);
                            i.putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName());
                            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                            startActivity(i);
                        }
                    } catch (Exception ignored) {
                    }
                }
            });
        }

        @JavascriptInterface
        public boolean batteryUnrestricted() {
            return AgentRunner.batteryUnrestricted(getApplicationContext());
        }

        @JavascriptInterface
        public void openBatterySettings() {
            runOnUiThread(new Runnable() {
                public void run() {
                    try {
                        Intent i = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                                Uri.parse("package:" + getPackageName()));
                        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                        startActivity(i);
                    } catch (Exception e) {
                        try {
                            Intent i = new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS);
                            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                            startActivity(i);
                        } catch (Exception e2) {
                            Toast.makeText(MainActivity.this, "Battery settings nahi khuli: " + e2, Toast.LENGTH_LONG).show();
                        }
                    }
                }
            });
        }

        @JavascriptInterface
        public String agentRun(final String goal) {
            final Context app = getApplicationContext();
            return AgentRunner.startTask(app, goal, false);
        }

        @JavascriptInterface
        public String agentStop() {
            return AgentRunner.stopTask(getApplicationContext());
        }

        @JavascriptInterface
        public String agentConfirm() {
            return AgentRunner.confirmPending(getApplicationContext());
        }

        @JavascriptInterface
        public String agentCancel() {
            return AgentRunner.cancelPending(getApplicationContext());
        }

        @JavascriptInterface
        public String agentResume() {
            return AgentRunner.resumeTask(getApplicationContext());
        }

        @JavascriptInterface
        public String agentDiscard() {
            return AgentRunner.discardResumable(getApplicationContext());
        }

        @JavascriptInterface
        public String bubbleOn() {
            final Context app = getApplicationContext();
            final boolean[] ok = {false};
            uiWait(new Runnable() {
                public void run() {
                    AgentRunner.init(app);
                    ok[0] = AgentOverlay.show(app);
                    if (ok[0]) prefs.edit().putBoolean(AgentRunner.PREFS_BUBBLE, true).apply();
                    AgentRunner.onBubbleShown();
                }
            }, 4000);
            try {
                return new JSONObject().put("ok", ok[0]).put("msg", ok[0]
                        ? "Bubble ON — kahin bhi bubble tap karke bolo."
                        : "Bubble nahi khula — pehle 'Allow' se overlay permission do.").toString();
            } catch (Exception e) {
                return "{\"ok\":" + ok[0] + "}";
            }
        }

        @JavascriptInterface
        public String bubbleOff() {
            final Context app = getApplicationContext();
            uiWait(new Runnable() {
                public void run() {
                    prefs.edit().putBoolean(AgentRunner.PREFS_BUBBLE, false).apply();
                    AgentOverlay.hide(app);
                    AgentRunner.onBubbleHidden();
                }
            }, 4000);
            return "{\"ok\":true}";
        }

        // ---------------- 0.34.0: Phone Live Watch (stream phone screen to the paired PC) ----------------
        @JavascriptInterface
        public String screenStreamOn() {
            boolean ok = ScreenStreamer.localStart(getApplicationContext());
            try {
                return new JSONObject().put("ok", ok).put("msg", ok
                        ? "📺 Phone screen PC par live ja rahi hai — PC Live Dashboard → Phone tab par dekho (ya bolo 'phone ki screen dekhta raho')."
                        : "Stream start nahi hua — Accessibility ON + phone paired hona chahiye (Android 11+).").toString();
            } catch (Exception e) {
                return "{\"ok\":" + ok + "}";
            }
        }

        @JavascriptInterface
        public String screenStreamOff() {
            ScreenStreamer.localStop(getApplicationContext());
            return "{\"ok\":true}";
        }

        @JavascriptInterface
        public String screenStreamStatus() {
            return ScreenStreamer.status().toString();
        }

        // ---------------- 0.34.3: in-app self-update (PC pushes newer APK → phone downloads + installer) ----------------
        @JavascriptInterface
        public String updateStatus() {
            return SelfUpdater.statusJson(getApplicationContext()).toString();
        }

        @JavascriptInterface
        public String updateInstall() {
            return SelfUpdater.refreshAndStart(getApplicationContext());
        }

        @JavascriptInterface
        public String updateOpenPermission() {
            SelfUpdater.openInstallPermissionSettings(getApplicationContext());
            return "{\"ok\":true}";
        }

        // ---------------- 0.44.0: phone file auto-save + auto-open (APK 0.33.0) ----------------
        @JavascriptInterface
        public void syncFiles(final String origin, final String token, final boolean allowOpen, final boolean manual) {
            try {
                DeepFileSync.syncAsync(MainActivity.this, origin, token, allowOpen, manual, new DeepFileSync.Callback() {
                    @Override
                    public void onResult(String json) {
                        callFileSyncResult(json);
                    }
                });
            } catch (Throwable e) {
                callFileSyncResult("{\"ok\":false,\"error\":" + JSONObject.quote(String.valueOf(e.getMessage())) + "}");
            }
        }

        @JavascriptInterface
        public String savedFiles() {
            return DeepFileSync.statusJson(getApplicationContext());
        }

        @JavascriptInterface
        public void setFileAutoSave(boolean on) {
            DeepFileSync.setAutoSave(getApplicationContext(), on);
        }

        @JavascriptInterface
        public void setFileAutoOpen(boolean on) {
            DeepFileSync.setAutoOpen(getApplicationContext(), on);
        }

        @JavascriptInterface
        public String openSavedFile(final String name) {
            final JSONObject[] box = {new JSONObject()};
            uiWait(new Runnable() {
                public void run() {
                    box[0] = DeepFileSync.openSavedNow(MainActivity.this, name);
                }
            }, 4000);
            return box[0].toString();
        }

        // ---------------- 0.45.0 (APK 0.34.0): in-app preview + share/forward + background job ----------------
        @JavascriptInterface
        public String previewSavedFile(final String name) {
            final JSONObject[] box = {new JSONObject()};
            uiWait(new Runnable() {
                public void run() {
                    try {
                        String safe = DeepFileSync.safeName(name);
                        JSONObject e = DeepFileSync.index(MainActivity.this).optJSONObject(safe);
                        String uri = e == null ? "" : e.optString("uri", "");
                        if (uri.isEmpty()) {
                            box[0].put("ok", false);
                            box[0].put("error", "File phone par saved nahi hai — pehle Sync karo.");
                            return;
                        }
                        Intent i = new Intent(MainActivity.this, FilePreviewActivity.class);
                        i.putExtra("name", safe);
                        i.putExtra("uri", uri);
                        startActivity(i);
                        box[0].put("ok", true);
                    } catch (Exception ex) {
                        try { box[0].put("ok", false); box[0].put("error", String.valueOf(ex.getMessage())); } catch (Throwable ignored) {}
                    }
                }
            }, 4000);
            return box[0].toString();
        }

        @JavascriptInterface
        public String shareSavedFile(final String name) {
            final JSONObject[] box = {new JSONObject()};
            uiWait(new Runnable() {
                public void run() {
                    box[0] = DeepFileSync.openShare(MainActivity.this, name, "", true);
                }
            }, 4000);
            return box[0].toString();
        }

        // ---------------- 0.47.0: Dual-mode Deep Phone — switch to Offline/Standalone mode ----------------
        @JavascriptInterface
        public boolean openOfflineMode() {
            try {
                prefs.edit().putBoolean(K_OFFLINE_MODE, true).apply();
                runOnUiThread(new Runnable() {
                    public void run() {
                        try {
                            startActivity(new Intent(MainActivity.this, OfflineActivity.class));
                            finish();
                        } catch (Throwable ignored) {
                        }
                    }
                });
                return true;
            } catch (Throwable e) {
                return false;
            }
        }

        // ---------------- 0.46.0: 24x7 sync toggle, sync diagnostics, app lock ----------------
        @JavascriptInterface
        public String syncDiagnostics() {
            return DeepFileSync.diagnosticsJson(getApplicationContext()).toString();
        }

        @JavascriptInterface
        public String setFgSync(boolean on) {
            try {
                DeepFileSync.setFgSync(getApplicationContext(), on);
                if (on && paired() && DeepFileSync.autoSave(getApplicationContext())) {
                    DeepFileJob.schedule(getApplicationContext());
                    DeepSyncService.start(getApplicationContext());
                } else {
                    DeepSyncService.stop(getApplicationContext());
                }
            } catch (Throwable ignored) {
            }
            return DeepFileSync.diagnosticsJson(getApplicationContext()).toString();
        }

        @JavascriptInterface
        public boolean appLockEnabled() {
            return lockEnabled();
        }

        @JavascriptInterface
        public boolean setAppLock(String pin) {
            return setAppLockPin(pin);
        }

        @JavascriptInterface
        public boolean clearAppLock(String pin) {
            return clearAppLockPin(pin);
        }
    }
}
