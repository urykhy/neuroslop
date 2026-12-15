package app.stillday.tasks;

import android.os.Bundle;
import android.os.Build;
import android.view.ViewGroup;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;
import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {
    @Override public void onCreate(Bundle state) {
        registerPlugin(DavTasksPlugin.class);
        registerPlugin(VoiceInputPlugin.class);
        registerPlugin(RemindersPlugin.class);
        super.onCreate(state);
        if (Build.VERSION.SDK_INT >= 35 && getBridge() != null) {
            var webView = getBridge().getWebView();
            var bars = WindowCompat.getInsetsController(getWindow(), webView);
            bars.setAppearanceLightStatusBars(true);
            bars.setAppearanceLightNavigationBars(true);
            getWindow().getDecorView().setBackgroundColor(0xfff6f7f3);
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
}
