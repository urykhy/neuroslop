# Stillday

A compact Android task manager built with Svelte and Capacitor. The layout borrows fast, single-line entry and visible priorities from [todo.txt](https://github.com/todotxt/todo.txt) and uses list navigation and completion checkboxes familiar from [Tasks.org](https://tasks.org/). There is no `.txt` format support.

## Run

```sh
./task setup          # Node.js 22+; installs dependencies under .dev/
./task dev            # Browser preview with sample tasks and local browser storage
./task test           # Model tests
./task browser:setup  # Optional: get Chromium for the browser smoke tests
./task test:browser   # Desktop and mobile smoke tests
./task android:build  # Debug APK (JDK 21, Android SDK 35 under .dev/android-sdk)
./task android:install
```

APK: `android/app/build/outputs/apk/debug/app-debug.apk`. App code, Android project source, `tests/`, and `Taskfile.yml` are in the project root; local tooling lives under `.dev/`. Android targets API 35. The browser preview is separate from the Android task store and never syncs.

## Android and DAVx⁵

Stillday reads and writes the local Android task provider. DAVx⁵ owns the Nextcloud account and performs CalDAV sync; Stillday neither asks for credentials nor connects directly to Nextcloud. [DAVx⁵ selects from known providers](https://github.com/bitfireAT/davx5-ose/blob/main/synctools/src/main/kotlin/at/bitfire/synctools/storage/TaskProvider.kt), so this app is a client of Tasks.org (`org.tasks.opentasks`) or OpenTasks (`org.dmfs.tasks`), not a new provider. OpenTasks is a candidate for running without Tasks.org, not yet verified here on Android 15. jtx Board uses a different provider and isn't supported by Stillday.

Select the same provider in DAVx⁵ and Stillday, allow Stillday's Android task permissions, and make sure DAVx⁵ has synced the desired lists. Stillday only displays visible, sync-enabled lists belonging to DAVx⁵ accounts. Edits go to the provider even when offline. “Reload local task lists” does not force a network sync; use DAVx⁵ if you want to trigger one manually. Avoid configuring both DAVx⁵ and the independent CalDAV client in Tasks.org to sync the same list into separate stores.

## Organizing tasks

- Type `Buy paint +Kitchen @errands` to add title-based markers. Stillday also displays existing Tasks.org labels from the DAVx⁵ provider's CalDAV `CATEGORIES`, including names with spaces. Click a chip or use the sidebar to filter; matching title and synced tags are grouped together. Stillday reads synced labels without changing them: use Tasks.org to assign, rename, or remove them.
- Typing `+` or `@` in quick add or the task title editor suggests existing projects or tags. Tap a suggestion or use the arrow keys and Enter. Suggestions insert title markers, not CalDAV categories. Names with spaces use braces, for example `@{Needs review}`.
- **Quick Add** opens a draft in the current list, or the first writable list in views like **All tasks**. Choose a different list in **Task details** if needed, then tap **Create task** to save the draft or **Cancel** to close without creating anything. On Android, tap the microphone in Quick Add to dictate the title or beside **Notes** in task details to dictate notes. Dictated text is added to the draft for review, and dictated titles don't inherit the active project or tag filter; you can add a marker yourself. Tap Stop to cancel dictation. Stillday doesn't store audio; your Android speech service processes it and may use the network. The browser preview doesn't offer dictation.
- Priorities are **A**, **B**, and **C**, or **None**. New selections sync as CalDAV priorities 1, 5, and 9. Existing priorities 1–4 show as A, 5 as B, and 6–9 as C without changing the saved value unless you change its letter.
- **Calendar** shows tasks by due date. Select a day to see its tasks or quick-add a task due on that date. Undated tasks remain available in the list views.
- List, provider, priority, checklist status, and due-date pickers use Stillday's styled dialogs. Android still controls operating-system prompts, such as task access permissions.
- To move a task, choose a different **Task list** in **Task details**, then tap **Save changes**. The destination must be writable and in the same DAVx⁵ account. Stillday uses the provider's move operation rather than recreating the task. Long-press a task or use its **⋮** button to **Mark as done**, **Reopen task**, or **Delete task**. Deletion requires confirmation and syncs to Nextcloud. Use the original app to move or delete linked and recurring tasks.
- On Android, use **Remind me** in the same menu to get a notification in 10 minutes, 20 minutes, 1 hour, 3 hours, 6 hours, or 1 day. Choosing a new time replaces the previous reminder; reopen the menu to remove it. Reminders stay on the phone and are not synced to Nextcloud. Allow notifications to receive them; granting **Alarms & reminders** access reduces delivery delays.
- In **Task details**, add a checklist step or type `- [ ] Step` in Notes. Check it off to mark it done, or use the **Step status** menu to mark it as an error. States are saved in the synced description as `[ ]`, `[x]`, and `[!]`. Save changes to commit them, or tap outside the dialog to dismiss it without saving. Reopen a completed task before adding steps. These are small steps in a description, not separate synced subtasks.

Synced CalDAV reminders, recurring-instance management, and full subtask controls are not implemented. Stillday sends only changed fields and leaves provider metadata and task properties alone. Timed dates and tasks with a start, duration, or recurrence have read-only dates here; recurring tasks cannot be completed in Stillday. Whether every property survives a full DAVx⁵ round trip still needs device testing.

## First Android 15 test

1. In Nextcloud, create a **disposable** task list, enable it in DAVx⁵, sync, and confirm the list appears in Tasks.org.
2. Install Stillday, grant task access, navigate to the disposable list, and add a uniquely named task. Sync from DAVx⁵ and confirm exactly one copy appears in Nextcloud and Tasks.org.
3. Give another test task a reminder, recurrence, or a subtask in Tasks.org. Rename it in Stillday, sync, and check that its other details and relationships survive.
4. On the first task, edit the title in Tasks.org and complete it in Nextcloud. Sync and reload in Stillday; confirm the new title and completed state. Reopen it in Stillday and check the change returns to Nextcloud.
5. Test OpenTasks separately before considering a provider switch on your main account. Don't uninstall Tasks.org or change DAVx⁵'s active provider just to try the initial Tasks.org test.
6. With two disposable lists under the same DAVx⁵ account, move a test task with notes, checklist steps, and a label. Sync and confirm it is gone from the source list and appears exactly once in the destination with its details intact.

The APK build and browser tests do not exercise Android permissions, the installed provider, or a live DAVx⁵/Nextcloud account.

If an edit fails, note the exact error, the task provider, and whether the operation was add, edit, complete, or reopen. First test a title-only edit on the disposable list to separate provider write errors from date or status restrictions.
