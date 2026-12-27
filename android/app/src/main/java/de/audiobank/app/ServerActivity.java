package de.audiobank.app;

import android.app.Activity;
import android.graphics.Insets;
import android.os.Build;
import android.os.Bundle;
import android.text.InputType;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.List;

/** Where the server is: at home and, if wanted, a second address for on the road (Tailscale). */
public final class ServerActivity extends Activity {
    private EditText home;
    private EditText away;
    private TextView message;
    private Button save;
    private String unreachable; // what was typed when nothing answered: a second tap saves it anyway

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        int p = dp(24);
        box.setPadding(p, p, p, p);
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(getColor(R.color.back));
        scroll.addView(box);
        setContentView(scroll);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            scroll.setOnApplyWindowInsetsListener((v, insets) -> {
                Insets i = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                v.setPadding(i.left, i.top, i.right, i.bottom);
                return WindowInsets.CONSUMED;
            });
            boolean dark = (getResources().getConfiguration().uiMode & 0x30) == 0x20;
            int bars = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
            getWindow().getDecorView().post(() -> getWindow().getInsetsController().setSystemBarsAppearance(dark ? 0 : bars, bars));
        }

        TextView title = label("Mit audiobank verbinden", 22, R.color.text);
        box.addView(title);
        box.addView(label("Adresse zu Hause", 14, R.color.text2), above(20));
        home = field("z. B. 192.168.1.20", Server.home(this));
        box.addView(home);
        box.addView(label("Adresse unterwegs (freiwillig)", 14, R.color.text2), above(16));
        away = field("z. B. die Tailscale-Adresse", Server.away(this));
        box.addView(away);
        box.addView(label("Die App nimmt die Adresse, die gerade antwortet. Der Port 8000 wird von selbst ergänzt.", 13, R.color.text2), above(4));
        message = label("", 14, R.color.text);
        message.setVisibility(View.GONE);
        box.addView(message, above(16));
        save = new Button(this);
        save.setText("Verbinden");
        save.setAllCaps(false);
        save.setOnClickListener(v -> check());
        box.addView(save, above(16));
    }

    private void check() {
        String a = home.getText().toString().trim();
        String b = away.getText().toString().trim();
        if (a.isEmpty() && !b.isEmpty()) {
            a = b;
            b = "";
        }
        List<String> first = Server.candidates(a);
        List<String> second = Server.candidates(b);
        if (first.isEmpty() || (!b.isEmpty() && second.isEmpty())) {
            say("Diese Adresse ist nicht vollständig.");
            return;
        }
        String typed = a + '\n' + b;
        boolean anyway = typed.equals(unreachable);
        save.setEnabled(false);
        say("Wird geprüft …");
        new Thread(() -> {
            String foundHome = Server.firstReachable(first);
            String foundAway = Server.firstReachable(second);
            runOnUiThread(() -> {
                if (isDestroyed()) return;
                save.setEnabled(true);
                boolean homeOk = foundHome != null;
                boolean awayOk = second.isEmpty() || foundAway != null;
                if (!anyway && !(homeOk && awayOk)) {
                    unreachable = typed;
                    save.setText("Trotzdem speichern");
                    say(homeOk ? "Zu Hause antwortet audiobank, die Adresse für unterwegs gerade nicht. Ist Tailscale auf diesem Gerät eingeschaltet?"
                            : foundAway != null ? "Unterwegs antwortet audiobank, die Adresse zu Hause gerade nicht. Bist du im Heimnetz?"
                            : "Unter dieser Adresse antwortet audiobank gerade nicht.");
                    return;
                }
                Server.save(this, homeOk ? foundHome : first.get(0),
                        second.isEmpty() ? "" : foundAway != null ? foundAway : second.get(0));
                setResult(RESULT_OK);
                finish();
            });
        }).start();
    }

    private void say(String text) {
        message.setText(text);
        message.setVisibility(View.VISIBLE);
    }

    private TextView label(String text, int size, int colour) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextSize(size);
        t.setTextColor(getColor(colour));
        return t;
    }

    private EditText field(String hint, String value) {
        EditText e = new EditText(this);
        e.setHint(hint);
        e.setText(value);
        e.setSingleLine(true);
        e.setTextColor(getColor(R.color.text));
        e.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        return e;
    }

    private LinearLayout.LayoutParams above(int dp) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(-1, -2);
        p.topMargin = dp(dp);
        return p;
    }

    private int dp(int n) {
        return Math.round(n * getResources().getDisplayMetrics().density);
    }
}
