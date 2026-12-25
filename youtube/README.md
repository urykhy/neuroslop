# Daytube

Personal, sideloaded YouTube viewer for **ARM64 Android phones and tablets running Android 10 or later**. No Google account is required for local follows. The app uses Svelte for browsing, Media3 for playback, Chaquopy to run yt-dlp, and a Deno executable shipped in the APK.

## Build and install

On a Linux x86-64 host, install [Go Task](https://taskfile.dev/), JDK 17+, Node.js 22.12+ with npm, Python 3.13, `unzip`, and `dpkg-deb`. Then run:

```sh
task bootstrap
task build
task install
```

`task bootstrap` downloads Android command-line tools, platform 35, Build Tools 35.0.0, platform-tools (ADB), Gradle 8.11.1, and `patchelf` into `.dev/`. It needs internet access but no `sudo`. Review and accept any SDK license prompts. For CI, after reviewing the terms, use `task bootstrap -- --accept-android-licenses`. Rerunning skips tools that are already installed. The first build installs the web dependencies and downloads and verifies the pinned yt-dlp and ARM64 Deno artifacts.

In this workspace, run `.dev/task` in place of `task`. For an existing manual toolchain, set `ANDROID_HOME` and have Gradle and `patchelf` on your `PATH`; an explicitly set `ANDROID_HOME` takes precedence over `.dev/android-sdk`. If you want the browser tests on a fresh setup, install Chromium with `task browser:install` first.

```sh
.dev/task verify
```

You can also copy `app/build/outputs/apk/debug/app-debug.apk` to your device and open it to install it. All Daytube APKs use `.dev/android-user/debug.keystore`. Back up this key privately and restore it when moving workspaces. Gradle stops if it is missing rather than signing with a different key. Android requires the same key for in-place upgrades.

## First device check

1. In **Settings**, check that both yt-dlp and Deno show a version. Search **by text** for a public video while signed out and open it.
2. Set **Preferred quality** to 720p and open two different videos. yt-dlp diagnostics appear in the inline player area while the video opens (and stay there if opening fails). Try **Cancel opening video** and **Stop playback**. Tap **CC** in the top row to toggle subtitles. Choose another subtitle language in **Playback options**, then verify **CC** turns that language off and back on. Check that **CC** is disabled on videos without subtitles and that **Stop** stays at the right on a narrow screen. Try **Fullscreen** and press Back to exit. Press Home while playing to try picture-in-picture, or use **Back to list** to keep playback running while you browse.
3. Follow a channel and like a video. **Following** lists channels, **Latest** lists subscription updates, and **Likes** groups local likes by channel. Choose **Unlike** to remove a like without sending feedback to YouTube. Reopen the app and check that your choices are still saved.
4. Use **Check for yt-dlp updates**. A verified newer archive is staged and activated on the next cold start, with import fallback to the previous working archive or bundled version. Deno is updated only by installing a new APK.
5. If YouTube asks for sign-in, use **Settings → YouTube session → Connect YouTube session** or **Import cookies.txt**. Choose your own signed-in Netscape export (up to 2 MB). Daytube stores only valid YouTube-domain rows privately on the device. It preserves domain, host-only, path, expiry and secure attributes, and loads the rows in memory through yt-dlp for HTTPS requests. Imported cookies take precedence over WebView cookies for search, discovery, Up next, subscriptions and playback. Daytube automatically saves cookie changes from YouTube HTTPS responses during these requests, without polling or modifying the export. This cannot renew a revoked session. Use **Replace cookies.txt** with a fresh export if signed out or if you imported with an older build that discarded scope information. **Clear session** removes imported and WebView cookies, not your follows or the original file. Delete the original securely after import.


The host tests do not validate Android playback, picture-in-picture, codecs, or Google sign-in. These need to be tested on a device.

**Settings → Storage** reports the size of temporary app and Deno caches. It excludes your library, backups, installed runtimes, and APK. Daytube does not download videos to a disk cache.

Playback can reuse static, versioned YouTube player scripts for up to seven days (24 MiB total, 8 MiB per script). A different version, variant or locale uses a different entry. Only script bodies and expiry/integrity data are stored, not URLs, cookies, account responses or media. Android can evict the cache. **Settings → Storage → Clear player scripts** removes just these files. Compare two different videos using **Startup diagnostics** or `DaytubeResolve` in Logcat. `event=player_cache` reports `miss`, `stored`, `skipped` or `hit`; a hit avoids an HTTP request and reports decoded bytes, not compressed wire size.

With debug messages enabled, `deno_prepare`, `deno_run` and `deno_output` show input preparation, subprocess time including I/O, and output handling for the bundled runtime. Daytube caches only the original downloaded player scripts.

**Buffered** in the player shows how far ahead Media3 has buffered, with an approximate byte count when yt-dlp provides the stream bitrate. This is a temporary playback buffer, not an offline copy. A zero reading means there is no buffer ahead; the video can continue if data arrives in time.

Daytube uses balanced buffering automatically. Media3 targets 5 seconds before starting playback, 8 seconds before resuming after a stall, and 60 seconds of media ahead when possible. These are targets, not fixed delays. Media3’s size limits and the remaining video length can reduce the actual buffer.

**Back to list** leaves playback running. Tap the same video again to show the existing player at its current position. If the stream is no longer usable or you changed its quality, Daytube opens a new stream instead.

**Likes** starts with each channel collapsed. Tap a channel name to show or hide its videos. Each channel expands independently, and groups stay open when switching tabs. In Search, Latest, and Likes, **Scroll to player** appears when the inline player is offscreen. Tap it to return without reopening the video.

In **Following** and **Likes**, drag the six-dot grip directly on a channel to move it. Swipe elsewhere to scroll, or focus a grip and use the keyboard arrow keys. Each list saves its own order on drop, including in backup and sync. Unplaced channels appear after ordered channels. Choose **Default order** in Following or **Newest likes first** in Likes to reset that list. Videos within each channel always stay newest-liked first.

**Up next** appears below the inline player in Search, Latest, and Likes once playback starts. It shows up to 20 YouTube watch-page picks, never substitutes recent uploads or search results, and keeps YouTube’s order within **This channel** and **Other channels**. YouTube’s designated next video gets autoplay priority. The watch-page lookup respects IPv4 mode and uses your connected YouTube session when available, retrying publicly on failure or empty results. `adb logcat -s DaytubeRecommend` shows the request source and filter counts, not account details. A session request does not prove YouTube personalized the response. Video lists show durations and upload dates when available. When YouTube supplies a precise publication timestamp, Daytube displays the time in the device’s time zone. Date-only entries do not show a time.

**Subscription** labels recent uploads from your signed-in YouTube subscription feed. Daytube mixes up to five of these into Home and Up next, one after every three YouTube picks, with any remaining uploads at the end of their group. It skips duplicates, ignored channels and filtered Shorts, and excludes the current video from Up next. This feed is independent of Daytube’s Following list and does not affect autoplay.

Tap the refresh icon next to **Up next** to request both lists again without reopening the player. The refresh icon on the blank Search page updates the home feed separately. In `adb logcat -s DaytubeRecommend`, `watch_page_login` indicates whether YouTube reported `signed_in`, `signed_out` or no clear signal (`unknown`). Compare to the same video’s sidebar, not YouTube Home. Daytube groups the initial sidebar results by channel and does not reproduce the browser’s dynamically loaded suggestions.

**Settings → Playback → Autoplay next video** is off by default. When enabled, Daytube plays the designated next video at the end if eligible. Otherwise it falls back to YouTube’s same-channel picks, then other channels. **Skip Shorts** and the current autoplay history still apply.

Tap the **headphones** icon in the player header to disable the video track while audio continues. The icon shows a checkmark while Listen only is on. Minimizing Daytube in this mode keeps audio playing without automatically opening picture-in-picture. Turning video back on restores automatic picture-in-picture. The mode stays in effect until turned off or the player service restarts; combined audio/video streams may still download video data.

**Settings → Playback → Skip Shorts** is on by default and hides detected Shorts in Search, Latest, and Up next (including autoplay). Direct links and Likes still play. Daytube uses YouTube’s Shorts labels and recent channel Shorts, not a duration cutoff. Unclassified uploads stay visible.

With a blank **Search** field, Daytube shows YouTube’s recommendation feed when available. If YouTube does not provide that feed, **Explore YouTube** shows a public search instead. If both requests are unavailable, Daytube can show recent cached uploads from Following. In `adb logcat -s DaytubeRecommend`, `event=discover_result` reports the feed source, the Home page’s login signal (`home_login`), and the number of videos before filtering. The login signal refers to the Home request, never to the public search fallback.

Tap **Ignore** beside a channel in Search or Up next to hide it from recommendations and autoplay. Expand **Ignored channels** in Settings and tap **Restore** to reverse this. Explicit searches, follows, Latest, and Likes are unchanged. The ignore list is included in backups and Nextcloud sync.

While refreshing suggestions, Daytube can show cached signed-out Search suggestions (up to 24 hours old) or recent subscriptions. Up next caches lookups in memory for five minutes and resets them when the session changes, including when imported cookies are replaced. These caches are not part of backups or sync.

Search results display dates beside the channel name. Daytube labels dates estimated from YouTube’s relative ages (for example, “2 months ago”) as **Around …**. If it already has a verified date for that video, it shows that instead. Videos with no date metadata have no date label.

Daytube automatically prevents screen timeout while a visible video is playing, but not during background or paused playback. Subtitles start off for each new video. Use **CC** or **Playback options** to enable them for that video.

During fullscreen playback the top toolbar hides after five seconds without touch input. Touch the screen to bring it back. The toolbar stays visible while paused or buffering and in the inline player.

**Settings → Connection → Check public IP & location** makes an on-demand request to `https://ifconfig.co/json`. It displays the network’s public IP and approximate location, without using GPS or saving the result to your library.

**Settings → Connection → Use IPv4 for yt-dlp** applies yt-dlp’s `--force-ipv4` behavior and makes the bundled urllib connector resolve IPv4 addresses directly instead of filtering after a dual-stack lookup. Successful results are cached in memory by host and port for 60 seconds, up to 64 entries. Changes to the default Android network or its link properties invalidate previous answers. Failed lookups aren't cached. The option is off by default, stored only on this device and does not change Media3’s playback connection.

**Settings → Connection → Run network test** makes three sequential HTTPS requests to YouTube’s `generate_204` endpoint through one yt-dlp downloader with the same IPv4 setting, without importing your account cookies. It runs only when tapped. **View network report → Copy report** shares the individual timings. The fastest, median and slowest values cover successful empty 204 responses only, including the first request, through reading the response. Creating the downloader and waiting for the worker are excluded. This tests the transport, not video extraction or streaming throughput. Logcat shows the batch under `DaytubeResolve` with a `benchmark=` number.

`dns_hits` and `dns_misses` refer to Daytube’s IPv4 cache, which may already be warm from browsing. With an explicit proxy the connector may be resolving the proxy itself. Select **Compare IPv4 and automatic DNS after the test** to separately time system lookups for `www.youtube.com` using IPv4 only and then unrestricted address families. These optional DNS probes bypass Daytube’s cache, not the system cache, and do not open IPv6 connections or affect the three HTTPS samples.

## Nextcloud Files sync

1. Install the official **Nextcloud Files** Android app and sign in there.
2. In Daytube, go to **Settings → Library backup & sync → Connect Nextcloud Files**. Select the account and approve Daytube in Nextcloud Files. Daytube does not ask for a server URL or app password.
3. Use **Sync now** to check synchronization. The Nextcloud Files app performs the WebDAV requests for `Daytube.json` on the selected account. If it is offline, Daytube keeps saving to this device and retries while open or the next time it opens.
4. **Import backup** merges a Daytube JSON backup into the current library; **Export backup** saves a copy. Sync and backups include follows, ignored channels, likes, seen videos, resume positions, and playback preferences, not YouTube cookies or credentials.

In **Auto** stream mode Daytube saves progress locally each minute. These checkpoints do not trigger Nextcloud requests. Pausing or finishing playback schedules a sync when connected. **Sync now** also includes current progress. Up to 1,500 recent video IDs, positions in milliseconds and update timestamps are included in `Daytube.json`. The latest update wins, even after a rewind. Finishing a video saves zero. For a handoff, pause on one device, allow it to sync, then sync the other device before opening the video. Sync never seeks a running player. Autoplay and non-Auto stream modes still start at the beginning.

## Local checks

```sh
task verify        # Build, verify the APK signature, and run all local tests
task test          # Unit and browser tests without building an APK
task test:unit     # Java, Python and JavaScript tests
task test:browser  # Svelte browser smoke tests at phone and tablet widths
task clean:gradle  # Remove only the project .gradle/ cache
```

Run `task browser:install` once if Playwright and Chromium are missing. It installs them under `.dev/`. The browser tests start their own loopback server and use a mock Android bridge; no device is required.

## Startup timings

Enable **Settings → yt-dlp → Show yt-dlp debug messages while opening a video**, then open a new video. The inline timer covers opening, not subsequent Media3 buffering. Open **Settings → yt-dlp → Startup diagnostics** for the last ten debug attempts held in memory. Choose an attempt by time and request number, or **Refresh** for the latest snapshot. **Copy report** copies the selected attempt without video titles, links, or cookies.

Compare **Resolver total** against **Player to ready** and **Player to first frame**. Both player measurements start at handoff and overlap; don't add them together. **Request to playback** ends when Media3 reports playing. The timeline highlights gaps of at least one second between events, not necessarily time spent on the preceding operation. For example, a gap after a JavaScript message isn't an isolated measurement of JavaScript execution. Retry counts reflect yt-dlp retry notices.

```sh
.dev/task benchmark:startup                         # Three host-side samples using the default resolver
.dev/task benchmark:startup -- --deno /path/to/deno  # Supply a native Linux Deno if needed
.dev/task timings:android                           # Startup, resolver, and early Media3 load and buffer logs
```

The host benchmark measures the normal signed-out resolver for one public video, then independently times the HTTP response and a fresh FFmpeg open through the first decoded frame if FFmpeg is available. These are Linux observations, not Media3 or device performance; don't add the host phases together. It does not print the video stream URLs.

For Android timings, enable **Show yt-dlp debug messages while opening a video**, connect the device, and start a video that isn't already playing. Logcat reports worker queue time, resolution time, Media3 handoff to ready (including initial buffering), handoff to first rendered frame, and total time from the native playback request. Reattaching an already playing video does not start a new measurement.

Use the shared `request=` number to match `DaytubeResolve`, `DaytubeStartup`, and `DaytubeLoad` lines. `DaytubeLoad` records a bounded set of load starts, ends, cancellations, and errors during startup and early buffering, including completions that arrive after a stall. Separate video and audio sources are identified when used; a single source can carry both. An error may show an HTTP status or an I/O category, and repeated attempts for the same `load=` can be matched without logging stream URLs, headers, or exception messages.

For a failed resume, compare `player_open start_position_ms` with `load_error offset_bytes` and `length_bytes` (open means no fixed length). These are the requested playback time and media byte range, not necessarily proportional. On HTTP 403 before playback first becomes ready, Daytube retries once after 500 ms without seeking or running yt-dlp again. Pausing, stopping or switching videos cancels the pending retry. If that fails, use **Retry playback** manually or reopen the video to resolve a fresh stream. For the same item, `DaytubeStartup` continues after `player_error`: compare `player_retry`, `manual_retry` and `playback_started` positions. `manual_retry wait_ms` measures the time from the error until buffering resumes. Total startup time includes that wait.

`DaytubeResolve` includes sanitized yt-dlp stage messages, `setup_end`, `http_start` / `http_end` pairs, `extract_end`, `selection_end`, and `resolver_end`. `open_ms` measures the transport call until it returns or fails. This may include reading and decompressing a compressed response. Use the same `request=` number as the copied report. Logcat also includes more detailed Media3 load and buffer events.

For the first 32 requests, match `http_phases` and `http_read` by `http=`. Observed phases include TLS context setup, DNS, TCP attempts, HTTP proxy tunnel, TLS handshake, sending, waiting through response headers (not exact first byte), and body reads inside open. Timings aggregate redirects and attempts; `other_ms` includes unclassified work and instrumentation overhead. `reused=0/1` means zero of one observed HTTP requests started with an existing socket. `read_ms` measures subsequent urllib reads, which may be from memory, not wire time. A missing phase is not a measured zero. These diagnostics use a thread-local Python profiler during transport calls only and skip phase tracing if another profiler is active. Network routing outside the app, such as a VPN, is not separately visible.

`DaytubeBuffer` logs an opening snapshot, samples roughly every five seconds, and a final snapshot while waiting to play during startup or an early stall. The byte counts are deltas since the previous sample and measure network reads, not decoded or playable bytes. An `*_active` count shows open transfers, not requests still waiting for headers. `single_*` covers playback without a separate audio source. Use `DaytubeLoad` to place timeouts, retries, and new loads on the same timeline.

For a comparison, open **Settings → Playback → Stream mode**. **Auto** retains the usual format selection and resume position. **Single stream** requires a direct media format with both video and audio, not an HLS playlist; **Separate streams** requires a video-only format and a separate audio track. With a fixed quality, the comparison modes require that exact resolution rather than silently switching modes or qualities. Newly opened videos in those modes start at 0:00 without overwriting Auto’s resume position. Compare `DaytubeStartup`’s `playback_started` line (`stream_mode`, `height`, `time_to_play_ms`) and any early buffering events across runs.

**Separate: direct video** requires a direct HTTPS video-only stream; **Separate: HLS video** requires an HLS video-only stream. Both select separate direct HTTPS audio using the same rules. Pick the same fixed resolution in both modes and compare the `video_delivery` and `audio_delivery` fields in `playback_started`, plus any early buffering events. The returned encodes may still differ in bitrate or codec.
