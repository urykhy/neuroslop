package app.pressurelog.mobile;

import android.os.Build;
import android.os.Bundle;
import android.content.Intent;
import android.view.ViewGroup;
import androidx.activity.OnBackPressedCallback;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;
import com.getcapacitor.BridgeActivity;
import com.nextcloud.android.sso.AccountImporter;

public class MainActivity extends BridgeActivity {
    @Override public void onCreate(Bundle state) {
        registerPlugin(PressureFilesPlugin.class);
        registerPlugin(NextcloudSyncPlugin.class);
        super.onCreate(state);
        if (getBridge() != null) {
            getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
                private boolean pending;

                @Override public void handleOnBackPressed() {
                    if (pending) return;
                    pending = true;
                    getBridge().getWebView().evaluateJavascript(
                        "!window.dispatchEvent(new Event('pressurelog:back', { cancelable: true }))",
                        handled -> {
                            pending = false;
                            if ("true".equals(handled) || isFinishing() || isDestroyed()) return;
                            setEnabled(false);
                            try { getOnBackPressedDispatcher().onBackPressed(); }
                            finally { setEnabled(true); }
                        }
                    );
                }
            });
        }
        if (Build.VERSION.SDK_INT >= 35 && getBridge() != null) {
            var webView = getBridge().getWebView();
            var bars = WindowCompat.getInsetsController(getWindow(), webView);
            bars.setAppearanceLightStatusBars(true);
            bars.setAppearanceLightNavigationBars(true);
            getWindow().getDecorView().setBackgroundColor(0xfff6f7f4);
            ViewCompat.setOnApplyWindowInsetsListener(webView, (view, insets) -> {
                var safe = insets.getInsets(WindowInsetsCompat.Type.systemBars() |
                    WindowInsetsCompat.Type.displayCutout() | WindowInsetsCompat.Type.ime());
                var params = (ViewGroup.MarginLayoutParams) view.getLayoutParams();
                if (params.leftMargin != safe.left || params.topMargin != safe.top ||
                        params.rightMargin != safe.right || params.bottomMargin != safe.bottom) {
                    params.setMargins(safe.left, safe.top, safe.right, safe.bottom);
                    view.setLayoutParams(params);
                }
                return WindowInsetsCompat.CONSUMED;
            });
            ViewCompat.requestApplyInsets(webView);
        }
    }

    @Override protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (getBridge() != null && (requestCode == AccountImporter.CHOOSE_ACCOUNT_SSO || requestCode == AccountImporter.REQUEST_AUTH_TOKEN_SSO)) {
            var handle = getBridge().getPlugin("NextcloudSync");
            if (handle != null && handle.getInstance() instanceof NextcloudSyncPlugin) {
                ((NextcloudSyncPlugin) handle.getInstance()).accountResult(requestCode, resultCode, data);
                return;
            }
        }
        super.onActivityResult(requestCode, resultCode, data);
    }
}
