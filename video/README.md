# Local Video Library

A passwordless video browser for a trusted LAN. CherryPy serves the Svelte frontend, the catalog API, and original video files. One SQLite database stores the catalog, its FTS5 search index, favorites, shared playback state, and cached media information and subtitles. No external metadata service or separate database is required.

## Build and test

Use [Task v3](https://taskfile.dev/installation/) from the repository root. Run `task` to list the commands, or use `.dev/task` if the workspace supplies a local binary. The main development command is **`task check`**.

| Command | What it runs |
| --- | --- |
| `task check` | Build the frontend, install locked Python dependencies, run server and Android tests, build the debug APK and verify its signing certificate |
| `task build` | Build the server frontend and Android APK without running tests |
| `task test` | Run server and Android tests without packaging the APK |
| `task test:all` | Run `task test` plus Chromium and Firefox smoke tests with conversion enabled |
| `task build:docker` | Build the Docker image; override the tag with `IMAGE=name:tag` |
| `task install:android` | Build, verify and install the APK using adb |

Task honors `ANDROID_HOME`, `GRADLE_USER_HOME` and `UV_PROJECT_ENVIRONMENT`. It also recognizes workspace tools in `.dev/android-sdk` and `.dev/gradle`, and uses `.dev/venv` if available when `.venv/bin/python` is missing or broken.

## Run on Debian 13

For a server-only installation, use `task build:server`; no Android SDK is needed. Install `uv`, Node 24 LTS (or Node 22.12+ on the 22.x line) and npm for the build.

```sh
sudo apt install python3 ffmpeg ca-certificates
# Install python3-venv too if you use Debian's python3 -m venv to create the environment.

task build:server

cp config.example.yaml config.yaml
# Edit media_roots, data_dir and host in config.yaml before starting.
task serve
```

If `.venv` came from a different machine and its Python symlink is broken, repair its interpreter link or move the broken environment aside, then run `task build:server` again. Node and npm are not needed to serve the built frontend.

Open <http://127.0.0.1:8080> for a local test. For LAN access, set `host` to the Debian server's LAN IP, and open `http://<server-lan-ip>:8080` from another device. If using a DNS or mDNS name, list it in `allowed_hosts`. As there are no accounts, anyone who can connect can watch, change favorites/resume state, and start enabled jobs. Use a firewall to restrict the port to your trusted subnet; don't port-forward it or expose it to the internet. Run CherryPy as a non-root user with read-only access to media and write access to `data_dir`. A read-only media mount also prevents filesystem-level access-time updates.

## Run with Docker

From the repository root, build the image and set up writable directories for YAML and catalog state:

```sh
task build:docker
mkdir -p docker-config docker-data
cp -n config.docker.yaml docker-config/config.yaml

docker run -d --name local-video-library --restart unless-stopped \
  --user "$(id -u):$(id -g)" \
  -p 127.0.0.1:8080:8080 \
  --mount "type=bind,src=/srv/media,dst=/media,readonly" \
  --mount "type=bind,src=$PWD/docker-config,dst=/config" \
  --mount "type=bind,src=$PWD/docker-data,dst=/data" \
  local-video-library
```

Run the setup as a non-root user with read access to the media; replace `/srv/media` with your host media directory. Use paths inside the container in `docker-config/config.yaml`. Open <http://127.0.0.1:8080> and click **Scan library**. For LAN access, replace `127.0.0.1` in `-p` with your host's LAN IP; keep `host: 0.0.0.0` inside the container. Restrict access to your trusted LAN. Configure `allowed_hosts` if connecting by hostname. The image includes FFmpeg and defaults to software encoding if you enable conversion; it does not configure GPU access. Rebuilding the image does not replace your mounted configuration or database.

## Catalog and playback

- **Scan library** walks the configured roots only on request and uses `ffprobe` to read video quality, codecs, and duration. Out-of-root symlinks are skipped; symlink and hard-link aliases within the roots are indexed as one file. Byte-identical copies with different filesystem identities are not deduplicated. A temporarily unavailable root does not erase its catalog entries. Run a scan after upgrading to fill in runtime and allocated disk size for existing videos.
- Beside the video count, the header shows the disk space and combined runtime of the currently listed results. Runtimes of a day or more are shown as days and hours, for example `2d 3h`. These totals follow the current search and view; they count the listed version of each row, not hidden alternate versions or time already watched. Unknown durations are omitted from the runtime total and identified in the header.
- Search uses SQLite FTS5 full-text matching on filenames, all `/`-separated path components (including aliases), and catalog metadata. Quality searches accept terms such as `1080p`, `1920x1080`, `hevc`, and `x265`; combine them with folder terms, for example `TV/Science Fiction 1080p`. The catalog shows the source directory in small gray text below each title. The playback pane displays the selected file's path relative to its media root.
- Prefix a term with `-` to exclude matches. For example, `1080p -dubbed -trailers` hides results matching either excluded term, and `-trailers` works on its own. This matches the same fields and prefixes as ordinary search; `-transcoding` still limits results to likely direct play.
- For generic filenames such as `Part 1.avi` or `VTS_01_0.VOB`, scans look for a meaningful enclosing folder below the media root, skipping DVD, season, and other recognized structural names. `title_overrides` in YAML maps parsed titles, stems, or basenames to exact display titles. The scanner automatically decodes strongly marked Russian transliteration (for example, `Istorija rycarja` → `История рыцаря`) and leaves ambiguous Latin titles alone. Concatenated Cyrillic titles such as `ИмПокоряетсяНебо` display as `Им покоряется небо`. A named Cyrillic folder also supplies the title for number-only episodes like `ЭскадронГусарЛетучих/01.avi`. A numbered filename can use a matching folder title, as in `Ocean Life/Ocean.Life.03.mkv` or `НеудобныйЧеловек/Neudobnyi.chelovek.1.avi`. Without a matching folder title, siblings that share a title and include both parts 1 and 2 establish a sequence. Number-only files can establish the same sequence inside a named subfolder. Use an override for ambiguous titles or exact spelling and capitalization. If upgrading an older YAML file, remove the `russian_translit` list and move any names that still need a correction to `title_overrides`. Restart and rescan after changing these settings.
- Filenames with explicit `Part I`, `Episode1`, or `часть 1` markers are ordered by number. Film installments such as *Back to the Future* and *Star Wars* stay together across release years, and the *Lord of the Rings* trilogy is ordered by subtitle. Numbered `Лекция` files use their folder as the series name. Groups with fewer than four entries still play in order.
- Multiple VOB files in the same `VIDEO_TS` directory use the enclosing film title and queue `VIDEO_TS.VOB` first, then `VTS` files by title set and segment number. This is file playback order, not DVD menu or title navigation.
- The playback pane shows source video quality, duration when known, each audio track’s codec and language, and playback compatibility on one line.
- To keep a query, click **+** (Save search) to the right of the search field and give it a name. **Saved searches** are shared across browsers and stored under `saved_searches` in the active YAML configuration. Select a name to run its query in All videos, reuse a name to update it, or click **×** to remove it. To save from the UI, the CherryPy user needs permission to update the YAML file and its directory; otherwise, edit the YAML directly.
- **Playback** is an estimate from the container, codecs, and the current browser’s advertised support. Firefox marks a default AC-3 audio track as requiring transcoding even if it can display the video without sound. Search `transcoding` for files likely to need conversion, or use `-transcoding` to keep only direct-play candidates and hide uncertain **Check** results. You can combine either with other terms, for example `1080p -transcoding`.
- **Series** shows groups of at least four distinct playback entries. Shorter groups stay under **Movies** and still play in order, unless their exact series name is listed under `always_series` in YAML. Numbered episodes and parts sort numerically. If filenames are ambiguous or unnumbered, use `series_aliases` or `series_orders` in YAML to specify the group or sequence.
- Files with the same canonical series, season and episode (or identical episode span) appear as one catalog row with a **versions** badge. Among releases matching the current search and filters, the catalog prefers the furthest unfinished position, then the highest resolution. Auto-next first looks for the same resolution and video codec as the release just played; if there is no match, it uses the usual progress and resolution preference. If versions tie during auto-next, the current folder wins. You can still pick a release manually. Each release has its own Starred and Resume state; timestamps are not transferred between files. For different spellings of a series, add the names to `series_aliases`, restart, and click **Scan library**.
- Explicit spans such as `1x01-02` or `S01E01-E02` are single playback entries covering multiple episodes. Auto-next skips alternate versions and entries that overlap the completed span; after `S01E01–E02`, it goes to `S01E03`, if present. A standalone episode remains selectable manually.
- **Starred** and **Resume** are shared across browsers. Resume is newest first, and its **Progress** column shows where you left off (for example `12:34` or `1:02:03`). It saves the playback position and last-watched time, not a log of every session. Click or focus and open a relative date to see the exact local date and time. Finishing a video removes it from Resume but keeps the date in video details.
- Direct play serves original bytes and seeks with HTTP byte ranges. Browser support depends on the container, codecs, and browser build. Optional conversion is described below. WebM (VP8/VP9) is a good baseline for Opera on Linux. H.264 MP4 also works when the browser build and OS provide that decoder. Alternate embedded sound tracks can be selected only if exposed by the browser. Supported embedded text captions and sidecars such as `Movie.en.srt` are converted to WebVTT and cached internally; image-based subtitles are not converted. If the browser blocks autoplay, click **Play next**. If the next file is unsupported, playback stops with a reason.
- Under **External playback**, tap **Open in Android player** on Android. This requires a browser that supports Android intent links (such as Chrome) and an installed player that accepts network video URLs. If nothing opens, copy **Original video URL** and paste it into a player such as VLC via **Open Network Stream**. The device must be able to reach the library on the LAN. This plays the original file, not a converted stream, and does not use or update the library’s Resume or auto-next.
- Titles and years come from local filenames and configured overrides. No external metadata lookups are performed. The obsolete `enrichment` YAML block is ignored and can be removed.

## Android app

**Local Video Library** opens directly from the Android launcher. On first launch, enter the server’s LAN address (for example `http://192.168.1.50:8080`). The app remembers it; tap **Server** to change it. The catalog runs the same frontend as the website in the app’s built-in Android System WebView, so search, saved searches, Starred, and Resume look and work the same without opening Firefox or Chrome. The Debian server must serve the current frontend build, and the phone must be able to reach it over the trusted LAN.

Select a video and tap **Play video** or **Resume video**. Playback uses Android Media3 on Android 8.0 (API 26) and newer, not the WebView video player. Tap the video to show the controls. Tap **Fullscreen** to enlarge the player or tap the icon again to exit fullscreen. Android **Back** returns to the library with the last played video's details open, even after moving to another episode. Tap **Floating window** to keep playing in Android picture-in-picture while using other apps, on devices that support it. Tap the floating window to show play/pause and **Next episode**; closing the window stops playback and saves progress.

**Next episode** follows the server’s episode order and version preference even if `auto_next` is disabled. A manual skip saves your current position without marking the video finished. The app reports progress every ten seconds and on pause or exit. Playback pauses when the player is no longer visible.

With `transcoding.enabled: true`, Android uses the same H.264/AAC HLS service as the browser. Tap the video to show **Playback: Auto** in the top bar next to **Floating window**, including in fullscreen. Auto converts MPEG-4 Part 2 (`mpeg4`, including DivX/Xvid) immediately to avoid distorted pictures. Other files play directly first, with one conversion attempt on decoder failure or missing video. Tap the mode to force **Original** or **Transcode** at the current source time. If conversion is disabled, Android plays the original without showing the mode selector.

Android uses the default audio track and adjusts subtitles and Resume to the source timeline. When the original duration is known, the seek bar shows the full video length, even while the server is converting. Seeking outside the converted portion starts a new conversion at the selected time. The player shows `h264_nvenc` for NVIDIA encoding or `libx264` for software.

If the Android player cannot select a video track or fails to display a picture, it stops instead of continuing with sound only. For playback errors (for example, MPEG-4 video with AC-3 audio in an AVI that the device cannot decode), tap **Open in another player** and select a network player such as VLC. This plays the original stream without library Resume or auto-next. **Choose another version** is available when the library has alternate releases. The selected release uses its own saved position.

On Debian 13, use OpenJDK 21 (`openjdk-21-jdk-headless`) and [Google's Android command-line tools](https://developer.android.com/studio#command-tools). Install `platforms;android-36` and `build-tools;36.0.0` with `sdkmanager`; `platform-tools` provides `adb`. From the repository root:

```sh
export ANDROID_HOME="$HOME/Android/Sdk"  # adjust if installed elsewhere
task test:android install:android
```

Debug builds use `.dev/android-user/debug.keystore` in the project directory by default. Set `VIDEO_DEBUG_KEYSTORE` to the absolute path of an existing key to override it. Keep this file private and back it up. To update an existing installation, use the same keystore that signed it. `task verify:android` builds `android/app/build/outputs/apk/debug/app-debug.apk` and checks its signature against this key without installing it.

The APK build runs `task build:connection` to bundle the Svelte address form, server bar and retry screen. These work without the Debian server and run separately from its catalog. Use `task test:connection` to exercise them with a mock Android bridge. Rebuilding the APK does not update the server-hosted catalog.

To verify the setup, pause in the app and check **Resume** in the catalog or in a browser; then finish an episode and check that the next one opens when `auto_next` is enabled. You can still open videos from Firefox or Chrome with **External playback → Open in Library Companion**. After you confirm the server with **Connect and play**, the app remembers that address and loads its catalog the next time you open it. You can also tap **Open library** directly in the player. If Firefox won't open the app, go to **Settings → Open links in apps** and choose **Ask before opening** or **Always**. **Open in Android player** remains available for VLC or another installed player, without shared progress.

## Optional on-demand conversion

Enable `transcoding.enabled: true` in `config.yaml` and restart CherryPy. In a browser, open the video's **Playback conversion** panel. Pick a source audio track and an output format, and click **Play with conversion**. Normal browser playback still tries the original first. Conversion starts at the current or saved source position and never changes the original.

- **H.264 / AAC (HLS):** FFmpeg decodes the source on the CPU and uses `h264_nvenc` by default. On Debian with the NVIDIA driver already installed, `ffmpeg` and `libnvidia-encode1` are sufficient for NVENC; no CUDA Toolkit is required. The hardware encoder needs to work for the CherryPy user. If it cannot start, the app retries with `libx264`; you can also set `h264_encoder: software` explicitly. HLS requires a browser with H.264/AAC support.
- **VP8 / Opus (WebM):** Software fallback for clients that cannot decode H.264, such as some Opera builds. Output is capped at 720p (HLS at 1080p) and audio is stereo in both profiles.
- HLS can seek within already converted segments. **Jump to source time** starts a new conversion at any source position; use it for WebM seeking or to go beyond the current HLS buffer. **Restart with these settings** applies a different audio track or output format at the current source time. Resume and subtitle timestamps are kept relative to the original file.
- The server runs one conversion session at a time. Temporary segments live under `data_dir`, with a configurable cache limit and idle expiry. **Stop conversion** releases the session; leaving the video or closing the server also cleans it up. If the server is killed without cleanup, remove leftover `conversion-*` directories from `data_dir` while it is stopped.
- Android releases the conversion when the player is no longer visible (including when you close PiP). Tap **Resume video** to restart at the saved position. If the app is killed or the stop request fails, it can replace its own abandoned session on that server. If another client disappeared without releasing its session, wait for `transcoding.idle_seconds` (90 seconds by default) after its last request and retry.

## Verification

Run `task test` for both the server and Android suites, or select one:

```sh
task test:server     # Builds the frontend, then runs Python and HTTP tests
task test:android    # Android unit tests only
```

The HTTP tests generate a temporary media file with `ffmpeg`. The optional browser task builds the frontend and installs the pinned Playwright dependency and browsers before running smoke tests:

```bash
task test:browser                  # Chromium and Firefox
task test:browser -- chromium      # Chromium only
```

Downloaded browsers live in `tests/.browser-cache/`, not in the container's home directory or in Git. Keep the checkout on a bind mount or persistent workspace volume to reuse the browsers after a container rebuild. The install step skips cached browsers; rerun it after upgrading Playwright. A fresh checkout without that cache needs a download, and the container still needs the browsers' system libraries.

To check an installed Opera executable, run `BROWSER_MEDIA=webm BROWSER_EXECUTABLE=/path/to/opera task test:browser -- chromium`. To check binding to an alternate local interface, set `BROWSER_HOST` to its IPv4 address. Set `BROWSER_CONVERSION=1` to also test playback during conversion, audio selection, timestamp jumps, and stopping. For deployment verification, open the configured LAN URL on a second device and play a representative file.
