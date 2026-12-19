package app.daybreak.weather;

import android.app.Activity;
import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.os.Bundle;
import android.provider.AlarmClock;
import android.widget.Toast;

/** Opens Clock directly from the widget, even on launchers that do not forward parent clicks. */
public final class ClockLaunchActivity extends Activity {
    private static final String[] CLOCK_PACKAGES = {
        "com.google.android.deskclock", "com.android.deskclock", "com.sec.android.app.clockpackage",
        "com.miui.clock", "com.coloros.alarmclock", "com.oplus.alarmclock", "com.oneplus.deskclock", "com.huawei.deskclock",
    };

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        if (!openClock()) Toast.makeText(this, R.string.widget_no_clock, Toast.LENGTH_SHORT).show();
        finish();
    }

    private boolean openClock() {
        // Start from this user-initiated activity instead of relying on the launcher to resolve an implicit intent.
        if (launch(new Intent(AlarmClock.ACTION_SHOW_ALARMS))) return true;
        for (String packageName : CLOCK_PACKAGES) {
            if (launch(getPackageManager().getLaunchIntentForPackage(packageName))) return true;
        }
        AlarmManager.AlarmClockInfo next = getSystemService(AlarmManager.class).getNextAlarmClock();
        PendingIntent showAlarm = next == null ? null : next.getShowIntent();
        if (showAlarm != null) {
            try { showAlarm.send(); return true; }
            catch (PendingIntent.CanceledException | SecurityException ignored) { /* No usable clock handler. */ }
        }
        return false;
    }

    private boolean launch(Intent intent) {
        if (intent == null) return false;
        try { startActivity(intent); return true; }
        catch (ActivityNotFoundException | SecurityException ignored) { return false; }
    }
}
