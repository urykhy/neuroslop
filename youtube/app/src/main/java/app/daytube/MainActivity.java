package app.daytube;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.PictureInPictureParams;
import android.content.ComponentName;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.RectF;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.text.Layout;
import android.text.format.Formatter;
import android.util.Log;
import android.util.Rational;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.accessibility.AccessibilityNodeInfo;
import android.webkit.CookieManager;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.ImageButton;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.ToggleButton;
import androidx.annotation.OptIn;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;
import androidx.core.view.WindowInsetsControllerCompat;
import androidx.media3.common.C;
import androidx.media3.common.MediaItem;
import androidx.media3.common.MediaMetadata;
import androidx.media3.common.MimeTypes;
import androidx.media3.common.PlaybackException;
import androidx.media3.common.Player;
import androidx.media3.common.text.Cue;
import androidx.media3.common.util.UnstableApi;
import androidx.media3.session.MediaController;
import androidx.media3.session.SessionToken;
import androidx.media3.ui.PlayerView;
import androidx.webkit.JavaScriptReplyProxy;
import androidx.webkit.WebViewAssetLoader;
import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;
import com.google.common.util.concurrent.ListenableFuture;
import com.nextcloud.android.sso.AccountImporter;
import com.nextcloud.android.sso.exceptions.NextcloudFilesAppNotInstalledException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.nio.charset.StandardCharsets;
import org.json.JSONArray;
import org.json.JSONObject;

@OptIn(markerClass = UnstableApi.class)
public final class MainActivity extends Activity {
    static final String SHOW_PLAYER = "app.daytube.SHOW_PLAYER";
    static final String ORIGIN = "https://appassets.androidplatform.net";
    private static final Set<String> OPERATIONS = new HashSet<>(Arrays.asList("search", "discover", "watchNext", "subscriptions", "feed", "channelPreview", "play", "update", "networkBenchmark", "clearPlayerCache"));
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final ExecutorService recommendationWorker = Executors.newSingleThreadExecutor();
    private final ExecutorService backups = Executors.newSingleThreadExecutor();
    private static final int IMPORT_BACKUP = 102, EXPORT_BACKUP = 103, IMPORT_COOKIES = 104;
    private JavaScriptReplyProxy fileReply;
    private int fileRequest;
    private byte[] exportData;
    private JavaScriptReplyProxy accountReply;
    private int accountRequest;
    private FrameLayout root;
    private FrameLayout videoFrame;
    private LinearLayout panel, controls;
    private ImageButton fullscreenButton;
    private ImageButton listenButton;
    private ImageButton subtitleButton;
    private Button retryPlayback;
    private PlayerView surface;
    private TextView title, bufferedAhead;
    private boolean started;
    private PlaybackPositions positions;
    private final SharedPreferences.OnSharedPreferenceChangeListener progressListener = (prefs, key) -> {
        if (PlaybackPositions.SYNC_REVISION.equals(key) && !isDestroyed()) announce("daytube:progress");
    };
    private boolean toolbarAutoHide;
    private boolean touchingScreen;
    private final Runnable hideToolbar = () -> {
        if (toolbarAutoHide && !touchingScreen) controls.setVisibility(View.GONE);
    };
    private boolean bufferTickScheduled;
    private final Runnable bufferTick = () -> {
        bufferTickScheduled = false;
        refreshBufferedAhead();
    };
    private WebView web;
    private ListenableFuture<MediaController> connection;
    private MediaController player;
    private boolean showingPlayer;
    private boolean fullscreen;
    private boolean immersiveApplied;
    private boolean inlinePlayer;
    private boolean webDialog;
    private RectF inlineBounds;
    private boolean openingSession;
    private String sharedText = "";
    private PlaybackProgress playbackRequest;

    public final class PlaybackProgress {
        private final JavaScriptReplyProxy reply;
        private final int id;
        private final long requestedMs;
        private final StartupReport report;
        private long resolveStartMs;
        private long resolvedMs;
        private volatile boolean cancelled;

        PlaybackProgress(JavaScriptReplyProxy reply, int id, boolean timings) {
            this.reply = reply;
            this.id = id;
            requestedMs = timings ? SystemClock.elapsedRealtime() : -1;
            report = timings ? new StartupReport(id, requestedMs) : null;
        }
        public boolean isCancelled() { return cancelled; }
        public void trace(String line) {
            if (requestedMs >= 0 && !cancelled) {
                long elapsed = SystemClock.elapsedRealtime() - requestedMs;
                Log.i("DaytubeResolve", "request=" + id + " elapsed_ms=" + elapsed + " " + line);
                runOnUiThread(() -> report.event(elapsed, line));
            }
        }
        public void emit(String line) {
            trace(line);
            long elapsed = SystemClock.elapsedRealtime() - requestedMs;
            runOnUiThread(() -> {
                if (cancelled || isDestroyed()) return;
                try { reply.postMessage(new JSONObject().put("id", id).put("progress", line).put("elapsed", elapsed).toString()); }
                catch (Exception ignored) { /* Page closed. */ }
            });
        }
        void finishResolution(String status) {
            if (report == null) return;
            if (resolveStartMs >= requestedMs) {
                report.mark("queue", resolveStartMs - requestedMs);
                long duration = (resolvedMs > 0 ? resolvedMs : SystemClock.elapsedRealtime()) - resolveStartMs;
                report.mark("resolve", duration);
                Log.i("DaytubeResolve", "request=" + id + " event=resolver_end queue_ms="
                        + (resolveStartMs - requestedMs) + " resolve_ms=" + duration + " " + status);
            }
            report.status(status);
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        positions = new PlaybackPositions(this);
        positions.listen(progressListener);
        Log.i("DaytubeRecommend", "event=activity_start build=subscriptions-r6");
        Nextcloud.clearOldDirectLogin(this);
        if (state != null) {
            showingPlayer = state.getBoolean("showingPlayer");
            fullscreen = state.getBoolean("fullscreen");
        }
        acceptIntent(getIntent());
        root = new FrameLayout(this);
        root.setBackgroundColor(Color.rgb(246, 247, 243));
        ViewCompat.setOnApplyWindowInsetsListener(root, (view, insets) -> {
            var safe = insets.getInsets(immersive() ? WindowInsetsCompat.Type.displayCutout()
                    : WindowInsetsCompat.Type.systemBars() | WindowInsetsCompat.Type.ime());
            if (isInPictureInPictureMode()) view.setPadding(0, 0, 0, 0);
            else view.setPadding(safe.left, safe.top, safe.right, safe.bottom);
            return insets;
        });
        web = new WebView(this);
        web.setBackgroundColor(Color.rgb(246, 247, 243));
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(false);
        WebViewAssetLoader assets = new WebViewAssetLoader.Builder().addPathHandler("/assets/",
                new WebViewAssetLoader.AssetsPathHandler(this)).build();
        web.setWebViewClient(new WebViewClient() {
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                return assets.shouldInterceptRequest(request.getUrl());
            }
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) { return true; }
        });

        panel = new LinearLayout(this);
        panel.setBackgroundColor(Color.rgb(21, 28, 22));
        panel.setOrientation(LinearLayout.VERTICAL);
        controls = new LinearLayout(this);
        // Keep Stop pinned at the right, even when the remaining controls need to scroll.
        HorizontalScrollView controlScroll = new HorizontalScrollView(this);
        controlScroll.setHorizontalScrollBarEnabled(false);
        LinearLayout leadingControls = new LinearLayout(this);
        controlScroll.addView(leadingControls, new FrameLayout.LayoutParams(-2, -1));
        controls.addView(controlScroll, new LinearLayout.LayoutParams(0, dp(44), 1));
        ImageButton back = icon(R.drawable.ic_browse, "Back to list — keep playing");
        back.setOnClickListener(v -> browse());
        ImageButton pip = icon(R.drawable.ic_pip, "Picture in picture");
        pip.setVisibility(getPackageManager().hasSystemFeature("android.software.picture_in_picture") ? View.VISIBLE : View.GONE);
        pip.setOnClickListener(v -> {
            if (!enterPictureInPictureMode(pipParams(false))) {
                android.widget.Toast.makeText(this, "Picture-in-picture is unavailable.", android.widget.Toast.LENGTH_SHORT).show();
            }
        });
        fullscreenButton = icon(R.drawable.ic_fullscreen, "Enter fullscreen");
        fullscreenButton.setOnClickListener(v -> setFullscreen(!fullscreen));
        listenButton = toggleIcon(R.drawable.ic_headphones, "Listen only");
        listenButton.setTooltipText("Listen only — turn video off or on");
        listenButton.setOnClickListener(v -> {
            if (canSelectTracks()) {
                player.setTrackSelectionParameters(player.getTrackSelectionParameters().buildUpon()
                        .setTrackTypeDisabled(C.TRACK_TYPE_VIDEO, !listenButton.isActivated()).build());
            }
            syncListenControl();
            updatePip();
        });
        subtitleButton = toggleIcon(R.drawable.ic_subtitles, "Subtitles");
        subtitleButton.setOnClickListener(v -> toggleSubtitles());
        ImageButton options = icon(R.drawable.ic_player_options, "Playback options");
        options.setOnClickListener(v -> announce("daytube:playerOptions"));
        for (View control : new View[]{back, subtitleButton, options, listenButton, pip, fullscreenButton}) {
            leadingControls.addView(control, new LinearLayout.LayoutParams(dp(44), dp(44)));
        }
        ImageButton stop = icon(R.drawable.ic_stop, "Stop playback");
        stop.setOnClickListener(v -> stopPlayback(true));
        controls.addView(stop, new LinearLayout.LayoutParams(dp(44), dp(44)));
        title = new TextView(this);
        title.setTextColor(Color.WHITE);
        title.setTextSize(17);
        int gap = Math.round(12 * getResources().getDisplayMetrics().density);
        title.setPadding(gap, gap, gap, gap);
        surface = (PlayerView) getLayoutInflater().inflate(R.layout.player_surface, panel, false);
        bufferedAhead = surface.findViewById(R.id.buffered_ahead);
        surface.setShowBuffering(PlayerView.SHOW_BUFFERING_WHEN_PLAYING);
        videoFrame = new FrameLayout(this);
        videoFrame.addView(surface, new FrameLayout.LayoutParams(-1, -1));
        retryPlayback = new Button(this);
        retryPlayback.setText("Retry playback");
        retryPlayback.setAllCaps(false);
        retryPlayback.setVisibility(View.GONE);
        retryPlayback.setOnClickListener(v -> {
            if (player == null || player.getPlayerError() == null) return;
            retryPlayback.setVisibility(View.GONE);
            player.prepare();
            player.play();
        });
        videoFrame.addView(retryPlayback, new FrameLayout.LayoutParams(-2, -2, Gravity.TOP | Gravity.CENTER_HORIZONTAL));
        panel.addView(controls);
        panel.addView(title);
        panel.addView(videoFrame, new LinearLayout.LayoutParams(-1, 0, 1));

        root.addView(web, new FrameLayout.LayoutParams(-1, -1));
        root.addView(panel, new FrameLayout.LayoutParams(-1, -1));
        root.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> {
            if (r - l != or - ol) render();
        });
        setContentView(root);
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            web.loadData("<h1>Update Android System WebView to use Daytube.</h1>", "text/html", "UTF-8");
        } else {
            WebViewCompat.addWebMessageListener(web, "Daytube", Collections.singleton(ORIGIN),
                    (view, message, source, mainFrame, reply) -> {
                        if (mainFrame && isLocalOrigin(source)) {
                            handle(message.getData(), reply);
                        }
                    });
            web.loadUrl(ORIGIN + "/assets/index.html");
        }

        connection = new MediaController.Builder(this,
                new SessionToken(this, new ComponentName(this, PlaybackService.class))).buildAsync();
        connection.addListener(() -> {
            try {
                player = connection.get();
                surface.setPlayer(player);
                centerSubtitles(player);
                surface.setErrorMessageProvider(error -> android.util.Pair.create(0,
                        PlaybackService.retryPending(player.getCurrentMediaItem()) ? "Retrying playback…"
                        : error.errorCode == PlaybackException.ERROR_CODE_IO_BAD_HTTP_STATUS
                                ? "The server rejected the stream. Reopen the video to refresh it."
                                : "Playback failed. Try opening the video again to refresh its stream."));
                player.addListener(new Player.Listener() {
                    @Override public void onEvents(Player p, Player.Events events) {
                        // PlayerView applies the original positions in onCues, before onEvents.
                        if (events.contains(Player.EVENT_CUES)) centerSubtitles(p);
                        syncPlayer();
                        if (events.contains(Player.EVENT_PLAYBACK_STATE_CHANGED) && p.getPlaybackState() == Player.STATE_ENDED) {
                            announceMediaEvent("daytube:ended", p);
                        }
                    }
                    @Override public void onPlayerError(PlaybackException error) { syncPlayer(); }
                    @Override public void onIsPlayingChanged(boolean playing) {
                        if (playing) announceMediaEvent("daytube:playing", player);
                    }
                });
                syncPlayer();
            } catch (Exception error) {
                title.setText("The Android player could not start.");
            }
        }, getMainExecutor());
        render();
    }

    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }

    static boolean isLocalOrigin(Uri source) {
        return "https".equals(source.getScheme()) && "appassets.androidplatform.net".equals(source.getEncodedAuthority());
    }

    private ImageButton icon(int drawable, String label) {
        ImageButton button = new ImageButton(this);
        button.setImageResource(drawable);
        button.setContentDescription(label);
        button.setTooltipText(label);
        applyControlBackground(button);
        return button;
    }

    private ImageButton toggleIcon(int drawable, String label) {
        ImageButton button = icon(drawable, label);
        button.setEnabled(false);
        button.setAccessibilityDelegate(new View.AccessibilityDelegate() {
            @Override public void onInitializeAccessibilityNodeInfo(View host, AccessibilityNodeInfo info) {
                super.onInitializeAccessibilityNodeInfo(host, info);
                info.setClassName(ToggleButton.class.getName());
                info.setCheckable(true);
                info.setChecked(host.isActivated());
            }
        });
        return button;
    }

    private void applyControlBackground(View button) {
        TypedValue ripple = new TypedValue();
        if (getTheme().resolveAttribute(android.R.attr.selectableItemBackground, ripple, true)) {
            button.setBackgroundResource(ripple.resourceId);
        }
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        acceptIntent(intent);
        render();
        if (SHOW_PLAYER.equals(intent.getAction()) || Intent.ACTION_SEND.equals(intent.getAction())) {
            announce("daytube:collapse");
        }
        announce("daytube:state");
    }

    private void acceptIntent(Intent intent) {
        if (SHOW_PLAYER.equals(intent.getAction())) {
            fullscreen = false;
            inlinePlayer = false;
            inlineBounds = null;
            showingPlayer = true;
        }
        if (Intent.ACTION_SEND.equals(intent.getAction())) {
            String text = intent.getStringExtra(Intent.EXTRA_TEXT);
            if (text != null) sharedText = text.substring(0, Math.min(1200, text.length()));
            showingPlayer = false;
            fullscreen = false;
            inlinePlayer = false;
            inlineBounds = null;
        }
    }

    @Override protected void onResume() {
        super.onResume();
        openingSession = false;
        announce("daytube:state");
    }

    @Override protected void onStart() {
        super.onStart();
        started = true;
        updateToolbar();
        refreshBufferedAhead();
    }

    @Override protected void onStop() {
        started = false;
        touchingScreen = false;
        updateToolbar();
        refreshBufferedAhead();
        super.onStop();
    }

    @Override protected void onSaveInstanceState(Bundle state) {
        state.putBoolean("showingPlayer", showingPlayer);
        state.putBoolean("fullscreen", fullscreen);
        super.onSaveInstanceState(state);
    }

    private void browse() {
        showingPlayer = false;
        fullscreen = false;
        inlinePlayer = false;
        inlineBounds = null;
        render();
        updatePip();
        announce("daytube:collapse");
    }

    private void render() {
        if (root == null) return;
        boolean pip = isInPictureInPictureMode();
        boolean immersive = immersive();
        int contentWidth = root.getWidth() - root.getPaddingLeft() - root.getPaddingRight();
        boolean wide = contentWidth >= dp(840);
        web.setVisibility(!pip && (webDialog || (!fullscreen && (!showingPlayer || wide))) ? View.VISIBLE : View.GONE);
        int webWidth = showingPlayer && wide && !pip && !webDialog && !fullscreen ? (int) (contentWidth * .46) : -1;
        frame(web, webWidth, -1, Gravity.TOP | Gravity.LEFT);
        boolean inline = !pip && !fullscreen && !showingPlayer && inlinePlayer && inlineBounds != null;
        panel.setVisibility(webDialog && !pip ? View.INVISIBLE : (pip || fullscreen || showingPlayer || inline) ? View.VISIBLE : View.GONE);
        int panelWidth = inline ? Math.round(inlineBounds.width()) : webWidth > 0 ? contentWidth - webWidth : -1;
        int panelHeight = inline ? Math.round(inlineBounds.height()) : -1;
        frame(panel, panelWidth, panelHeight, Gravity.TOP | (webWidth > 0 ? Gravity.RIGHT : Gravity.LEFT));
        panel.setTranslationX(inline ? inlineBounds.left : 0);
        panel.setTranslationY(inline ? inlineBounds.top : 0);
        placePlayerControls(immersive);
        updateToolbar();
        title.setVisibility(!pip && !fullscreen && showingPlayer ? View.VISIBLE : View.GONE);
        surface.setUseController(!pip);
        updateSystemBars(immersive);
        updateKeepAwake();
        refreshBufferedAhead();
    }

    private void refreshBufferedAhead() {
        MediaItem current = player == null ? null : player.getCurrentMediaItem();
        boolean visible = started && current != null && panel.getVisibility() == View.VISIBLE && !isInPictureInPictureMode();
        if (!visible) {
            bufferedAhead.setText("");
            if (bufferTickScheduled) {
                root.removeCallbacks(bufferTick);
                bufferTickScheduled = false;
            }
            return;
        }
        long millis = Math.max(0, player.getTotalBufferedDuration());
        String duration = millis > 0 && millis < 1000 ? "<1s" : millis / 1000 + "s";
        double kbps = current.mediaMetadata.extras == null ? 0 : current.mediaMetadata.extras.getDouble("bitrateKbps");
        String bytes = millis == 0 ? " · 0 B" : kbps > 0 && Double.isFinite(kbps)
                ? " · ~" + Formatter.formatShortFileSize(this, Math.round(millis * kbps / 8)) : "";
        bufferedAhead.setText("Buffered: " + duration + bytes);
        if (!bufferTickScheduled) {
            bufferTickScheduled = true;
            root.postDelayed(bufferTick, 1000);
        }
    }

    private void updateKeepAwake() {
        boolean visibleVideo = panel.getVisibility() == View.VISIBLE && !webDialog;
        root.setKeepScreenOn(visibleVideo && player != null && player.isPlaying());
    }

    private void placePlayerControls(boolean overlay) {
        String label = fullscreen ? "Exit fullscreen" : "Enter fullscreen";
        if (!label.contentEquals(fullscreenButton.getContentDescription())) {
            fullscreenButton.setImageResource(fullscreen ? R.drawable.ic_exit_fullscreen : R.drawable.ic_fullscreen);
            fullscreenButton.setContentDescription(label);
            fullscreenButton.setTooltipText(label);
        }
        var parent = (ViewGroup) controls.getParent();
        ViewGroup target = overlay ? videoFrame : panel;
        if (parent == target) return;
        boolean keepFocus = fullscreenButton.hasFocus();
        parent.removeView(controls);
        var retryLayout = (FrameLayout.LayoutParams) retryPlayback.getLayoutParams();
        retryLayout.topMargin = overlay ? dp(44) : 0;
        retryPlayback.setLayoutParams(retryLayout);
        if (overlay) {
            videoFrame.addView(controls, new FrameLayout.LayoutParams(-1, -2, Gravity.TOP | Gravity.LEFT));
            controls.setBackgroundColor(0xb0151c16);
        } else {
            panel.addView(controls, 0, new LinearLayout.LayoutParams(-1, -2));
            controls.setBackgroundColor(Color.TRANSPARENT);
        }
        if (keepFocus) fullscreenButton.requestFocus();
    }

    private boolean immersive() { return fullscreen && !webDialog && !isInPictureInPictureMode(); }

    private void updateToolbar() {
        boolean autoHide = started && immersive() && player != null && player.isPlaying();
        if (autoHide && toolbarAutoHide) return; // Layout updates must not restart the timer.
        toolbarAutoHide = autoHide;
        showToolbar();
    }

    private void showToolbar() {
        root.removeCallbacks(hideToolbar);
        controls.setVisibility(isInPictureInPictureMode() ? View.GONE : View.VISIBLE);
        if (toolbarAutoHide && !touchingScreen) root.postDelayed(hideToolbar, 5_000);
    }

    @Override public boolean dispatchTouchEvent(MotionEvent event) {
        // Let Media3 receive the original tap before revealing buttons under the finger.
        boolean handled = super.dispatchTouchEvent(event);
        switch (event.getActionMasked()) {
            case MotionEvent.ACTION_DOWN -> touchingScreen = true;
            case MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> touchingScreen = false;
            default -> { return handled; }
        }
        if (toolbarAutoHide) showToolbar();
        return handled;
    }

    private void updateSystemBars(boolean hide) {
        if (immersiveApplied == hide) return;
        immersiveApplied = hide;
        var bars = WindowCompat.getInsetsController(getWindow(), root);
        if (hide) {
            bars.setSystemBarsBehavior(WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            bars.hide(WindowInsetsCompat.Type.systemBars());
        } else bars.show(WindowInsetsCompat.Type.systemBars());
        root.setBackgroundColor(hide ? Color.BLACK : Color.rgb(246, 247, 243));
        ViewCompat.requestApplyInsets(root);
    }

    private void setFullscreen(boolean enabled) {
        if (enabled && (player == null || player.getCurrentMediaItem() == null)) return;
        fullscreen = enabled;
        render();
        updatePip();
        if (!enabled) announce("daytube:layout");
    }

    private void frame(View view, int width, int height, int gravity) {
        var layout = (FrameLayout.LayoutParams) view.getLayoutParams();
        if (layout.width != width || layout.height != height || layout.gravity != gravity) {
            view.setLayoutParams(new FrameLayout.LayoutParams(width, height, gravity));
        }
    }

    private void placeInline(JSONObject args) {
        if (!args.optBoolean("visible")) {
            inlineBounds = null;
        } else {
            double viewport = args.optDouble("viewport", 0);
            if (viewport < 1 || web.getWidth() < 1) return;
            double scale = web.getWidth() / viewport;
            float left = (float) (args.optDouble("x", 0) * scale);
            float top = (float) (args.optDouble("y", 0) * scale);
            float width = (float) (args.optDouble("width", 0) * scale);
            float height = (float) (args.optDouble("height", 0) * scale);
            if (left < 0 || width < 1 || height < 1 || left + width > web.getWidth() + 2
                    || height > dp(1400) || top > web.getHeight() || top + height <= 0) {
                inlineBounds = null;
            } else {
                inlineBounds = new RectF(left, top, left + width, top + height);
            }
        }
        render();
        updatePip();
    }

    private void syncPlayer() {
        updateToolbar();
        MediaItem current = player.getCurrentMediaItem();
        boolean failed = current != null && player.getPlayerError() != null && !PlaybackService.retryPending(current);
        retryPlayback.setVisibility(failed ? View.VISIBLE : View.GONE);
        if (current != null) {
            var metadata = current.mediaMetadata;
            String resolution = metadata.extras == null ? "" : metadata.extras.getInt("height") + "p";
            title.setText(metadata.title + "  ·  " + resolution);
        } else if (fullscreen) setFullscreen(false);
        syncListenControl();
        syncSubtitleControl();
        updateKeepAwake();
        refreshBufferedAhead();
        updatePip();
    }

    private boolean canSelectTracks() {
        return player != null && player.getCurrentMediaItem() != null
                && player.isCommandAvailable(Player.COMMAND_SET_TRACK_SELECTION_PARAMETERS);
    }

    private boolean listenOnly() {
        return player != null && player.getTrackSelectionParameters().disabledTrackTypes.contains(C.TRACK_TYPE_VIDEO);
    }

    private void syncListenControl() {
        boolean available = canSelectTracks();
        listenButton.setEnabled(available);
        boolean listening = available && listenOnly();
        if (listenButton.isActivated() != listening) {
            listenButton.setActivated(listening);
            listenButton.setImageResource(listening ? R.drawable.ic_headphones_on : R.drawable.ic_headphones);
        }
    }

    private void centerSubtitles(Player source) {
        var subtitles = surface.getSubtitleView();
        if (subtitles == null || !source.isCommandAvailable(Player.COMMAND_GET_TEXT)) return;
        var centered = new ArrayList<Cue>();
        for (Cue cue : source.getCurrentCues().cues) {
            centered.add(cue.text == null ? cue : cue.buildUpon()
                    .setPosition(0.5f).setPositionAnchor(Cue.ANCHOR_TYPE_MIDDLE)
                    .setTextAlignment(Layout.Alignment.ALIGN_CENTER)
                    .setMultiRowAlignment(Layout.Alignment.ALIGN_CENTER).build());
        }
        subtitles.setCues(centered);
    }

    private ArrayList<String> captionLanguages() {
        MediaItem current = player == null ? null : player.getCurrentMediaItem();
        Bundle details = current == null ? null : current.mediaMetadata.extras;
        return details == null ? null : details.getStringArrayList("captionLanguages");
    }

    private String preferredCaption(ArrayList<String> languages) {
        if (languages == null || languages.isEmpty()) return "";
        var preferred = player.getTrackSelectionParameters().preferredTextLanguages;
        return !preferred.isEmpty() && languages.contains(preferred.get(0)) ? preferred.get(0) : languages.get(0);
    }

    private boolean subtitlesEnabled() {
        return !player.getTrackSelectionParameters().disabledTrackTypes.contains(C.TRACK_TYPE_TEXT);
    }

    private void syncSubtitleControl() {
        var languages = captionLanguages();
        boolean available = canSelectTracks() && languages != null && !languages.isEmpty();
        boolean enabled = available && subtitlesEnabled();
        subtitleButton.setEnabled(available);
        subtitleButton.setAlpha(available ? 1f : .45f);
        String tooltip = !available ? "No subtitles available" : enabled ? "Hide subtitles" : "Show subtitles";
        if (!tooltip.equals(subtitleButton.getTooltipText())) subtitleButton.setTooltipText(tooltip);
        if (subtitleButton.isActivated() != enabled) {
            subtitleButton.setActivated(enabled);
            subtitleButton.setImageResource(enabled ? R.drawable.ic_subtitles_on : R.drawable.ic_subtitles);
        }
    }

    private void setSubtitles(String language, boolean enabled) {
        player.setTrackSelectionParameters(player.getTrackSelectionParameters().buildUpon()
                .clearOverridesOfType(C.TRACK_TYPE_TEXT).setTrackTypeDisabled(C.TRACK_TYPE_TEXT, !enabled)
                .setPreferredTextLanguage(language.isEmpty() ? null : language).build());
    }

    private void toggleSubtitles() {
        if (!canSelectTracks()) return;
        String language = preferredCaption(captionLanguages());
        if (language.isEmpty()) return;
        setSubtitles(language, !subtitlesEnabled());
        syncSubtitleControl();
    }

    private boolean canAutoPip() {
        return !listenOnly() && (fullscreen || showingPlayer || (inlinePlayer && inlineBounds != null))
                && !webDialog && !openingSession && player != null && player.getPlayWhenReady()
                && player.getCurrentMediaItem() != null && player.getPlaybackState() != Player.STATE_ENDED
                && player.getPlayerError() == null;
    }

    private PictureInPictureParams pipParams(boolean auto) {
        var params = new PictureInPictureParams.Builder().setAspectRatio(new Rational(16, 9));
        if (Build.VERSION.SDK_INT >= 31) params.setAutoEnterEnabled(auto);
        return params.build();
    }

    private void updatePip() {
        if (getPackageManager().hasSystemFeature("android.software.picture_in_picture")) {
            setPictureInPictureParams(pipParams(canAutoPip()));
        }
    }

    @Override protected void onUserLeaveHint() {
        super.onUserLeaveHint();
        if (Build.VERSION.SDK_INT < 31 && canAutoPip()
                && getPackageManager().hasSystemFeature("android.software.picture_in_picture")) {
            enterPictureInPictureMode(pipParams(false));
        }
    }

    @Override public void onPictureInPictureModeChanged(boolean pip, Configuration config) {
        super.onPictureInPictureModeChanged(pip, config);
        render();
        ViewCompat.requestApplyInsets(root);
    }

    @Override public void onBackPressed() {
        if (webDialog) announce("daytube:back");
        else if (fullscreen) setFullscreen(false);
        else if (showingPlayer || (inlinePlayer && inlineBounds != null)) browse();
        else moveTaskToBack(true);
    }

    @Override protected void onDestroy() {
        positions.stopListening(progressListener);
        root.removeCallbacks(hideToolbar);
        if (root != null) root.removeCallbacks(bufferTick);
        if (playbackRequest != null) playbackRequest.cancelled = true;
        worker.shutdownNow();
        recommendationWorker.shutdownNow();
        backups.shutdownNow();
        surface.setPlayer(null);
        MediaController.releaseFuture(connection);
        root.removeView(web);
        web.destroy();
        super.onDestroy();
    }

    private void announce(String event) {
        if (web != null) web.evaluateJavascript("dispatchEvent(new Event('" + event + "'))", null);
    }

    private void announceMediaEvent(String event, Player source) {
        MediaItem item = source.getCurrentMediaItem();
        if (item == null || isDestroyed()) return;
        web.evaluateJavascript("dispatchEvent(new CustomEvent('" + event + "',{detail:"
                + JSONObject.quote(item.mediaId) + "}))", null);
    }

    private void handle(String raw, JavaScriptReplyProxy reply) {
        if (raw == null || raw.length() > Nextcloud.LIMIT + 4096) return;
        final JSONObject request;
        try { request = new JSONObject(raw); }
        catch (Exception invalid) { return; }
        int id = request.optInt("id");
        String op = request.optString("op");
        JSONObject args = request.optJSONObject("args");
        var settings = getSharedPreferences("settings", MODE_PRIVATE);
        try {
            switch (op) {
                case "readProgress" -> {
                    JSONObject snapshot = positions.snapshot();
                    MediaItem item = player == null ? null : player.getCurrentMediaItem();
                    if (item != null && player.isPlaying() && item.mediaMetadata.extras != null
                            && "auto".equals(item.mediaMetadata.extras.getString("requestedStreamMode", "auto"))) {
                        snapshot.put(item.mediaId, new JSONObject().put("at", System.currentTimeMillis())
                                .put("positionMs", player.getCurrentPosition()));
                    }
                    respond(reply, id, snapshot, null);
                    return;
                }
                case "recommendationStats" -> {
                    String source = switch (args.optString("source")) {
                        case "session" -> "session_watch_page";
                        case "public" -> "public_watch_page";
                        default -> "unavailable";
                    };
                    int same = args.getInt("same"), others = args.getInt("others");
                    Log.i("DaytubeRecommend", "source=" + source + " parsed=" + args.getInt("parsed")
                            + " ignored=" + args.getInt("ignored") + " shorts=" + args.getInt("shorts")
                            + " same_channel=" + same + " other_channels=" + others + " displayed=" + (same + others));
                    respond(reply, id, true, null);
                    return;
                }
                case "startupHistory" -> {
                    respond(reply, id, StartupReport.history(), null);
                    return;
                }
                case "state" -> {
                    respond(reply, id, new JSONObject().put("session", settings.getBoolean("useSession", false))
                            .put("importedCookies", YouTubeCookies.status(settings.getString(YouTubeCookies.KEY, null),
                                    System.currentTimeMillis() / 1000))
                            .put("cloud", Nextcloud.configured(this)).put("shared", sharedText), null);
                    sharedText = "";
                    return;
                }
                case "connect" -> {
                    openingSession = true;
                    updatePip();
                    startActivity(new Intent(this, SessionActivity.class));
                    respond(reply, id, JSONObject.NULL, null);
                    return;
                }
                case "clear" -> {
                    ImportedSession.replace(settings, null, false);
                    CookieManager.getInstance().removeAllCookies(removed -> {
                        CookieManager.getInstance().flush();
                        respond(reply, id, JSONObject.NULL, null);
                    });
                    return;
                }
                case "show" -> {
                    if (player != null && player.getCurrentMediaItem() != null) {
                        fullscreen = false;
                        inlinePlayer = false;
                        inlineBounds = null;
                        showingPlayer = true;
                        render();
                        updatePip();
                    }
                    respond(reply, id, JSONObject.NULL, null);
                    return;
                }
                case "reopenInline" -> {
                    respond(reply, id, reopenInline(args), null);
                    return;
                }
                case "place" -> {
                    if (args != null) placeInline(args);
                    return;
                }
                case "modal" -> {
                    webDialog = args != null && args.optBoolean("visible");
                    render();
                    updatePip();
                    return;
                }
                case "stop" -> {
                    stopPlayback(false);
                    respond(reply, id, JSONObject.NULL, null);
                    return;
                }
                case "playerOptions" -> {
                    respond(reply, id, playerOptions(), null);
                    return;
                }
                case "applyPlayerOptions" -> {
                    applyPlayerOptions(args);
                    respond(reply, id, JSONObject.NULL, null);
                    return;
                }
                case "cloudConnect" -> {
                    chooseNextcloudAccount(reply, id);
                    return;
                }
                case "cacheSize" -> {
                    backups.execute(() -> {
                        try {
                            long bytes = CacheSize.measure(getApplicationContext());
                            runOnUiThread(() -> respond(reply, id, bytes, null));
                        } catch (Exception error) {
                            runOnUiThread(() -> respond(reply, id, null, "Couldn’t measure the cache."));
                        }
                    });
                    return;
                }
                case "publicIp" -> {
                    backups.execute(() -> {
                        try {
                            var result = PublicIp.lookup();
                            runOnUiThread(() -> respond(reply, id, result, null));
                        } catch (Exception error) {
                            runOnUiThread(() -> respond(reply, id, null, "Couldn’t reach ifconfig.co or read the result. Try again."));
                        }
                    });
                    return;
                }
                case "cloudDisconnect", "cloudRead", "cloudWrite" -> {
                    backups.execute(() -> cloud(op, args, reply, id));
                    return;
                }
                case "importBackup", "exportBackup", "importCookies" -> {
                    chooseDocument(op, args, reply, id);
                    return;
                }
            }
            if (raw.length() > 4096) throw new IllegalArgumentException();
            if (!OPERATIONS.contains(op) && !"version".equals(op)) throw new IllegalArgumentException();
            if (args == null) throw new IllegalArgumentException();
            boolean suggestion = args.optBoolean("suggestion") && ("feed".equals(op) || "search".equals(op));
            String session = !suggestion && settings.getBoolean("useSession", false)
                    && ("play".equals(op) || "search".equals(op) || "discover".equals(op) || "watchNext".equals(op) || "subscriptions".equals(op))
                    ? resolverSession(settings.getString(YouTubeCookies.KEY, null)) : null;
            ImportedSession imported = ImportedSession.capture(settings, session);
            PlaybackProgress progress = "play".equals(op) ? new PlaybackProgress(reply, id, args.optBoolean("debug")) : null;
            if (progress != null) {
                if (playbackRequest != null) playbackRequest.cancelled = true;
                playbackRequest = progress;
            }
            boolean backgroundLookup = suggestion || "discover".equals(op) || "watchNext".equals(op) || "subscriptions".equals(op)
                    || "feed".equals(op) || "networkBenchmark".equals(op);
            if ("watchNext".equals(op) || "discover".equals(op) || "subscriptions".equals(op) || "play".equals(op)) {
                Log.i("DaytubeRecommend", "event=request operation=" + op + " session="
                        + (session == null || session.isEmpty() ? "unavailable" : "available")
                        + " cookie_format=" + (YouTubeCookies.scoped(session) ? "netscape" : "header")
                        + " cookie_markers=" + (YouTubeCookies.scoped(session)
                            ? YouTubeCookies.status(session, System.currentTimeMillis() / 1000) : YouTubeCookies.markers(session)));
            }
            (backgroundLookup ? recommendationWorker : worker).execute(() -> {
                try {
                    if (progress != null && progress.cancelled) {
                        runOnUiThread(() -> finishCancelled(progress, reply, id));
                        return;
                    }
                    if (progress != null && progress.requestedMs >= 0) {
                        progress.resolveStartMs = SystemClock.elapsedRealtime();
                        progress.trace("Resolver worker started.");
                    }
                    Object result = "version".equals(op) ? ResolveRuntime.initialize(getApplicationContext())
                            : new org.json.JSONTokener(ResolveRuntime.request(getApplicationContext(),
                                    "play".equals(op) ? "resolve" : op, args.toString(), session == null ? "" : session, progress, imported)).nextValue();
                    if (progress != null && progress.requestedMs >= 0) progress.resolvedMs = SystemClock.elapsedRealtime();
                    if ("watchNext".equals(op) || "discover".equals(op)) {
                        JSONObject page = (JSONObject) result;
                        String login = switch (page.optString("login")) {
                            case "signed_in" -> "signed_in";
                            case "signed_out" -> "signed_out";
                            default -> "unknown";
                        };
                        if ("discover".equals(op)) {
                            String outcome = switch (page.optString("homeResult")) {
                                case "ok" -> "ok";
                                case "empty" -> "empty";
                                default -> "error";
                            };
                            Log.i("DaytubeRecommend", "event=discover_result home_login=" + login
                                    + " home_result=" + outcome + " source="
                                    + ("recommended".equals(page.optString("source")) ? "youtube_home" : "public_search")
                                    + " videos=" + page.getJSONArray("videos").length());
                        } else Log.i("DaytubeRecommend", "watch_page_login=" + login);
                    } else if ("subscriptions".equals(op)) {
                        Log.i("DaytubeRecommend", "subscription_videos=" + ((JSONArray) result).length());
                    }
                    if ("networkBenchmark".equals(op)) {
                        JSONObject benchmark = (JSONObject) result;
                        JSONArray events = benchmark.getJSONArray("events");
                        for (int i = 0; i < events.length(); i++) {
                            JSONArray event = events.getJSONArray(i);
                            Log.i("DaytubeResolve", "benchmark=" + id + " elapsed_ms=" + event.getLong(0) + " " + event.getString(1));
                        }
                        Log.i("DaytubeResolve", "benchmark=" + id + " successes=" + benchmark.getInt("successes")
                                + " median_ms=" + benchmark.optString("median", "n/a") + " ipv4=" + args.optBoolean("forceIpv4"));
                    }
                    runOnUiThread(() -> {
                        if (isDestroyed()) return;
                        if (finishCancelled(progress, reply, id)) return;
                        try {
                            if ("play".equals(op)) resultForPlayback(id, reply, (JSONObject) result, args, progress);
                            else respond(reply, id, result, null);
                        } catch (Exception error) {
                            if (progress != null) progress.finishResolution("Player failed to open");
                            respond(reply, id, null, "The Android player could not open this video.");
                        }
                    });
                } catch (Exception error) {
                    if ("discover".equals(op)) Log.i("DaytubeRecommend", "event=discover_result source=unavailable");
                    if ("subscriptions".equals(op)) Log.i("DaytubeRecommend", "subscriptions=unavailable");
                    runOnUiThread(() -> {
                        if (finishCancelled(progress, reply, id)) return;
                        if (progress != null) progress.finishResolution("Resolution failed");
                        respond(reply, id, null, switch (op) {
                        case "version" -> "The yt-dlp runtime could not start.";
                        case "networkBenchmark" -> "Couldn’t run the yt-dlp network test. Try again.";
                        case "clearPlayerCache" -> "Couldn’t clear player scripts. Try again.";
                        case "play" -> "Couldn’t resolve this video. Check the startup diagnostics for details.";
                        case "update" -> "Couldn’t verify and stage the yt-dlp update. Your installed version is unchanged.";
                        case "feed", "channelPreview" -> "Couldn’t refresh this channel.";
                        case "discover", "watchNext", "subscriptions" -> "Couldn’t load YouTube suggestions.";
                        default -> "Couldn’t search YouTube. Check your connection and try again.";
                    }); });
                }
            });
        } catch (Exception invalid) { respond(reply, id, null, "Invalid request."); }
    }

    private boolean finishCancelled(PlaybackProgress progress, JavaScriptReplyProxy reply, int id) {
        if (progress == null) return false;
        if (progress == playbackRequest) playbackRequest = null;
        if (!progress.cancelled) return false;
        progress.finishResolution("Cancelled");
        respond(reply, id, JSONObject.NULL, null);
        return true;
    }

    private void stopPlayback(boolean fromNative) {
        if (playbackRequest != null) playbackRequest.cancelled = true;
        if (player != null) {
            player.pause();
            player.stop();
            player.clearMediaItems();
        }
        showingPlayer = false;
        fullscreen = false;
        inlinePlayer = false;
        inlineBounds = null;
        render();
        updatePip();
        if (fromNative) announce("daytube:stopped");
    }

    private JSONObject playerOptions() throws Exception {
        MediaItem current = player == null ? null : player.getCurrentMediaItem();
        if (current == null || current.mediaMetadata.extras == null) throw new IllegalStateException();
        Bundle details = current.mediaMetadata.extras;
        var languages = details.getStringArrayList("captionLanguages");
        var labels = details.getStringArrayList("captionLabels");
        JSONArray options = new JSONArray();
        if (languages != null && labels != null) {
            for (int i = 0; i < languages.size(); i++) {
                options.put(new JSONObject().put("value", languages.get(i)).put("label", labels.get(i)));
            }
        }
        String caption = subtitlesEnabled() ? preferredCaption(languages) : "";
        return new JSONObject().put("captions", options).put("caption", caption)
                .put("speed", player.getPlaybackParameters().speed);
    }

    private boolean reopenInline(JSONObject args) {
        if (args == null || player == null || player.getPlayerError() != null) return false;
        int state = player.getPlaybackState();
        if (state != Player.STATE_READY && state != Player.STATE_BUFFERING) return false;
        MediaItem current = player.getCurrentMediaItem();
        if (current == null || !current.mediaId.equals(args.optString("id"))) return false;
        Bundle details = current.mediaMetadata.extras;
        if (details == null || details.getInt("requestedQuality", -1) != args.optInt("quality", -2)
                || !args.optString("streamMode", "auto").equals(details.getString("requestedStreamMode", "auto"))
                || details.getBoolean("forceIpv4") != args.optBoolean("forceIpv4")
                || !args.optString("language").equals(details.getString("requestedLanguage"))
                || details.getBoolean("requestedDubbed") != args.optBoolean("dubbed")) return false;
        showInlinePlayer();
        return true;
    }

    private void showInlinePlayer() {
        inlinePlayer = true;
        showingPlayer = false;
        fullscreen = false;
        render();
        updatePip();
    }

    private void applyPlayerOptions(JSONObject args) {
        MediaItem current = player == null ? null : player.getCurrentMediaItem();
        if (args == null || current == null || current.mediaMetadata.extras == null) throw new IllegalArgumentException();
        String caption = args.optString("caption");
        var languages = current.mediaMetadata.extras.getStringArrayList("captionLanguages");
        double speed = args.optDouble("speed");
        if ((!caption.isEmpty() && (languages == null || !languages.contains(caption)))
                || !Double.isFinite(speed) || speed < .5 || speed > 2) throw new IllegalArgumentException();
        setSubtitles(caption.isEmpty() ? preferredCaption(languages) : caption, !caption.isEmpty());
        player.setPlaybackSpeed((float) speed);
    }

    private void cloud(String op, JSONObject args, JavaScriptReplyProxy reply, int id) {
        Log.i("DaytubeSync", "operation=" + op + " request=" + id + " event=start");
        try {
            Object result = switch (op) {
                case "cloudDisconnect" -> {
                    Nextcloud.disconnect(this);
                    yield JSONObject.NULL;
                }
                case "cloudRead" -> Nextcloud.download(this);
                case "cloudWrite" -> Nextcloud.upload(this, args);
                default -> throw new IllegalArgumentException();
            };
            Log.i("DaytubeSync", "operation=" + op + " request=" + id + " event=returned");
            runOnUiThread(() -> respond(reply, id, result, null));
        } catch (Exception error) {
            Log.w("DaytubeSync", "operation=" + op + " request=" + id + " event=failed type=" + error.getClass().getSimpleName());
            String message = error instanceof Nextcloud.CloudError ? error.getMessage()
                    : "Nextcloud Files could not reach the server or read the backup.";
            runOnUiThread(() -> respond(reply, id, null, message));
        }
    }

    private void chooseNextcloudAccount(JavaScriptReplyProxy reply, int id) {
        if (accountReply != null) {
            respond(reply, id, null, "The Nextcloud account picker is already open.");
            return;
        }
        openingSession = true;
        updatePip();
        try {
            AccountImporter.pickNewAccount(this);
            accountReply = reply;
            accountRequest = id;
        } catch (Exception error) {
            openingSession = false;
            updatePip();
            respond(reply, id, null, error instanceof NextcloudFilesAppNotInstalledException
                    ? "Install Nextcloud Files and sign in first."
                    : "Couldn’t open the Nextcloud Files account picker.");
        }
    }

    private void handleNextcloudResult(int requestCode, int resultCode, Intent intent) {
        if (accountReply == null) return;
        if (resultCode != RESULT_OK || intent == null) {
            finishNextcloudChoice(JSONObject.NULL, null);
            return;
        }
        try {
            if (requestCode == AccountImporter.CHOOSE_ACCOUNT_SSO) {
                openingSession = true;
                updatePip();
                AccountImporter.requestAuthToken(this, intent);
            } else {
                AccountImporter.onActivityResult(requestCode, resultCode, intent, this, account -> {
                    Nextcloud.connect(this, account.name);
                    finishNextcloudChoice(true, null);
                });
            }
        } catch (Exception error) {
            finishNextcloudChoice(null, "Couldn’t connect. Check that you’re signed in to Nextcloud Files and try again.");
        }
    }

    private void finishNextcloudChoice(Object result, String error) {
        var reply = accountReply;
        accountReply = null;
        openingSession = false;
        updatePip();
        if (reply != null) respond(reply, accountRequest, result, error);
    }

    private String resolverSession(String imported) {
        return imported == null ? CookieManager.getInstance().getCookie(SessionActivity.YOUTUBE)
                : YouTubeCookies.forResolver(imported, System.currentTimeMillis() / 1000);
    }

    private void chooseDocument(String op, JSONObject args, JavaScriptReplyProxy reply, int id) throws Exception {
        if (fileReply != null) throw new IllegalStateException();
        boolean export = op.equals("exportBackup");
        byte[] content = export ? args.getJSONObject("data").toString().getBytes(StandardCharsets.UTF_8) : null;
        if (content != null && content.length > Nextcloud.LIMIT) {
            respond(reply, id, null, "The Daytube backup is larger than 2 MB.");
            return;
        }
        Intent pick = new Intent(export ? Intent.ACTION_CREATE_DOCUMENT : Intent.ACTION_OPEN_DOCUMENT)
                .addCategory(Intent.CATEGORY_OPENABLE).setType(export ? "application/json" : "*/*");
        if (export) pick.putExtra(Intent.EXTRA_TITLE, "Daytube.json");
        openingSession = true;
        updatePip();
        startActivityForResult(pick, export ? EXPORT_BACKUP : op.equals("importCookies") ? IMPORT_COOKIES : IMPORT_BACKUP);
        fileReply = reply;
        fileRequest = id;
        exportData = content;
    }

    @Override protected void onActivityResult(int requestCode, int resultCode, Intent intent) {
        super.onActivityResult(requestCode, resultCode, intent);
        if (requestCode == AccountImporter.CHOOSE_ACCOUNT_SSO || requestCode == AccountImporter.REQUEST_AUTH_TOKEN_SSO) {
            handleNextcloudResult(requestCode, resultCode, intent);
            return;
        }
        if (requestCode != IMPORT_BACKUP && requestCode != EXPORT_BACKUP && requestCode != IMPORT_COOKIES) return;
        JavaScriptReplyProxy reply = fileReply;
        int id = fileRequest;
        byte[] content = exportData;
        fileReply = null;
        exportData = null;
        if (reply == null) return;
        Uri file = intent == null ? null : intent.getData();
        if (resultCode != RESULT_OK || file == null) {
            respond(reply, id, JSONObject.NULL, null);
            return;
        }
        backups.execute(() -> {
            try {
                Object result;
                if (requestCode == EXPORT_BACKUP) {
                    try (var output = getContentResolver().openOutputStream(file, "wt")) { output.write(content); }
                    result = true;
                } else if (requestCode == IMPORT_COOKIES) {
                    String saved;
                    long now = System.currentTimeMillis() / 1000;
                    try (var input = getContentResolver().openInputStream(file)) {
                        saved = YouTubeCookies.filter(Nextcloud.read(input), now);
                    } catch (Nextcloud.CloudError tooLarge) {
                        throw new YouTubeCookies.ImportError("File exceeds 2 MB. Export only YouTube cookies, not the entire browser profile.");
                    }
                    ImportedSession.replace(getSharedPreferences("settings", MODE_PRIVATE), saved, true);
                    result = YouTubeCookies.status(saved, now);
                } else {
                    try (var input = getContentResolver().openInputStream(file)) { result = new JSONObject(Nextcloud.read(input)); }
                }
                runOnUiThread(() -> respond(reply, id, result, null));
            } catch (YouTubeCookies.ImportError error) {
                runOnUiThread(() -> respond(reply, id, null, error.getMessage()));
            } catch (Exception error) {
                String message = requestCode == IMPORT_COOKIES
                        ? "Couldn’t read cookies.txt. Save it to Downloads on this device and choose it again."
                        : "Couldn’t read or write this Daytube backup file.";
                runOnUiThread(() -> respond(reply, id, null, message));
            }
        });
    }

    private void resultForPlayback(int id, JavaScriptReplyProxy reply, JSONObject info, JSONObject args,
                                   PlaybackProgress progress) throws Exception {
        if (player == null) throw new IllegalStateException();
        String autoplayFrom = args.optString("autoplayFrom");
        MediaItem current = player.getCurrentMediaItem();
        if (!autoplayFrom.isEmpty() && (current == null || !autoplayFrom.equals(current.mediaId)
                || player.getPlaybackState() != Player.STATE_ENDED)) {
            progress.finishResolution("Autoplay skipped");
            respond(reply, id, JSONObject.NULL, null);
            return;
        }
        String requestedMode = args.optString("streamMode", "auto");
        int requestedQuality = args.optInt("quality");
        if (info.has("resolveFailure")) {
            String reason = info.optString("resolveFailure");
            String message = switch (reason) {
                case "sign_in" -> "YouTube asked for sign-in. Check your YouTube session in Settings.";
                case "verification" -> "YouTube requested additional verification. Check this video in your signed-in browser.";
                case "no_streams" -> "YouTube returned no compatible video and audio streams.";
                case "unavailable" -> "YouTube reports this video is unavailable.";
                case "network" -> "Couldn’t reach YouTube. Check your connection and try again.";
                default -> "Couldn’t resolve this video. Check the startup diagnostics for details.";
            };
            Log.i("DaytubeResolve", "event=resolve_failure reason=" + message);
            progress.finishResolution(message);
            respond(reply, id, null, message);
            return;
        }
        if (info.optBoolean("streamModeUnavailable")) {
            progress.finishResolution("Stream unavailable");
            String mode = switch (requestedMode) {
                case "single" -> "a single stream";
                case "separateDirect" -> "direct video with direct audio";
                case "separateHls" -> "HLS video with direct audio";
                default -> "separate streams";
            };
            String resolution = requestedQuality > 0 ? " at " + requestedQuality + "p" : "";
            respond(reply, id, null, "This video doesn’t offer " + mode + resolution + ". Choose another quality or stream mode in Settings.");
            return;
        }
        JSONObject video = info.getJSONObject("video");
        JSONObject audio = info.optJSONObject("audio");
        String mediaId = info.getString("id");
        Bundle streams = new Bundle();
        streams.putString("video", video.getString("url"));
        streams.putBoolean("videoHls", video.getBoolean("hls"));
        if (audio != null) {
            streams.putString("audio", audio.getString("url"));
            streams.putBoolean("audioHls", audio.getBoolean("hls"));
        }
        Bundle details = new Bundle();
        details.putInt("height", info.getInt("height"));
        details.putDouble("bitrateKbps", info.optDouble("bitrateKbps", 0));
        details.putInt("requestedQuality", requestedQuality);
        details.putString("requestedStreamMode", requestedMode);
        details.putBoolean("forceIpv4", args.optBoolean("forceIpv4"));
        details.putString("streamMode", audio == null ? "single" : "separate");
        details.putString("videoDelivery", streams.getBoolean("videoHls") ? "hls" : "direct");
        details.putString("audioDelivery", audio == null ? "in_video_source" : streams.getBoolean("audioHls") ? "hls" : "direct");
        details.putString("requestedLanguage", args.optString("language"));
        details.putBoolean("requestedDubbed", args.optBoolean("dubbed"));
        var captionLanguages = new ArrayList<String>();
        var captionLabels = new ArrayList<String>();
        ArrayList<MediaItem.SubtitleConfiguration> subtitles = new ArrayList<>();
        JSONArray tracks = info.optJSONArray("subtitles");
        if (tracks != null) {
            for (int i = 0; i < tracks.length(); i++) {
                JSONObject track = tracks.getJSONObject(i);
                captionLanguages.add(track.getString("language"));
                captionLabels.add(track.getString("label"));
                subtitles.add(new MediaItem.SubtitleConfiguration.Builder(Uri.parse(track.getString("url")))
                        .setMimeType(MimeTypes.TEXT_VTT).setLanguage(track.getString("language"))
                        .setLabel(track.getString("label")).build());
            }
        }
        details.putStringArrayList("captionLanguages", captionLanguages);
        details.putStringArrayList("captionLabels", captionLabels);
        long resume = 0;
        if ("auto".equals(requestedMode) && autoplayFrom.isEmpty()) {
            resume = positions.resume(mediaId, mediaId.equals(args.optString("id")) ? args.optJSONObject("resume") : null);
            if (current != null && current.mediaId.equals(mediaId) && player.getPlaybackState() != Player.STATE_ENDED) {
                resume = player.getCurrentPosition();
            }
        }
        details.putLong("startPositionMs", resume);
        if (progress.requestedMs >= 0) {
            progress.finishResolution("Sent to player");
            StartupTiming.attach(details, progress.id, progress.requestedMs, progress.resolveStartMs, progress.resolvedMs);
        }
        MediaItem item = new MediaItem.Builder().setMediaId(mediaId).setUri(video.getString("url"))
                .setRequestMetadata(new MediaItem.RequestMetadata.Builder().setExtras(streams).build())
                .setSubtitleConfigurations(subtitles)
                .setMediaMetadata(new MediaMetadata.Builder().setTitle(info.getString("title"))
                        .setArtist(info.getString("channel")).setArtworkUri(Uri.parse(info.getString("image")))
                        .setExtras(details).build()).build();
        setSubtitles(captionLanguages.isEmpty() ? "" : captionLanguages.get(0), false);
        player.setMediaItem(item, resume);
        player.prepare();
        player.play();
        if (autoplayFrom.isEmpty()) showInlinePlayer();
        info.remove("video");
        info.remove("audio");
        info.remove("bitrateKbps");
        info.put("subtitleCount", subtitles.size());
        info.remove("subtitles");
        respond(reply, id, info, null);
    }

    private void respond(JavaScriptReplyProxy reply, int id, Object result, String error) {
        if (isDestroyed()) return;
        try {
            reply.postMessage(new JSONObject().put("id", id).put("result", result)
                    .put("error", error).toString());
        } catch (Exception ignored) { /* The page may have gone away. */ }
    }
}
