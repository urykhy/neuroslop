package app.daytube;

import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;
import androidx.annotation.OptIn;
import androidx.media3.common.MediaItem;
import androidx.media3.common.Player;
import androidx.media3.common.util.UnstableApi;
import androidx.media3.datasource.DataSource;
import androidx.media3.datasource.DataSpec;
import androidx.media3.datasource.TransferListener;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

/** Samples network bytes from Media3's HTTP sources while the player waits for data. */
@OptIn(markerClass = UnstableApi.class)
final class BufferProgress implements Player.Listener {
    private static final String TAG = "DaytubeBuffer";
    private static final long SAMPLE_MS = 5_000;
    private static final int MAX_SAMPLES = 60;

    static final class Transfers {
        final Source video = new Source();
        final Source audio = new Source();
        final Source single = new Source();
        private final long requestedMs;
        private final int requestId;
        private int samples;

        Transfers(int requestId, long requestedMs) {
            this.requestId = requestId;
            this.requestedMs = requestedMs;
        }

        boolean matches(MediaItem item) {
            long[] milestones = StartupTiming.milestones(item);
            return milestones != null && milestones[0] == requestedMs && StartupTiming.requestId(item) == requestId;
        }
    }

    static final class Source implements TransferListener {
        private final AtomicLong bytes = new AtomicLong();
        private final AtomicInteger active = new AtomicInteger();

        @Override public void onTransferInitializing(DataSource source, DataSpec spec, boolean network) {}

        @Override public void onTransferStart(DataSource source, DataSpec spec, boolean network) {
            if (network) active.incrementAndGet();
        }

        @Override public void onBytesTransferred(DataSource source, DataSpec spec, boolean network, int count) {
            if (network) bytes.addAndGet(count);
        }

        @Override public void onTransferEnd(DataSource source, DataSpec spec, boolean network) {
            if (network) active.decrementAndGet();
        }
    }

    private final StartupTiming startup;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable tick = this::sampleAgain;
    private volatile Transfers prepared;
    private Transfers sampling;
    private Player player;
    private long previousMs, previousVideo, previousAudio, previousSingle;

    BufferProgress(StartupTiming startup) { this.startup = startup; }

    Transfers prepare(MediaItem item) {
        long[] milestones = StartupTiming.milestones(item);
        Transfers transfers = milestones == null ? null : new Transfers(StartupTiming.requestId(item), milestones[0]);
        prepared = transfers;
        return transfers;
    }

    @Override public void onEvents(Player player, Player.Events events) {
        if (!events.containsAny(Player.EVENT_PLAYBACK_STATE_CHANGED, Player.EVENT_PLAY_WHEN_READY_CHANGED,
                Player.EVENT_MEDIA_ITEM_TRANSITION)) return;
        Transfers current = prepared;
        boolean matches = current != null && current.matches(player.getCurrentMediaItem());
        boolean buffering = player.getPlaybackState() == Player.STATE_BUFFERING && player.getPlayWhenReady();
        if (sampling != null && (!matches || sampling != current || !buffering)) {
            if (matches && sampling == current) report("end");
            clear();
        }
        if (sampling == null && matches && buffering && current.samples < MAX_SAMPLES
                && startup.canTraceLoad(current.requestId, current.requestedMs)) {
            this.player = player;
            sampling = current;
            previousMs = SystemClock.elapsedRealtime();
            previousVideo = current.video.bytes.get();
            previousAudio = current.audio.bytes.get();
            previousSingle = current.single.bytes.get();
            report("start");
            handler.postDelayed(tick, SAMPLE_MS);
        }
    }

    void clear() {
        handler.removeCallbacks(tick);
        sampling = null;
        player = null;
    }

    private void sampleAgain() {
        if (sampling == null || sampling != prepared || !sampling.matches(player.getCurrentMediaItem())) {
            clear();
            return;
        }
        report("sample");
        if (sampling.samples < MAX_SAMPLES) handler.postDelayed(tick, SAMPLE_MS);
    }

    private void report(String event) {
        if (sampling.samples >= MAX_SAMPLES) return;
        sampling.samples++;
        long now = SystemClock.elapsedRealtime();
        long video = sampling.video.bytes.get();
        long audio = sampling.audio.bytes.get();
        long single = sampling.single.bytes.get();
        Log.i(TAG, "request=" + sampling.requestId + " event=buffer_" + event
                + " elapsed_ms=" + (now - sampling.requestedMs) + " interval_ms=" + (now - previousMs)
                + " loading=" + player.isLoading() + " buffered_ms=" + player.getTotalBufferedDuration()
                + " video_bytes=" + (video - previousVideo) + " audio_bytes=" + (audio - previousAudio)
                + " single_bytes=" + (single - previousSingle) + " video_active=" + sampling.video.active.get()
                + " audio_active=" + sampling.audio.active.get() + " single_active=" + sampling.single.active.get());
        previousMs = now;
        previousVideo = video;
        previousAudio = audio;
        previousSingle = single;
    }
}
