package com.deep.phone;

import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.PixelFormat;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

/**
 * 0.26.0 Deep Agent floating bubble: draggable overlay bubble + tiny status pill.
 * Tap: idle → voice command · running → stop · confirm → confirm ("haan"). Long-press → open Deep app (Agent tab).
 */
final class AgentOverlay {
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static WindowManager wm;
    private static LinearLayout root;
    private static BubbleView bubble;
    private static TextView label;
    private static WindowManager.LayoutParams lp;
    private static Context appCtx;
    private static volatile boolean showing = false;
    private static View panelRoot;
    private static View pickerRoot;
    private static final Runnable TICK = new Runnable() {
        public void run() {
            update();
            if (root != null) MAIN.postDelayed(this, 650);
        }
    };

    private AgentOverlay() {
    }

    static boolean isShowing() {
        return showing;
    }

    static boolean show(Context ctx) {
        if (ctx == null) return false;
        appCtx = ctx.getApplicationContext();
        if (Looper.myLooper() != Looper.getMainLooper()) return false;  // call on the UI thread
        if (root != null) return true;
        if (!AgentRunner.canOverlay(appCtx)) return false;
        try {
            wm = (WindowManager) appCtx.getSystemService(Context.WINDOW_SERVICE);
            float d = appCtx.getResources().getDisplayMetrics().density;
            root = new LinearLayout(appCtx);
            root.setOrientation(LinearLayout.VERTICAL);
            root.setGravity(Gravity.CENTER_HORIZONTAL);

            label = new TextView(appCtx);
            label.setTextSize(11.5f);
            label.setTextColor(Color.WHITE);
            label.setPadding((int) (d * 10), (int) (d * 5), (int) (d * 10), (int) (d * 5));
            GradientDrawable bg = new GradientDrawable();
            bg.setCornerRadius(18 * d);
            bg.setColor(Color.parseColor("#CC0B1220"));
            bg.setStroke(Math.max(1, (int) (d * 1)), Color.parseColor("#776366F1"));
            label.setBackground(bg);
            label.setVisibility(View.GONE);
            label.setSingleLine(true);
            label.setMaxWidth((int) (d * 250));
            label.setEllipsize(TextUtils.TruncateAt.END);
            LinearLayout.LayoutParams llp = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            llp.bottomMargin = (int) (d * 6);
            root.addView(label, llp);

            bubble = new BubbleView(appCtx);
            int bs = (int) (d * 56);
            root.addView(bubble, new LinearLayout.LayoutParams(bs, bs));

            int type = Build.VERSION.SDK_INT >= 26 ? WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY : WindowManager.LayoutParams.TYPE_PHONE;
            lp = new WindowManager.LayoutParams(WindowManager.LayoutParams.WRAP_CONTENT, WindowManager.LayoutParams.WRAP_CONTENT, type,
                    WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL
                            | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN, PixelFormat.TRANSLUCENT);
            lp.gravity = Gravity.TOP | Gravity.START;
            android.content.SharedPreferences sp = appCtx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
            int sw = appCtx.getResources().getDisplayMetrics().widthPixels;
            int sh = appCtx.getResources().getDisplayMetrics().heightPixels;
            int sx = sp.getInt("agent_bubble_x", -1), sy = sp.getInt("agent_bubble_y", -1);
            String dock = sp.getString("agent_bubble_dock", "");
            if ("island".equals(dock)) {
                lp.x = Math.max(0, sw / 2 - bs / 2);
                lp.y = 0;
            } else if ("left".equals(dock)) {
                lp.x = 0;
                lp.y = Math.max((int) (d * 40), Math.min(sh - bs - (int) (d * 40), sy >= 0 ? sy : sh / 2));
            } else if ("right".equals(dock)) {
                lp.x = Math.max(0, sw - bs);
                lp.y = Math.max((int) (d * 40), Math.min(sh - bs - (int) (d * 40), sy >= 0 ? sy : sh / 2));
            } else if (sx >= 0 && sy >= 0) {
                lp.x = Math.max(0, Math.min(sw - (int) (d * 60), sx));
                lp.y = Math.max(0, Math.min(sh - (int) (d * 90), sy));
            } else {
                lp.x = sw - (int) (d * 80);
                lp.y = Math.max((int) (d * 80), sh / 2);
            }
            wm.addView(root, lp);
            showing = true;
            MAIN.removeCallbacks(TICK);
            MAIN.post(TICK);
            return true;
        } catch (Throwable e) {
            root = null;
            label = null;
            bubble = null;
            showing = false;
            return false;
        }
    }

    static void hide(Context ctx) {
        if (Looper.myLooper() != Looper.getMainLooper()) {
            MAIN.post(new Runnable() {
                public void run() {
                    hide(appCtx);
                    AgentRunner.onBubbleHidden();
                }
            });
            return;
        }
        MAIN.removeCallbacks(TICK);
        try {
            if (wm != null && root != null) wm.removeView(root);
        } catch (Throwable ignored) {
        }
        root = null;
        bubble = null;
        label = null;
        showing = false;
    }

    static void refresh() {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            update();
        } else {
            MAIN.post(new Runnable() {
                public void run() {
                    update();
                }
            });
        }
    }

    private static void update() {
        if (root == null || label == null) return;
        try {
            String st = AgentRunner.getState();
            boolean run = AgentRunner.isRunning();
            boolean conf = AgentRunner.isConfirmPending();
            String text = "";
            if (conf) text = "Confirm: tap = haan";
            else if (run) text = "acting".equals(st) ? "Deep: kar raha hoon…" : "Deep: soch raha hoon…";
            else if ("error".equals(st)) text = "Deep: error — app kholo";
            if (text.isEmpty()) {
                label.setVisibility(View.GONE);
            } else {
                label.setVisibility(View.VISIBLE);
                label.setText(text);
            }
            if (bubble != null) bubble.invalidate();
        } catch (Throwable ignored) {
        }
    }

    static void showQuickPanel(final Context ctx) {
        if (ctx == null) return;
        appCtx = ctx.getApplicationContext();
        MAIN.post(new Runnable() {
            public void run() {
                try {
                    hideQuickPanel();
                    if (!AgentRunner.canOverlay(appCtx)) return;
                    android.content.SharedPreferences sp = appCtx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
                    if (!showing) {
                        sp.edit().putBoolean(AgentRunner.PREFS_BUBBLE, true).apply();
                        show(appCtx);
                    }
                    wm = (WindowManager) appCtx.getSystemService(Context.WINDOW_SERVICE);
                    float d = appCtx.getResources().getDisplayMetrics().density;
                    LinearLayout box = new LinearLayout(appCtx);
                    box.setOrientation(LinearLayout.VERTICAL);
                    GradientDrawable bg = new GradientDrawable();
                    bg.setCornerRadius(18 * d);
                    bg.setColor(Color.parseColor("#F20B1220"));
                    bg.setStroke(Math.max(1, (int) (d * 1)), Color.parseColor("#556366F1"));
                    box.setBackground(bg);
                    box.setPadding((int) (d * 10), (int) (d * 10), (int) (d * 10), (int) (d * 10));
                    TextView title = new TextView(appCtx);
                    title.setText("\u26a1 Deep quick features");
                    title.setTextColor(Color.WHITE);
                    title.setTextSize(13f);
                    title.setTypeface(Typeface.DEFAULT_BOLD);
                    title.setPadding((int) (d * 6), 0, (int) (d * 6), (int) (d * 6));
                    box.addView(title);
                    box.addView(panelButton("\uD83C\uDFA4 Bolo (voice)", new Runnable() {
                        public void run() {
                            hideQuickPanel();
                            try {
                                Intent i = new Intent(appCtx, AgentVoiceActivity.class);
                                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_ANIMATION);
                                appCtx.startActivity(i);
                            } catch (Throwable ignored) {
                            }
                        }
                    }));
                    box.addView(panelButton("\uD83C\uDFAF Game tap picker (macro record)", new Runnable() {
                        public void run() {
                            showTapPicker(appCtx);
                        }
                    }));
                    box.addView(panelButton("\u25B6 Last macro chalte raho (jab tak na rokun)", new Runnable() {
                        public void run() {
                            runLastMacro(false);
                        }
                    }));
                    box.addView(panelButton("\u23F1 Last macro 1 ghanta", new Runnable() {
                        public void run() {
                            runLastMacro(true);
                        }
                    }));
                    box.addView(panelButton((ScreenStreamer.isStreaming() || ScreenStreamer.status().optBoolean("watch"))
                            ? "\u23F9 Phone screen stream OFF" : "\uD83D\uDCFA Phone screen stream ON (PC live)", new Runnable() {
                        public void run() {
                            try {
                                if (ScreenStreamer.isStreaming() || ScreenStreamer.status().optBoolean("watch")) {
                                    ScreenStreamer.localStop(appCtx);
                                } else {
                                    ScreenStreamer.localStart(appCtx);
                                }
                            } catch (Throwable ignored) {
                            }
                            hideQuickPanel();
                        }
                    }));
                    box.addView(panelButton("\u23F9 Stop task / loop", new Runnable() {
                        public void run() {
                            try {
                                AgentRunner.stopTask(appCtx);
                            } catch (Throwable ignored) {
                            }
                            hideQuickPanel();
                        }
                    }));
                    box.addView(panelButton("\uD83E\uDD16 Agent tab kholo", new Runnable() {
                        public void run() {
                            hideQuickPanel();
                            openAgentTab();
                        }
                    }));
                    box.addView(panelButton("\uD83D\uDCF1 Refresh / open Deep", new Runnable() {
                        public void run() {
                            hideQuickPanel();
                            try {
                                Intent i = new Intent(appCtx, MainActivity.class);
                                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
                                appCtx.startActivity(i);
                            } catch (Throwable ignored) {
                            }
                        }
                    }));
                    box.addView(panelButton("\u2716 Band karo", new Runnable() {
                        public void run() {
                            hideQuickPanel();
                        }
                    }));
                    int type = Build.VERSION.SDK_INT >= 26 ? WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY : WindowManager.LayoutParams.TYPE_PHONE;
                    WindowManager.LayoutParams plp = new WindowManager.LayoutParams(WindowManager.LayoutParams.WRAP_CONTENT,
                            WindowManager.LayoutParams.WRAP_CONTENT, type,
                            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL
                                    | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN, PixelFormat.TRANSLUCENT);
                    plp.gravity = Gravity.END | Gravity.CENTER_VERTICAL;
                    plp.x = (int) (d * 8);
                    if (wm != null) {
                        wm.addView(box, plp);
                        panelRoot = box;
                    }
                } catch (Throwable ignored) {
                }
            }
        });
    }

    private static Button panelButton(String text, final Runnable action) {
        Button b = new Button(appCtx);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(13.5f);
        b.setTextColor(Color.WHITE);
        b.setBackgroundColor(Color.parseColor("#1A2438"));
        float d = appCtx.getResources().getDisplayMetrics().density;
        b.setPadding((int) (12 * d), 0, (int) (12 * d), 0);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.topMargin = (int) (6 * d);
        b.setLayoutParams(lp);
        b.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                try {
                    action.run();
                } catch (Throwable ignored) {
                }
            }
        });
        return b;
    }

    static void hideQuickPanel() {
        try {
            if (wm != null && panelRoot != null) wm.removeView(panelRoot);
        } catch (Throwable ignored) {
        }
        panelRoot = null;
    }

    private static void openAgentTab() {
        try {
            Intent i = new Intent(appCtx, MainActivity.class);
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
            i.putExtra("open_agent", true);
            PendingIntent pi = PendingIntent.getActivity(appCtx, 22, i, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            pi.send();
        } catch (Throwable ignored) {
        }
    }

    private static void runLastMacro(boolean hour) {
        try {
            String macro = appCtx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE).getString("agent_last_macro", "");
            if (macro == null || macro.trim().isEmpty()) {
                Toast.makeText(appCtx, "Pehle 🎯 Game tap picker se macro record karo", Toast.LENGTH_SHORT).show();
                return;
            }
            String goal = hour ? ("loop: " + macro + " for 60 minutes") : ("loop: " + macro + " jab tak main na rokun");
            hideQuickPanel();
            AgentRunner.startTask(appCtx, goal, true);
        } catch (Throwable ignored) {
        }
    }

    // ------------------------------------------------------------------ 0.33.0 game macro tap picker
    static void showTapPicker(final Context ctx) {
        if (ctx == null) return;
        appCtx = ctx.getApplicationContext();
        MAIN.post(new Runnable() {
            public void run() {
                try {
                    hideTapPicker();
                    hideQuickPanel();
                    if (!AgentRunner.canOverlay(appCtx)) {
                        Toast.makeText(appCtx, "Overlay permission OFF hai (Agent tab me Overlay ON karo)", Toast.LENGTH_SHORT).show();
                        return;
                    }
                    wm = (WindowManager) appCtx.getSystemService(Context.WINDOW_SERVICE);
                    float d = appCtx.getResources().getDisplayMetrics().density;
                    FrameLayout frame = new FrameLayout(appCtx);
                    final PickerView pv = new PickerView(appCtx);
                    frame.addView(pv, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
                    LinearLayout bar = new LinearLayout(appCtx);
                    bar.setOrientation(LinearLayout.HORIZONTAL);
                    bar.setGravity(Gravity.CENTER_VERTICAL);
                    GradientDrawable bg = new GradientDrawable();
                    bg.setCornerRadius(16 * d);
                    bg.setColor(Color.parseColor("#F20B1220"));
                    bg.setStroke(Math.max(1, (int) d), Color.parseColor("#556366F1"));
                    bar.setBackground(bg);
                    bar.setPadding((int) (d * 6), (int) (d * 6), (int) (d * 6), (int) (d * 6));
                    final TextView info = new TextView(appCtx);
                    info.setText("🎯 0 taps — game ke buttons par tap karo");
                    info.setTextColor(Color.WHITE);
                    info.setTextSize(11f);
                    info.setSingleLine(true);
                    info.setEllipsize(TextUtils.TruncateAt.END);
                    LinearLayout.LayoutParams ilp = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
                    bar.addView(info, ilp);
                    final Runnable refreshInfo = new Runnable() {
                        public void run() {
                            info.setText("🎯 " + pv.count() + " taps — game ke buttons par tap karo");
                        }
                    };
                    pv.infoRefresher = refreshInfo;
                    bar.addView(compactButton("↶ Undo", new Runnable() {
                        public void run() {
                            pv.undo();
                            refreshInfo.run();
                        }
                    }));
                    bar.addView(compactButton("✖ Cancel", new Runnable() {
                        public void run() {
                            hideTapPicker();
                        }
                    }));
                    bar.addView(compactButton("✔ Done", new Runnable() {
                        public void run() {
                            String macro = pv.macro();
                            if (macro.isEmpty()) {
                                Toast.makeText(appCtx, "Koi tap record nahi hua", Toast.LENGTH_SHORT).show();
                                return;
                            }
                            try {
                                appCtx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE).edit()
                                        .putString("agent_last_macro", macro).apply();
                            } catch (Throwable ignored) {
                            }
                            int cnt = pv.count();
                            hideTapPicker();
                            Toast.makeText(appCtx, "Macro saved (" + cnt + " taps) — bubble/notification → ▶ Macro chalao", Toast.LENGTH_LONG).show();
                        }
                    }));
                    FrameLayout.LayoutParams blp = new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT);
                    blp.gravity = Gravity.TOP;
                    blp.topMargin = (int) (d * 34);
                    blp.leftMargin = (int) (d * 6);
                    blp.rightMargin = (int) (d * 6);
                    frame.addView(bar, blp);
                    int type = Build.VERSION.SDK_INT >= 26 ? WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY : WindowManager.LayoutParams.TYPE_PHONE;
                    WindowManager.LayoutParams wlp = new WindowManager.LayoutParams(WindowManager.LayoutParams.MATCH_PARENT,
                            WindowManager.LayoutParams.MATCH_PARENT, type,
                            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                            PixelFormat.TRANSLUCENT);
                    wlp.gravity = Gravity.TOP | Gravity.START;
                    if (wm != null) {
                        wm.addView(frame, wlp);
                        pickerRoot = frame;
                    }
                } catch (Throwable ignored) {
                }
            }
        });
    }

    static void hideTapPicker() {
        try {
            if (wm != null && pickerRoot != null) wm.removeView(pickerRoot);
        } catch (Throwable ignored) {
        }
        pickerRoot = null;
    }

    private static Button compactButton(String text, final Runnable action) {
        Button b = new Button(appCtx);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(11.5f);
        b.setTextColor(Color.WHITE);
        b.setBackgroundColor(Color.parseColor("#1A2438"));
        float d = appCtx.getResources().getDisplayMetrics().density;
        b.setPadding((int) (8 * d), 0, (int) (8 * d), 0);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.leftMargin = (int) (4 * d);
        b.setLayoutParams(lp);
        b.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                try {
                    action.run();
                } catch (Throwable ignored) {
                }
            }
        });
        return b;
    }

    private static final class PickerView extends View {
        private final Paint fill = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint ring = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint txt = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint hint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final java.util.ArrayList<int[]> pts = new java.util.ArrayList<>();
        private final int[] loc = new int[2];
        Runnable infoRefresher;
        private float downX, downY;
        private boolean moved;

        PickerView(Context c) {
            super(c);
            setBackgroundColor(Color.parseColor("#55000000"));
        }

        int count() {
            return pts.size();
        }

        void undo() {
            if (!pts.isEmpty()) {
                pts.remove(pts.size() - 1);
                invalidate();
            }
        }

        String macro() {
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < pts.size(); i++) {
                if (i > 0) sb.append("; wait 350; ");
                sb.append("tap ").append(pts.get(i)[0]).append(' ').append(pts.get(i)[1]);
            }
            return sb.toString();
        }

        @Override
        protected void onDraw(Canvas cv) {
            super.onDraw(cv);
            float d = getResources().getDisplayMetrics().density;
            getLocationOnScreen(loc);
            hint.setColor(Color.parseColor("#E2E8F0"));
            hint.setTextAlign(Paint.Align.CENTER);
            hint.setTextSize(14f * d);
            cv.drawText("Game me jis button par tap karna hai (order me) tap karo", getWidth() / 2f, getHeight() * 0.15f, hint);
            hint.setTextSize(11.5f * d);
            hint.setColor(Color.parseColor("#94A3B8"));
            cv.drawText("Max 16 taps · upar Done / Undo / Cancel", getWidth() / 2f, getHeight() * 0.15f + 20f * d, hint);
            int n = pts.size();
            for (int i = 0; i < n; i++) {
                float x = pts.get(i)[0] - loc[0], y = pts.get(i)[1] - loc[1];
                fill.setColor(0xCC2563EB);
                cv.drawCircle(x, y, 19 * d, fill);
                ring.setStyle(Paint.Style.STROKE);
                ring.setStrokeWidth(2.5f * d);
                ring.setColor(Color.WHITE);
                cv.drawCircle(x, y, 19 * d, ring);
                txt.setColor(Color.WHITE);
                txt.setTextAlign(Paint.Align.CENTER);
                txt.setTypeface(Typeface.DEFAULT_BOLD);
                txt.setTextSize(13 * d);
                Paint.FontMetrics fm = txt.getFontMetrics();
                cv.drawText(String.valueOf(i + 1), x, y - (fm.ascent + fm.descent) / 2f, txt);
            }
        }

        @Override
        public boolean onTouchEvent(MotionEvent e) {
            switch (e.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    downX = e.getRawX();
                    downY = e.getRawY();
                    moved = false;
                    return true;
                case MotionEvent.ACTION_MOVE:
                    if (Math.abs(e.getRawX() - downX) > 28 || Math.abs(e.getRawY() - downY) > 28) moved = true;
                    return true;
                case MotionEvent.ACTION_UP:
                    if (!moved) {
                        if (pts.size() >= 16) {
                            Toast.makeText(getContext(), "Max 16 taps — Done dabao ya Undo karo", Toast.LENGTH_SHORT).show();
                        } else {
                            pts.add(new int[]{Math.round(e.getRawX()), Math.round(e.getRawY())});
                            invalidate();
                            if (infoRefresher != null) infoRefresher.run();
                        }
                    }
                    return true;
            }
            return true;
        }
    }

    private static final class BubbleView extends View {
        private final Paint fill = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint ring = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint txt = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Handler h = new Handler(Looper.getMainLooper());
        private final int slop;
        private float downRawX, downRawY;
        private int startX, startY;
        private boolean moved, longFired;
        private long downAt;
        private final Runnable longPress = new Runnable() {
            public void run() {
                if (!moved && !longFired) {
                    longFired = true;
                    try {
                        performHapticFeedback(android.view.HapticFeedbackConstants.LONG_PRESS);
                    } catch (Throwable ignored) {
                    }
                    openApp();
                }
            }
        };

        BubbleView(Context c) {
            super(c);
            slop = ViewConfiguration.get(c).getScaledTouchSlop();
            setClickable(true);
            setContentDescription("Deep Agent bubble");
        }

        @Override
        protected void onDraw(Canvas cv) {
            float w = getWidth(), hh = getHeight();
            float cx = w / 2f, cy = hh / 2f;
            float density = getResources().getDisplayMetrics().density;
            float r = Math.min(cx, cy) - 3f * density;
            if (r <= 0) return;
            boolean conf = AgentRunner.isConfirmPending();
            boolean run = AgentRunner.isRunning();
            boolean err = "error".equals(AgentRunner.getState()) && !run;
            boolean busy = run && !conf;
            int col = conf ? 0xFFD97706 : (err ? 0xFFDC2626 : (busy ? 0xFF0891B2 : 0xFF4F46E5));
            String dockMode = getContext().getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE).getString("agent_bubble_dock", "");
            if (moved && !longFired) {  // dragging: iPhone-style camera punch-hole look
                float pr = r * 0.44f;
                fill.setColor(0xFF05070C);
                cv.drawCircle(cx, cy, pr, fill);
                ring.setStyle(Paint.Style.STROKE);
                ring.setStrokeWidth(density * 1.8f);
                ring.setColor(0xFF334155);
                ring.setAlpha(255);
                cv.drawCircle(cx, cy, pr, ring);
                ring.setColor(busy ? 0xFF0891B2 : (conf ? 0xFFD97706 : 0xFF3B82F6));
                ring.setAlpha(190);
                cv.drawCircle(cx + pr * 0.16f, cy - pr * 0.16f, pr * 0.26f, ring);
                return;
            }
            if ("island".equals(dockMode)) {  // Dynamic Island style pill docked at top-center
                float pw = w - 4f * density, ph = Math.max(20f * density, hh * 0.46f);
                float left = cx - pw / 2f, top = cy - ph / 2f;
                fill.setColor(0xFF05070C);
                cv.drawRoundRect(new android.graphics.RectF(left, top, left + pw, top + ph), ph / 2f, ph / 2f, fill);
                ring.setStyle(Paint.Style.STROKE);
                ring.setStrokeWidth(density * 1.4f);
                ring.setColor(col);
                ring.setAlpha(225);
                cv.drawRoundRect(new android.graphics.RectF(left + 1.5f, top + 1.5f, left + pw - 1.5f, top + ph - 1.5f), ph / 2f, ph / 2f, ring);
                fill.setColor(col);
                cv.drawCircle(left + ph * 0.56f, cy, ph * 0.25f, fill);
                if (busy) postInvalidateDelayed(100);
                return;
            }
            fill.setColor(col);
            cv.drawCircle(cx, cy, r, fill);
            ring.setStyle(Paint.Style.STROKE);
            ring.setStrokeWidth(density * 2.2f);
            ring.setColor(Color.WHITE);
            if (busy) {
                float phase = (SystemClock.uptimeMillis() % 900) / 900f;
                ring.setAlpha((int) (60 + 140 * Math.abs(Math.sin(phase * Math.PI))));
            } else {
                ring.setAlpha(95);
            }
            cv.drawCircle(cx, cy, r - ring.getStrokeWidth() / 2f, ring);
            txt.setColor(Color.WHITE);
            txt.setTextAlign(Paint.Align.CENTER);
            txt.setTypeface(Typeface.DEFAULT_BOLD);
            txt.setTextSize(r * 0.74f);
            Paint.FontMetrics fm = txt.getFontMetrics();
            cv.drawText(conf ? "?" : "D", cx, cy - (fm.ascent + fm.descent) / 2f, txt);
            if (busy) postInvalidateDelayed(70);
        }

        @Override
        public boolean onTouchEvent(MotionEvent e) {
            switch (e.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    downRawX = e.getRawX();
                    downRawY = e.getRawY();
                    startX = lp.x;
                    startY = lp.y;
                    moved = false;
                    longFired = false;
                    downAt = SystemClock.uptimeMillis();
                    h.postDelayed(longPress, 560);
                    return true;
                case MotionEvent.ACTION_MOVE: {
                    float dx = e.getRawX() - downRawX, dy = e.getRawY() - downRawY;
                    if (!moved && (Math.abs(dx) > slop || Math.abs(dy) > slop)) {
                        moved = true;
                        h.removeCallbacks(longPress);
                    }
                    if (moved) {
                        lp.x = startX + (int) dx;
                        lp.y = startY + (int) dy;
                        try {
                            if (wm != null && root != null) wm.updateViewLayout(root, lp);
                        } catch (Throwable ignored) {
                        }
                    }
                    return true;
                }
                case MotionEvent.ACTION_UP:
                    h.removeCallbacks(longPress);
                    if (moved) {  // 0.33.0: dock to nearest edge, or top-center Dynamic Island style
                        try {
                            Context c = getContext();
                            android.content.SharedPreferences sp = c.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
                            float d = c.getResources().getDisplayMetrics().density;
                            int sw = c.getResources().getDisplayMetrics().widthPixels;
                            int sh = c.getResources().getDisplayMetrics().heightPixels;
                            int bs = (int) (d * 56);
                            String dock;
                            if (e.getRawY() < sh * 0.16f && e.getRawX() > sw * 0.25f && e.getRawX() < sw * 0.75f) {
                                dock = "island";
                                lp.x = Math.max(0, sw / 2 - bs / 2);
                                lp.y = 0;
                            } else if (e.getRawX() < sw / 2f) {
                                dock = "left";
                                lp.x = 0;
                                lp.y = Math.max((int) (d * 30), Math.min(sh - bs - (int) (d * 30), lp.y));
                            } else {
                                dock = "right";
                                lp.x = Math.max(0, sw - bs);
                                lp.y = Math.max((int) (d * 30), Math.min(sh - bs - (int) (d * 30), lp.y));
                            }
                            if (wm != null && root != null) wm.updateViewLayout(root, lp);
                            sp.edit().putString("agent_bubble_dock", dock).putInt("agent_bubble_x", lp.x).putInt("agent_bubble_y", lp.y).apply();
                            invalidate();
                        } catch (Throwable ignored) {
                        }
                        moved = false;
                    } else if (!longFired && SystemClock.uptimeMillis() - downAt < 560) {
                        performClick();
                        onTap();
                    }
                    return true;
                case MotionEvent.ACTION_CANCEL:
                    h.removeCallbacks(longPress);
                    return true;
            }
            return super.onTouchEvent(e);
        }

        @Override
        public boolean performClick() {
            super.performClick();
            return true;
        }

        private void onTap() {
            Context c = getContext();
            try {
                if (AgentRunner.isConfirmPending()) {
                    AgentRunner.confirmPending(c);
                } else if (AgentRunner.isRunning()) {
                    AgentRunner.stopTask(c);
                } else {
                    Intent i = new Intent(c, AgentVoiceActivity.class);
                    i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_ANIMATION);
                    c.startActivity(i);
                }
            } catch (Throwable ignored) {
            }
        }

        private void openApp() {
            try {
                Context c = getContext();
                Intent i = new Intent(c, MainActivity.class);
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
                i.putExtra("open_agent", true);
                PendingIntent pi = PendingIntent.getActivity(c, 21, i, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
                pi.send();
            } catch (Throwable ignored) {
            }
        }
    }
}
