# Pressure Log

A local-first, single-person Android blood pressure log built with Svelte and Capacitor. Record systolic and diastolic pressure (mmHg), optional pulse (bpm), date/time, left or right arm, tags, and notes. Edit, delete, search, or filter readings in **History**. **Overview** has pressure and pulse charts with 7-day, 30-day, 3-month, 1-year, and all-time ranges. The app does not interpret readings or recommend medical targets.

## Run and build

Use Node.js 22+ and [Go Task](https://taskfile.dev/). Local tools, caches, downloads, and the web build are kept under `.dev/`. In this workspace Task is also available at `.dev/pressure-task/node_modules/.bin/task`.

```sh
task setup
task dev                 # Local browser preview on 127.0.0.1
task test                # Model and import tests
task browser:setup       # If Playwright/Chromium aren't already under .dev/
task test:browser        # Desktop and mobile Chromium smoke tests
task android:build       # Android SDK 35 under .dev/android-sdk and JDK 21
task android:install     # Requires a connected device
```

The debug APK is `android/app/build/outputs/apk/debug/app-debug.apk`. Browser data is separate from Android data. Tests use synthetic readings, except for an optional parser check against the private workbook when it is present.

Tap or drag across either chart to open matching popups at the same time: systolic and diastolic values on the pressure chart, and pulse on the pulse chart. Under **Data & settings → Color limits**, you can set optional lower and upper limits for each value. Readings below a limit have blue highlighting and a ↓; readings above a limit have red highlighting and an ↑. These device-local limits are not medical classifications.

Turn on **7-day moving average** in **Trends** to replace the individual pressure and pulse lines with dashed averages. Each point averages the selected day's daily mean with the daily means from the previous six calendar days, skipping days without a value for that metric. Configured upper and lower limits appear as red and blue horizontal lines in either view. Pressure background shading is always based on the original readings, not the averages.

## Import and export

- Select **Data & settings → Import file** and choose a Pressure Log CSV, a MelStudio legacy `.xls` workbook, or `pressure-log-sync-v1.json` downloaded from Nextcloud. Preview readings before saving. Choose whether to keep timestamp conflicts alongside existing readings; import never overwrites a reading. Importing the sync file does not require a connection and skips known reading IDs and deletion records.
- The MelStudio adapter reads the measurement sheet, recognizes the Russian headers, parses the separate local date/time cells, and keeps comments and tags. If the file doesn't record an arm, the field stays unset. Other MelStudio fields (such as weight, medication, or derived statistics) are outside this log's schema. Import interprets timestamps without a timezone in the phone's current timezone.
- The supplied sample's report says **185 readings**, but its measurement sheet contains **33 populated records**. Both the import preview and the optional test flag the mismatch. The workbook is not bundled, modified, or auto-imported.
- CSV contains `timestamp,systolic,diastolic,pulse,arm,tags,note`. Exported timestamps are ISO 8601 UTC and tags are JSON arrays inside CSV cells. Data is saved to a user-selected location on Android. Keep exports private; they contain health data.

## Language and Nextcloud sync

- Change between **English** and **Русский** in **Data & settings → Language**. The first launch follows the phone's language when Russian is set.
- On Android, install **Nextcloud Files** and sign in to your HTTPS Nextcloud account there. In Pressure Log, open **Data & settings → Nextcloud sync → Connect with Nextcloud Files**, choose the account, and approve access. The [Nextcloud Android SSO library](https://github.com/nextcloud/Android-SingleSignOn) sends WebDAV requests through Nextcloud Files; you don't enter a password in Pressure Log. The SSO grant is encrypted with Android Keystore. Disconnecting removes that saved grant from Pressure Log without deleting local readings or the server file.
- Automatic sync runs on launch, on return to the foreground, after changes, and periodically while the app is visible. It does not run in the background when the app is closed. **Sync now** triggers it manually. Both devices must use the same Nextcloud account and server. Targets and language are device-local. Sync keeps deletions and uses version checks on the shared file, `pressure-log-sync-v1.json`; edits to the same reading on two devices resolve to the newest recorded edit. Keep a separate CSV backup.
- If upgrading from the direct WebDAV build, connect once using Nextcloud Files. The old saved password is removed; local readings and the remote sync file are left in place. Choose the same Nextcloud account to continue syncing that file. Keep Nextcloud Files installed and signed in.
