package com.deep.phone;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import java.util.ArrayList;
import java.util.Locale;

/**
 * 0.35.0: compact in-app voice capture card (no Google voice full-screen dialog).
 *
 * Uses the system SpeechRecognizer API directly and shows a small bottom card with live partial text and
 * auto-send when the user stops talking. Launched from the floating bubble / quick panel / notification
 * (starts an Agent command) or from the phone page "Bol" buttons (returns the recognized text to the WebView).
 */
public class AgentVoiceActivity extends Activity implements RecognitionListener {
    static final String EXTRA_RETURN = "return_to_caller";
    static final String EXTRA_TEXT = "text";
    static final String EXTRA_ERROR = "error";
    private static final int REQ_AUDIO = 72;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private SpeechRecognizer sr;
    private boolean listening, delivered, destroyed, returnToCaller;
    private int attempts;
    private TextView title, partial, hint;
    private View micDot;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        returnToCaller = getIntent() != null && getIntent().getBooleanExtra(EXTRA_RETURN, false);
        Window w = getWindow();
        w.setBackgroundDrawableResource(android.R.color.transparent);
        w.addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);
        WindowManager.LayoutParams lp = w.getAttributes();
        lp.dimAmount = 0.22f;
        w.setAttributes(lp);
        w.setGravity(Gravity.BOTTOM);
        buildUi();
        if (Build.VERSION.SDK_INT >= 23
                && checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            hint.setText("Mic permission ka popup dekho...");
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_AUDIO);
        } else {
            startRecognition();
        }
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private void buildUi() {
        FrameLayout root = new FrameLayout(this);
        root.setPadding(dp(14), dp(14), dp(14), dp(26));
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        GradientDrawable bg = new GradientDrawable();
        bg.setCornerRadius(dp(22));
        bg.setColor(Color.parseColor("#F50B1220"));
        bg.setStroke(Math.max(1, dp(1)), Color.parseColor("#556366F1"));
        card.setBackground(bg);
        card.setPadding(dp(16), dp(14), dp(14), dp(12));
        card.setElevation(dp(12));

        LinearLayout top = new LinearLayout(this);
        top.setOrientation(LinearLayout.HORIZONTAL);
        top.setGravity(Gravity.CENTER_VERTICAL);
        micDot = new View(this);
        GradientDrawable dot = new GradientDrawable();
        dot.setShape(GradientDrawable.OVAL);
        dot.setColor(Color.parseColor("#818cf8"));
        micDot.setBackground(dot);
        top.addView(micDot, new LinearLayout.LayoutParams(dp(12), dp(12)));
        title = new TextView(this);
        title.setText("Deep sun raha hai...");
        title.setTextColor(Color.WHITE);
        title.setTextSize(16f);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams tp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        tp.leftMargin = dp(10);
        top.addView(title, tp);
        card.addView(top);

        partial = new TextView(this);
        partial.setText("Bolo...");
        partial.setTextColor(Color.parseColor("#e2e8f0"));
        partial.setTextSize(15f);
        partial.setMaxLines(3);
        partial.setPadding(0, dp(8), 0, dp(4));
        card.addView(partial);

        LinearLayout bottom = new LinearLayout(this);
        bottom.setOrientation(LinearLayout.HORIZONTAL);
        bottom.setGravity(Gravity.CENTER_VERTICAL);
        hint = new TextView(this);
        hint.setText("Rukne par apne aap bhej dega");
        hint.setTextColor(Color.parseColor("#8b9bb4"));
        hint.setTextSize(12f);
        bottom.addView(hint, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        Button cancel = new Button(this);
        cancel.setText("Cancel");
        cancel.setAllCaps(false);
        cancel.setTextColor(Color.WHITE);
        cancel.setTextSize(13f);
        cancel.setBackgroundColor(Color.parseColor("#26344b"));
        cancel.setPadding(dp(12), dp(6), dp(12), dp(6));
        cancel.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                cancelAndFinish();
            }
        });
        bottom.addView(cancel, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));
        card.addView(bottom);

        root.addView(card, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM));
        setContentView(root);
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode != REQ_AUDIO) return;
        if (grantResults != null && grantResults.length > 0
                && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
            startRecognition();
        } else {
            fail("Mic permission chahiye — Settings > Apps > Deep Phone > Permissions > Microphone allow karo.", true);
        }
    }

    private void startRecognition() {
        if (delivered || destroyed) return;
        try {
            if (!SpeechRecognizer.isRecognitionAvailable(this)) {
                fail("Speech recognizer available nahi hai — keyboard mic ya Agent tab me likho.", true);
                return;
            }
            if (sr == null) {
                sr = SpeechRecognizer.createSpeechRecognizer(this);
                sr.setRecognitionListener(this);
            }
            listening = true;
            Intent i = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
            i.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
            i.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "en-IN");
            i.putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, "en-IN");
            i.putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true);
            i.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1);
            sr.startListening(i);
            title.setText("Deep sun raha hai...");
            hint.setText("Rukne par apne aap bhej dega");
        } catch (Throwable e) {
            fail("Mic start nahi hua — dobara try karo ya keyboard mic use karo.", true);
        }
    }

    private String firstResult(Bundle results) {
        if (results == null) return "";
        try {
            ArrayList<String> list = results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
            if (list == null || list.isEmpty() || list.get(0) == null) return "";
            return list.get(0).trim();
        } catch (Throwable e) {
            return "";
        }
    }

    private void retryOrFail() {
        if (delivered || destroyed) return;
        if (attempts < 1) {
            attempts++;
            title.setText("Phir se bolo...");
            hint.setText("Sunai nahi diya — abhi sun raha hoon");
            partial.setText("Bolo...");
            ui.postDelayed(new Runnable() {
                public void run() {
                    startRecognition();
                }
            }, 350);
            return;
        }
        fail("Kuch samajh nahi aaya — dobara tap karke bolo.", true);
    }

    private void deliver(String text) {
        if (delivered || destroyed) return;
        delivered = true;
        listening = false;
        String t = text == null ? "" : text.trim();
        if (t.isEmpty()) {
            fail("Kuch sunai nahi diya — dobara try karo.", true);
            return;
        }
        if (returnToCaller) {
            Intent out = new Intent();
            out.putExtra(EXTRA_TEXT, t);
            setResult(RESULT_OK, out);
        } else {
            try {
                AgentRunner.onVoiceCommand(getApplicationContext(), t);
            } catch (Throwable e) {
                Toast.makeText(getApplicationContext(), "Voice command start nahi hua — dobara bolo.", Toast.LENGTH_LONG).show();
            }
        }
        finish();
    }

    private void fail(String msg, boolean toast) {
        if (delivered && returnToCaller) {
            finish();
            return;
        }
        delivered = true;
        listening = false;
        if (returnToCaller) {
            Intent out = new Intent();
            out.putExtra(EXTRA_TEXT, "");
            out.putExtra(EXTRA_ERROR, msg == null ? "" : msg);
            setResult(RESULT_CANCELED, out);
        } else if (toast && msg != null && !msg.isEmpty()) {
            Toast.makeText(getApplicationContext(), msg, Toast.LENGTH_LONG).show();
        }
        finish();
    }

    private void cancelAndFinish() {
        if (!delivered) {
            delivered = true;
            listening = false;
            if (returnToCaller) {
                Intent out = new Intent();
                out.putExtra(EXTRA_TEXT, "");
                setResult(RESULT_CANCELED, out);
            }
        }
        finish();
    }

    @Override
    public void onBackPressed() {
        cancelAndFinish();
    }

    @Override
    protected void onDestroy() {
        destroyed = true;
        ui.removeCallbacksAndMessages(null);
        try {
            if (sr != null) {
                sr.cancel();
                sr.destroy();
            }
        } catch (Throwable ignored) {
        }
        sr = null;
        super.onDestroy();
    }

    // ---------------- RecognitionListener (main thread) ----------------
    @Override
    public void onReadyForSpeech(Bundle params) {
        if (delivered || destroyed) return;
        title.setText("Deep sun raha hai...");
        hint.setText("Bolo — rukne par apne aap bhej dega");
    }

    @Override
    public void onBeginningOfSpeech() {
        if (delivered || destroyed) return;
        hint.setText("Sunkar samajh raha hoon...");
    }

    @Override
    public void onRmsChanged(float rmsdB) {
        if (micDot == null || delivered || destroyed) return;
        float f = Math.max(0f, Math.min(1f, rmsdB / 10f));
        micDot.setAlpha(0.45f + 0.55f * f);
        float s = 1f + 0.7f * f;
        micDot.setScaleX(s);
        micDot.setScaleY(s);
    }

    @Override
    public void onBufferReceived(byte[] buffer) {
    }

    @Override
    public void onEndOfSpeech() {
        if (delivered || destroyed) return;
        title.setText("Samajh raha hoon...");
        hint.setText("Result aa raha hai...");
    }

    @Override
    public void onError(int error) {
        if (delivered || destroyed) return;
        listening = false;
        if (error == SpeechRecognizer.ERROR_NO_MATCH || error == SpeechRecognizer.ERROR_SPEECH_TIMEOUT) {
            retryOrFail();
            return;
        }
        String msg;
        switch (error) {
            case SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS:
                msg = "Mic permission chahiye — Settings > Apps > Deep Phone > Permissions me allow karo.";
                break;
            case SpeechRecognizer.ERROR_NETWORK:
            case SpeechRecognizer.ERROR_NETWORK_TIMEOUT:
            case SpeechRecognizer.ERROR_SERVER:
            case SpeechRecognizer.ERROR_SERVER_DISCONNECTED:
            case SpeechRecognizer.ERROR_TOO_MANY_REQUESTS:
                msg = "Google speech service se connect nahi hua — internet check karo ya keyboard mic use karo.";
                break;
            case SpeechRecognizer.ERROR_RECOGNIZER_BUSY:
                msg = "Speech recognizer busy hai — thodi der baad try karo.";
                break;
            case SpeechRecognizer.ERROR_AUDIO:
                msg = "Mic audio nahi mila — dobara try karo.";
                break;
            default:
                msg = "Sunai nahi diya — phir tap karke bolo.";
                break;
        }
        fail(msg, true);
    }

    @Override
    public void onResults(Bundle results) {
        if (delivered || destroyed) return;
        String text = firstResult(results);
        if (text.isEmpty()) {
            retryOrFail();
            return;
        }
        deliver(text);
    }

    @Override
    public void onPartialResults(Bundle partialResults) {
        if (delivered || destroyed) return;
        String text = firstResult(partialResults);
        if (!text.isEmpty()) partial.setText(text);
    }

    @Override
    public void onEvent(int eventType, Bundle params) {
    }
}
