package com.deep.phone;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Notification / bubble action buttons (Stop, Confirm, Cancel). */
public class AgentActionReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        if (context == null || intent == null) return;
        String a = String.valueOf(intent.getAction());
        if ("com.deep.phone.AGENT_STOP".equals(a)) {
            AgentRunner.stopTask(context);
        } else if ("com.deep.phone.AGENT_RESUME".equals(a)) {
            AgentRunner.resumeTask(context);
        } else if ("com.deep.phone.AGENT_DISCARD".equals(a)) {
            AgentRunner.discardResumable(context);
        } else if ("com.deep.phone.AGENT_CONFIRM".equals(a)) {
            AgentRunner.confirmPending(context);
        } else if ("com.deep.phone.AGENT_CANCEL".equals(a)) {
            AgentRunner.cancelPending(context);
        } else if ("com.deep.phone.AGENT_PANEL".equals(a)) {
            AgentOverlay.showQuickPanel(context);
        } else if ("com.deep.phone.SCREEN_STREAM_ON".equals(a)) {
            ScreenStreamer.localStart(context);
        } else if ("com.deep.phone.SCREEN_STREAM_OFF".equals(a)) {
            ScreenStreamer.localStop(context);
        }
    }
}
