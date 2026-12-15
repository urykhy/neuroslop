package app.stillday.tasks;

import android.app.AlarmManager;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Build;

import androidx.core.app.NotificationCompat;

import java.util.ArrayList;
import java.util.List;

/** Local reminders keyed by provider and task ID, without copying tasks into app storage. */
public class TaskReminders extends BroadcastReceiver {
    private static final String CHANNEL = "task-reminders";
    private static final String FIRE = "app.stillday.tasks.REMIND";

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences("task_reminders", Context.MODE_PRIVATE);
    }

    private static String prefix(String provider) {
        if (!("tasks".equals(provider) || "opentasks".equals(provider))) throw new IllegalArgumentException("Unknown task provider.");
        return provider + ":";
    }

    static String key(String provider, String id) {
        if (id == null || !id.matches("[1-9][0-9]{0,18}")) throw new IllegalArgumentException("This task cannot have a reminder.");
        return prefix(provider) + id;
    }

    static long at(Context context, String key) { return prefs(context).getLong(key, 0); }

    static List<String> pending(Context context, String provider) {
        String prefix = prefix(provider);
        var ids = new ArrayList<String>();
        for (var entry : prefs(context).getAll().entrySet()) {
            if (entry.getKey().startsWith(prefix) && entry.getValue() instanceof Long at && at > 0) {
                ids.add(entry.getKey().substring(prefix.length()));
            }
        }
        return ids;
    }

    static boolean exactAllowed(Context context) {
        return Build.VERSION.SDK_INT < 31 || context.getSystemService(AlarmManager.class).canScheduleExactAlarms();
    }

    private static PendingIntent alarm(Context context, String key, int flags) {
        var uri = new Uri.Builder().scheme("stillday-reminder").authority("task").appendPath(key).build();
        var intent = new Intent(context, TaskReminders.class).setAction(FIRE).setData(uri);
        return PendingIntent.getBroadcast(context, 0, intent, flags | PendingIntent.FLAG_IMMUTABLE);
    }

    static synchronized boolean schedule(Context context, String key, long at) {
        boolean exact = arm(context, key, at);
        prefs(context).edit().putLong(key, at).apply();
        return exact;
    }

    private static boolean arm(Context context, String key, long at) {
        var manager = context.getSystemService(AlarmManager.class);
        var pending = alarm(context, key, PendingIntent.FLAG_UPDATE_CURRENT);
        if (exactAllowed(context)) {
            try {
                manager.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pending);
                return true;
            } catch (SecurityException ignored) { /* Exact access may have changed. */ }
        }
        manager.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pending);
        return false;
    }

    static synchronized void cancel(Context context, String key) {
        prefs(context).edit().remove(key).apply();
        var pending = alarm(context, key, PendingIntent.FLAG_NO_CREATE);
        if (pending != null) {
            context.getSystemService(AlarmManager.class).cancel(pending);
            pending.cancel();
        }
        context.getSystemService(NotificationManager.class).cancel(key, 1);
    }

    static boolean notificationsAllowed(Context context) {
        var manager = context.getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel(CHANNEL, "Task reminders", NotificationManager.IMPORTANCE_DEFAULT));
        return manager.areNotificationsEnabled() && manager.getNotificationChannel(CHANNEL).getImportance() != NotificationManager.IMPORTANCE_NONE;
    }

    static String taskTitle(Context context, String key) {
        var parts = key.split(":", 2);
        String authority = "tasks".equals(parts[0]) ? "org.tasks.opentasks" : "org.dmfs.tasks";
        var uri = Uri.parse("content://" + authority + "/tasks").buildUpon().appendPath(parts[1]).build();
        try (var row = context.getContentResolver().query(uri, new String[]{"title", "status", "completed", "account_type"}, null, null, null)) {
            if (row == null || !row.moveToFirst() || row.getInt(1) >= 2 || !row.isNull(2)) return null;
            if (!("bitfire.at.davdroid".equals(row.getString(3)) || "com.davdroid".equals(row.getString(3)))) return null;
            String title = row.getString(0);
            return title == null || title.trim().isEmpty() ? "Untitled task" : title;
        } catch (RuntimeException e) { return null; }
    }

    @Override public void onReceive(Context context, Intent intent) {
        String action = intent.getAction();
        if (Intent.ACTION_BOOT_COMPLETED.equals(action) || AlarmManager.ACTION_SCHEDULE_EXACT_ALARM_PERMISSION_STATE_CHANGED.equals(action)) {
            rearm(context);
        } else if (FIRE.equals(action) && intent.getData() != null) {
            String key = intent.getData().getLastPathSegment();
            if (key == null) return;
            var pending = goAsync();
            new Thread(() -> {
                try { deliver(context, key); }
                finally { pending.finish(); }
            }, "Stillday reminder").start();
        }
    }

    private static synchronized void rearm(Context context) {
        for (var entry : prefs(context).getAll().entrySet()) {
            if (entry.getValue() instanceof Long at) arm(context, entry.getKey(), Math.max(at, System.currentTimeMillis() + 1_000));
        }
    }

    private static synchronized void deliver(Context context, String key) {
        long due = at(context, key);
        if (due <= 0 || due > System.currentTimeMillis()) return;
        prefs(context).edit().remove(key).apply();
        String title = taskTitle(context, key);
        if (title == null || !notificationsAllowed(context)) return;
        var openApp = new Intent(context, MainActivity.class).setAction(Intent.ACTION_MAIN).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        var contentIntent = PendingIntent.getActivity(context, 0, openApp, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        var notice = new NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_reminder)
            .setContentTitle("Task reminder").setContentText(title)
            .setStyle(new NotificationCompat.BigTextStyle().bigText(title))
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setContentIntent(contentIntent).setAutoCancel(true).build();
        try { context.getSystemService(NotificationManager.class).notify(key, 1, notice); }
        catch (SecurityException ignored) { /* Notification access may have changed. */ }
    }
}
