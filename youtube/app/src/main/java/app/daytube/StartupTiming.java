package app.daytube;

import android.os.Bundle;
import android.os.SystemClock;
import android.util.Log;
import androidx.media3.common.MediaItem;
import androidx.media3.common.PlaybackException;
import androidx.media3.common.Player;

/** Record only wall-clock startup milestones, without video IDs, URLs, or account details. */
final class StartupTiming implements Player.Listener {
    private static final String TAG = "DaytubeStartup";
    private static final String KEY = "startupTiming";
    private static final String REQUEST_KEY = "startupRequest";
    private static final long EARLY_BUFFERING_WINDOW_MS = 15_000;
    private long[] timing;
    private StartupReport startup;
    private long readyMs = -1;
    private long frameMs = -1;
    private long playingMs = -1;
    private long bufferingMs = -1;
    private int requestId;
    private String streamMode;
    private String videoDelivery;
    private String audioDelivery;
    private int height;
    private long startPositionMs;
    private long failedAtMs = -1;

    static void attach(Bundle details, int requestId, long requestedMs, long resolveStartMs, long resolvedMs) {
        details.putLongArray(KEY, new long[] {requestedMs, resolveStartMs, resolvedMs, SystemClock.elapsedRealtime()});
        details.putInt(REQUEST_KEY, requestId);
    }

    static long[] milestones(MediaItem item) {
        Bundle extras = item == null ? null : item.mediaMetadata.extras;
        return extras == null ? null : extras.getLongArray(KEY);
    }

    static int requestId(MediaItem item) {
        Bundle extras = item.mediaMetadata.extras;
        return extras == null ? 0 : extras.getInt(REQUEST_KEY);
    }

    boolean canTraceLoad(int id, long requestedMs) {
        if (timing == null || requestId != id || timing[0] != requestedMs) return false;
        long start = Math.max(frameMs, playingMs);
        return start < 0 || SystemClock.elapsedRealtime() - start <= EARLY_BUFFERING_WINDOW_MS || bufferingMs >= 0;
    }

    @Override public void onMediaItemTransition(MediaItem item, int reason) {
        timing = milestones(item);
        requestId = item == null ? 0 : requestId(item);
        startup = timing == null ? null : StartupReport.find(requestId, timing[0]);
        if (timing != null) {
            Bundle extras = item.mediaMetadata.extras;
            streamMode = extras.getString("streamMode", "unknown");
            videoDelivery = extras.getString("videoDelivery", "unknown");
            audioDelivery = extras.getString("audioDelivery", "unknown");
            height = extras.getInt("height");
            startPositionMs = extras.getLong("startPositionMs");
            Log.i(TAG, "request=" + requestId + " event=player_open stream_mode=" + streamMode
                    + " height=" + height + " start_position_ms=" + startPositionMs);
            if (startup != null) startup.event(SystemClock.elapsedRealtime() - timing[0],
                    height + "p · " + streamMode + " · video: " + videoDelivery + " · audio: " + audioDelivery
                            + " · Start position: " + startPositionMs + " ms");
        }
        readyMs = frameMs = playingMs = bufferingMs = failedAtMs = -1;
    }

    @Override public void onEvents(Player player, Player.Events events) {
        if (timing == null) return;
        if (events.contains(Player.EVENT_IS_PLAYING_CHANGED) && player.isPlaying() && playingMs < 0) {
            playbackStarted(player.getCurrentPosition());
        }
        if (!events.contains(Player.EVENT_PLAYBACK_STATE_CHANGED)) return;
        long now = SystemClock.elapsedRealtime();
        switch (player.getPlaybackState()) {
            case Player.STATE_READY -> {
                if (readyMs < 0) {
                    readyMs = now;
                    if (startup != null) startup.mark("ready", now - timing[3]);
                    report();
                }
                if (bufferingMs >= 0) {
                    Log.i(TAG, "request=" + requestId + " event=early_buffering_end duration_ms=" + (now - bufferingMs)
                            + " buffered_ms=" + player.getTotalBufferedDuration());
                    bufferingMs = -1;
                }
            }
            case Player.STATE_BUFFERING -> {
                if (failedAtMs >= 0) {
                    long waitMs = now - failedAtMs;
                    failedAtMs = -1;
                    Log.i(TAG, "request=" + requestId + " event=manual_retry wait_ms=" + waitMs
                            + " position_ms=" + player.getCurrentPosition() + " elapsed_ms=" + (now - timing[0]));
                    if (startup != null) {
                        startup.event(now - timing[0], "Manual retry after " + waitMs + " ms");
                        startup.status("Retrying playback");
                    }
                }
                long start = frameMs >= 0 ? frameMs : playingMs;
                if (start >= 0 && now - start <= EARLY_BUFFERING_WINDOW_MS && player.getPlayWhenReady()) {
                    bufferingMs = now;
                    Log.i(TAG, "request=" + requestId + " event=early_buffering_start"
                            + (frameMs >= 0 ? " after_first_frame_ms=" : " after_playing_ms=") + (now - start)
                            + " position_ms=" + player.getCurrentPosition()
                            + " buffered_ms=" + player.getTotalBufferedDuration());
                }
            }
            default -> bufferingMs = -1;
        }
    }

    private void playbackStarted(long positionMs) {
        playingMs = SystemClock.elapsedRealtime();
        if (startup != null) {
            startup.mark("play", playingMs - timing[0]);
            startup.event(playingMs - timing[0], "Playback position: " + positionMs + " ms");
            startup.status("Playback started");
        }
        Log.i(TAG, "request=" + requestId + " event=playback_started stream_mode=" + streamMode + " height=" + height
                + " video_delivery=" + videoDelivery + " audio_delivery=" + audioDelivery
                + " start_position_ms=" + startPositionMs + " position_ms=" + positionMs
                + " time_to_play_ms=" + (playingMs - timing[0]));
    }

    @Override public void onRenderedFirstFrame() {
        if (timing != null && frameMs < 0) {
            frameMs = SystemClock.elapsedRealtime();
            if (startup != null) {
                startup.mark("frame", frameMs - timing[3]);
                startup.event(frameMs - timing[0], "First frame rendered");
            }
            report();
        }
    }

    void retryScheduled(int attempt, long delayMs) {
        if (timing == null) return;
        if (startup != null) startup.status("HTTP 403 · Retry " + attempt + " in " + delayMs + " ms");
        Log.i(TAG, "request=" + requestId + " event=player_retry_scheduled http_status=403 attempt=" + attempt
                + " delay_ms=" + delayMs + " elapsed_ms=" + (SystemClock.elapsedRealtime() - timing[0]));
    }

    void retrying(int attempt, long positionMs) {
        if (timing == null) return;
        if (startup != null) startup.status("Retry " + attempt + " at " + positionMs + " ms");
        Log.i(TAG, "request=" + requestId + " event=player_retry http_status=403 attempt=" + attempt + " position_ms=" + positionMs
                + " elapsed_ms=" + (SystemClock.elapsedRealtime() - timing[0]));
    }

    void playerError(PlaybackException error, int attempts) {
        if (timing != null && canTraceLoad(requestId, timing[0])) {
            var http = MediaLoadTracing.httpError(error);
            if (startup != null) startup.status("Player error: " + (http == null ? error.getErrorCodeName() : "HTTP " + http.responseCode));
            Log.i(TAG, "request=" + requestId + " outcome=player_error code=" + error.getErrorCodeName()
                    + " automatic_retries=" + attempts
                    + " resolve_ms=" + (timing[2] - timing[1])
                    + " elapsed_ms=" + (SystemClock.elapsedRealtime() - timing[0]));
            // A manual prepare reuses the same item, so there is no new media transition.
            if (readyMs < 0 && playingMs < 0) failedAtMs = SystemClock.elapsedRealtime();
            else timing = null;
        }
    }

    private void report() {
        if (readyMs < 0 || frameMs < 0) return;
        Log.i(TAG, "request=" + requestId + " event=startup_milestones queue_ms=" + (timing[1] - timing[0])
                + " resolve_ms=" + (timing[2] - timing[1])
                + " player_ready_ms=" + (readyMs - timing[3])
                + " first_frame_ms=" + (frameMs - timing[3])
                + " total_ms=" + (frameMs - timing[0]));
    }
}
