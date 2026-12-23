package com.deep.phone;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 0.33.0 Deep local fast brain: instant on-device commands WITHOUT the PC round-trip.
 * Adds game LOOPS (repeat a combo for N times / N minutes / until stopped) and reels for a duration
 * ("reels chalao 1 ghanta"), plus tap/swipe/wait sequences for games (COC / Clash Royale style routines).
 */
final class LocalBrain {
    static final class Step {
        final String type;   // open | tap | swipe | wait | key | type | tap_text | read | reels | loop
        final float x1, y1, x2, y2;
        final long ms;
        final int count;
        final String text;
        final List<Step> sub;  // for "loop": steps repeated

        Step(String type, float x1, float y1, float x2, float y2, long ms, int count, String text) {
            this(type, x1, y1, x2, y2, ms, count, text, null);
        }

        Step(String type, float x1, float y1, float x2, float y2, long ms, int count, String text, List<Step> sub) {
            this.type = type;
            this.x1 = x1;
            this.y1 = y1;
            this.x2 = x2;
            this.y2 = y2;
            this.ms = ms;
            this.count = count;
            this.text = text;
            this.sub = sub;
        }
    }

    private static final Pattern P_TAP_XY = Pattern.compile(
            "^(?:tap|click|dabao|daba)\\s+(\\d{1,4})\\s*[, ]\\s*(\\d{1,4})(?:\\s+(\\d{1,3})\\s*(?:times?|baar|bar|baari|x))?$");
    private static final Pattern P_SWIPE_XY = Pattern.compile(
            "^swipe\\s+(\\d{1,4})\\s*[, ]\\s*(\\d{1,4})\\s*[, ]\\s*(\\d{1,4})\\s*[, ]\\s*(\\d{1,4})"
                    + "(?:\\s+(\\d{1,4})\\s*ms)?(?:\\s+(\\d{1,3})\\s*(?:times?|baar|bar|x))?$");
    private static final Pattern P_WAIT = Pattern.compile("^(?:wait|ruko|thoda\\s+ruko)\\s+(\\d{1,5})\\s*(ms|s|sec|secs|second|seconds|min|minute|minutes)?$");
    private static final Pattern P_OPEN1 = Pattern.compile("^(?:open|launch|start|kholo|khol\\s+do|chalu\\s+karo|khelo|khel|play)\\s+(.+)$");
    private static final Pattern P_OPEN2 = Pattern.compile("^(.+?)\\s+(?:ko\\s+)?(?:kholo|khol\\s+do|open\\s+karo|chalu\\s+karo|khelo|play|open)$");
    private static final Pattern P_TYPE1 = Pattern.compile("^(?:type|likho)\\s+(.+)$");
    private static final Pattern P_TYPE2 = Pattern.compile("^(.+?)\\s+(?:type\\s+karo|likho)$");
    private static final Pattern P_REELS = Pattern.compile(
            "^(?:reels?|shorts?)\\s+(?:chalao|chalu\\s+karo|scroll\\s+karo|play\\s+karo|dekh(?:ta|te)?\\s+rah(?:o|u)?n?g[ae]?)"
                    + "(?:\\s+(\\d{1,4})\\s*(baar|bar|times?|reels?))?"
                    + "(?:\\s+(\\d{1,3})\\s*(minute|minutes|min|mins|sec|secs|seconds?|second|ghanta|ghante|ghante|hour|hours|hr))?"
                    + "(?:\\s+(jaldi|fast|tez|quickly))?$");
    private static final Pattern P_REELS_DUR = Pattern.compile(
            "^(?:reels?|shorts?)\\s+(\\d{1,3})\\s*(minute|minutes|min|mins|ghanta|ghante|hour|hours|hr)\\s+(?:chalao|chalu\\s+karo|scroll\\s+karo|play\\s+karo)(?:\\s+(jaldi|fast|tez|quickly))?$");
    private static final Pattern P_SCROLL = Pattern.compile(
            "^(?:scroll|swipe)\\s+(down|up|neeche|upar)?(?:\\s+(\\d{1,4})\\s*(?:baar|bar|times?|swipes?))?(?:\\s+(jaldi|fast|tez))?$");
    private static final Pattern P_SCROLL_HI = Pattern.compile(
            "^(neeche|upar|niche)\\s+(?:scroll|swipe)\\s*(?:karo|kar\\s+do)?(?:\\s+(\\d{1,4})\\s*(?:baar|bar|times?))?$");
    private static final Pattern P_LOOP_TIMES = Pattern.compile("^loop\\s+(\\d{1,5})\\s*(?:times?|baar|bar|rounds?)\\s*[:,-]?\\s*(.+)$");
    private static final Pattern P_LOOP_FOR = Pattern.compile("^(?:loop\\s*[:,-]?\\s*)?(.+?)\\s+(?:ko\\s+)?(?:for\\s+)?(\\d{1,4})\\s*(minute|minutes|min|mins|ghanta|ghante|ghanto|hour|hours|hr|sec|secs|seconds?|second)\\s*(?:tak|ke\\s+liye|for)?\\s*(?:karo|chalao|chalte\\s+raho|repeat\\s+karo|loop\\s+karo|kar\\s+do)?$");
    private static final Pattern P_LOOP_FOREVER = Pattern.compile("^(?:loop\\s*[:,-]?\\s*)(.+?)\\s+(?:jab\\s+tak\\s+(?:main\\s+)?(?:na\\s+)?rok\\w*|until\\s+stopped|nonstop|non[- ]?stop)$");
    private static final Pattern P_WATCH_SCREEN = Pattern.compile(
            "^(?:pc\\s+ko\\s+)?(?:phone\\s+(?:ki|ka|ke)?\\s*)?screen(?:\\s+ko)?\\s+(?:zara\\s+)?(?:live\\s+|stream\\s+)?"
                    + "(?:dekh(?:ta|te|ti)?\\s+rah[eo]?|dekho|dekhe|watch\\s+karo|monitor\\s+karo|"
                    + "(?:live|stream)\\s+(?:karo|kar\\s+do|chalu\\s+karo)|"
                    + "(?:share|stream)\\s+karo|dikhao|dikha\\s+do|bhejo|bhej\\s+do|chalu\\s+karo|on\\s+karo|"
                    + "pc\\s+(?:par|ko)\\s+(?:bhejo|dikhao|stream\\s+karo))"
                    + "(?:\\s+jab\\s+(?:mai|main|me)\\s+bolu[n]?)?$");
    private static final Pattern P_UNWATCH_SCREEN = Pattern.compile(
            "^(?:phone\\s+(?:ki|ka|ke)?\\s*)?screen(?:\\s+(?:ko\\s+)?(?:dekhna|dikhana|stream(?:ing)?|watch(?:ing)?|live|share(?:\\s+karna)?|bhejna))?\\s+"
                    + "(?:band|stop|off)\\s*(?:karo|kar\\s+do|kar)?$");
    private static final Pattern P_GAME_NOUN = Pattern.compile(
            "\\b(?:game|games|gameplay|clash\\s*royale|clash\\s*royal|clash\\s*of\\s*clans|coc|bgmi|pubg|free\\s*fire|subway\\s*surfers?|among\\s*us|minecraft|roblox)\\b");
    private static final Pattern P_GAME_PLAY = Pattern.compile(
            "(?:\\bplay\\b|auto\\s*play|autoplay|auto-play|\\bkhel\\w*|khelna|shuru\\s+se|\\bstart\\b|chalu\\s+karo)");
    private static final Pattern P_NOT_GAME = Pattern.compile(
            "\\b(?:reels?|shorts?|feed|scroll|swipe|padho|padh|likho|type|songs?|gaana|gana|music|video|movie|film|youtube|download|install|play\\s*store)\\b");
    private static final Pattern P_GAME_DUR = Pattern.compile(
            "(\\d{1,4})\\s*(ghant\\w*|hours?|hr|minutes?|mins?|min|seconds?|secs?|sec)");

    private static final String POLICY_WORDS = " like save skip ads ad sponsored slow aaram aram ";

    private LocalBrain() {
    }

    private static String clean(String s) {
        if (s == null) return "";
        String x = s.trim().toLowerCase(Locale.ROOT).replace('\u2019', '\'').replace('\u201c', '"').replace('\u201d', '"');
        x = x.replaceAll("[.!?]+$", "").replaceAll("\\s+", " ").trim();
        return x;
    }

    private static int num(String s, int def) {
        try {
            return Integer.parseInt(String.valueOf(s).trim());
        } catch (Exception e) {
            return def;
        }
    }

    private static boolean hasAny(String x, String... words) {
        for (String w : words) if (x.contains(w)) return true;
        return false;
    }

    private static boolean policyReels(String x) {
        for (String w : POLICY_WORDS.trim().split(" ")) if (x.contains(w)) return true;
        return false;
    }

    private static long unitMs(String unit) {
        String u = unit == null ? "" : unit.toLowerCase(Locale.ROOT);
        if (u.startsWith("hour") || u.startsWith("hr") || u.startsWith("ghant")) return 3600000L;
        if (u.startsWith("min")) return 60000L;
        if (u.isEmpty() || u.startsWith("ms")) return 1L;
        return 1000L;
    }

    private static Step parseGameplay(String g) {
        if (g == null || g.isEmpty() || P_NOT_GAME.matcher(g).find()) return null;
        boolean auto = g.contains("auto play") || g.contains("autoplay") || g.contains("auto-play") || g.contains("gameplay");
        if (!auto && (!P_GAME_NOUN.matcher(g).find() || !P_GAME_PLAY.matcher(g).find())) return null;
        String app = "";
        if (g.contains("clash royale") || g.contains("clash royal")) app = "clash royale";
        else if (g.contains("clash of clans") || g.matches(".*\\bcoc\\b.*")) app = "coc";
        else if (g.contains("bgmi") || g.contains("pubg")) app = "bgmi";
        else if (g.contains("free fire") || g.contains("freefire")) app = "free fire";
        else if (g.contains("subway")) app = "subway surfers";
        long dur = 0;
        Matcher m = P_GAME_DUR.matcher(g);
        if (m.find()) {
            int n = num(m.group(1), 0);
            dur = Math.max(1000L, Math.min(12 * 3600000L, n * unitMs(m.group(2))));
        }
        return new Step("gameplay", 0, 0, 0, 0, dur, 0, app);
    }

    private static Step parseOne(String raw) {
        String p = clean(raw);
        if (p.isEmpty()) return null;
        if (p.equals("back") || p.equals("wapas") || p.equals("back jao") || p.equals("go back")) return new Step("key", 0, 0, 0, 0, 0, 1, "back");
        if (p.equals("home") || p.equals("home screen") || p.equals("go home")) return new Step("key", 0, 0, 0, 0, 0, 1, "home");
        if (p.equals("recents") || p.equals("recent apps")) return new Step("key", 0, 0, 0, 0, 0, 1, "recents");
        if (p.equals("notifications") || p.equals("notification panel")) return new Step("key", 0, 0, 0, 0, 0, 1, "notifications");
        Matcher m = P_WAIT.matcher(p);
        if (m.matches()) {
            int n = num(m.group(1), 500);
            long ms = n * unitMs(m.group(2));
            return new Step("wait", 0, 0, 0, 0, Math.max(20, Math.min(3600000, ms)), 1, "");
        }
        m = P_TAP_XY.matcher(p);
        if (m.matches()) {
            int cnt = m.group(3) == null ? 1 : Math.max(1, Math.min(500, num(m.group(3), 1)));
            return new Step("tap", num(m.group(1), 0), num(m.group(2), 0), 0, 0, 60, cnt, "");
        }
        m = P_SWIPE_XY.matcher(p);
        if (m.matches()) {
            long dur = m.group(5) == null ? 220 : Math.max(40, Math.min(3000, num(m.group(5), 220)));
            int cnt = m.group(6) == null ? 1 : Math.max(1, Math.min(500, num(m.group(6), 1)));
            return new Step("swipe", num(m.group(1), 0), num(m.group(2), 0), num(m.group(3), 0), num(m.group(4), 0), dur, cnt, "");
        }
        m = P_OPEN1.matcher(p);
        if (!m.matches()) m = P_OPEN2.matcher(p);
        if (m.matches() && !hasAny(p, "tap", "click", "press", "dabao", "scroll", "swipe", "type", "likho", "reel", "short")) {
            String app = m.group(1).replaceAll("(?i)\\b(ko|please|zara|deep|app|application|android|phone)\\b", " ").replaceAll("\\s+", " ").trim();
            if (!app.isEmpty() && app.length() <= 32) return new Step("open", 0, 0, 0, 0, 0, 1, app);
        }
        m = P_TYPE1.matcher(p);
        if (!m.matches()) m = P_TYPE2.matcher(p);
        if (m.matches() && !hasAny(m.group(1), "tap", "click", "open", "kholo", "scroll", "reel")) {
            String txt = m.group(1).replaceAll("^[\"']+|[\"']+$", "").trim();
            if (!txt.isEmpty() && txt.length() <= 600) return new Step("type", 0, 0, 0, 0, 0, 1, txt);
        }
        return null;
    }

    private static Step parseTapText(String p) {
        String q = null;
        String[] pats = {
                "^(?:please\\s+)?(?:tap|click|press|dabao)\\s+(?:on\\s+|karo\\s+)?[\"']?(.+?)[\"']?$",
                "^(.+?)\\s+(?:par|pe|ko)\\s+(?:tap|click|press|tap\\s+karo|click\\s+karo|dabao|daba\\s+do)$",
                "^(.+?)\\s+(?:tap\\s+karo|click\\s+karo|dabao)$"
        };
        for (String pat : pats) {
            Matcher m = Pattern.compile(pat).matcher(p);
            if (m.matches()) {
                q = m.group(1).replace("\"", "").replace("'", "").trim();
                break;
            }
        }
        if (q == null || q.isEmpty() || q.length() > 80) return null;
        if (q.matches("^\\d{1,4}[ ,]+\\d{1,4}.*$")) return null;
        if (hasAny(q, "open", "kholo", "scroll", "reel", "short", "type", "likho", "swipe", "loop")) return null;
        return new Step("tap_text", 0, 0, 0, 0, 0, 1, q);
    }

    private static List<Step> parseSteps(String goal, boolean allowLoop) {
        String g = clean(goal);
        if (g.isEmpty()) return null;
        ArrayList<Step> out = new ArrayList<>();

        // 0) 0.34.2 local game auto-play: "game khelo", "start kar ... game khel", "clash royale khelo 1 ghanta"
        Step gp = parseGameplay(g);
        if (gp != null) return single(gp);

        // 0) LOOPS: "loop 100 times: <combo>", "loop: <combo> for 60 minutes", "<combo> 1 ghante tak karo",
        //    "loop: <combo> jab tak main na rokun"
        if (allowLoop) {
            Matcher lp = P_LOOP_TIMES.matcher(g);
            if (lp.matches()) {
                List<Step> inner = parseSteps(lp.group(2), false);
                if (inner != null && !inner.isEmpty())
                    return single(new Step("loop", 0, 0, 0, 0, 0, Math.max(1, Math.min(100000, num(lp.group(1), 1))), "", inner));
            }
            lp = P_LOOP_FOREVER.matcher(g);
            if (lp.matches()) {
                List<Step> inner = parseSteps(lp.group(1), false);
                if (inner != null && !inner.isEmpty())
                    return single(new Step("loop", 0, 0, 0, 0, 0, 0, "", inner));
            }
            if (g.contains("loop") || hasAny(g, " ghanta", " ghante", " minute", " minutes", " min ", " hour", " hours", " sec", " second", " tak karo", " tak chalao", " tak chalte", " ke liye")) {
                lp = P_LOOP_FOR.matcher(g);
                if (lp.matches()) {
                    String body = lp.group(1).replaceAll("^(?:loop\\s*[:,-]?\\s*)", "").trim();
                    List<Step> inner = parseSteps(body, false);
                    if (inner != null && !inner.isEmpty()) {
                        long dur = Math.max(1000, Math.min(12 * 3600000L, num(lp.group(2), 1) * unitMs(lp.group(3))));
                        return single(new Step("loop", 0, 0, 0, 0, dur, 0, "", inner));
                    }
                }
            }
        }

        // 0.5) 0.34.0 phone screen live share to PC: ON / OFF
        if (P_UNWATCH_SCREEN.matcher(g).matches()) {
            out.add(new Step("unwatch", 0, 0, 0, 0, 0, 1, ""));
            return out;
        }
        if (P_WATCH_SCREEN.matcher(g).matches()) {
            out.add(new Step("watch", 0, 0, 0, 0, 0, 1, ""));
            return out;
        }
        // 1) screen read
        if (hasAny(g, "screen padho", "screen padh", "read screen", "screen batao", "kya dikh raha", "what's on screen", "what is on screen", "screen summarize")) {
            out.add(new Step("read", 0, 0, 0, 0, 0, 1, ""));
            return out;
        }
        // 2) fast reels (policies like "like karo"/"skip ads"/"slow" go to the PC brain)
        if (!policyReels(g)) {
            Matcher m = P_REELS.matcher(g);
            if (m.matches()) {
                boolean fast = m.group(4) != null;
                long dwell = fast ? 650 : 1200;
                int cnt = 5;
                long total = 0;
                if (m.group(1) != null) cnt = Math.max(1, Math.min(10000, num(m.group(1), 5)));
                else if (m.group(3) != null) {
                    total = Math.max(1000, num(m.group(3), 1) * unitMs(m.group(2)));
                    cnt = (int) Math.max(1, Math.min(20000, total / (dwell + 170)));
                }
                String app = g.contains("short") ? "youtube" : "instagram";
                if (total > 0) return single(new Step("loop", 0, 0, 0, 0, total, 0, app, singleList(new Step("reels", 0, 0, 0, 0, dwell, 1, app))));
                return single(new Step("reels", 0, 0, 0, 0, dwell, cnt, app));
            }
            Matcher rd = P_REELS_DUR.matcher(g);
            if (rd.matches() && !policyReels(g)) {
                long total = Math.max(1000, num(rd.group(1), 1) * unitMs(rd.group(2)));
                boolean fast = rd.group(3) != null;
                long dwell = fast ? 650 : 1200;
                String app = g.contains("short") ? "youtube" : "instagram";
                return single(new Step("loop", 0, 0, 0, 0, total, 0, app, singleList(new Step("reels", 0, 0, 0, 0, dwell, 1, app))));
            }
        }
        // 3) fast scroll N times
        Matcher m = P_SCROLL.matcher(g);
        if (!m.matches()) m = P_SCROLL_HI.matcher(g);
        if (m.matches()) {
            String dir = m.group(1) == null ? "down" : m.group(1);
            boolean up = dir.equals("up") || dir.equals("upar");
            int cnt = m.group(2) == null ? 1 : Math.max(1, Math.min(500, num(m.group(2), 1)));
            out.add(new Step("swipe", 0, 0, 0, up ? 1 : 0, 0, cnt, up ? "scrollup" : "scrolldown"));
            return out;
        }
        // 4) semicolon / then / phir sequences
        String[] parts = g.split("\\s*(?:;|\\bthen\\b|\\bphir\\b|\\bfir\\b)\\s*");
        if (parts.length >= 2) {
            ArrayList<Step> seq = new ArrayList<>();
            boolean ok = true;
            for (String part : parts) {
                Step s = parseOne(part);
                if (s == null) {
                    ok = false;
                    break;
                }
                seq.add(s);
            }
            if (ok && !seq.isEmpty()) return seq;
        }
        // 5) single macro/goal command
        Step one = parseOne(g);
        if (one != null) {
            out.add(one);
            return out;
        }
        // 6) tap visible text
        Step tt = parseTapText(g);
        if (tt != null) {
            out.add(tt);
            return out;
        }
        return null;
    }

    private static List<Step> single(Step s) {
        ArrayList<Step> l = new ArrayList<>();
        l.add(s);
        return l;
    }

    private static List<Step> singleList(Step s) {
        return single(s);
    }

    /** Parse a goal into instant local steps, or null when the PC brain should handle it. */
    static List<Step> parse(String goal) {
        return parseSteps(goal, true);
    }
}
