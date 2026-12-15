package app.stillday.tasks;

import android.Manifest;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;

import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;

@CapacitorPlugin(name = "Reminders", permissions = @Permission(alias = "notifications", strings = Manifest.permission.POST_NOTIFICATIONS))
public class RemindersPlugin extends Plugin {
    private String key(PluginCall call) { return TaskReminders.key(call.getString("provider"), call.getString("id")); }

    @PluginMethod public void status(PluginCall call) {
        try {
            call.resolve(new JSObject().put("at", TaskReminders.at(getContext(), key(call)))
                .put("exact", TaskReminders.exactAllowed(getContext())));
        } catch (RuntimeException e) { call.reject("Couldn’t read this task’s reminder."); }
    }

    @PluginMethod public void pending(PluginCall call) {
        try {
            call.resolve(new JSObject().put("ids", new JSArray(TaskReminders.pending(getContext(), call.getString("provider")))));
        } catch (RuntimeException e) { call.reject("Couldn’t read scheduled reminders."); }
    }

    @PluginMethod public void schedule(PluginCall call) {
        if (Build.VERSION.SDK_INT >= 33 && getPermissionState("notifications") != PermissionState.GRANTED) {
            requestPermissionForAlias("notifications", call, "permissionResult");
        } else saveReminder(call);
    }

    @PermissionCallback private void permissionResult(PluginCall call) {
        if (getPermissionState("notifications") == PermissionState.GRANTED) saveReminder(call);
        else call.reject("Allow Stillday notifications in Android settings to receive reminders.");
    }

    private void saveReminder(PluginCall call) {
        try {
            int minutes = call.getInt("minutes", 0);
            if (minutes != 10 && minutes != 20 && minutes != 60 && minutes != 180 && minutes != 360 && minutes != 1440) {
                call.reject("Choose one of the reminder times shown.");
                return;
            }
            String key = key(call);
            if (!TaskReminders.notificationsAllowed(getContext())) {
                call.reject("Enable Stillday’s Task reminders notifications in Android settings.");
                return;
            }
            if (TaskReminders.taskTitle(getContext(), key) == null) {
                call.reject("This task is completed or no longer available for a reminder.");
                return;
            }
            long at = System.currentTimeMillis() + minutes * 60_000L;
            boolean exact = TaskReminders.schedule(getContext(), key, at);
            call.resolve(new JSObject().put("at", at).put("exact", exact));
        } catch (RuntimeException e) { call.reject("Couldn’t schedule this reminder. Try again."); }
    }

    @PluginMethod public void cancel(PluginCall call) {
        try { TaskReminders.cancel(getContext(), key(call)); call.resolve(); }
        catch (RuntimeException e) { call.reject("Couldn’t remove this reminder."); }
    }

    @PluginMethod public void exactSettings(PluginCall call) {
        try {
            if (Build.VERSION.SDK_INT >= 31 && !TaskReminders.exactAllowed(getContext())) {
                getActivity().startActivity(new Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM,
                    Uri.parse("package:" + getContext().getPackageName())));
            }
            call.resolve();
        } catch (RuntimeException e) { call.reject("Open Android settings and look for Alarms & reminders."); }
    }
}
