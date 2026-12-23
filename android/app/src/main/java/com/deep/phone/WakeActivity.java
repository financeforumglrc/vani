package com.deep.phone;

import android.app.Activity;
import android.app.KeyguardManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.WindowManager;

/**
 * 0.37.0: tiny translucent helper launched when a long task needs the screen while it is off/locked.
 * Turns the screen on and dismisses a Swipe/None keyguard via requestDismissKeyguard; a secure PIN/pattern
 * lock stays locked (Android security) and AgentRunner reports that clearly.
 */
public class WakeActivity extends Activity {
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        try {
            if (Build.VERSION.SDK_INT >= 27) {
                setShowWhenLocked(true);
                setTurnScreenOn(true);
            } else {
                getWindow().addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED
                        | WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON);
            }
            final KeyguardManager km = (KeyguardManager) getSystemService(KEYGUARD_SERVICE);
            if (km != null && km.isKeyguardLocked()) {
                if (Build.VERSION.SDK_INT >= 26) {
                    km.requestDismissKeyguard(this, new KeyguardManager.KeyguardDismissCallback() {
                        @Override
                        public void onDismissSucceeded() {
                            finishSoon();
                        }

                        @Override
                        public void onDismissCancelled() {
                            finishSoon();
                        }

                        @Override
                        public void onDismissError() {
                            finishSoon();
                        }
                    });
                } else {
                    finishSoon();
                }
            } else {
                finishSoon();
            }
        } catch (Throwable e) {
            finish();
        }
    }

    private void finishSoon() {
        try {
            new Handler(Looper.getMainLooper()).postDelayed(new Runnable() {
                public void run() {
                    finish();
                }
            }, 220L);
        } catch (Throwable e) {
            finish();
        }
    }
}
