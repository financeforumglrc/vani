package com.deep.phone;

import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.text.TextUtils;
import android.view.DisplayCutout;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.view.WindowMetrics;
import java.util.List;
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
    private static boolean islandMode = false;
    private static int islandCutW = 0, islandCutH = 0;  // 0.46.0: real display-cutout size (px) the island wraps
    private static int islandLeftW = 0, islandRightW = 0;  // 0.49.0: asymmetric wings (realme GT 7: compact right wing clears status-bar icons)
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

    /**
     * 0.46.0 iPhone-style Dynamic Island around the REAL camera cutout (realme GT 7 punch-hole, notches, etc.):
     * reads DisplayCutout via WindowMetrics/WindowInsets (API 30+) and returns {x, y, w, h, cutW, cutH, leftW, rightW}.
     * 0.49.0 (realme GT 7 on-device fix): the pill is asymmetric like the iPhone island — wide LEFT wing (brand/status)
     * and compact RIGHT wing on real cutout devices — so its right edge stops before the status-bar icons
     * (Bluetooth / charging / network speed draw ABOVE overlay windows on realme UI and used to sit on the right wing).
     * The pill is also a bit taller (cutH + 18dp) because the top status-bar touch zone swallows taps: the lower part
     * of the island (below the status bar) is now a bigger tap target. [[0.46.0 island geometry]] [[0.49.0 island wings]]
     */
    static int[] computeIsland(Context ctx) {
        float d = ctx.getResources().getDisplayMetrics().density;
        int sw = ctx.getResources().getDisplayMetrics().widthPixels;
        int cutW, cutH, cx = sw / 2, cy;
        Rect cut = null;
        if (Build.VERSION.SDK_INT >= 30) {
            try {
                WindowManager w = (WindowManager) ctx.getSystemService(Context.WINDOW_SERVICE);
                WindowMetrics wmtr = w.getCurrentWindowMetrics();
                WindowInsets wi = wmtr.getWindowInsets();
                DisplayCutout dc = wi.getDisplayCutout();  // null when the display has no cutout
                if (dc != null) {
                    List<Rect> rects = dc.getBoundingRects();
                    if (rects != null && !rects.isEmpty()) {
                        for (Rect r : rects) {
                            if (r != null && r.width() > 0 && r.height() > 0) {
                                cut = new Rect(r);
                                if (r.top <= (int) (d * 10f)) break;  // prefer the top camera cutout
                            }
                        }
                    }
                }
            } catch (Throwable ignored) {
            }
        }
        if (cut != null) {
            cutW = cut.width();
            cutH = cut.height();
            cx = cut.centerX();
            cy = cut.centerY();
        } else {
            cutW = 0;
            cutH = 0;
            cy = Math.round(d * 25f);
        }
        int leftWing = Math.round(d * 46f);
        int rightWing = cut != null ? Math.round(d * 16f) : leftWing;  // compact right wing only when a real cutout exists
        int visualCut = cut != null ? cutW : Math.round(d * 18f);
        int w = Math.min(sw, visualCut + leftWing + rightWing);
        int h = Math.max(Math.round(d * 34f), (cut != null ? cutH : Math.round(d * 18f)) + Math.round(d * 18f));
        int x = cut != null ? Math.max(0, Math.min(sw - w, cx - leftWing - visualCut / 2))
                : Math.max(0, Math.min(sw - w, cx - w / 2));
        int y = cut != null ? Math.max(0, cy - h / 2) : Math.round(d * 8f);
        return new int[]{x, y, w, h, cutW, cutH, leftWing, rightWing};
    }

    /** 0.46.0: switch the overlay window to the cutout-hugging Dynamic Island capsule. [[0.46.0 island apply]] */
    static void applyIsland(Context ctx) {
        if (ctx == null || lp == null) return;
        int[] g = computeIsland(ctx);
        islandMode = true;
        islandCutW = g[4];
        islandCutH = g[5];
        islandLeftW = g[6];
        islandRightW = g[7];
        lp.gravity = Gravity.TOP | Gravity.START;
        lp.width = g[2];
        lp.height = g[3];
        lp.x = g[0];
        lp.y = g[1];
        lp.flags |= WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN;
        if (Build.VERSION.SDK_INT >= 30) {
            lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS;  // draw around the camera hole
        } else if (Build.VERSION.SDK_INT >= 28) {
            lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
        }
        if (root != null && bubble != null) {
            if (label != null) label.setVisibility(View.GONE);
            root.setPadding(0, 0, 0, 0);
            bubble.setLayoutParams(new LinearLayout.LayoutParams(g[2], g[3]));
        }
    }

    /** 0.46.0: back to the normal 56dp draggable bubble. [[0.46.0 bubble restore]] */
    static void applyBubble(Context ctx) {
        if (ctx == null) return;
        float d = ctx.getResources().getDisplayMetrics().density;
        islandMode = false;
        islandCutW = 0;
        islandCutH = 0;
        islandLeftW = 0;
        islandRightW = 0;
        if (lp != null) {
            lp.width = WindowManager.LayoutParams.WRAP_CONTENT;
            lp.height = WindowManager.LayoutParams.WRAP_CONTENT;
            lp.flags &= ~WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS;
            if (Build.VERSION.SDK_INT >= 28) {
                lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_DEFAULT;
            }
        }
        if (root != null && bubble != null) {
            int bs = (int) (d * 56);
            bubble.setLayoutParams(new LinearLayout.LayoutParams(bs, bs));
        }
    }

    /** 0.46.0: dragging out of the top island restores the bubble under the finger. [[0.46.0 island drag]] */
    static int[] dragFromIsland(Context ctx, float rawX, float rawY) {
        float d = ctx.getResources().getDisplayMetrics().density;
        int sw = ctx.getResources().getDisplayMetrics().widthPixels;
        int sh = ctx.getResources().getDisplayMetrics().heightPixels;
        int bs = (int) (d * 56);
        applyBubble(ctx);
        if (lp != null) {
            lp.x = Math.max(0, Math.min(sw - bs, Math.round(rawX - bs / 2f)));
            lp.y = Math.max((int) (d * 24), Math.min(sh - bs - (int) (d * 24), Math.round(rawY - bs / 2f)));
            if (root != null && wm != null) {
                try {
                    wm.updateViewLayout(root, lp);
                } catch (Throwable ignored) {
                }
            }
        }
        return new int[]{lp != null ? lp.x : 0, lp != null ? lp.y : 0};
    }

    static boolean isIslandMode() {
        return islandMode;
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
                lp.gravity = Gravity.TOP | Gravity.START;
                applyIsland(appCtx);  // 0.46.0: wrap the real camera cutout (punch-hole) instead of a blind top-center pill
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
        islandMode = false;
        islandCutW = 0;
        islandCutH = 0;
        islandLeftW = 0;
        islandRightW = 0;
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
            if (islandMode) {  // island draws its own status wings around the camera — no floating label above it
                label.setVisibility(View.GONE);
                if (bubble != null) bubble.invalidate();
                return;
            }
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
        private boolean moved, longFired, wasIsland;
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
            if (islandMode && !moved) {  // 0.46.0: Dynamic Island capsule wrapped around the real camera cutout (wings on both sides)
                float hgt = hh, rad = hgt / 2f;
                fill.setStyle(Paint.Style.FILL);
                fill.setColor(0xFF05070C);
                fill.setAlpha(255);
                cv.drawRoundRect(new RectF(0, 0, w, hgt), rad, rad, fill);
                ring.setStyle(Paint.Style.STROKE);
                ring.setStrokeWidth(density * 1.5f);
                ring.setColor(0xFF0F172A);
                ring.setAlpha(220);
                cv.drawRoundRect(new RectF(density * 1.5f, density * 1.5f, w - density * 1.5f, hgt - density * 1.5f), rad, rad, ring);
                ring.setColor(col);
                ring.setAlpha(conf ? 240 : 165);
                ring.setStrokeWidth(density * 1.4f);
                cv.drawRoundRect(new RectF(density * 1.6f, density * 1.6f, w - density * 1.6f, hgt - density * 1.6f), rad - density, rad - density, ring);
                // 0.49.0 realme GT 7: asymmetric wings — wide LEFT wing (brand glyph) + compact RIGHT wing (status dot) on
                // real cutout devices so the pill ends before the system status-bar icons (they draw above overlays and
                // used to sit right on top of the right wing dot). The camera hole is left-of-centre like the iPhone island.
                float cutW = islandCutW, cutH = islandCutH;
                float leftW = islandLeftW > 0 ? islandLeftW : (w - cutW) / 2f;
                float rightW = islandRightW > 0 ? islandRightW : (w - cutW) / 2f;
                float cutCx = cutW > 0f ? leftW + cutW / 2f : w / 2f;
                if (cutW > 0f && cutH > 0f) {
                    ring.setStrokeWidth(Math.max(1f, density * 1.2f));
                    ring.setColor(0xFF1E293B);
                    ring.setAlpha(230);
                    cv.drawCircle(cutCx, cy, Math.min(cutW, cutH) * 0.42f, ring);  // lens cue around the REAL cutout centre
                }
                float lx = leftW / 2f, rx = w - rightW / 2f;
                // left wing: brand glyph / confirm glyph / busy dots
                txt.setColor(conf ? 0xFFFBBF24 : 0xFFE0E7FF);
                txt.setTextAlign(Paint.Align.CENTER);
                txt.setTypeface(Typeface.DEFAULT_BOLD);
                txt.setTextSize(Math.min(hgt * 0.36f, leftW * 0.56f));
                Paint.FontMetrics fm = txt.getFontMetrics();
                cv.drawText(conf ? "?" : (busy ? "…" : "D"), lx, cy - (fm.ascent + fm.descent) / 2f, txt);
                // right wing: live status dot with pulsing halo while working (sized to the compact right wing)
                float pulse = busy ? (0.55f + 0.45f * (float) Math.abs(Math.sin((SystemClock.uptimeMillis() % 900) / 900f * Math.PI))) : 1f;
                float halo = Math.max(density * 6.4f, Math.min(hgt * 0.18f, rightW * 0.40f));
                float dot = Math.max(density * 3.2f, halo * 0.55f);
                fill.setColor(col);
                fill.setAlpha((int) (255 * pulse));
                cv.drawCircle(rx, cy, dot, fill);
                ring.setStyle(Paint.Style.STROKE);
                ring.setStrokeWidth(density * 1.3f);
                ring.setColor(col);
                ring.setAlpha((int) (150 * pulse));
                cv.drawCircle(rx, cy, halo, ring);
                if (busy) postInvalidateDelayed(70);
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
                    wasIsland = islandMode;  // 0.46.0: dragging out of the cutout island switches back to the free bubble
                    downAt = SystemClock.uptimeMillis();
                    h.postDelayed(longPress, 560);
                    return true;
                case MotionEvent.ACTION_MOVE: {
                    float dx = e.getRawX() - downRawX, dy = e.getRawY() - downRawY;
                    if (!moved && (Math.abs(dx) > slop || Math.abs(dy) > slop)) {
                        moved = true;
                        h.removeCallbacks(longPress);
                        if (wasIsland || islandMode) {
                            int[] ip = dragFromIsland(getContext(), e.getRawX(), e.getRawY());
                            startX = ip[0];
                            startY = ip[1];
                            downRawX = e.getRawX();
                            downRawY = e.getRawY();
                            wasIsland = false;
                            dx = 0;
                            dy = 0;
                        }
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
                                applyIsland(c);  // 0.46.0: snap around the real camera cutout (or compact top-center fallback)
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
                            moved = false;
                            update();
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
