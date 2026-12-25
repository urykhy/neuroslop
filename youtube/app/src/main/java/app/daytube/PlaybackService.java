package app.daytube;

import android.app.PendingIntent;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import androidx.annotation.OptIn;
import androidx.media3.common.AudioAttributes;
import androidx.media3.common.C;
import androidx.media3.common.MediaItem;
import androidx.media3.common.MimeTypes;
import androidx.media3.common.Player;
import androidx.media3.common.util.UnstableApi;
import androidx.media3.datasource.DefaultHttpDataSource;
import androidx.media3.exoplayer.DefaultLoadControl;
import androidx.media3.exoplayer.ExoPlayer;
import androidx.media3.exoplayer.drm.DrmSessionManagerProvider;
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory;
import androidx.media3.exoplayer.source.MediaSource;
import androidx.media3.exoplayer.source.MergingMediaSource;
import androidx.media3.exoplayer.upstream.DefaultLoadErrorHandlingPolicy;
import androidx.media3.exoplayer.upstream.LoadErrorHandlingPolicy;
import androidx.media3.session.MediaSession;
import androidx.media3.session.MediaSessionService;

@OptIn(markerClass = UnstableApi.class)
public final class PlaybackService extends MediaSessionService {
    // Both the service and the activity observe playback on the main looper.
    private static String pendingRetryId;
    private final Handler retryHandler = new Handler(Looper.getMainLooper());
    private MediaSession session;
    private BufferProgress bufferProgress;
    private PlaybackPositions positions;
    private final Handler checkpoints = new Handler(Looper.getMainLooper());
    private final Runnable checkpoint = new Runnable() {
        @Override public void run() {
            Player player = session.getPlayer();
            if (!player.isPlaying() || player.getCurrentMediaItem() == null) return;
            // A periodic recovery checkpoint must not start a Nextcloud transfer.
            savePosition(player.getCurrentMediaItem(), player.getCurrentPosition(), false);
            checkpoints.postDelayed(this, 60_000);
        }
    };

    static boolean retryPending(MediaItem item) {
        return item != null && item.mediaId.equals(pendingRetryId);
    }

    private void cancelRetry() {
        retryHandler.removeCallbacksAndMessages(null);
        pendingRetryId = null;
    }

    @Override public void onCreate() {
        super.onCreate();
        positions = new PlaybackPositions(this);
        StartupTiming startup = new StartupTiming();
        bufferProgress = new BufferProgress(startup);
        // Keep a minute ahead when possible; rebuild a larger cushion after a stall.
        DefaultLoadControl balanced = new DefaultLoadControl.Builder()
                .setBufferDurationsMs(/* minBufferMs= */ 60_000, /* maxBufferMs= */ 60_000,
                        /* bufferForPlaybackMs= */ 5_000, /* bufferForPlaybackAfterRebufferMs= */ 8_000)
                .build();
        ExoPlayer player = new ExoPlayer.Builder(this)
                .setLoadControl(balanced)
                .setMediaSourceFactory(new StreamFactory(startup, bufferProgress))
                .setAudioAttributes(AudioAttributes.DEFAULT, true)
                .setWakeMode(C.WAKE_MODE_NETWORK)
                .setHandleAudioBecomingNoisy(true).build();
        player.addListener(startup);
        player.addListener(bufferProgress);
        player.addListener(new Player.Listener() {
            private final StartupRetry retry = new StartupRetry();
            private MediaItem playingItem;

            @Override public void onMediaItemTransition(MediaItem item, int reason) {
                cancelRetry();
                retry.clear();
                if (reason == Player.MEDIA_ITEM_TRANSITION_REASON_PLAYLIST_CHANGED
                        && item != null && item.mediaMetadata.extras != null) {
                    retry.opened();
                }
            }

            @Override public void onPlaybackStateChanged(int state) {
                if (state != Player.STATE_IDLE) cancelRetry();
                if (state == Player.STATE_READY || state == Player.STATE_ENDED) retry.clear();
                if (state == Player.STATE_ENDED && player.getCurrentMediaItem() != null) {
                    savePosition(player.getCurrentMediaItem(), 0);
                    playingItem = null;
                }
            }

            @Override public void onPlayWhenReadyChanged(boolean playWhenReady, int reason) {
                if (!playWhenReady && pendingRetryId != null) {
                    retry.clear();
                    cancelRetry();
                }
            }

            @Override public void onEvents(Player source, Player.Events events) {
                // onPlayerError precedes the transition to IDLE. Wait until it is complete.
                if (!events.contains(Player.EVENT_PLAYER_ERROR)) return;
                cancelRetry();
                var error = source.getPlayerError();
                if (error == null) return;
                var http = MediaLoadTracing.httpError(error);
                MediaItem item = source.getCurrentMediaItem();
                long delayMs = retry.nextDelayMs(http == null ? 0 : http.responseCode,
                        source.getPlaybackState() == Player.STATE_IDLE && source.getPlayWhenReady()
                                && item != null);
                if (delayMs == StartupRetry.NONE) {
                    startup.playerError(error, retry.attempts());
                    return;
                }
                pendingRetryId = item.mediaId;
                int attempt = retry.attempts();
                startup.retryScheduled(attempt, delayMs);
                retryHandler.postDelayed(() -> {
                    pendingRetryId = null;
                    if (source.getPlayerError() != error || !item.equals(source.getCurrentMediaItem())
                            || source.getPlaybackState() != Player.STATE_IDLE || !source.getPlayWhenReady()) return;
                    startup.retrying(attempt, source.getCurrentPosition());
                    // Same recovery as the manual button. Media3 retains the current position.
                    source.prepare();
                    source.play();
                }, delayMs);
            }

            @Override public void onPositionDiscontinuity(Player.PositionInfo oldPosition,
                    Player.PositionInfo newPosition, int reason) {
                if (reason == Player.DISCONTINUITY_REASON_REMOVE && playingItem != null && playingItem.equals(oldPosition.mediaItem)) {
                    savePosition(oldPosition.mediaItem, oldPosition.positionMs);
                    playingItem = null;
                } else if (reason == Player.DISCONTINUITY_REASON_SEEK && !player.isPlaying()
                        && player.getPlaybackState() == Player.STATE_READY && newPosition.mediaItem != null) {
                    savePosition(newPosition.mediaItem, newPosition.positionMs);
                }
            }
            @Override public void onIsPlayingChanged(boolean playing) {
                checkpoints.removeCallbacks(checkpoint);
                if (playing) {
                    playingItem = player.getCurrentMediaItem();
                    checkpoints.postDelayed(checkpoint, 60_000);
                } else {
                    if (playingItem != null && playingItem.equals(player.getCurrentMediaItem())
                            && player.getPlaybackState() != Player.STATE_ENDED) {
                        savePosition(playingItem, player.getCurrentPosition());
                    }
                    playingItem = null;
                }
            }
        });
        PendingIntent open = PendingIntent.getActivity(this, 0,
                new Intent(this, MainActivity.class).setAction(MainActivity.SHOW_PLAYER)
                        .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP),
                PendingIntent.FLAG_IMMUTABLE);
        session = new MediaSession.Builder(this, player).setSessionActivity(open).build();
    }

    private void savePosition(MediaItem item, long value) {
        savePosition(item, value, true);
    }

    private void savePosition(MediaItem item, long value, boolean requestSync) {
        Bundle details = item.mediaMetadata.extras;
        if (details != null && !"auto".equals(details.getString("requestedStreamMode", "auto"))) return;
        positions.save(item.mediaId, value, requestSync);
    }

    @Override public MediaSession onGetSession(MediaSession.ControllerInfo info) { return session; }

    @Override public void onDestroy() {
        cancelRetry();
        checkpoints.removeCallbacks(checkpoint);
        if (bufferProgress != null) bufferProgress.clear();
        if (session != null) {
            Player player = session.getPlayer();
            if (player.isPlaying() && player.getCurrentMediaItem() != null) {
                savePosition(player.getCurrentMediaItem(), player.getCurrentPosition());
            }
            player.release();
            session.release();
        }
        super.onDestroy();
    }

    private static final class StreamFactory implements MediaSource.Factory {
        private final DefaultMediaSourceFactory delegate = new DefaultMediaSourceFactory(httpFactory());
        private final StartupTiming startup;
        private final BufferProgress bufferProgress;
        private final Handler loadEvents = new Handler(Looper.getMainLooper());
        private DrmSessionManagerProvider drmProvider;
        private LoadErrorHandlingPolicy errorPolicy;

        StreamFactory(StartupTiming startup, BufferProgress bufferProgress) {
            this.startup = startup;
            this.bufferProgress = bufferProgress;
            setLoadErrorHandlingPolicy(new DefaultLoadErrorHandlingPolicy() {
                @Override public long getRetryDelayMsFor(LoadErrorInfo info) {
                    var http = MediaLoadTracing.httpError(info.exception);
                    if (http != null && http.responseCode == 403) return C.TIME_UNSET;
                    return super.getRetryDelayMsFor(info);
                }
            });
        }

        private static DefaultHttpDataSource.Factory httpFactory() {
            return new DefaultHttpDataSource.Factory().setAllowCrossProtocolRedirects(false)
                    .setUserAgent("Mozilla/5.0 (Android) Daytube/0.1");
        }

        private MediaSource create(MediaItem item, BufferProgress.Source counters) {
            if (counters == null) return delegate.createMediaSource(item);
            var tracedFactory = new DefaultMediaSourceFactory(httpFactory().setTransferListener(counters));
            if (drmProvider != null) tracedFactory.setDrmSessionManagerProvider(drmProvider);
            if (errorPolicy != null) tracedFactory.setLoadErrorHandlingPolicy(errorPolicy);
            return tracedFactory.createMediaSource(item);
        }

        @Override public MediaSource createMediaSource(MediaItem item) {
            Bundle data = item.requestMetadata.extras;
            MediaItem video = item.buildUpon()
                    .setUri(stream(data.getString("video")))
                    .setMimeType(data.getBoolean("videoHls") ? MimeTypes.APPLICATION_M3U8 : null).build();
            String audio = data.getString("audio");
            BufferProgress.Transfers counters = bufferProgress.prepare(item);
            MediaSource picture = create(video, counters == null ? null : audio == null ? counters.single : counters.video);
            MediaLoadTracing.attach(picture, item, loadEvents, startup, audio == null ? "single" : "video");
            if (audio == null) return picture;
            MediaItem sound = new MediaItem.Builder().setUri(stream(audio))
                    .setMimeType(data.getBoolean("audioHls") ? MimeTypes.APPLICATION_M3U8 : null).build();
            MediaSource soundSource = create(sound, counters == null ? null : counters.audio);
            MediaLoadTracing.attach(soundSource, item, loadEvents, startup, "audio");
            return new MergingMediaSource(picture, soundSource);
        }

        private Uri stream(String url) {
            Uri uri = Uri.parse(url);
            String host = uri.getHost();
            if (!"https".equals(uri.getScheme()) || host == null || !host.endsWith(".googlevideo.com")
                    || !host.equals(uri.getEncodedAuthority())) throw new IllegalArgumentException("Invalid stream URL");
            return uri;
        }

        @Override public int[] getSupportedTypes() { return delegate.getSupportedTypes(); }
        @Override public MediaSource.Factory setDrmSessionManagerProvider(DrmSessionManagerProvider provider) {
            delegate.setDrmSessionManagerProvider(provider);
            drmProvider = provider;
            return this;
        }
        @Override public MediaSource.Factory setLoadErrorHandlingPolicy(LoadErrorHandlingPolicy policy) {
            delegate.setLoadErrorHandlingPolicy(policy);
            errorPolicy = policy;
            return this;
        }
    }
}
