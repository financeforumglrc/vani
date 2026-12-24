package com.deep.phone;

import android.app.Activity;
import android.content.ContentResolver;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.pdf.PdfRenderer;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.text.InputType;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/**
 * 0.45.0 (APK 0.34.0): in-app preview for saved Deep files.
 * PDF → first 3 pages rendered locally with PdfRenderer; DOCX → word/document.xml paragraphs; XLSX → first sheet rows
 * (sharedStrings aware); PPTX → slide text; TXT/MD/CSV/JSON → UTF-8 text. Plus Share (WhatsApp/Telegram/Email) + Open with.
 * No external app or network is needed for preview.
 */
public class FilePreviewActivity extends Activity {
    private static final String TAG = "DeepFilePreview";
    private TextView body;
    private LinearLayout content;
    private String name = "";
    private String uriStr = "";
    private final Handler ui = new Handler(Looper.getMainLooper());

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        name = getIntent().getStringExtra("name");
        uriStr = getIntent().getStringExtra("uri");
        if (name == null) name = "File";
        if (uriStr == null) uriStr = "";
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.parseColor("#0b1220"));
        root.setPadding(dp(10), dp(10), dp(10), dp(10));
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        TextView title = new TextView(this);
        title.setText(name);
        title.setTextColor(Color.parseColor("#e2e8f0"));
        title.setTextSize(15);
        title.setSingleLine(true);
        title.setEllipsize(android.text.TextUtils.TruncateAt.MIDDLE);
        bar.addView(title, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        Button share = new Button(this); share.setText("Share"); share.setTextSize(12); share.setAllCaps(false);
        share.setOnClickListener(new View.OnClickListener() { public void onClick(View v) { DeepFileSync.openShare(FilePreviewActivity.this, name, uriStr, true); } });
        bar.addView(share);
        Button open = new Button(this); open.setText("Open with"); open.setTextSize(12); open.setAllCaps(false);
        open.setOnClickListener(new View.OnClickListener() { public void onClick(View v) { DeepFileSync.openShare(FilePreviewActivity.this, name, uriStr, false); } });
        bar.addView(open);
        Button close = new Button(this); close.setText("Close"); close.setTextSize(12); close.setAllCaps(false);
        close.setOnClickListener(new View.OnClickListener() { public void onClick(View v) { finish(); } });
        bar.addView(close);
        root.addView(bar);
        ScrollView sv = new ScrollView(this);
        content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        sv.addView(content);
        body = new TextView(this);
        body.setTextColor(Color.parseColor("#e2e8f0"));
        body.setTextSize(13.5f);
        body.setLineSpacing(dp(3), 1.0f);
        body.setPadding(dp(6), dp(8), dp(6), dp(20));
        body.setTextIsSelectable(true);
        body.setText("Loading preview…");
        content.addView(body);
        root.addView(sv, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        setContentView(root);
        load();
    }

    private int dp(int v) { return (int) (v * getResources().getDisplayMetrics().density); }

    private void load() {
        if (uriStr.isEmpty()) { body.setText("File URI nahi mila."); return; }
        final Uri uri = Uri.parse(uriStr);
        final String ext = name.contains(".") ? name.substring(name.lastIndexOf('.') + 1).toLowerCase() : "";
        Thread t = new Thread(new Runnable() {
            @Override
            public void run() {
                if ("pdf".equals(ext)) {
                    renderPdf(uri);
                    return;
                }
                String text;
                try {
                    if ("docx".equals(ext)) text = extractDocx(uri);
                    else if ("xlsx".equals(ext) || "xlsm".equals(ext)) text = extractXlsx(uri);
                    else if ("pptx".equals(ext)) text = extractPptx(uri);
                    else text = readPlain(uri);
                } catch (Throwable e) {
                    Log.w(TAG, "preview failed: " + e.getMessage());
                    text = "Preview nahi bana: " + e.getMessage() + "\n\nOpen with / Share buttons use karo.";
                }
                final String out = text == null || text.trim().isEmpty() ? "(empty file)" : text;
                ui.post(new Runnable() { public void run() { body.setText(out); } });
            }
        }, "deep-preview");
        t.setDaemon(true);
        t.start();
    }

    private void renderPdf(Uri uri) {
        ParcelFileDescriptor pfd = null;
        PdfRenderer renderer = null;
        try {
            pfd = getContentResolver().openFileDescriptor(uri, "r");
            if (pfd == null) throw new Exception("PDF open nahi hua");
            renderer = new PdfRenderer(pfd);
            final int count = renderer.getPageCount();
            final List<Bitmap> pages = new ArrayList<>();
            int targetW = Math.min(1100, Math.max(720, getResources().getDisplayMetrics().widthPixels * 2));
            for (int i = 0; i < Math.min(3, count); i++) {
                PdfRenderer.Page page = renderer.openPage(i);
                float scale = targetW / (float) page.getWidth();
                int w = targetW, h = Math.max(1, Math.round(page.getHeight() * scale));
                Bitmap bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888);
                bmp.eraseColor(Color.WHITE);
                page.render(bmp, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY);
                page.close();
                pages.add(bmp);
            }
            final String note = "PDF · " + count + " page(s)" + (count > 3 ? " — first 3 dikh rahe hain (Open with se poora kholo)" : "");
            ui.post(new Runnable() {
                public void run() {
                    body.setVisibility(View.GONE);
                    TextView info = new TextView(FilePreviewActivity.this);
                    info.setText(note);
                    info.setTextColor(Color.parseColor("#94a3b8"));
                    info.setTextSize(12);
                    info.setPadding(dp(6), dp(4), dp(6), dp(8));
                    content.addView(info, 0);
                    for (Bitmap bmp : pages) {
                        ImageView iv = new ImageView(FilePreviewActivity.this);
                        iv.setImageBitmap(bmp);
                        iv.setAdjustViewBounds(true);
                        iv.setPadding(dp(2), dp(2), dp(2), dp(10));
                        content.addView(iv, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
                    }
                }
            });
        } catch (Throwable e) {
            Log.w(TAG, "pdf render failed: " + e.getMessage());
            final String err = "PDF preview nahi bana: " + e.getMessage() + "\n\n'Open with' dabao (Drive PDF viewer) ya Share karo.";
            ui.post(new Runnable() { public void run() { body.setText(err); } });
        } finally {
            try { if (renderer != null) renderer.close(); } catch (Throwable ignored) {}
            try { if (pfd != null) pfd.close(); } catch (Throwable ignored) {}
        }
    }

    private String readStream(InputStream in, int max) throws Exception {
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] buf = new byte[16384];
        int n, total = 0;
        while ((n = in.read(buf)) > 0) {
            total += n;
            if (total > max) break;
            bos.write(buf, 0, n);
        }
        return new String(bos.toByteArray(), StandardCharsets.UTF_8);
    }

    private String readPlain(Uri uri) throws Exception {
        InputStream in = getContentResolver().openInputStream(uri);
        if (in == null) throw new Exception("file open nahi hui");
        try { return readStream(in, 300000); } finally { try { in.close(); } catch (Throwable ignored) {} }
    }

    private Map<String, String> unzip(Uri uri, int maxEntry) throws Exception {
        Map<String, String> map = new HashMap<>();
        InputStream in = getContentResolver().openInputStream(uri);
        if (in == null) throw new Exception("zip open nahi hui");
        ZipInputStream zis = new ZipInputStream(in);
        try {
            ZipEntry e;
            while ((e = zis.getNextEntry()) != null) {
                String n = e.getName();
                if (n == null) continue;
                boolean keep = n.equals("word/document.xml") || n.equals("xl/sharedStrings.xml")
                        || n.startsWith("xl/worksheets/sheet") && n.endsWith(".xml")
                        || n.startsWith("ppt/slides/slide") && n.endsWith(".xml");
                if (keep) map.put(n, readStream(zis, maxEntry));
            }
        } finally {
            try { zis.close(); } catch (Throwable ignored) {}
            try { in.close(); } catch (Throwable ignored) {}
        }
        return map;
    }

    private static String xmlUnescape(String s) {
        return s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"").replace("&apos;", "'").replace("&amp;", "&");
    }

    private static String stripTags(String s) {
        return s.replaceAll("<[^>]+>", "");
    }

    private String extractDocx(Uri uri) throws Exception {
        Map<String, String> z = unzip(uri, 2500000);
        String xml = z.get("word/document.xml");
        if (xml == null) throw new Exception("word/document.xml nahi mila");
        String s = xml.replaceAll("(?i)</w:p>", "\n").replaceAll("(?i)<w:tab[^>]*/>", "\t")
                .replaceAll("(?i)<w:br[^>]*/>", "\n").replaceAll("(?i)</w:tc>", " | ")
                .replaceAll("(?i)</w:tr>", "\n");
        // keep paragraph/run text only: grab all <w:t> contents, use paragraph markers already in newlines
        StringBuilder sb = new StringBuilder();
        Matcher m = Pattern.compile("(?is)<w:t[^>]*>(.*?)</w:t>|(\\n|\\t|\\|)").matcher(stripOutsideTextTags(s));
        while (m.find()) {
            if (m.group(1) != null) sb.append(xmlUnescape(stripTags(m.group(1))));
            else if (m.group(2) != null) sb.append(m.group(2).replace("\\n", "\n").replace("\\t", "\t").replace("\\|", " | "));
        }
        String out = sb.toString().replaceAll("[ \\t]+\\n", "\n").replaceAll("\\n{3,}", "\n\n").trim();
        return out.length() > 0 ? out : "(DOCX me text nahi mila)";
    }

    private static String stripOutsideTextTags(String s) {
        // keep only <w:t ...>...</w:t> and literal \n / \t / | markers inserted above
        StringBuilder sb = new StringBuilder();
        Matcher m = Pattern.compile("(?is)<w:t[^>]*>.*?</w:t>|\\n|\\t|\\|").matcher(s);
        while (m.find()) sb.append(m.group(0));
        return sb.toString();
    }

    private String extractXlsx(Uri uri) throws Exception {
        Map<String, String> z = unzip(uri, 2500000);
        List<String> shared = new ArrayList<>();
        String ss = z.get("xl/sharedStrings.xml");
        if (ss != null) {
            Matcher m = Pattern.compile("(?is)<si[^>]*>(.*?)</si>").matcher(ss);
            while (m.find()) {
                StringBuilder sb = new StringBuilder();
                Matcher t = Pattern.compile("(?is)<t[^>]*>(.*?)</t>").matcher(m.group(1));
                while (t.find()) sb.append(xmlUnescape(stripTags(t.group(1))));
                shared.add(sb.toString());
            }
        }
        List<String> sheets = new ArrayList<>();
        for (String k : z.keySet()) if (k.startsWith("xl/worksheets/sheet") && k.endsWith(".xml")) sheets.add(k);
        Collections.sort(sheets);
        StringBuilder out = new StringBuilder();
        for (int si = 0; si < Math.min(2, sheets.size()); si++) {
            String xml = z.get(sheets.get(si));
            if (xml == null) continue;
            if (sheets.size() > 1) out.append("── Sheet ").append(si + 1).append(" ──\n");
            Matcher rows = Pattern.compile("(?is)<row[^>]*>(.*?)</row>").matcher(xml);
            int rc = 0;
            while (rows.find() && rc < 300) {
                rc++;
                List<String> cells = new ArrayList<>();
                Matcher cm = Pattern.compile("(?is)<c([^>]*)>(.*?)</c>").matcher(rows.group(1));
                while (cm.find()) {
                    String attrs = cm.group(1) == null ? "" : cm.group(1);
                    String inner = cm.group(2) == null ? "" : cm.group(2);
                    String val = "";
                    if (attrs.contains("t=\"s\"")) {
                        Matcher vm = Pattern.compile("(?is)<v>(.*?)</v>").matcher(inner);
                        if (vm.find()) {
                            try {
                                int idx = Integer.parseInt(vm.group(1).trim());
                                val = idx >= 0 && idx < shared.size() ? shared.get(idx) : "";
                            } catch (Throwable ignored) {}
                        }
                    } else if (attrs.contains("t=\"inlineStr\"") || inner.contains("<is")) {
                        Matcher tm = Pattern.compile("(?is)<t[^>]*>(.*?)</t>").matcher(inner);
                        StringBuilder b = new StringBuilder();
                        while (tm.find()) b.append(xmlUnescape(stripTags(tm.group(1))));
                        val = b.toString();
                    } else {
                        Matcher vm = Pattern.compile("(?is)<v>(.*?)</v>").matcher(inner);
                        if (vm.find()) val = xmlUnescape(stripTags(vm.group(1)));
                    }
                    cells.add(val.replace("\n", " "));
                }
                while (!cells.isEmpty() && cells.get(cells.size() - 1).isEmpty()) cells.remove(cells.size() - 1);
                if (!cells.isEmpty()) out.append(android.text.TextUtils.join(" | ", cells)).append("\n");
            }
            out.append("\n");
        }
        String res = out.toString().trim();
        return res.isEmpty() ? "(XLSX me rows nahi mile)" : res + "\n\n(Preview: first sheet(s), first 300 rows — Open with/Excel ke liye Share karo)";
    }

    private String extractPptx(Uri uri) throws Exception {
        Map<String, String> z = unzip(uri, 2500000);
        List<String> slides = new ArrayList<>();
        for (String k : z.keySet()) if (k.startsWith("ppt/slides/slide") && k.endsWith(".xml")) slides.add(k);
        Collections.sort(slides, new Comparator<String>() {
            public int compare(String a, String b) {
                int na = num(a), nb = num(b);
                return Integer.compare(na, nb);
            }
        });
        StringBuilder out = new StringBuilder();
        for (int i = 0; i < slides.size(); i++) {
            out.append("── Slide ").append(i + 1).append(" ──\n");
            Matcher t = Pattern.compile("(?is)<a:t>(.*?)</a:t>").matcher(z.get(slides.get(i)));
            while (t.find()) out.append(xmlUnescape(stripTags(t.group(1)))).append("\n");
            out.append("\n");
        }
        return out.toString().trim();
    }

    private static int num(String s) {
        Matcher m = Pattern.compile("(\\d+)").matcher(s);
        int last = 0;
        while (m.find()) { try { last = Integer.parseInt(m.group(1)); } catch (Throwable ignored) {} }
        return last;
    }
}
