package org.localvideolib.companion;

import android.app.AlertDialog;
import android.app.PendingIntent;
import android.app.PictureInPictureParams;
import android.app.RemoteAction;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.Rect;
import android.graphics.drawable.Icon;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Rational;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.ImageButton;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import androidx.activity.ComponentActivity;
import androidx.activity.OnBackPressedCallback;
import androidx.annotation.OptIn;
import androidx.core.content.ContextCompat;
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
import androidx.media3.common.VideoSize;
import androidx.media3.common.util.UnstableApi;
import androidx.media3.exoplayer.ExoPlayer;
import androidx.media3.ui.PlayerView;

import org.json.JSONException;

import java.io.IOException;
import java.util.ArrayList;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

@OptIn(markerClass = UnstableApi.class)
public class PlayerActivity extends ComponentActivity {
    private static final long SAVE_INTERVAL_MS = 10_000;
    private static final long FIRST_FRAME_TIMEOUT_MS = 10_000;
    private static final int PIP_TOGGLE = 1;
    private static final int PIP_NEXT = 2;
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
    private ImageButton nextEpisode;
    private ImageButton skipFailed;
    private LinearLayout playerActions;
    private TextView pipNotice;
    private Session session;
    private PlaybackLink returnVideo;
    private int loadVersion;
    private boolean foreground;
    private boolean destroyed;
    private boolean fullscreen;
    private boolean pipAvailable;
    private boolean inPip;
    private boolean controlsVisible;
    private boolean renderedVideo;
    private boolean playbackFailed;
    private String pipAction;
    private final BroadcastReceiver pipControls = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) {
            if (!inPip || !pipAction.equals(intent.getAction())) return;
            switch (intent.getIntExtra("command", 0)) {
                case PIP_TOGGLE -> {
                    if (session != null && !playbackFailed) {
                        boolean ended = player.getPlaybackState() == Player.STATE_ENDED;
                        if (ended) player.seekToDefaultPosition();
                        player.setPlayWhenReady(ended || !player.getPlayWhenReady());
                    }
                }
                case PIP_NEXT -> openNext();
                default -> { }
            }
        }
    };
    private record Session(PlaybackLink link, LibraryApi api, LibraryApi.Episode episode, PlaybackProgress progress) {}

    protected boolean openedByLibrary() { return false; }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        WindowCompat.setDecorFitsSystemWindows(getWindow(), false);
        pipAvailable = getPackageManager().hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE);
        if (pipAvailable) {
            pipAction = getPackageName() + ".PIP." + UUID.randomUUID();
            ContextCompat.registerReceiver(this, pipControls, new IntentFilter(pipAction), ContextCompat.RECEIVER_NOT_EXPORTED);
        }
        buildView();
        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override public void handleOnBackPressed() { returnToCatalog(false); }
        });
        player = new ExoPlayer.Builder(this).build();
        player.setAudioAttributes(AudioAttributes.DEFAULT, true);
        player.setHandleAudioBecomingNoisy(true);
        playerView.setPlayer(player);
        player.addListener(new Player.Listener() {
            @Override public void onIsPlayingChanged(boolean isPlaying) {
                main.removeCallbacks(ticker);
                main.removeCallbacks(firstFrameTimeout);
                playerView.setKeepScreenOn(isPlaying && !inPip);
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
                updatePipActions();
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

            @Override public void onPlayWhenReadyChanged(boolean playWhenReady, int reason) { updatePipActions(); }

            @Override public void onVideoSizeChanged(VideoSize size) { updatePipActions(); }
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
        // Entering PiP pauses the activity without stopping it while the video is still visible.
        foreground = false;
        player.pause();
        checkpoint(player.getPlaybackState() == Player.STATE_ENDED);
        super.onStop();
    }

    @Override public void onPictureInPictureModeChanged(boolean isInPictureInPictureMode, Configuration config) {
        super.onPictureInPictureModeChanged(isInPictureInPictureMode, config);
        inPip = isInPictureInPictureMode;
        playerView.setUseController(!inPip);
        playerView.setKeepScreenOn(!inPip && player.isPlaying());
        updateChrome();
        if (!inPip && session != null && !playbackFailed) playerView.showController();
        updatePlayerActions();
    }

    @Override protected void onDestroy() {
        destroyed = true;
        if (pipAvailable) unregisterReceiver(pipControls);
        clearPlayer();
        playerView.setPlayer(null);
        player.release();
        network.shutdown(); // Allow a final queued progress save to finish.
        super.onDestroy();
    }

    private void openIntent(Intent intent) {
        loadVersion++;
        returnVideo = null;
        setResult(RESULT_CANCELED);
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
                    returnVideo = link;
                    if (openedByLibrary()) setResult(RESULT_OK, withVideo(new Intent()));
                    title.setText(episode.title());
                    status.setText("");
                    playerView.setVisibility(View.VISIBLE);
                    player.setMediaItem(mediaItem(link, episode), episode.startMillis());
                    player.setPlayWhenReady(foreground);
                    player.prepare();
                    updatePlayerActions();
                });
            } catch (IOException | JSONException ex) {
                main.post(() -> {
                    if (destroyed || version != loadVersion) return;
                    setFullscreen(false);
                    status.setText(getString(R.string.load_error, ex.getMessage()));
                    showAction(R.string.retry_video, () -> load(link));
                    if (inPip) pipNotice.setText(R.string.pip_playback_error);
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
        updatePlayerActions();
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
        updatePlayerActions();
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
                    if (checkpoint.finished() && active.episode().autoNext() && !isFinishing()) openNext();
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

    private void openNext() {
        Session active = session;
        if (active == null || active.episode().nextId() == null) return;
        // load() checkpoints the current file, but only natural playback completion marks it finished.
        load(new PlaybackLink(active.link().origin(), active.episode().nextId()));
    }

    private PictureInPictureParams pipParams(boolean entering) {
        VideoSize size = player.getVideoSize();
        float ratio = size.width > 0 && size.height > 0 ? size.width * size.pixelWidthHeightRatio / size.height : 16f / 9;
        if (!Float.isFinite(ratio) || ratio <= 0) ratio = 16f / 9;
        // Stay inside Android's supported range even with very wide or tall source files.
        var params = new PictureInPictureParams.Builder()
                .setAspectRatio(new Rational(Math.round(1000 * Math.max(.42f, Math.min(2.38f, ratio))), 1000));
        if (entering) {
            View surface = playerView.getVideoSurfaceView();
            Rect bounds = new Rect();
            if (surface != null && surface.getGlobalVisibleRect(bounds)) params.setSourceRectHint(bounds);
        }
        var actions = new ArrayList<RemoteAction>();
        if (session != null) {
            if (!playbackFailed) {
                boolean pause = player.getPlayWhenReady() && player.getPlaybackState() != Player.STATE_ENDED;
                actions.add(pipButton(PIP_TOGGLE, pause ? android.R.drawable.ic_media_pause : android.R.drawable.ic_media_play,
                        pause ? R.string.pause_playback : R.string.play_video));
            }
            if (session.episode().nextId() != null) {
                actions.add(pipButton(PIP_NEXT, android.R.drawable.ic_media_next, R.string.next_episode));
            }
        }
        return params.setActions(actions).build();
    }

    private RemoteAction pipButton(int command, int icon, int title) {
        Intent intent = new Intent(pipAction).setPackage(getPackageName()).putExtra("command", command);
        var pending = PendingIntent.getBroadcast(this, command, intent, PendingIntent.FLAG_IMMUTABLE);
        String label = getString(title);
        return new RemoteAction(Icon.createWithResource(this, icon), label, label, pending);
    }

    private void enterFloatingWindow() {
        if (!pipAvailable || session == null || playbackFailed || inPip) return;
        playerView.hideController();
        try {
            if (enterPictureInPictureMode(pipParams(true))) return;
        } catch (IllegalStateException | IllegalArgumentException ignored) {
            // Android can deny picture-in-picture while another activity is opening or in restricted modes.
        }
        playerView.showController();
        Toast.makeText(this, R.string.pip_unavailable, Toast.LENGTH_SHORT).show();
    }

    private void updatePipActions() {
        if (inPip && !destroyed && !isFinishing()) setPictureInPictureParams(pipParams(false));
    }

    private void updatePlayerActions() {
        boolean hasNext = session != null && session.episode().nextId() != null;
        nextEpisode.setVisibility(hasNext ? View.VISIBLE : View.GONE);
        skipFailed.setVisibility(playbackFailed && hasNext && !inPip ? View.VISIBLE : View.GONE);
        playerActions.setVisibility(controlsVisible && !inPip && session != null && !playbackFailed && (hasNext || pipAvailable)
                ? View.VISIBLE : View.GONE);
        pipNotice.setVisibility(inPip && (session == null || playbackFailed) ? View.VISIBLE : View.GONE);
        pipNotice.setText(playbackFailed ? R.string.pip_playback_error : R.string.pip_loading);
        updatePipActions();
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
            int types = inPip ? 0 : WindowInsetsCompat.Type.displayCutout();
            if (!fullscreen && !inPip) types |= WindowInsetsCompat.Type.systemBars();
            var edges = insets.getInsets(types);
            int gap = fullscreen || inPip ? 0 : pad;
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
        skipFailed = iconControl(R.drawable.ic_next_episode, R.string.next_episode, this::openNext);
        skipFailed.setLayoutParams(new LinearLayout.LayoutParams(dp(48), dp(48)));
        header.addView(skipFailed);
        if (!openedByLibrary()) {
            Button library = new Button(this);
            library.setText(R.string.open_library);
            library.setOnClickListener(view -> returnToCatalog(true));
            header.addView(library);
        }
        playerView = new PlayerView(this);
        playerView.setShowSubtitleButton(true);
        playerView.setShowNextButton(false);
        playerView.setShowPreviousButton(false);
        playerView.setFullscreenButtonClickListener(this::setFullscreen);

        FrameLayout surface = new FrameLayout(this);
        surface.addView(playerView, new FrameLayout.LayoutParams(-1, -1));
        pipNotice = new TextView(this);
        pipNotice.setGravity(Gravity.CENTER);
        surface.addView(pipNotice, new FrameLayout.LayoutParams(-1, -1));
        playerActions = new LinearLayout(this);
        playerActions.setGravity(Gravity.END);
        ImageButton floating = iconControl(R.drawable.ic_floating_window, R.string.floating_window, this::enterFloatingWindow);
        floating.setVisibility(pipAvailable ? View.VISIBLE : View.GONE);
        playerActions.addView(floating, new LinearLayout.LayoutParams(dp(48), dp(48)));
        nextEpisode = iconControl(R.drawable.ic_next_episode, R.string.next_episode, this::openNext);
        playerActions.addView(nextEpisode, new LinearLayout.LayoutParams(dp(48), dp(48)));
        surface.addView(playerActions, new FrameLayout.LayoutParams(-2, -2, Gravity.TOP | Gravity.END));
        playerView.setControllerVisibilityListener((PlayerView.ControllerVisibilityListener) visibility -> {
            controlsVisible = visibility == View.VISIBLE;
            updatePlayerActions();
        });
        updatePlayerActions();
        layout.addView(surface, new LinearLayout.LayoutParams(-1, 0, 1));
        setContentView(layout);
    }

    private int dp(int size) {
        return Math.round(size * getResources().getDisplayMetrics().density);
    }

    private ImageButton iconControl(int icon, int text, Runnable click) {
        ImageButton button = new ImageButton(this);
        button.setImageResource(icon);
        button.setScaleType(ImageView.ScaleType.CENTER);
        button.setBackgroundResource(R.drawable.player_icon_background);
        button.setContentDescription(getString(text));
        button.setTooltipText(getString(text));
        button.setOnClickListener(view -> click.run());
        return button;
    }

    private void setFullscreen(boolean enabled) {
        if (fullscreen == enabled) return;
        fullscreen = enabled;
        playerView.setFullscreenButtonState(enabled);
        updateChrome();
    }

    private void updateChrome() {
        header.setVisibility(fullscreen || inPip ? View.GONE : View.VISIBLE);
        layout.setBackgroundColor(fullscreen || inPip ? Color.BLACK : Color.TRANSPARENT);
        var bars = WindowCompat.getInsetsController(getWindow(), layout);
        if (!inPip && fullscreen) {
            bars.setSystemBarsBehavior(WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            bars.hide(WindowInsetsCompat.Type.systemBars());
        } else if (!inPip) {
            bars.setSystemBarsBehavior(WindowInsetsControllerCompat.BEHAVIOR_DEFAULT);
            bars.show(WindowInsetsCompat.Type.systemBars());
        }
        ViewCompat.requestApplyInsets(layout);
    }

    private Intent withVideo(Intent intent) {
        if (returnVideo != null) {
            intent.putExtra(LibraryActivity.EXTRA_ORIGIN, returnVideo.origin());
            intent.putExtra(LibraryActivity.EXTRA_VIDEO_ID, returnVideo.id());
        }
        return intent;
    }

    private void returnToCatalog(boolean openLibrary) {
        checkpoint(player.getPlaybackState() == Player.STATE_ENDED);
        if (!openedByLibrary() && (openLibrary || returnVideo != null)) {
            // Return to the app's catalog task, not a new catalog on the browser's back stack.
            startActivity(withVideo(new Intent(this, LibraryActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK
                    | Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP)));
        }
        finish();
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
