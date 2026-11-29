package org.localvideolib.companion;

import android.content.Intent;
import android.graphics.Color;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.text.TextUtils;
import android.text.InputType;
import android.view.View;
import android.view.WindowInsets;
import android.view.inputmethod.InputMethodManager;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

import androidx.activity.ComponentActivity;
import androidx.activity.OnBackPressedCallback;
import androidx.webkit.WebMessageCompat;
import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;

import java.util.Collections;
import java.util.Objects;
import java.util.function.Consumer;

public final class LibraryActivity extends ComponentActivity {
    private String origin;
    private final Consumer<String> saves = server -> {
        if (server.equals(origin)) refreshCatalog();
    };
    private LinearLayout root;
    private WebView web;
    private boolean resumed;
    private boolean editing;
    private boolean launching;
    private int pad;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        pad = Math.round(12 * getResources().getDisplayMetrics().density);
        if (Build.VERSION.SDK_INT >= 30 && Build.VERSION.SDK_INT < 35) getWindow().setDecorFitsSystemWindows(false);
        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override public void handleOnBackPressed() { back(); }
        });

        root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.rgb(242, 246, 245));
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                Insets edges = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                int keyboard = insets.getInsets(WindowInsets.Type.ime()).bottom;
                view.setPadding(edges.left, edges.top, edges.right, Math.max(edges.bottom, keyboard));
                var controller = view.getWindowInsetsController();
                int lightBars = android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                        | android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
                if (controller != null) controller.setSystemBarsAppearance(lightBars, lightBars);
            }
            return insets;
        });
        setContentView(root);
        PlaybackUpdates.add(saves);
        origin = RecentServer.get(this);
        if (origin == null) showSetup();
        else showLibrary();
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        launching = false;
        String latest = RecentServer.get(this);
        if (!Objects.equals(origin, latest)) {
            origin = latest;
            if (origin == null) showSetup();
            else showLibrary();
        }
        if (web != null) web.onResume();
        refreshCatalog();
    }

    @Override protected void onPause() {
        resumed = false;
        if (web != null) web.onPause();
        super.onPause();
    }

    @Override protected void onDestroy() {
        PlaybackUpdates.remove(saves);
        clearPage();
        super.onDestroy();
    }

    private void back() {
        if (editing && origin != null) {
            showLibrary();
        } else if (web != null && web.getVisibility() == View.VISIBLE) {
            WebView active = web;
            active.evaluateJavascript("!window.dispatchEvent(new Event('videolib:back', { cancelable: true }))", result -> {
                if (active == web && !"true".equals(result)) finish();
            });
        } else {
            finish();
        }
    }

    private void refreshCatalog() {
        if (resumed && web != null && web.getVisibility() == View.VISIBLE) {
            web.evaluateJavascript("window.dispatchEvent(new Event('videolib:refresh'))", null);
        }
    }

    private void clearPage() {
        WebView previous = web;
        web = null;
        root.removeAllViews();
        if (previous != null) {
            previous.stopLoading();
            previous.destroy();
        }
    }

    private void showSetup() {
        clearPage();
        editing = true;
        LinearLayout form = new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        form.setPadding(pad, pad, pad, pad);
        root.addView(form);
        TextView heading = new TextView(this);
        heading.setText(R.string.library_name);
        heading.setTextSize(24);
        form.addView(heading);
        TextView help = new TextView(this);
        help.setText(R.string.server_help);
        form.addView(help);
        EditText address = new EditText(this);
        address.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        address.setSingleLine(true);
        address.setHint(R.string.server_example);
        address.setText(origin);
        form.addView(address);
        Button connect = new Button(this);
        connect.setText(R.string.connect);
        form.addView(connect);
        connect.setOnClickListener(view -> {
            String next;
            try {
                next = PlaybackLink.serverOrigin(address.getText().toString());
            } catch (IllegalArgumentException ex) {
                address.setError(getString(R.string.bad_server));
                return;
            }
            getSystemService(InputMethodManager.class).hideSoftInputFromWindow(address.getWindowToken(), 0);
            origin = next;
            RecentServer.remember(this, next);
            showLibrary();
        });
        if (origin != null) {
            Button cancel = new Button(this);
            cancel.setText(android.R.string.cancel);
            cancel.setOnClickListener(view -> showLibrary());
            form.addView(cancel);
        }
    }

    private void showLibrary() {
        clearPage();
        editing = false;
        String server = origin;

        LinearLayout bar = new LinearLayout(this);
        bar.setPadding(pad, 0, pad, 0);
        bar.setGravity(android.view.Gravity.CENTER_VERTICAL);
        TextView host = new TextView(this);
        host.setText(server);
        host.setSingleLine(true);
        host.setEllipsize(TextUtils.TruncateAt.END);
        bar.addView(host, new LinearLayout.LayoutParams(0, -2, 1));
        Button change = new Button(this);
        change.setText(R.string.server);
        change.setOnClickListener(view -> showSetup());
        bar.addView(change);
        root.addView(bar);

        LinearLayout errorPane = new LinearLayout(this);
        errorPane.setPadding(pad, pad, pad, pad);
        errorPane.setOrientation(LinearLayout.VERTICAL);
        errorPane.setVisibility(View.GONE);
        TextView message = new TextView(this);
        errorPane.addView(message);
        Button retry = new Button(this);
        retry.setText(R.string.retry_library);
        retry.setOnClickListener(view -> showLibrary());
        errorPane.addView(retry);
        root.addView(errorPane);

        WebView page = new WebView(this);
        if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            WebViewCompat.addWebMessageListener(page, "LocalVideoLibrary", Collections.singleton(server),
                    (view, request, source, mainFrame, reply) -> {
                        if (mainFrame && PlaybackLink.allowsNavigation(server, source.toString())) {
                            openVideo(view, request, server);
                        }
                    });
        } else {
            page.destroy();
            message.setText(R.string.update_webview);
            errorPane.setVisibility(View.VISIBLE);
            return;
        }
        web = page;
        var settings = page.getSettings();
        settings.setJavaScriptEnabled(true); // Required for the configured library frontend.
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(android.webkit.WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        page.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return request.isForMainFrame() && !PlaybackLink.allowsNavigation(server, request.getUrl().toString());
            }

            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) failed(view);
            }

            @Override public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse error) {
                if (request.isForMainFrame()) failed(view);
            }

            private void failed(WebView view) {
                if (view != web) return;
                view.setVisibility(View.GONE);
                message.setText(getString(R.string.open_library_error, server));
                errorPane.setVisibility(View.VISIBLE);
            }
        });
        root.addView(page, new LinearLayout.LayoutParams(-1, 0, 1));
        page.loadUrl(server + "/");
    }

    private void openVideo(WebView view, WebMessageCompat request, String server) {
        if (view != web || !resumed || launching || request.getType() != WebMessageCompat.TYPE_STRING) return;
        String id = request.getData();
        if (!PlaybackLink.validId(id)) return;
        Uri link = new Uri.Builder().scheme("videolib").authority("play")
                .appendQueryParameter("server", server).appendQueryParameter("id", id).build();
        launching = true;
        startActivity(new Intent(Intent.ACTION_VIEW, link, this, LibraryPlayerActivity.class));
    }
}
