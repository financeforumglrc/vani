package com.deep.phone;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.AccessibilityServiceInfo;
import android.accessibilityservice.GestureDescription;
import android.graphics.Bitmap;
import android.graphics.ColorSpace;
import android.graphics.Path;
import android.graphics.Rect;
import android.hardware.HardwareBuffer;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.DisplayMetrics;
import android.util.Log;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

/**
 * 0.26.0 Deep Agent: the on-device AccessibilityService that lets Deep see the phone screen (compressed UI
 * tree + screenshot on Android 11+) and operate it (tap / long-press / swipe / pinch, text input, Back/Home/
 * Recents, open apps). The agent loop lives in {@link AgentRunner}; this service only exposes safe primitives.
 */
public class DeepAgentService extends AccessibilityService {
    private static volatile DeepAgentService inst;
    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile String fgPkg = "";
    private volatile long lastEventAt = 0;
    private volatile long lastInstallTry = 0;
    private static volatile Thread installWatch = null;

    public static DeepAgentService get() {
        return inst;
    }

    public static boolean isReady() {
        return inst != null;
    }

    @Override
    protected void onServiceConnected() {
        super.onServiceConnected();
        inst = this;
        try {
            AccessibilityServiceInfo info = getServiceInfo();
            if (info != null) {
                info.flags |= AccessibilityServiceInfo.FLAG_REPORT_VIEW_IDS
                        | AccessibilityServiceInfo.FLAG_INCLUDE_NOT_IMPORTANT_VIEWS
                        | AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS;
                setServiceInfo(info);
            }
        } catch (Throwable ignored) {
        }
        try {
            AgentRunner.onServiceReady(getApplicationContext());
        } catch (Throwable ignored) {
        }
        try {
            ScreenStreamer.onServiceReady(getApplicationContext());
        } catch (Throwable ignored) {
        }
        try {
            if (SelfUpdater.autoConfirmActive()) startInstallWatch();
        } catch (Throwable ignored) {
        }
    }

    @Override
    public void onDestroy() {
        try {
            ScreenStreamer.onServiceLost();
        } catch (Throwable ignored) {
        }
        if (inst == this) inst = null;
        super.onDestroy();
    }

    @Override
    public void onInterrupt() {
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {
        if (event == null) return;
        lastEventAt = System.currentTimeMillis();
        try {
            int type = event.getEventType();
            if (type == AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED) {
                CharSequence p = event.getPackageName();
                if (p != null) {
                    String s = p.toString();
                    if (!s.equals(getPackageName())) fgPkg = s;
                }
            }
        } catch (Throwable ignored) {
        }
        // 0.34.3 self-update: while our PackageInstaller session is waiting, confirm the system installer dialog
        // ("Update"/"Install") automatically. If the OEM blocks accessibility clicks, the dialog simply stays for one tap.
        try {
            int tp = event.getEventType();
            CharSequence pn = event.getPackageName();
            String ps = pn == null ? "" : pn.toString().toLowerCase(Locale.ROOT);
            if ((tp == AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED || tp == AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED)
                    && ps.contains("packageinstaller") && SelfUpdater.autoConfirmActive()) {
                long now = SystemClock.uptimeMillis();
                if (now - lastInstallTry > 1200) {
                    lastInstallTry = now;
                    Thread t = new Thread(new Runnable() {
                        public void run() {
                            try {
                                Thread.sleep(700);
                            } catch (InterruptedException ignored) {
                            }
                            if (!SelfUpdater.autoConfirmActive()) return;
                            try {
                                if (tapInstallDialogButton()) {
                                    SelfUpdater.noteAutoConfirmed();
                                    Log.i("DeepAgent", "update dialog gesture-tap sent");
                                }
                            } catch (Throwable ignored) {
                            }
                        }
                    }, "deep-install-click");
                    t.setDaemon(true);
                    t.start();
                }
            }
        } catch (Throwable ignored) {
        }
    }

    /**
     * 0.34.3: system installer dialogs ignore AccessibilityNodeInfo.ACTION_CLICK from third-party services, so tap the
     * visible "Update"/"Install" button by its bounds with an accessibility gesture (like a real finger tap).
     */
    private static volatile long lastInstallGestureAt = 0;
    private static volatile long lastInstallMissLog = 0;
    private boolean tapInstallDialogButton() {
        final String[] want = {"update", "install", "install anyway", "continue"};
        try {
            List<AccessibilityNodeInfo> rs = roots();
            for (AccessibilityNodeInfo root : rs) {
                String pkg = "";
                try {
                    CharSequence p = root.getPackageName();
                    pkg = p == null ? "" : p.toString();
                } catch (Throwable ignored) {
                }
                if (!pkg.toLowerCase(Locale.ROOT).contains("packageinstaller")) continue;
                AccessibilityNodeInfo hit = findClickableText(root, want, 0);
                if (hit == null) continue;
                Rect r = new Rect();
                try {
                    hit.getBoundsInScreen(r);
                } catch (Throwable ignored) {
                }
                long now = SystemClock.uptimeMillis();
                if (now - lastInstallGestureAt > 2400) {
                    lastInstallGestureAt = now;
                    boolean tapped = false;
                    if (r.width() > 0 && r.height() > 0) tapped = gestureTap(r.centerX(), r.centerY());
                    Log.i("DeepAgent", "install button '" + hit.getText() + "' at " + r.centerX() + "," + r.centerY() + " gestureTap=" + tapped);
                    if (tapped) return true;
                }
                boolean clicked = false;
                AccessibilityNodeInfo cur = hit;
                for (int i = 0; i < 4 && cur != null; i++) {
                    try {
                        if (cur.isClickable() || cur.isCheckable()) {
                            clicked = cur.performAction(AccessibilityNodeInfo.ACTION_CLICK);
                            break;
                        }
                        cur = cur.getParent();
                    } catch (Throwable ignored) {
                    }
                }
                Log.i("DeepAgent", "install button '" + hit.getText() + "' at " + r.centerX() + "," + r.centerY() + " actionClick=" + clicked);
                if (clicked) return true;
            }
            if (SystemClock.uptimeMillis() - lastInstallMissLog > 4000) {
                lastInstallMissLog = SystemClock.uptimeMillis();
                Log.i("DeepAgent", "install watch: no installer button visible (roots=" + rs.size() + ")");
            }
        } catch (Throwable ignored) {
        }
        return false;
    }

    /** Depth-first search for a clickable Button/label whose text/desc equals one of the wanted words. */
    private AccessibilityNodeInfo findClickableText(AccessibilityNodeInfo n, String[] want, int depth) {
        if (n == null || depth > 40) return null;
        try {
            CharSequence tx = n.getText();
            CharSequence ds = n.getContentDescription();
            String t = (tx == null ? "" : tx.toString()).trim().toLowerCase(Locale.ROOT);
            String d = (ds == null ? "" : ds.toString()).trim().toLowerCase(Locale.ROOT);
            boolean btn = false;
            try {
                btn = n.isClickable() || "android.widget.Button".equals(String.valueOf(n.getClassName()));
            } catch (Throwable ignored) {
            }
            if (btn) {
                for (String w : want) {
                    if (t.equals(w) || d.equals(w)) return n;
                }
            }
        } catch (Throwable ignored) {
        }
        try {
            int c = n.getChildCount();
            for (int i = 0; i < c; i++) {
                AccessibilityNodeInfo ch = null;
                try {
                    ch = n.getChild(i);
                } catch (Throwable ignored) {
                }
                AccessibilityNodeInfo f = findClickableText(ch, want, depth + 1);
                if (f != null) return f;
            }
        } catch (Throwable ignored) {
        }
        return null;
    }

    /** 0.34.3: watchdog while a self-update session waits for the system installer dialog. */
    static void startInstallWatch() {
        Thread old = installWatch;
        if (old != null && old.isAlive()) return;
        Thread t = new Thread(new Runnable() {
            public void run() {
                long lastTry = 0;
                Log.i("DeepAgent", "install watch started");
                while (SelfUpdater.autoConfirmActive()) {
                    try {
                        long now = SystemClock.uptimeMillis();
                        if (now - lastTry > 1500) {
                            lastTry = now;
                            DeepAgentService svcForTick = DeepAgentService.get();
                            Boolean ok = svcForTick == null ? null : svcForTick.onMain(new Callable<Boolean>() {
                                public Boolean call() {
                                    DeepAgentService cur = DeepAgentService.get();
                                    if (cur == null) return Boolean.FALSE;
                                    return cur.tapInstallDialogButton();
                                }
                            }, null, 4000);
                            if (ok != null && ok) {
                                SelfUpdater.noteAutoConfirmed();
                                Log.i("DeepAgent", "update dialog auto-confirm attempted");
                            }
                        }
                        Thread.sleep(350);
                    } catch (InterruptedException e) {
                        break;
                    } catch (Throwable ignored) {
                    }
                }
            }
        }, "deep-install-watch");
        t.setDaemon(true);
        installWatch = t;
        t.start();
    }

    // ------------------------------------------------------------------ geometry helpers
    @SuppressWarnings("deprecation")
    public int[] screenSize() {
        try {
            WindowManager wm = (WindowManager) getSystemService(WINDOW_SERVICE);
            if (Build.VERSION.SDK_INT >= 30) {
                Rect r = wm.getMaximumWindowMetrics().getBounds();
                if (r.width() > 0 && r.height() > 0) return new int[]{r.width(), r.height()};
            }
            DisplayMetrics dm = new DisplayMetrics();
            wm.getDefaultDisplay().getRealMetrics(dm);
            if (dm.widthPixels > 0 && dm.heightPixels > 0) return new int[]{dm.widthPixels, dm.heightPixels};
        } catch (Throwable ignored) {
        }
        return new int[]{1080, 2400};
    }

    private <T> T onMain(Callable<T> c, T fallback, long ms) {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            try {
                return c.call();
            } catch (Throwable e) {
                return fallback;
            }
        }
        final AtomicReference<T> ref = new AtomicReference<>(fallback);
        final CountDownLatch latch = new CountDownLatch(1);
        main.post(new Runnable() {
            public void run() {
                try {
                    ref.set(c.call());
                } catch (Throwable ignored) {
                } finally {
                    latch.countDown();
                }
            }
        });
        try {
            latch.await(ms, TimeUnit.MILLISECONDS);
        } catch (InterruptedException ignored) {
        }
        return ref.get();
    }

    private List<AccessibilityNodeInfo> roots() {
        List<AccessibilityNodeInfo> out = new ArrayList<>();
        try {
            AccessibilityNodeInfo active = getRootInActiveWindow();
            if (active != null) out.add(active);
            List<AccessibilityWindowInfo> wins = getWindows();
            if (wins != null) {
                for (AccessibilityWindowInfo w : wins) {
                    if (w == null) continue;
                    int t = w.getType();
                    if (t == AccessibilityWindowInfo.TYPE_INPUT_METHOD) continue;  // keyboard noise
                    AccessibilityNodeInfo r = w.getRoot();
                    if (r == null) continue;
                    boolean dup = false;
                    for (AccessibilityNodeInfo e : out) {
                        try {
                            if (e.getWindowId() == r.getWindowId()) {
                                dup = true;
                                break;
                            }
                        } catch (Throwable ignored) {
                        }
                    }
                    if (!dup) out.add(r);
                }
            }
        } catch (Throwable ignored) {
        }
        return out;
    }

    private static boolean isInteractive(AccessibilityNodeInfo n) {
        try {
            return n.isClickable() || n.isLongClickable() || n.isEditable() || n.isCheckable() || n.isScrollable();
        } catch (Throwable e) {
            return false;
        }
    }

    private String shortId(AccessibilityNodeInfo n) {
        try {
            String id = n.getViewIdResourceName();
            if (id == null) return "";
            int i = id.indexOf('/');
            return i >= 0 ? id.substring(i + 1) : id;
        } catch (Throwable e) {
            return "";
        }
    }

    private static String simpleClass(CharSequence cls) {
        if (cls == null) return "view";
        String s = cls.toString();
        int i = s.lastIndexOf('.');
        return i >= 0 ? s.substring(i + 1) : s;
    }

    private static String trim(String s, int max) {
        if (s == null) return "";
        s = s.replace('\n', ' ').replace('\r', ' ').trim();
        return s.length() > max ? s.substring(0, max) : s;
    }

    /** Compress the current screen's accessibility tree into a small JSON object for the Deep brain. */
    public JSONObject captureTreeJson() {
        JSONObject tree = new JSONObject();
        try {
            final int[] count = {0};
            final JSONArray nodes = new JSONArray();
            final List<AccessibilityNodeInfo> roots = roots();
            String pkg = "";
            String title = "";
            for (int ri = 0; ri < roots.size() && count[0] < 150; ri++) {
                AccessibilityNodeInfo root = roots.get(ri);
                if (root == null) continue;
                if (pkg.isEmpty()) {
                    CharSequence p = root.getPackageName();
                    if (p != null && !getPackageName().contentEquals(p)) pkg = p.toString();
                }
                walk(root, nodes, count, 0);
            }
            try {
                List<AccessibilityWindowInfo> wins = getWindows();
                if (wins != null) {
                    for (AccessibilityWindowInfo w : wins) {
                        if (w != null && w.isActive() && w.getTitle() != null) title = trim(w.getTitle().toString(), 60);
                    }
                }
            } catch (Throwable ignored) {
            }
            if (pkg.isEmpty() && !fgPkg.isEmpty()) pkg = fgPkg;
            tree.put("pkg", pkg);
            tree.put("title", title);
            tree.put("nodes", nodes);
            tree.put("count", count[0]);
            tree.put("ts", System.currentTimeMillis());
        } catch (Throwable ignored) {
        }
        return tree;
    }

    private void walk(AccessibilityNodeInfo n, JSONArray out, int[] count, int depth) {
        if (n == null || depth > 26 || count[0] >= 150) return;
        try {
            CharSequence tc = n.getText();
            CharSequence dc = n.getContentDescription();
            String text = trim(tc == null ? "" : tc.toString(), 80);
            String desc = trim(dc == null ? "" : dc.toString(), 60);
            if (desc.isEmpty() && Build.VERSION.SDK_INT >= 26) {
                try {
                    CharSequence hint = n.getHintText();
                    if (hint != null) desc = trim(hint.toString(), 60);
                } catch (Throwable ignored) {
                }
            }
            boolean interactive = isInteractive(n);
            boolean visible = n.isVisibleToUser();
            if ((!text.isEmpty() || !desc.isEmpty() || interactive) && (visible || !text.isEmpty() || !desc.isEmpty())) {
                JSONObject o = new JSONObject();
                if (!text.isEmpty()) o.put("t", text);
                if (!desc.isEmpty()) o.put("d", desc);
                String id = shortId(n);
                if (!id.isEmpty()) o.put("id", id);
                o.put("c", simpleClass(n.getClassName()));
                Rect r = new Rect();
                n.getBoundsInScreen(r);
                o.put("b", new JSONArray().put(r.left).put(r.top).put(r.right).put(r.bottom));
                if (n.isClickable()) o.put("cl", true);
                if (n.isLongClickable()) o.put("lg", true);
                if (n.isEditable()) o.put("ed", true);
                if (n.isScrollable()) o.put("sc", true);
                if (n.isCheckable() && n.isChecked()) o.put("ck", true);
                if (n.isFocused()) o.put("fc", true);
                if (n.isPassword()) o.put("pw", true);
                if (!n.isEnabled()) o.put("en", false);
                out.put(o);
                count[0]++;
            }
            int nChildren = n.getChildCount();
            for (int i = 0; i < nChildren && count[0] < 150; i++) {
                AccessibilityNodeInfo ch = null;
                try {
                    ch = n.getChild(i);
                    if (ch != null) walk(ch, out, count, depth + 1);
                } catch (Throwable ignored) {
                }
            }
        } catch (Throwable ignored) {
        }
    }

    // ------------------------------------------------------------------ text search helpers
    private AccessibilityNodeInfo searchNode(String query) {
        if (query == null) return null;
        String q = query.trim().toLowerCase(Locale.ROOT);
        if (q.isEmpty()) return null;
        AccessibilityNodeInfo best = null;
        int bestScore = 0;
        for (AccessibilityNodeInfo root : roots()) {
            int[] sc = {0};
            AccessibilityNodeInfo found = searchIn(root, q, sc, 0);
            if (found != null && sc[0] > bestScore) {
                best = found;
                bestScore = sc[0];
            }
        }
        return bestScore >= 45 ? best : null;
    }

    private AccessibilityNodeInfo searchIn(AccessibilityNodeInfo n, String q, int[] score, int depth) {
        if (n == null || depth > 28) return null;
        AccessibilityNodeInfo best = null;
        try {
            String text = trim(n.getText() == null ? "" : n.getText().toString(), 200).toLowerCase(Locale.ROOT);
            String desc = trim(n.getContentDescription() == null ? "" : n.getContentDescription().toString(), 200).toLowerCase(Locale.ROOT);
            if (desc.isEmpty() && Build.VERSION.SDK_INT >= 26 && n.getHintText() != null) {
                desc = trim(n.getHintText().toString(), 200).toLowerCase(Locale.ROOT);
            }
            String id = shortId(n).toLowerCase(Locale.ROOT);
            int s = 0;
            if (text.equals(q) || desc.equals(q)) s = 100;
            else if (!text.isEmpty() && text.contains(q)) s = 70;
            else if (!desc.isEmpty() && desc.contains(q)) s = 70;
            else if (!text.isEmpty() && q.contains(text) && text.length() >= 2) s = 55;
            else if (!id.isEmpty() && id.contains(q.replace(' ', '_'))) s = 45;
            if (s > 0 && isInteractive(n)) s += 10;
            if (s > score[0]) {
                score[0] = s;
                best = n;
            }
        } catch (Throwable ignored) {
        }
        try {
            int c = n.getChildCount();
            for (int i = 0; i < c; i++) {
                AccessibilityNodeInfo ch = null;
                try {
                    ch = n.getChild(i);
                    AccessibilityNodeInfo f = searchIn(ch, q, score, depth + 1);
                    if (f != null) best = f;  // 0.34.3: adopt a better-scoring child match (was: kept an earlier weaker match)
                    if (score[0] >= 110) return best;
                } catch (Throwable ignored) {
                }
            }
        } catch (Throwable ignored) {
        }
        return best;
    }

    /** Tap the best matching visible label/desc/id. */
    public boolean clickByText(final String query) {
        Boolean ok = onMain(new Callable<Boolean>() {
            public Boolean call() {
                AccessibilityNodeInfo n = searchNode(query);
                if (n == null) return Boolean.FALSE;
                AccessibilityNodeInfo cur = n;
                for (int i = 0; i < 7 && cur != null; i++) {
                    try {
                        if (cur.isClickable() || cur.isCheckable()) {
                            if (cur.performAction(AccessibilityNodeInfo.ACTION_CLICK)) return Boolean.TRUE;
                        }
                        cur = cur.getParent();
                    } catch (Throwable ignored) {
                    }
                }
                Rect r = new Rect();
                n.getBoundsInScreen(r);
                if (r.width() > 0 && r.height() > 0) return gestureTap(r.centerX(), r.centerY());
                return Boolean.FALSE;
            }
        }, Boolean.FALSE, 6000);
        return ok != null && ok;
    }

    /** Type into the currently focused editable field. Returns "" on success or a reason on refusal/failure. */
    public String typeText(final String text) {
        String res = onMain(new Callable<String>() {
            public String call() {
                AccessibilityNodeInfo f = null;
                try {
                    f = getRootInActiveWindow() == null ? null : getRootInActiveWindow().findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
                } catch (Throwable ignored) {
                }
                if (f == null) return "No focused input field.";
                try {
                    if (f.isPassword()) return "Refusing to type into a password field.";
                    if (!f.isEditable()) {
                        AccessibilityNodeInfo p = f.getParent();
                        if (p != null && p.isEditable()) f = p;
                    }
                    if (!f.isEditable()) return "Focused view is not an editable field.";
                    Bundle b = new Bundle();
                    b.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text == null ? "" : text);
                    return f.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, b) ? "" : "Text field rejected input.";
                } catch (Throwable e) {
                    return "Type failed: " + e.getClass().getSimpleName();
                }
            }
        }, "Type timed out.", 6000);
        return res == null ? "Type failed." : res;
    }

    /** Set text on a node matched by label/desc/id (never password fields). */
    public boolean setText(final String target, final String text) {
        Boolean ok = onMain(new Callable<Boolean>() {
            public Boolean call() {
                AccessibilityNodeInfo n = searchNode(target);
                if (n == null) return Boolean.FALSE;
                try {
                    if (n.isPassword()) return Boolean.FALSE;
                    if (!n.isEditable()) {
                        AccessibilityNodeInfo p = n.getParent();
                        if (p != null && p.isEditable()) n = p;
                    }
                    if (!n.isEditable()) return Boolean.FALSE;
                    Bundle b = new Bundle();
                    b.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text == null ? "" : text);
                    return n.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, b);
                } catch (Throwable e) {
                    return Boolean.FALSE;
                }
            }
        }, Boolean.FALSE, 6000);
        return ok != null && ok;
    }

    // ------------------------------------------------------------------ gestures
    private boolean dispatchPath(Path path, long durationMs) {
        try {
            GestureDescription.StrokeDescription stroke = new GestureDescription.StrokeDescription(path, 0, Math.max(1, durationMs));
            GestureDescription gd = new GestureDescription.Builder().addStroke(stroke).build();
            return dispatchGesture(gd, null, null);
        } catch (Throwable e) {
            return false;
        }
    }

    private Path pointPath(float x, float y) {
        Path p = new Path();
        p.moveTo(x, y);
        p.lineTo(x + 1f, y);
        return p;
    }

    private float clampX(float x) {
        int[] s = screenSize();
        return Math.max(1f, Math.min(s[0] - 2f, x));
    }

    private float clampY(float y) {
        int[] s = screenSize();
        return Math.max(1f, Math.min(s[1] - 2f, y));
    }

    public boolean gestureTap(float x, float y) {
        return dispatchPath(pointPath(clampX(x), clampY(y)), 60);
    }

    public boolean gestureLongPress(float x, float y) {
        return dispatchPath(pointPath(clampX(x), clampY(y)), 720);
    }

    public boolean gestureSwipe(float x1, float y1, float x2, float y2, long durationMs) {
        Path p = new Path();
        p.moveTo(clampX(x1), clampY(y1));
        p.lineTo(clampX(x2), clampY(y2));
        return dispatchPath(p, Math.max(50, Math.min(3000, durationMs)));
    }

    public boolean gesturePinch(float cx, float cy, String dir) {
        try {
            int[] s = screenSize();
            float spread = Math.min(s[0], s[1]) * 0.16f;
            boolean out = "out".equalsIgnoreCase(dir);
            Path a = new Path();
            Path b = new Path();
            if (out) {
                a.moveTo(clampX(cx), clampY(cy - spread * 0.5f));
                a.lineTo(clampX(cx), clampY(cy - spread));
                b.moveTo(clampX(cx), clampY(cy + spread * 0.5f));
                b.lineTo(clampX(cx), clampY(cy + spread));
            } else {
                a.moveTo(clampX(cx), clampY(cy - spread));
                a.lineTo(clampX(cx), clampY(cy - spread * 0.5f));
                b.moveTo(clampX(cx), clampY(cy + spread));
                b.lineTo(clampX(cx), clampY(cy + spread * 0.5f));
            }
            GestureDescription gd = new GestureDescription.Builder()
                    .addStroke(new GestureDescription.StrokeDescription(a, 0, 280))
                    .addStroke(new GestureDescription.StrokeDescription(b, 0, 280))
                    .build();
            return dispatchGesture(gd, null, null);
        } catch (Throwable e) {
            return false;
        }
    }

    public boolean key(String name) {
        try {
            String k = name == null ? "" : name.trim().toLowerCase(Locale.ROOT);
            if ("back".equals(k)) return performGlobalAction(GLOBAL_ACTION_BACK);
            if ("home".equals(k)) return performGlobalAction(GLOBAL_ACTION_HOME);
            if ("recents".equals(k)) return performGlobalAction(GLOBAL_ACTION_RECENTS);
            if ("notifications".equals(k)) return performGlobalAction(GLOBAL_ACTION_NOTIFICATIONS);
            if ("enter".equals(k)) {
                if (Build.VERSION.SDK_INT >= 30) {
                    Boolean ok = onMain(new Callable<Boolean>() {
                        public Boolean call() {
                            try {
                                AccessibilityNodeInfo root = getRootInActiveWindow();
                                AccessibilityNodeInfo f = root == null ? null : root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
                                if (f == null) return Boolean.FALSE;
                                return f.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.getId());
                            } catch (Throwable e) {
                                return Boolean.FALSE;
                            }
                        }
                    }, Boolean.FALSE, 4000);
                    return ok != null && ok;
                }
                return false;
            }
        } catch (Throwable ignored) {
        }
        return false;
    }

    // ------------------------------------------------------------------ screenshots (Android 11+)
    public boolean screenshotSupported() {
        return Build.VERSION.SDK_INT >= 30;
    }

    public byte[] screenshotJpeg(int maxWidth, int quality) {
        if (Build.VERSION.SDK_INT < 30) return null;
        if (Looper.myLooper() == Looper.getMainLooper()) return null;  // never block the UI thread
        final CountDownLatch latch = new CountDownLatch(1);
        final byte[][] out = new byte[1][];
        try {
            takeScreenshot(android.view.Display.DEFAULT_DISPLAY, getMainExecutor(), new TakeScreenshotCallback() {
                @Override
                public void onSuccess(ScreenshotResult result) {
                    Bitmap sw = null;
                    HardwareBuffer hb = null;
                    Bitmap hw = null;
                    try {
                        hb = result.getHardwareBuffer();
                        ColorSpace cs = result.getColorSpace();
                        hw = Bitmap.wrapHardwareBuffer(hb, cs);
                        if (hw != null) sw = hw.copy(Bitmap.Config.ARGB_8888, false);
                        if (sw != null) {
                            int w = sw.getWidth(), h = sw.getHeight();
                            if (w > maxWidth && w > 0) {
                                int nh = Math.max(1, Math.round(h * (maxWidth / (float) w)));
                                Bitmap scaled = Bitmap.createScaledBitmap(sw, maxWidth, nh, true);
                                if (scaled != sw) {
                                    sw.recycle();
                                    sw = scaled;
                                }
                            }
                            ByteArrayOutputStream bo = new ByteArrayOutputStream();
                            sw.compress(Bitmap.CompressFormat.JPEG, Math.max(30, Math.min(90, quality)), bo);
                            out[0] = bo.toByteArray();
                        }
                    } catch (Throwable ignored) {
                    } finally {
                        try {
                            if (sw != null) sw.recycle();
                        } catch (Throwable ignored) {
                        }
                        try {
                            if (hw != null) hw.recycle();
                        } catch (Throwable ignored) {
                        }
                        try {
                            if (hb != null) hb.close();
                        } catch (Throwable ignored) {
                        }
                        latch.countDown();
                    }
                }

                @Override
                public void onFailure(int errorCode) {
                    latch.countDown();
                }
            });
            latch.await(6, TimeUnit.SECONDS);
        } catch (Throwable ignored) {
        }
        return out[0];
    }
}
