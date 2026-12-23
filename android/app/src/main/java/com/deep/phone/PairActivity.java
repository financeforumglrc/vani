package com.deep.phone;

import android.app.Activity;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

/** First-run pairing: paste the dashboard pairing link or scan its QR code. */
public class PairActivity extends Activity {
    private static final int REQ_SCAN = 41;
    private EditText input;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(Color.parseColor("#0f1729"));
        getWindow().setNavigationBarColor(Color.parseColor("#0b1220"));
        ScrollView sv = new ScrollView(this);
        sv.setBackgroundColor(Color.parseColor("#0b1220"));
        LinearLayout ll = new LinearLayout(this);
        ll.setOrientation(LinearLayout.VERTICAL);
        int p = dp(22);
        ll.setPadding(p, p, p, p);
        sv.addView(ll, new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        ImageView icon = new ImageView(this);
        icon.setImageResource(R.mipmap.ic_launcher);
        LinearLayout.LayoutParams ip = new LinearLayout.LayoutParams(dp(76), dp(76));
        ip.gravity = Gravity.CENTER_HORIZONTAL;
        ip.topMargin = dp(18);
        ll.addView(icon, ip);

        TextView title = tv("Pair Deep Phone", 26, Color.WHITE, Typeface.BOLD);
        title.setGravity(Gravity.CENTER_HORIZONTAL);
        title.setPadding(0, dp(10), 0, 0);
        ll.addView(title);
        TextView sub = tv("Deepanshu's AI agent — phone app", 13, Color.parseColor("#8b9bb4"), Typeface.NORMAL);
        sub.setGravity(Gravity.CENTER_HORIZONTAL);
        sub.setPadding(0, dp(2), 0, dp(16));
        ll.addView(sub);

        TextView steps = tv(
                "1. PC par Deep chalu ho aur phone PC wale Wi-Fi par ho.\n"
                        + "2. PC dashboard kholo → Phone & sync → QR scan karo, ya 'Copy pairing link' dabao.\n"
                        + "3. Neeche link paste karo ya 'Scan QR from PC' se QR scan karo.\n"
                        + "4. Pair hote hi app jud jayega — pairing token sirf is phone me save hota hai.",
                15, Color.parseColor("#cbd5e1"), Typeface.NORMAL);
        steps.setLineSpacing(dp(3), 1.0f);
        steps.setPadding(dp(14), dp(12), dp(14), dp(12));
        steps.setBackgroundColor(Color.parseColor("#111a2e"));
        ll.addView(steps);

        input = new EditText(this);
        input.setHint("http://192.168.x.x:47830/?token=...");
        input.setHintTextColor(Color.parseColor("#8b9bb4"));
        input.setTextColor(Color.WHITE);
        input.setTextSize(15);
        input.setSingleLine(true);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setBackgroundColor(Color.parseColor("#0b1220"));
        input.setPadding(dp(12), dp(12), dp(12), dp(12));
        LinearLayout.LayoutParams inlp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        inlp.topMargin = dp(14);
        ll.addView(input, inlp);

        Button pair = btn("Pair & Connect", Color.parseColor("#4f46e5"), Color.WHITE);
        pair.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                doPair();
            }
        });
        LinearLayout row1 = new LinearLayout(this);
        row1.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams r1 = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        r1.topMargin = dp(10);
        LinearLayout.LayoutParams half = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        half.rightMargin = dp(6);
        row1.addView(pair, half);
        Button paste = btn("Paste", Color.parseColor("#26344b"), Color.WHITE);
        paste.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                pasteClipboard();
            }
        });
        LinearLayout.LayoutParams half2 = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        half2.leftMargin = dp(6);
        row1.addView(paste, half2);
        ll.addView(row1, r1);

        Button scan = btn("Scan QR from PC", Color.parseColor("#26344b"), Color.WHITE);
        scan.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                startActivityForResult(new Intent(PairActivity.this, QrScanActivity.class), REQ_SCAN);
            }
        });
        LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        slp.topMargin = dp(10);
        ll.addView(scan, slp);

        TextView help = tv(
                "Link khul nahi raha? PC aur phone same Wi-Fi par hona chahiye, PC par Windows Firewall me python.exe / "
                        + "port 47830 allow karo, aur dashboard me 'Check connection' dabao. Pairing token reset ho to naya QR scan karo.",
                12, Color.parseColor("#8b9bb4"), Typeface.NORMAL);
        help.setPadding(0, dp(14), 0, 0);
        ll.addView(help);

        SharedPreferences prefs = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE);
        String oldBase = prefs.getString(MainActivity.K_BASE, "");
        if (!oldBase.isEmpty()) input.setText(oldBase);
        setContentView(sv);
    }

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density);
    }

    private TextView tv(String text, float sp, int color, int style) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextSize(sp);
        t.setTextColor(color);
        t.setTypeface(Typeface.create("sans-serif", style));
        return t;
    }

    private Button btn(String text, int bg, int fg) {
        Button b = new Button(this);
        b.setText(text);
        b.setTextColor(fg);
        b.setTextSize(15);
        b.setAllCaps(false);
        b.setBackgroundColor(bg);
        b.setPadding(dp(12), dp(10), dp(12), dp(10));
        return b;
    }

    private void pasteClipboard() {
        try {
            ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
            if (cm != null && cm.hasPrimaryClip() && cm.getPrimaryClip() != null && cm.getPrimaryClip().getItemCount() > 0) {
                CharSequence cs = cm.getPrimaryClip().getItemAt(0).coerceToText(this);
                if (cs != null && cs.length() > 0) {
                    input.setText(cs.toString().trim());
                    return;
                }
            }
        } catch (Exception ignored) {
        }
        Toast.makeText(this, "Clipboard khali hai.", Toast.LENGTH_SHORT).show();
    }

    private void doPair() {
        String raw = input.getText().toString().trim();
        Uri u;
        try {
            u = Uri.parse(raw);
        } catch (Exception e) {
            toast("Link sahi nahi hai.");
            return;
        }
        String scheme = u.getScheme() == null ? "" : u.getScheme().toLowerCase();
        String host = u.getHost();
        String tok = u.getQueryParameter("token");
        if (!(scheme.equals("http") || scheme.equals("https")) || host == null || host.isEmpty()
                || tok == null || tok.trim().length() < 8) {
            toast("Pairing link paste karo: http://<PC-IP>:47830/?token=...");
            return;
        }
        String base = scheme + "://" + host + (u.getPort() > 0 ? ":" + u.getPort() : "") + "/";
        SharedPreferences prefs = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE);
        prefs.edit()
                .putString(MainActivity.K_BASE, base)
                .putString(MainActivity.K_TOKEN, tok.trim())
                .apply();
        Intent i = new Intent(this, MainActivity.class);
        i.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK);
        startActivity(i);
        finish();
    }

    private void toast(String s) {
        Toast.makeText(this, s, Toast.LENGTH_LONG).show();
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_SCAN && resultCode == RESULT_OK && data != null) {
            String url = data.getStringExtra("url");
            if (url != null && !url.trim().isEmpty()) {
                input.setText(url.trim());
                doPair();
            }
        }
    }
}
