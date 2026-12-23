package com.deep.phone;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/** Tiny HTTP JSON client for the phone agent: talks to the paired Deep PC (LAN or Cloudflare HTTPS tunnel). */
final class AgentApi {
    private AgentApi() {
    }

    static String baseUrl(Context ctx) {
        if (ctx == null) return "";
        SharedPreferences p = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
        return p.getString(MainActivity.K_BASE, "");
    }

    static String token(Context ctx) {
        if (ctx == null) return "";
        SharedPreferences p = ctx.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
        return p.getString(MainActivity.K_TOKEN, "");
    }

    static JSONObject post(Context ctx, String path, JSONObject body, int readTimeoutMs) {
        HttpURLConnection c = null;
        try {
            String base = baseUrl(ctx);
            String tok = token(ctx);
            if (base == null || base.isEmpty() || tok == null || tok.isEmpty()) {
                return err("Phone paired nahi hai — Deep app me pairing link dobara lagao.");
            }
            String clean = base.replaceAll("/+$", "");
            URL url = new URL(clean + path);
            c = (HttpURLConnection) url.openConnection();
            c.setConnectTimeout(8000);
            c.setReadTimeout(readTimeoutMs);
            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setUseCaches(false);
            c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            c.setRequestProperty("Accept", "application/json");
            c.setRequestProperty("X-Deep-Token", tok);
            byte[] data = body.toString().getBytes(StandardCharsets.UTF_8);
            c.setFixedLengthStreamingMode(data.length);
            OutputStream os = c.getOutputStream();
            os.write(data);
            os.flush();
            os.close();
            int code = c.getResponseCode();
            InputStream is = code >= 400 ? c.getErrorStream() : c.getInputStream();
            String txt = readAll(is);
            JSONObject out;
            try {
                out = new JSONObject(txt);
            } catch (Exception e) {
                out = new JSONObject();
                out.put("ok", false);
                out.put("error", "Server reply samajh nahi aaya (HTTP " + code + ").");
            }
            if (code >= 400) {
                out.put("ok", false);
                if (!out.has("error") || out.optString("error", "").isEmpty()) out.put("error", "HTTP " + code);
                out.put("http", code);
            } else if (!out.has("ok")) {
                out.put("ok", true);
            }
            return out;
        } catch (Exception e) {
            return err(e.getClass().getSimpleName() + (e.getMessage() != null ? (": " + e.getMessage()) : ""));
        } finally {
            try {
                if (c != null) c.disconnect();
            } catch (Throwable ignored) {
            }
        }
    }

    private static JSONObject err(String msg) {
        JSONObject o = new JSONObject();
        try {
            o.put("ok", false);
            o.put("error", msg == null ? "network error" : msg);
        } catch (Exception ignored) {
        }
        return o;
    }

    private static String readAll(InputStream is) throws Exception {
        if (is == null) return "";
        BufferedReader br = new BufferedReader(new InputStreamReader(is, StandardCharsets.UTF_8));
        StringBuilder sb = new StringBuilder();
        String line;
        while ((line = br.readLine()) != null) sb.append(line).append('\n');
        br.close();
        return sb.toString().trim();
    }
}
