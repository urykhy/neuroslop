package org.localvideolib.companion;

import android.app.AlertDialog;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import androidx.activity.ComponentActivity;
import androidx.activity.OnBackPressedCallback;
import androidx.annotation.OptIn;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;
import androidx.core.view.WindowInsetsControllerCompat;
import androidx.media3.common.AudioAttributes;
import androidx.media3.common.C;
import androidx.media3.common.MediaItem;
import androidx.media3.common.MimeTypes;
import androidx.media3.common.PlaybackException;
import androidx.media3.common.Player;
import androidx.media3.common.util.UnstableApi;
import androidx.media3.exoplayer.ExoPlayer;
import androidx.media3.ui.PlayerView;

import org.json.JSONException;

import java.io.IOException;
import java.util.ArrayList;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

@OptIn(markerClass = UnstableApi.class)
public class PlayerActivity extends ComponentActivity {
    private static final long SAVE_INTERVAL_MS = 10_000;
    private static final long FIRST_FRAME_TIMEOUT_MS = 10_000;
    private final Handler main = new Handler(Looper.getMainLooper());
    // Keep progress posts ordered, and flush the old video before reading a new video.
    private final ExecutorService network = Executors.newSingleThreadExecutor();
    private final Runnable ticker = new Runnable() {
        @Override public void run() {
            if (player.isPlaying()) {
                checkpoint(false);
                main.postDelayed(this, SAVE_INTERVAL_MS);
            }
        }
    };
    private final Runnable firstFrameTimeout = this::checkFirstFrame;

    private ExoPlayer player;
    private PlayerView playerView;
    private LinearLayout layout;
    private LinearLayout header;
    private TextView title;
    private TextView status;
    private TextView saveStatus;
    private Button action;
    private Button alternatives;
    private Session session;
    private int loadVersion;
    private boolean foreground;
    private boolean destroyed;
    private boolean fullscreen;
    private boolean renderedVideo;
    private boolean playbackFailed;
    private final OnBackPressedCallback exitFullscreen = new OnBackPressedCallback(false) {
        @Override public void handleOnBackPressed() { setFullscreen(false); }
    };

    private record Session(PlaybackLink link, LibraryApi api, LibraryApi.Episode episode, PlaybackProgress progress) {}

    protected boolean openedByLibrary() { return false; }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        WindowCompat.setDecorFitsSystemWindows(getWindow(), false);
        buildView();
        getOnBackPressedDispatcher().addCallback(this, exitFullscreen);
        player = new ExoPlayer.Builder(this).build();
        player.setAudioAttributes(AudioAttributes.DEFAULT, true);
        player.setHandleAudioBecomingNoisy(true);
        playerView.setPlayer(player);
        player.addListener(new Player.Listener() {
            @Override public void onIsPlayingChanged(boolean isPlaying) {
                main.removeCallbacks(ticker);
                main.removeCallbacks(firstFrameTimeout);
                playerView.setKeepScreenOn(isPlaying);
                if (session == null) return;
                if (isPlaying) {
                    if (renderedVideo) startSaving();
                    else main.postDelayed(firstFrameTimeout, FIRST_FRAME_TIMEOUT_MS);
                } else if (player.getPlaybackState() != Player.STATE_ENDED) {
                    checkpoint(false);
                }
            }

            @Override public void onRenderedFirstFrame() {
                if (session == null || renderedVideo || playbackFailed) return;
                renderedVideo = true;
                main.removeCallbacks(firstFrameTimeout);
                if (player.isPlaying()) startSaving();
            }

            @Override public void onEvents(Player current, Player.Events events) {
                if (session == null || playbackFailed || current.getPlaybackState() != Player.STATE_READY
                        || !events.containsAny(Player.EVENT_TRACKS_CHANGED, Player.EVENT_PLAYBACK_STATE_CHANGED)) return;
                var tracks = current.getCurrentTracks();
                if (!tracks.isEmpty() && !tracks.isTypeSelected(C.TRACK_TYPE_VIDEO)) {
                    playbackError(getString(R.string.no_video_track));
                }
            }

            @Override public void onPlaybackStateChanged(int state) {
                if (state != Player.STATE_ENDED || session == null || playbackFailed) return;
                if (renderedVideo) checkpoint(true);
                else playbackError(getString(R.string.no_video_picture));
            }

            @Override public void onPositionDiscontinuity(Player.PositionInfo oldPosition,
                    Player.PositionInfo newPosition, int reason) {
                if (reason == Player.DISCONTINUITY_REASON_SEEK && !player.isPlaying()
                        && player.getPlaybackState() != Player.STATE_ENDED) checkpoint(false);
            }

            @Override public void onPlayerError(PlaybackException error) {
                playbackError(getString(R.string.playback_error, error.getErrorCodeName()));
            }
        });
        openIntent(getIntent());
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        openIntent(intent);
    }

    @Override protected void onStart() {
        super.onStart();
        foreground = true;
    }

    @Override protected void onStop() {
        foreground = false;
        player.pause();
        checkpoint(player.getPlaybackState() == Player.STATE_ENDED);
        super.onStop();
    }

    @Override protected void onDestroy() {
        destroyed = true;
        clearPlayer();
        playerView.setPlayer(null);
        player.release();
        network.shutdown(); // Allow a final queued progress save to finish.
        super.onDestroy();
    }

    private void openIntent(Intent intent) {
        loadVersion++;
        setFullscreen(false);
        clearPlayer();
        title.setText(R.string.app_name);
        saveStatus.setText("");
        hideAction();
        Uri uri = intent.getData();
        if (!Intent.ACTION_VIEW.equals(intent.getAction()) || uri == null) {
            status.setText(R.string.open_from_browser);
            return;
        }
        try {
            if (!"videolib".equals(uri.getScheme()) || !"play".equals(uri.getEncodedAuthority())) {
                throw new IllegalArgumentException();
            }
            PlaybackLink link = PlaybackLink.parse(uri.getQueryParameter("server"), uri.getQueryParameter("id"));
            if (openedByLibrary()) {
                load(link);
                return;
            }
            // A browsable link can come from any site. Don't contact a supplied server before confirmation.
            status.setText(getString(R.string.confirm_library, link.origin()));
            showAction(R.string.connect_and_play, () -> {
                RecentServer.remember(this, link.origin());
                load(link);
            });
        } catch (IllegalArgumentException ex) {
            status.setText(R.string.invalid_link);
        }
    }

    private void load(PlaybackLink link) {
        int version = ++loadVersion;
        clearPlayer();
        hideAction();
        saveStatus.setText("");
        status.setText(getString(R.string.loading_library, link.origin()));
        var api = new LibraryApi(link.origin());
        network.execute(() -> {
            try {
                LibraryApi.Episode episode = api.episode(link.id());
                main.post(() -> {
                    if (destroyed || version != loadVersion) return;
                    session = new Session(link, api, episode, new PlaybackProgress());
                    title.setText(episode.title());
                    status.setText("");
                    playerView.setVisibility(View.VISIBLE);
                    player.setMediaItem(mediaItem(link, episode), episode.startMillis());
                    player.setPlayWhenReady(foreground);
                    player.prepare();
                });
            } catch (IOException | JSONException ex) {
                main.post(() -> {
                    if (destroyed || version != loadVersion) return;
                    setFullscreen(false);
                    status.setText(getString(R.string.load_error, ex.getMessage()));
                    showAction(R.string.retry_video, () -> load(link));
                });
            }
        });
    }

    private static MediaItem mediaItem(PlaybackLink link, LibraryApi.Episode episode) {
        var subtitles = new ArrayList<MediaItem.SubtitleConfiguration>();
        for (var subtitle : episode.subtitles()) {
            subtitles.add(new MediaItem.SubtitleConfiguration.Builder(Uri.parse(subtitle.url()))
                    .setMimeType(MimeTypes.TEXT_VTT).setLanguage(subtitle.language()).setLabel(subtitle.label()).build());
        }
        return new MediaItem.Builder().setMediaId(link.id()).setUri(episode.streamUrl())
                .setSubtitleConfigurations(subtitles).build();
    }

    private void clearPlayer() {
        checkpoint(player.getPlaybackState() == Player.STATE_ENDED);
        session = null;
        main.removeCallbacks(ticker);
        main.removeCallbacks(firstFrameTimeout);
        renderedVideo = false;
        playbackFailed = false;
        alternatives.setVisibility(View.GONE);
        alternatives.setOnClickListener(null);
        player.stop();
        player.clearMediaItems();
        playerView.setKeepScreenOn(false);
        playerView.setVisibility(View.GONE);
    }

    private void startSaving() {
        if (session == null || playbackFailed) return;
        if (session.progress().completed()) {
            hideAction();
            saveStatus.setText("");
        }
        session.progress().playing();
        main.removeCallbacks(ticker);
        main.postDelayed(ticker, SAVE_INTERVAL_MS);
    }

    private void checkFirstFrame() {
        if (!renderedVideo && player.isPlaying()) playbackError(getString(R.string.no_video_picture));
    }

    private void playbackError(String message) {
        Session active = session;
        if (active == null || playbackFailed) return;
        playbackFailed = true;
        player.pause();
        setFullscreen(false);
        playerView.setVisibility(View.GONE);
        status.setText(message);
        showAction(R.string.retry_video, () -> load(active.link()));
        var releases = active.episode().alternatives();
        if (!releases.isEmpty()) {
            alternatives.setVisibility(View.VISIBLE);
            alternatives.setOnClickListener(view -> new AlertDialog.Builder(this)
                    .setTitle(R.string.choose_release)
                    .setItems(releases.stream().map(LibraryApi.Release::label).toArray(String[]::new), (dialog, index) ->
                        load(new PlaybackLink(active.link().origin(), releases.get(index).id())))
                    .setNegativeButton(android.R.string.cancel, null).show());
        }
    }

    private void checkpoint(boolean finished) {
        Session active = session;
        if (active == null) return;
        var checkpoint = active.progress().capture(player.getCurrentPosition(), finished);
        if (checkpoint != null) save(active, checkpoint);
    }

    private void save(Session active, PlaybackProgress.Checkpoint checkpoint) {
        network.execute(() -> {
            try {
                active.api().progress(active.link().id(), checkpoint);
                main.post(() -> {
                    PlaybackUpdates.notifySaved(active.link().origin());
                    if (destroyed || session != active || !active.progress().isLatest(checkpoint)) return;
                    saveStatus.setText("");
                    if (checkpoint.finished() && active.episode().nextId() != null) {
                        load(new PlaybackLink(active.link().origin(), active.episode().nextId()));
                    }
                });
            } catch (IOException | JSONException ex) {
                main.post(() -> {
                    if (destroyed || session != active || !active.progress().isLatest(checkpoint)) return;
                    active.progress().failed(checkpoint);
                    saveStatus.setText(checkpoint.finished() ? R.string.completion_error : R.string.position_error);
                    if (checkpoint.finished()) {
                        setFullscreen(false);
                        showAction(R.string.retry_completion, () -> {
                            hideAction();
                            save(active, checkpoint);
                        });
                    }
                });
            }
        });
    }

    private TextView addText(LinearLayout layout, int size) {
        TextView text = new TextView(this);
        text.setTextSize(size);
        layout.addView(text);
        return text;
    }

    private void buildView() {
        layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        int pad = Math.round(12 * getResources().getDisplayMetrics().density);
        ViewCompat.setOnApplyWindowInsetsListener(layout, (view, insets) -> {
            int types = WindowInsetsCompat.Type.displayCutout();
            if (!fullscreen) types |= WindowInsetsCompat.Type.systemBars();
            var edges = insets.getInsets(types);
            int gap = fullscreen ? 0 : pad;
            view.setPadding(gap + edges.left, gap + edges.top, gap + edges.right, gap + edges.bottom);
            return insets;
        });
        header = new LinearLayout(this);
        header.setOrientation(LinearLayout.VERTICAL);
        layout.addView(header);
        title = addText(header, 18);
        status = addText(header, 14);
        saveStatus = addText(header, 14);
        action = new Button(this);
        header.addView(action);
        alternatives = new Button(this);
        alternatives.setText(R.string.choose_release);
        header.addView(alternatives);
        if (!openedByLibrary()) {
            Button library = new Button(this);
            library.setText(R.string.open_library);
            library.setOnClickListener(view -> {
                // Open the app's catalog task, not a new catalog on the browser's back stack.
                startActivity(new Intent(this, LibraryActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK
                        | Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP));
                finish();
            });
            header.addView(library);
        }
        playerView = new PlayerView(this);
        playerView.setShowSubtitleButton(true);
        playerView.setShowNextButton(false);
        playerView.setShowPreviousButton(false);
        playerView.setFullscreenButtonClickListener(this::setFullscreen);
        layout.addView(playerView, new LinearLayout.LayoutParams(-1, 0, 1));
        setContentView(layout);
    }

    private void setFullscreen(boolean enabled) {
        if (fullscreen == enabled) return;
        fullscreen = enabled;
        exitFullscreen.setEnabled(enabled);
        header.setVisibility(enabled ? View.GONE : View.VISIBLE);
        layout.setBackgroundColor(enabled ? Color.BLACK : Color.TRANSPARENT);
        playerView.setFullscreenButtonState(enabled);
        var bars = WindowCompat.getInsetsController(getWindow(), layout);
        if (enabled) {
            bars.setSystemBarsBehavior(WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            bars.hide(WindowInsetsCompat.Type.systemBars());
        } else {
            bars.setSystemBarsBehavior(WindowInsetsControllerCompat.BEHAVIOR_DEFAULT);
            bars.show(WindowInsetsCompat.Type.systemBars());
        }
        ViewCompat.requestApplyInsets(layout);
    }

    private void showAction(int label, Runnable task) {
        action.setText(label);
        action.setOnClickListener(view -> task.run());
        action.setVisibility(View.VISIBLE);
    }

    private void hideAction() {
        action.setVisibility(View.GONE);
        action.setOnClickListener(null);
    }
}
