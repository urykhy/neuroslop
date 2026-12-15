package app.stillday.tasks;

import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.ContentValues;
import android.database.ContentObserver;
import android.database.Cursor;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;
import org.json.JSONObject;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

/** Ordinary DMFS provider client. DAVx⁵ owns accounts, sync metadata and networking. */
@CapacitorPlugin(name = "DavTasks", permissions = {
    @Permission(alias = "tasks", strings = {"org.tasks.permission.READ_TASKS", "org.tasks.permission.WRITE_TASKS"}),
    @Permission(alias = "opentasks", strings = {"org.dmfs.permission.READ_TASKS", "org.dmfs.permission.WRITE_TASKS"})
})
public class DavTasksPlugin extends Plugin {
    private enum Provider {
        TASKS("tasks", "Tasks.org", "org.tasks.opentasks", "org.tasks"),
        OPEN_TASKS("opentasks", "OpenTasks", "org.dmfs.tasks", "org.dmfs.tasks");

        final String id, name, authority, packageName;
        Provider(String id, String name, String authority, String packageName) {
            this.id = id; this.name = name; this.authority = authority; this.packageName = packageName;
        }
        Uri uri(String path) { return Uri.parse("content://" + authority + "/" + path); }
    }

    private static final String DAV_LIST = "account_type IN (?,?) AND sync_enabled=1 AND visible=1";
    private static final String[] DAV_TYPES = {"bitfire.at.davdroid", "com.davdroid"};
    private static final String[] LIST_FIELDS = {"_id", "list_name", "list_color", "list_access_level", "account_name", "account_type"};
    private static final String[] TASK_FIELDS = {
        "_id", "list_id", "title", "description", "status", "completed", "due", "priority", "is_allday", "tz",
        "dtstart", "duration", "rrule", "rdate", "exdate", "original_instance_id", "original_instance_sync_id", "parent_id", "_uid"
    };
    private static final String[] CATEGORY_FIELDS = {"task_id", "data1"};
    private static final String CATEGORY_MIME = "vnd.android.cursor.item/category";
    private static final String RELATION_MIME = "vnd.android.cursor.item/relation";

    private final ContentObserver observer = new ContentObserver(new Handler(Looper.getMainLooper())) {
        @Override public void onChange(boolean selfChange, Uri uri) { changed(); }
    };
    private Provider observing;

    private void changed() { notifyListeners("tasksChanged", new JSObject()); }
    @Override protected void handleOnResume() { changed(); }
    @Override protected void handleOnDestroy() { resolver().unregisterContentObserver(observer); }

    private ContentResolver resolver() { return getContext().getContentResolver(); }
    private boolean installed(Provider provider) {
        var info = getContext().getPackageManager().resolveContentProvider(provider.authority, 0);
        return info != null && provider.packageName.equals(info.packageName) && info.enabled && info.exported;
    }
    private boolean granted(Provider provider) { return getPermissionState(provider.id) == PermissionState.GRANTED; }
    private Provider selected(PluginCall call, boolean requireGrant) {
        for (Provider provider : Provider.values()) {
            if (provider.id.equals(call.getString("provider")) && installed(provider)) {
                if (!requireGrant || granted(provider)) return provider;
                throw new SecurityException("Task access has not been granted for " + provider.name + ".");
            }
        }
        throw new IllegalArgumentException("The selected task provider is not installed or enabled.");
    }

    @PluginMethod public void providers(PluginCall call) {
        var results = new JSArray();
        for (Provider provider : Provider.values()) {
            if (installed(provider)) results.put(new JSObject().put("id", provider.id)
                .put("name", provider.name).put("granted", granted(provider)));
        }
        call.resolve(new JSObject().put("providers", results));
    }

    @PluginMethod public void connect(PluginCall call) {
        try {
            Provider provider = selected(call, false);
            if (granted(provider)) permissionResult(call);
            else requestPermissionForAlias(provider.id, call, "permissionResult");
        } catch (Exception e) { fail(call, e); }
    }

    @PermissionCallback private void permissionResult(PluginCall call) {
        try { call.resolve(new JSObject().put("granted", granted(selected(call, false)))); }
        catch (Exception e) { fail(call, e); }
    }

    @PluginMethod public void load(PluginCall call) {
        try {
            Provider provider = selected(call, true);
            if (observing != provider) {
                resolver().unregisterContentObserver(observer);
                observing = null;
                resolver().registerContentObserver(provider.uri(""), true, observer);
                observing = provider;
            }
            var lists = new JSArray();
            var tasks = new LinkedHashMap<String, JSObject>();
            var ids = new ArrayList<String>();
            try (Cursor cursor = query(provider.uri("tasklists"), LIST_FIELDS, DAV_LIST, DAV_TYPES)) {
                while (cursor.moveToNext()) {
                    String id = Long.toString(number(cursor, "_id"));
                    ids.add(id);
                    String name = string(cursor, "list_name");
                    lists.put(new JSObject().put("id", id).put("name", name.trim().isEmpty() ? "Untitled list" : name)
                        .put("accountKey", accountKey(cursor))
                        .put("color", cursor.isNull(cursor.getColumnIndexOrThrow("list_color")) ? "#678858" :
                            String.format(Locale.ROOT, "#%06x", number(cursor, "list_color") & 0xFFFFFF))
                        .put("writable", writable(cursor)));
                }
            }
            if (!ids.isEmpty()) {
                // IDs came from numeric provider columns, never from JS or user input.
                String selection = "list_id IN (" + String.join(",", ids) + ") AND original_instance_id IS NULL AND original_instance_sync_id IS NULL";
                try (Cursor cursor = query(provider.uri("tasks"), TASK_FIELDS, selection, null)) {
                    while (cursor.moveToNext()) {
                        if (number(cursor, "status") != 3) tasks.put(Long.toString(number(cursor, "_id")), toTask(cursor));
                    }
                }
            }
            boolean tagReadFailed = false;
            try { loadCategories(provider, tasks); }
            catch (RuntimeException e) { tagReadFailed = true; }
            var results = new JSArray();
            for (JSObject task : tasks.values()) results.put(task);
            call.resolve(new JSObject().put("lists", lists).put("tasks", results).put("tagReadFailed", tagReadFailed));
        } catch (Exception e) { fail(call, e); }
    }

    private void loadCategories(Provider provider, Map<String, JSObject> tasks) {
        var ids = new ArrayList<>(tasks.keySet());
        var tags = new LinkedHashMap<String, JSArray>();
        // Restrict category reads to visible DAVx⁵ tasks and keep each request bounded.
        for (int start = 0; start < ids.size(); start += 250) {
            var batch = ids.subList(start, Math.min(start + 250, ids.size()));
            String placeholders = String.join(",", java.util.Collections.nCopies(batch.size(), "?"));
            var args = new ArrayList<String>();
            args.add(CATEGORY_MIME);
            args.addAll(batch);
            try (Cursor cursor = query(provider.uri("properties"), CATEGORY_FIELDS,
                    "mimetype=? AND task_id IN (" + placeholders + ")", args.toArray(new String[0]))) {
                while (cursor.moveToNext()) {
                    String name = string(cursor, "data1").trim(); // Property.Category.CATEGORY_NAME
                    if (!name.isEmpty()) {
                        String taskId = Long.toString(number(cursor, "task_id"));
                        if (tasks.containsKey(taskId)) tags.computeIfAbsent(taskId, key -> new JSArray()).put(name);
                    }
                }
            }
        }
        for (var entry : tags.entrySet()) tasks.get(entry.getKey()).put("syncedTags", entry.getValue());
    }

    @PluginMethod public void add(PluginCall call) {
        try {
            Provider provider = selected(call, true);
            long listId = id(call.getString("listId"));
            requireWritable(provider, listId);
            var values = new ContentValues();
            values.put("list_id", listId);
            textPatch(call.getData(), values);
            if (!values.containsKey("title")) throw new IllegalArgumentException("Enter a task title.");
            if (call.getString("due", "").length() > 0) setDue(values, call.getString("due"));
            Uri created = resolver().insert(provider.uri("tasks"), values);
            if (created == null) {
                throw new IllegalStateException("The provider could not create the task.");
            }
            call.resolve(new JSObject().put("id", created.getLastPathSegment()));
        } catch (Exception e) { fail(call, e, "create task"); }
    }

    @PluginMethod public void update(PluginCall call) {
        String stage = "read task";
        try {
            Provider provider = selected(call, true);
            long taskId = id(call.getString("id"));
            Uri collection = provider.uri("tasks");
            Uri taskUri = ContentUris.withAppendedId(collection, taskId);
            JSObject patch = call.getObject("patch");
            if (patch == null) throw new IllegalArgumentException("Missing task changes.");
            long listId;
            long destinationListId = 0;
            var values = new ContentValues();
            try (Cursor row = query(taskUri, TASK_FIELDS, null, null)) {
                if (!row.moveToFirst() || number(row, "status") == 3 || has(row, "original_instance_id") || has(row, "original_instance_sync_id")) {
                    throw new IllegalStateException("This task is no longer available for editing.");
                }
                listId = number(row, "list_id");
                if (patch.has("listId")) {
                    long destination = id(patch.getString("listId"));
                    if (destination != listId) {
                        stage = "check whether the task can move";
                        if (moveLocked(row) || isLinked(provider, taskId, string(row, "_uid"))) {
                            throw new IllegalStateException("Move linked or recurring tasks in the original task app.");
                        }
                        destinationListId = destination;
                    }
                }
                textPatch(patch, values);
                if (patch.has("due")) {
                    if (dueLocked(row)) throw new IllegalStateException("Edit this task’s schedule in its original app.");
                    setDue(values, patch.getString("due"));
                }
                if (patch.has("completed")) {
                    if (recurring(row)) throw new IllegalStateException("Complete recurring tasks in their original app.");
                    boolean completed = patch.getBoolean("completed");
                    values.put("status", completed ? 2 : 0);
                    values.put("percent_complete", completed ? 100 : 0);
                    values.put("completed_is_allday", 0);
                    if (completed) values.put("completed", System.currentTimeMillis());
                    else values.putNull("completed");
                }
            }
            stage = "check list access";
            String sourceAccount = requireWritable(provider, listId);
            if (destinationListId != 0) {
                if (!sourceAccount.equals(requireWritable(provider, destinationListId))) {
                    throw new IllegalStateException("Choose a list in the same DAVx⁵ account.");
                }
                // A normal list_id update invokes the provider's move processor, which keeps the task's
                // properties and handles the source deletion and destination upload for the sync adapter.
                values.put("list_id", destinationListId);
            }
            stage = "save task";
            // Some DMFS providers concatenate the item URI's ID and a supplied SQL filter without a space.
            // Use the collection URI with a single, fully parameterized filter instead.
            if (values.size() > 0 && resolver().update(collection, values, LIVE_TASK, taskArgs(taskId, listId)) != 1) {
                throw new IllegalStateException("The provider could not update this task. Reload and try again.");
            }
            if (Integer.valueOf(2).equals(values.getAsInteger("status"))) discardReminder(provider, taskId);
            call.resolve();
        } catch (Exception e) { fail(call, e, stage); }
    }

    private static final String LIVE_TASK = "_id=? AND list_id=? AND _deleted=0";

    private static String[] taskArgs(long taskId, long listId) {
        return new String[]{Long.toString(taskId), Long.toString(listId)};
    }

    @PluginMethod public void remove(PluginCall call) {
        try {
            Provider provider = selected(call, true);
            long taskId = id(call.getString("id"));
            long listId = id(call.getString("listId"));
            Uri collection = provider.uri("tasks");
            requireWritable(provider, listId);
            try (Cursor row = query(collection, TASK_FIELDS, LIVE_TASK, taskArgs(taskId, listId))) {
                if (!row.moveToFirst() || number(row, "status") == 3) {
                    throw new IllegalStateException("This task is no longer available in the selected list.");
                }
                if (moveLocked(row) || has(row, "original_instance_id") || has(row, "original_instance_sync_id") ||
                        isLinked(provider, taskId, string(row, "_uid"))) {
                    throw new IllegalStateException("Delete linked or recurring tasks in the original task app.");
                }
            }
            // The provider marks DAVx⁵ tasks deleted for sync when called as an ordinary task app.
            if (resolver().delete(collection, LIVE_TASK, taskArgs(taskId, listId)) != 1) {
                throw new IllegalStateException("The provider could not delete this task. Reload and try again.");
            }
            discardReminder(provider, taskId);
            call.resolve();
        } catch (Exception e) { fail(call, e, "delete task"); }
    }

    private void discardReminder(Provider provider, long taskId) {
        try { TaskReminders.cancel(getContext(), TaskReminders.key(provider.id, Long.toString(taskId))); }
        catch (RuntimeException ignored) { /* The receiver also checks that the task is still open. */ }
    }

    private Cursor query(Uri uri, String[] fields, String selection, String[] args) {
        Cursor cursor = resolver().query(uri, fields, selection, args, null);
        if (cursor == null) throw new IllegalStateException("The task provider is unavailable.");
        return cursor;
    }

    private String requireWritable(Provider provider, long listId) {
        try (Cursor row = query(ContentUris.withAppendedId(provider.uri("tasklists"), listId),
                LIST_FIELDS, DAV_LIST, DAV_TYPES)) {
            if (!row.moveToFirst() || !writable(row)) throw new IllegalStateException("This synced list is unavailable or read-only.");
            return accountKey(row);
        }
    }

    private static String accountKey(Cursor row) {
        return new JSArray().put(string(row, "account_type")).put(string(row, "account_name")).toString();
    }

    private boolean isLinked(Provider provider, long taskId, String uid) {
        String selection = "mimetype=? AND (task_id=? OR CAST(data1 AS INTEGER)=?";
        String id = Long.toString(taskId);
        String[] args = uid.isEmpty() ? new String[]{RELATION_MIME, id, id} : new String[]{RELATION_MIME, id, id, uid};
        if (!uid.isEmpty()) selection += " OR data3=?";
        try (Cursor cursor = query(provider.uri("properties"), new String[]{"property_id"}, selection + ")", args)) {
            return cursor.moveToFirst();
        }
    }

    private static boolean writable(Cursor row) {
        // DAVx⁵ uses 700 for owner/writable and 200 for read-only; 0 is the legacy DMFS default.
        long access = number(row, "list_access_level");
        return access == 0 || access >= 700;
    }

    private static JSObject toTask(Cursor row) {
        String due = "";
        if (has(row, "due")) {
            ZoneId zone = ZoneOffset.UTC;
            if (number(row, "is_allday") == 0) {
                zone = ZoneId.systemDefault();
                try { zone = ZoneId.of(string(row, "tz")); } catch (java.time.DateTimeException ignored) {}
            }
            due = Instant.ofEpochMilli(number(row, "due")).atZone(zone).toLocalDate().toString();
        }
        return new JSObject().put("id", Long.toString(number(row, "_id")))
            .put("listId", Long.toString(number(row, "list_id")))
            .put("title", string(row, "title")).put("notes", string(row, "description")).put("due", due)
            .put("priority", number(row, "priority")).put("completed", number(row, "status") == 2 || has(row, "completed"))
            .put("dueLocked", dueLocked(row)).put("completionLocked", recurring(row)).put("moveLocked", moveLocked(row));
    }

    private static void textPatch(JSONObject patch, ContentValues values) throws Exception {
        if (patch.has("title")) {
            String title = patch.getString("title").trim();
            if (title.isEmpty() || title.length() > 500) throw new IllegalArgumentException("Enter a task title of up to 500 characters.");
            values.put("title", title);
        }
        if (patch.has("notes")) values.put("description", patch.getString("notes"));
        if (patch.has("priority")) {
            int priority = patch.getInt("priority");
            if (priority < 0 || priority > 9) throw new IllegalArgumentException("Priority must be between 0 and 9.");
            values.put("priority", priority);
        }
    }

    private static void setDue(ContentValues values, String due) {
        if (due.isEmpty()) { values.putNull("due"); values.put("is_allday", 0); }
        else {
            values.put("due", LocalDate.parse(due).atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli());
            values.put("is_allday", 1);
        }
    }

    private static boolean recurring(Cursor row) {
        return !string(row, "rrule").isEmpty() || !string(row, "rdate").isEmpty() || !string(row, "exdate").isEmpty();
    }
    private static boolean moveLocked(Cursor row) { return recurring(row) || number(row, "parent_id") > 0; }
    private static boolean dueLocked(Cursor row) {
        return recurring(row) || has(row, "dtstart") || has(row, "duration") ||
            (has(row, "due") && number(row, "is_allday") == 0);
    }
    private static boolean has(Cursor row, String column) { return !row.isNull(row.getColumnIndexOrThrow(column)); }
    private static long number(Cursor row, String column) { return row.getLong(row.getColumnIndexOrThrow(column)); }
    private static String string(Cursor row, String column) {
        String value = row.getString(row.getColumnIndexOrThrow(column));
        return value == null ? "" : value;
    }
    private static long id(String value) {
        if (value == null || !value.matches("[1-9][0-9]{0,18}")) throw new IllegalArgumentException("Invalid task or list ID.");
        return Long.parseLong(value);
    }
    private static void fail(PluginCall call, Exception e) {
        fail(call, e, "load provider data");
    }
    private static void fail(PluginCall call, Exception e, String stage) {
        if (e instanceof IllegalArgumentException || e instanceof IllegalStateException || e instanceof SecurityException) {
            call.reject(e.getMessage(), e);
        } else call.reject("The task provider could not " + stage + " (" + e.getClass().getSimpleName() + ").", e);
    }
}
