package com.deep.phone;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.regex.Pattern;

/**
 * 0.48.0 Offline multi-step agent (rule/template planner + tool workers + per-step verification):
 * "open YouTube then note: dekha" / "torch on; note: light on" / "report: ... then note: pdf banaya".
 * Each worker action returns its own verified outcome; if any step fails the remaining steps are skipped and
 * the user gets exactly which steps passed/failed. No network/LLM involved (fully standalone).
 */
final class OfflineAgent {
    private static final Pattern SPLIT = Pattern.compile("(?i)\\s*(?:;|\\bthen\\b|\\bphir\\b|\\buske\\s+baad\\b|\\bafter\\s+that\\b|\\bnext\\b)\\s*");

    private OfflineAgent() {
    }

    static JSONObject run(Context ctx, String raw) {
        String s = raw == null ? "" : raw.trim();
        if (s.isEmpty()) return OfflineTools.run(ctx, s);
        String[] parts = SPLIT.split(s);
        List<String> steps = new ArrayList<>();
        for (String p : parts) if (p != null && !p.trim().isEmpty()) steps.add(p.trim());
        if (steps.size() <= 1) return OfflineTools.run(ctx, s);
        JSONArray arr = new JSONArray();
        int verified = 0;
        String failed = "";
        StringBuilder summary = new StringBuilder();
        try {
            for (int i = 0; i < steps.size(); i++) {
                String st = steps.get(i);
                JSONObject r = OfflineTools.run(ctx, st);
                boolean ok = r.optBoolean("ok", false);
                r.put("step", st);
                r.put("step_no", i + 1);
                arr.put(r);
                if (summary.length() > 0) summary.append(" → ");
                summary.append(ok ? "✓ " : "✗ ").append(st.length() > 34 ? st.substring(0, 34) + "…" : st);
                if (ok) {
                    verified++;
                } else {
                    failed = "Step " + (i + 1) + " (" + st + "): " + r.optString("message", "fail");
                    break;
                }
            }
        } catch (Throwable e) {
            failed = "Agent error: " + e.getMessage();
        }
        JSONObject out = new JSONObject();
        try {
            boolean ok = failed.isEmpty() && verified == steps.size();
            out.put("ok", ok);
            out.put("verified", ok);
            out.put("steps_done", verified);
            out.put("steps_total", steps.size());
            out.put("steps", arr);
            out.put("message", ok
                    ? "Verified ✓ " + verified + "/" + steps.size() + " steps: " + summary
                    : failed + " — " + verified + "/" + steps.size() + " step(s) verified before failure. " + summary);
        } catch (Throwable ignored) {
        }
        return out;
    }
}
