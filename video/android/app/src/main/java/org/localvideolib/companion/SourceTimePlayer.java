package org.localvideolib.companion;

import androidx.annotation.OptIn;
import androidx.media3.common.C;
import androidx.media3.common.ForwardingPlayer;
import androidx.media3.common.Player;
import androidx.media3.common.Timeline;
import androidx.media3.common.util.UnstableApi;
import androidx.media3.exoplayer.source.ForwardingTimeline;

import java.util.function.LongConsumer;

/** Present source time to PlayerView without changing ExoPlayer's HLS clock or saved progress. */
@OptIn(markerClass = UnstableApi.class)
final class SourceTimePlayer extends ForwardingPlayer {
    private final LibraryApi.Conversion conversion;
    private final long duration;
    private final LongConsumer restart;

    SourceTimePlayer(Player player, LibraryApi.Conversion conversion, long duration, LongConsumer restart) {
        super(player);
        this.conversion = conversion;
        this.duration = duration;
        this.restart = restart;
    }

    @Override public Timeline getCurrentTimeline() {
        return new ForwardingTimeline(super.getCurrentTimeline()) {
            @Override public Window getWindow(int index, Window window, long projectionUs) {
                super.getWindow(index, window, projectionUs);
                window.durationUs = duration * 1000;
                return window;
            }
        };
    }

    @Override public long getDuration() { return duration; }
    @Override public long getContentDuration() { return duration; }
    @Override public long getCurrentPosition() { return getContentPosition(); }
    @Override public long getBufferedPosition() { return getContentBufferedPosition(); }

    @Override public long getContentPosition() {
        return Math.min(duration, conversion.sourcePosition(super.getContentPosition()));
    }

    @Override public long getContentBufferedPosition() {
        return Math.min(duration, conversion.sourcePosition(super.getContentBufferedPosition()));
    }

    @Override public void seekTo(long positionMs) {
        if (positionMs == C.TIME_UNSET) {
            super.seekToDefaultPosition();
            return;
        }
        long target = Math.max(0, Math.min(positionMs, duration));
        long relative = conversion.playlistPosition(target, super.getContentDuration());
        if (relative >= 0) super.seekTo(relative);
        else restart.accept(Math.min(target, Math.max(0, duration - 1000)));
    }

    @Override public void seekTo(int mediaItemIndex, long positionMs) {
        if (mediaItemIndex == getCurrentMediaItemIndex()) seekTo(positionMs);
        else super.seekTo(mediaItemIndex, positionMs);
    }

    @Override public void seekBack() { seekTo(getContentPosition() - getSeekBackIncrement()); }
    @Override public void seekForward() { seekTo(getContentPosition() + getSeekForwardIncrement()); }
}
