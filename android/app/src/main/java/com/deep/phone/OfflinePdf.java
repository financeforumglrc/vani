package com.deep.phone;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.provider.MediaStore;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;

/** 0.48.0: tiny offline PDF writer (no libraries) — note/report → real PDF saved to Download/DeepPhone + indexed for Preview/Share. */
final class OfflinePdf {
    private OfflinePdf() {
    }

    private static String esc(String s) {
        StringBuilder b = new StringBuilder();
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '\\' || c == '(' || c == ')') b.append('\\').append(c);
            else if (c >= 32 && c < 127) b.append(c);
            else if (c == '\t') b.append(' ');
            else b.append('?');
        }
        return b.toString();
    }

    static byte[] buildPdf(String title, String body) {
        List<String> lines = new ArrayList<>();
        lines.add(title == null ? "Deep Offline Report" : title);
        lines.add("Generated offline by Deep Phone · " + new SimpleDateFormat("dd MMM yyyy, h:mm a", Locale.ENGLISH).format(new Date()));
        lines.add("");
        for (String para : (body == null ? "" : body).split("\\r?\\n", -1)) {
            String cur = "";
            for (String word : para.trim().split("\\s+")) {
                if (cur.isEmpty()) cur = word;
                else if (cur.length() + 1 + word.length() <= 86) cur += " " + word;
                else {
                    lines.add(cur);
                    cur = word;
                }
                while (cur.length() > 86) {
                    lines.add(cur.substring(0, 86));
                    cur = cur.substring(86);
                }
            }
            if (!cur.isEmpty()) lines.add(cur);
        }
        int perPage = 44;
        int pages = Math.max(1, (lines.size() + perPage - 1) / perPage);
        List<String> objects = new ArrayList<>();
        // 1 catalog, 2 pages, 3 font, then per page: page obj + content obj
        int kidsStart = 4;
        StringBuilder kids = new StringBuilder();
        for (int i = 0; i < pages; i++) kids.append(kidsStart + i * 2).append(" 0 R ");
        objects.add("<< /Type /Catalog /Pages 2 0 R >>");
        objects.add("<< /Type /Pages /Kids [" + kids + "] /Count " + pages + " >>");
        objects.add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>");
        for (int p = 0; p < pages; p++) {
            int from = p * perPage, to = Math.min(lines.size(), from + perPage);
            StringBuilder cs = new StringBuilder("BT /F1 11 Tf 16 TL 42 800 Td\n");
            for (int i = from; i < to; i++) cs.append("(").append(esc(lines.get(i))).append(") Tj T*\n");
            cs.append("ET");
            byte[] cbytes = cs.toString().getBytes(StandardCharsets.ISO_8859_1);
            objects.add("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents " + (kidsStart + p * 2 + 1) + " 0 R >>");
            objects.add("<< /Length " + cbytes.length + " >>\nstream\n" + cs + "\nendstream");
        }
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        StringBuilder xref = new StringBuilder();
        write(out, "%PDF-1.4\n%\u00e2\u00e3\u00cf\u00d3\n".getBytes(StandardCharsets.ISO_8859_1));
        List<Integer> offsets = new ArrayList<>();
        for (int i = 0; i < objects.size(); i++) {
            offsets.add(out.size());
            write(out, ((i + 1) + " 0 obj\n" + objects.get(i) + "\nendobj\n").getBytes(StandardCharsets.ISO_8859_1));
        }
        int xrefPos = out.size();
        xref.append("xref\n0 ").append(objects.size() + 1).append("\n0000000000 65535 f \n");
        for (Integer off : offsets) xref.append(String.format(Locale.ENGLISH, "%010d 00000 n \n", off));
        xref.append("trailer\n<< /Size ").append(objects.size() + 1).append(" /Root 1 0 R >>\nstartxref\n").append(xrefPos).append("\n%%EOF\n");
        write(out, xref.toString().getBytes(StandardCharsets.ISO_8859_1));
        return out.toByteArray();
    }

    private static void write(OutputStream o, byte[] b) {
        try {
            o.write(b);
        } catch (Exception ignored) {
        }
    }

    static JSONObject create(Context ctx, String body) {
        JSONObject res = new JSONObject();
        try {
            Context app = ctx.getApplicationContext();
            String name = "Deep-Offline-Report-" + new SimpleDateFormat("yyyyMMdd-HHmmss", Locale.ENGLISH).format(new Date()) + ".pdf";
            String title = "Deep Offline Report";
            byte[] pdf = buildPdf(title, body == null ? "" : body);
            String uriStr = "", path = "Download/DeepPhone/" + name;
            if (Build.VERSION.SDK_INT >= 29) {
                ContentResolver cr = app.getContentResolver();
                ContentValues v = new ContentValues();
                v.put(MediaStore.Downloads.DISPLAY_NAME, name);
                v.put(MediaStore.Downloads.MIME_TYPE, "application/pdf");
                v.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/" + DeepFileSync.PUBLIC_FOLDER + "/");
                v.put(MediaStore.Downloads.IS_PENDING, 1);
                Uri item = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
                if (item == null) throw new Exception("MediaStore insert fail");
                OutputStream os = cr.openOutputStream(item, "w");
                if (os == null) throw new Exception("openOutputStream fail");
                os.write(pdf);
                os.flush();
                os.close();
                ContentValues done = new ContentValues();
                done.put(MediaStore.Downloads.IS_PENDING, 0);
                try {
                    cr.update(item, done, null, null);
                } catch (Throwable ignored) {
                }
                uriStr = item.toString();
            } else {
                File dir = new File(app.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS), DeepFileSync.PUBLIC_FOLDER);
                if (!dir.exists()) dir.mkdirs();
                File f = new File(dir, name);
                FileOutputStream fo = new FileOutputStream(f);
                fo.write(pdf);
                fo.close();
                uriStr = Uri.fromFile(f).toString();
                path = "DeepPhone (app storage)/" + name;
            }
            try {
                JSONObject idx = DeepFileSync.index(app);
                JSONObject e = new JSONObject();
                long now = System.currentTimeMillis();
                e.put("size", pdf.length);
                e.put("mtime", now / 1000.0);
                e.put("uri", uriStr);
                e.put("path", path);
                e.put("savedAt", now);
                e.put("opened", true);
                idx.put(name, e);
                DeepFileSync.saveIndex(app, idx);
            } catch (Throwable ignored) {
            }
            res.put("ok", true);
            res.put("name", name);
            res.put("path", path);
            res.put("size", pdf.length);
            res.put("message", "PDF bana: " + name + " (" + pdf.length + " bytes) — Files me Preview/Share karo (offline).");
        } catch (Throwable e) {
            try {
                res.put("ok", false);
                res.put("message", "PDF banane me error: " + e.getMessage());
            } catch (Throwable ignored) {
            }
        }
        return res;
    }
}
