# Чеклист — receipt spending for Debian and Android

Single-user Russian receipt journal for a **trusted LAN**. The server has no authentication. Do not expose it to the internet or an untrusted Wi-Fi network. Android accepts a manually entered server URL, including HTTP for an isolated home LAN.

## Run on Debian 13

Required tools: Python 3.12+, `uv`, Tesseract with `rus` and `eng`, and Node/npm on the machine that builds the UI. On a clean Debian host, the OCR packages are `tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng`. SQLite is used through Python with FTS5; neither the `sqlite3` CLI nor `python3-venv` is required. Pillow and ZXing are Python dependencies in `uv.lock`, not APT dependencies on Debian amd64.

### Developer shortcuts

Use the Go Task binary in the project directory (`./task`) or `task` from `PATH`:

```sh
./task build:ui                 # install locked npm dependencies if needed; build dist/
./task run                      # build the UI and start the Debian server
./task run -- --host 192.168.1.10   # use your Debian machine's LAN address
./task test                     # Python and frontend unit tests
./task build:android            # build the UI and APK after the SDK setup below
./task install:android          # install or update the built APK via adb
```

Open `http://127.0.0.1:8080`. To connect a phone, start the server with `--host <Debian LAN IP>`, or bind to `0.0.0.0` and restrict port 8080 to your LAN with the host firewall. Enter the absolute base URL in Android settings. The default database and originals are in `data/`; pass `--data /path/to/ledger` to relocate them. Stop the server before copying the whole data directory for a manual backup.

## Build Android

The Android project packages the **same built Svelte interface**, instead of making the phone load the server's web page. Its WebView has a local origin with an Android networking bridge, IndexedDB holds synced receipt data, and WorkManager persists and retries camera uploads. API mutations require the server; browsing, charts, and local search don't. Android 8.0+ (API 26) with a current WebView is the build target for compatibility; the oldest supported device still needs testing.

The supplied ZIP has already been unpacked under `.dev/android-sdk/cmdline-tools/latest/` in this workspace. On a fresh checkout, put the ZIP contents in that layout before running the following. Build prerequisites: JDK 17 or 21, Gradle **8.11.1**, Android API 35 and Build Tools 35.0.0. Keep the Gradle distribution under `.dev/` if downloading it locally.

```sh
export ANDROID_HOME="$PWD/.dev/android-sdk"
export ANDROID_USER_HOME="$PWD/.dev/android-user"
export GRADLE_USER_HOME="$PWD/.dev/gradle"
SDKMANAGER="$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager"
"$SDKMANAGER" --sdk_root="$ANDROID_HOME" --licenses    # review and accept interactively
"$SDKMANAGER" --sdk_root="$ANDROID_HOME" 'platform-tools' 'platforms;android-35' 'build-tools;35.0.0'
task build:android
task install:android
```

If Gradle is not on `PATH`, download `gradle-8.11.1-bin.zip` from the [official distributions](https://services.gradle.org/distributions/) into `.dev/`, verify it against the published SHA-256, and extract it there. The SDK tools ZIP only provides the installer; it does not supply the platform or build-tools.

Enable USB debugging before installing. If more than one device or emulator is connected, use `ANDROID_SERIAL=<serial> ./task install:android`. The install task uses the existing APK; run `./task build:android` first if you changed the source.

## Behavior and limits

- The web and Android UI share a **RU / EN** selector. English is the default regardless of browser or device language; an explicit choice is saved locally. Dates and amounts follow the selected locale, but the currency stays RUB, and OCR, Russian search, and receipt data are unchanged.
- When adding UI text, use the English message in code and add its Russian translation to `ui/i18n.js`. Keep receipt data and category IDs unchanged.

- Only reviewed receipts count in charts. OCR reads structured price tables, wrapped item blocks with `price × quantity`, and layouts that print `quantity × price` on the left with line amounts at the far right. These rules use the printed layout rather than the merchant name. The split-column reader marks conflicting digits for review and only accepts a one-digit correction when repeated amount reads agree with both the printed item count and receipt total. Product names can still contain OCR typos. The fiscal QR is decoded locally when readable. There is no fiscal service lookup. Returns and multi-photo receipts are not implemented.
- In **Prices**, filter by name and sort by most recent, name A–Z, or name Z–A. The filter and sort order stay in effect after a rename or merge.
- Online, press **Rename** on a product row. Enter submits a rename. To merge duplicates, check several products with the same selling unit, press **Merge duplicates**, choose a checked name or type a new one, then confirm. Selections persist across searches. Changes apply to reviewed receipts across all stores without deleting purchases or changing categories, quantities, paid prices, or totals. Drafts are untouched.
- When merging different pack sizes, **Keep original sizes** applies a common name but keeps separate price histories. To correct wrongly recorded sizes, choose one of the selected sizes instead. This rewrites the pack size on all selected purchases and changes calculated prices per kg or litre.
- If item blocks do not balance and the split-column reader finds no items, OCR retries with the two sides of the paper straightened independently. It uses the retry only when the rows add up to a total supported by the receipt, never just their sum. Faint dates get a separate high-contrast footer pass. These retries can take longer and do not change previously stored receipts.
- Product comparisons use the same name, selling unit, and package size. New OCR drafts put recognized measurements such as `250мл` and `450г` in the package-size field, not in the title or purchased quantity. On curved receipts, an unrecognized Russian word is corrected only if another OCR pass read a close dictionary match in the same position. Review can correct the title and size. Weighed goods already priced per kg are not converted a second time. Unclear sizes and multipacks may need manual entry.
- After you approve an OCR correction, the local server remembers the original OCR text and the approved name and category for that shop. New drafts show suggestions in both interfaces; click **Применить** to use one. Matching tolerates differences in spacing, punctuation and similar Cyrillic/Latin letters, but checks printed numbers and units. A package size embedded in an older OCR title can match the same size in a new draft’s separate field. Conflicting prior reviews suppress suggestions, and deleting a receipt removes its examples. This never changes quantity, price, or total and does not learn from old approved receipts that lack OCR item provenance.
- The phone can discard photos before upload starts. Once a transfer may have reached the server, retries use the same ID until it receives a definitive response. The full photo is removed from the phone after acknowledgement. Deleting a server receipt online also deletes its original; no automatic deletion is configured. Original photos are viewed online.
- Android's cached receipt list and charts are read-only offline. Offline search matches prefixes and tolerates a single typo in longer words. Online search uses SQLite FTS5 and Russian word normalization. The web UI also falls back to its last cached list, but camera queuing and background upload are Android features.

## Tests

```sh
task test
task browser:setup  # once
task test:browser   # mocked receipt data; no running server required
```

Manual smoke test: go offline, take a photo, and check the queue. Reconnect and verify only one receipt appears. Review it online, enter the correct total and items, then disconnect again and verify the receipt appears in offline search and charts. The supplied Перекрёсток example has 14 items and a total of 2,831.84 ₽; the 30 ₽ discount is already reflected in the line totals.

For the optional OCR smoke test, start a disposable server with `task run -- --data /path/to/empty-directory --port 18765` and upload the sample first. Run `TEST_URL=http://127.0.0.1:18765 task test:ocr-browser`. **This edits and approves the receipt.** It writes desktop and phone-width screenshots into `.dev/`.
