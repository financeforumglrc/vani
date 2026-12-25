package com.deep.phone;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.speech.RecognizerIntent;
import android.speech.tts.TextToSpeech;
import android.view.ViewGroup;
import android.webkit.JavascriptInterface;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Locale;

/**
 * 0.47.0 Deep Phone Offline Mode (Standalone): loads a local HTML page (no server) with a native bridge for
 * offline quick actions (apps/settings/torch/notes/reminders/dial/alarm/timer), saved-file Preview/Share, local TTS
 * and offline-preferring speech recognition. No PC or internet required for this screen.
 */
public class OfflineActivity extends Activity {
    private static final int REQ_OFFLINE_VOICE = 71;
    private static final String ORIGIN = "https://offline.deep.local/";
    private WebView web;
    private TextToSpeech tts;
    private boolean ttsReady = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        web = new WebView(this);
        web.setBackgroundColor(0xFF0B1220);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        web.setWebViewClient(new WebViewClient());
        web.addJavascriptInterface(new Bridge(), "OfflineApp");
        setContentView(web, new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        web.loadDataWithBaseURL(ORIGIN, OfflineHtml.PAGE, "text/html", "utf-8", null);
        try {
            tts = new TextToSpeech(this, new TextToSpeech.OnInitListener() {
                @Override
                public void onInit(int status) {
                    ttsReady = status == TextToSpeech.SUCCESS;
                    if (ttsReady && tts != null) {
                        try {
                            int ok = tts.setLanguage(new Locale("hi", "IN"));
                            if (ok == TextToSpeech.LANG_MISSING_DATA || ok == TextToSpeech.LANG_NOT_SUPPORTED) {
                                tts.setLanguage(new Locale("en", "IN"));
                            }
                        } catch (Throwable ignored) {
                        }
                    }
                }
            });
        } catch (Throwable ignored) {
        }
    }

    private void callJs(final String js) {
        runOnUiThread(new Runnable() {
            public void run() {
                try {
                    if (web != null) web.evaluateJavascript(js, null);
                } catch (Throwable ignored) {
                }
            }
        });
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_OFFLINE_VOICE) {
            String text = "";
            String err = "";
            if (resultCode == RESULT_OK && data != null) {
                try {
                    ArrayList<String> list = data.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS);
                    if (list != null && !list.isEmpty()) text = list.get(0);
                } catch (Throwable ignored) {
                }
            }
            if (text == null || text.isEmpty()) err = "Kuch suna nahi / offline speech pack install karo.";
            callJs("window.__offlineVoice && window.__offlineVoice(" + JSONObject.quote(text == null ? "" : text) + "," + JSONObject.quote(err) + ")");
        }
    }

    @Override
    protected void onDestroy() {
        try {
            if (tts != null) {
                tts.stop();
                tts.shutdown();
            }
        } catch (Throwable ignored) {
        }
        try {
            if (web != null) {
                web.removeJavascriptInterface("OfflineApp");
                web.destroy();
            }
        } catch (Throwable ignored) {
        }
        super.onDestroy();
    }

    private class Bridge {
        private String errJson(String msg) {
            try {
                return new JSONObject().put("ok", false).put("error", msg).toString();
            } catch (Throwable e) {
                return "{\"ok\":false}";
            }
        }

        @JavascriptInterface
        public String info() {
            try {
                String ver = "";
                try {
                    ver = getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
                } catch (Throwable ignored) {
                }
                return new JSONObject().put("ok", true).put("mode", "offline").put("version", ver)
                        .put("tts", ttsReady).put("files", DeepFileSync.index(OfflineActivity.this).length()).toString();
            } catch (Throwable e) {
                return errJson(String.valueOf(e.getMessage()));
            }
        }

        @JavascriptInterface
        public String listFiles() {
            JSONArray arr = new JSONArray();
            try {
                JSONObject idx = DeepFileSync.index(OfflineActivity.this);
                java.util.Iterator<String> it = idx.keys();
                while (it.hasNext()) {
                    String name = it.next();
                    JSONObject e = idx.optJSONObject(name);
                    if (e == null) continue;
                    arr.put(new JSONObject().put("name", name).put("size", e.optLong("size", 0))
                            .put("path", e.optString("path", "Download/DeepPhone/" + name))
                            .put("savedAt", e.optLong("savedAt", 0)));
                }
            } catch (Throwable ignored) {
            }
            try {
                return new JSONObject().put("ok", true).put("files", arr).toString();
            } catch (Throwable e) {
                return errJson(String.valueOf(e.getMessage()));
            }
        }

        @JavascriptInterface
        public String preview(String name) {
            try {
                String safe = DeepFileSync.safeName(name);
                JSONObject e = DeepFileSync.index(OfflineActivity.this).optJSONObject(safe);
                final String uri = e == null ? "" : e.optString("uri", "");
                if (uri.isEmpty()) return errJson("File phone par saved nahi hai.");
                runOnUiThread(new Runnable() {
                    public void run() {
                        try {
                            Intent i = new Intent(OfflineActivity.this, FilePreviewActivity.class);
                            i.putExtra("name", safe);
                            i.putExtra("uri", uri);
                            startActivity(i);
                        } catch (Throwable ignored) {
                        }
                    }
                });
                return new JSONObject().put("ok", true).toString();
            } catch (Throwable ex) {
                return errJson(String.valueOf(ex.getMessage()));
            }
        }

        @JavascriptInterface
        public String share(final String name) {
            try {
                String safe = DeepFileSync.safeName(name);
                JSONObject e = DeepFileSync.index(OfflineActivity.this).optJSONObject(safe);
                if (e == null || e.optString("uri", "").isEmpty()) return errJson("File phone par saved nahi hai.");
                runOnUiThread(new Runnable() {
                    public void run() {
                        try {
                            DeepFileSync.openShare(OfflineActivity.this, safe, "", true);
                        } catch (Throwable ignored) {
                        }
                    }
                });
                return new JSONObject().put("ok", true).toString();
            } catch (Throwable ex) {
                return errJson(String.valueOf(ex.getMessage()));
            }
        }

        @JavascriptInterface
        public String run(String text) {
            return OfflineTools.run(OfflineActivity.this, text == null ? "" : text).toString();
        }

        @JavascriptInterface
        public String listNotes() {
            try {
                return new JSONObject().put("ok", true).put("notes", OfflineStore.list(OfflineActivity.this, OfflineStore.K_NOTES)).toString();
            } catch (Throwable e) {
                return errJson(String.valueOf(e.getMessage()));
            }
        }

        @JavascriptInterface
        public String listReminders() {
            try {
                return new JSONObject().put("ok", true).put("reminders", OfflineStore.list(OfflineActivity.this, OfflineStore.K_REMS)).toString();
            } catch (Throwable e) {
                return errJson(String.valueOf(e.getMessage()));
            }
        }

        @JavascriptInterface
        public String delNote(String id) {
            boolean ok = OfflineStore.remove(OfflineActivity.this, OfflineStore.K_NOTES, id);
            return ok ? "{\"ok\":true}" : errJson("Note nahi mila.");
        }

        @JavascriptInterface
        public String delRem(String id) {
            boolean ok = OfflineStore.removeReminder(OfflineActivity.this, id);
            return ok ? "{\"ok\":true}" : errJson("Reminder nahi mila.");
        }

        @JavascriptInterface
        public String speak(String text) {
            try {
                if (!ttsReady || tts == null) return errJson("TTS engine abhi ready nahi.");
                tts.speak(text == null ? "" : text, TextToSpeech.QUEUE_FLUSH, null, "deep-offline");
                return "{\"ok\":true}";
            } catch (Throwable e) {
                return errJson(String.valueOf(e.getMessage()));
            }
        }

        @JavascriptInterface
        public String listen() {
            runOnUiThread(new Runnable() {
                public void run() {
                    try {
                        Intent i = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
                        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
                        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "en-IN");
                        i.putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true);
                        i.putExtra(RecognizerIntent.EXTRA_PROMPT, "Deep offline — bolo");
                        startActivityForResult(i, REQ_OFFLINE_VOICE);
                    } catch (Throwable e) {
                        callJs("window.__offlineVoice && window.__offlineVoice(''," + JSONObject.quote("Speech recognizer nahi mila: " + e.getMessage()) + ")");
                    }
                }
            });
            return "{\"ok\":true}";
        }

        @JavascriptInterface
        public String pcMode() {
            runOnUiThread(new Runnable() {
                public void run() {
                    try {
                        SharedPreferences sp = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE);
                        sp.edit().putBoolean(MainActivity.K_OFFLINE_MODE, false).apply();
                        startActivity(new Intent(OfflineActivity.this, MainActivity.class));
                        finish();
                    } catch (Throwable ignored) {
                    }
                }
            });
            return "{\"ok\":true}";
        }
    }
}
