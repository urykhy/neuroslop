package app.daytube;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.LinkProperties;
import android.net.Network;
import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import java.io.File;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.util.concurrent.atomic.AtomicLong;

final class ResolveRuntime {
    private static PyObject adapter;
    private static String version;
    private static final AtomicLong networkEpoch = new AtomicLong();

    private ResolveRuntime() {}

    static synchronized String initialize(Context context) throws Exception {
        if (adapter != null) return version;
        File bundle = new File(context.getCacheDir(), "bundled-yt-dlp.zip");
        try (var source = context.getAssets().open("yt_dlp.zip")) {
            Files.copy(source, bundle.toPath(), StandardCopyOption.REPLACE_EXISTING);
        }
        if (!Python.isStarted()) Python.start(new AndroidPlatform(context));
        PyObject candidate = Python.getInstance().getModule("tube");
        String executable = new File(context.getApplicationInfo().nativeLibraryDir, "libdeno.so").getPath();
        version = candidate.callAttr("initialize", context.getNoBackupFilesDir().getPath(),
                bundle.getPath(), executable, networkEpoch).toString();
        // The resolver and its DNS cache live for the process, not the activity.
        context.getSystemService(ConnectivityManager.class).registerDefaultNetworkCallback(
                new ConnectivityManager.NetworkCallback() {
                    @Override public void onAvailable(Network network) { networkEpoch.incrementAndGet(); }
                    @Override public void onLost(Network network) { networkEpoch.incrementAndGet(); }
                    @Override public void onLinkPropertiesChanged(Network network, LinkProperties properties) {
                        networkEpoch.incrementAndGet();
                    }
                });
        adapter = candidate;
        return version;
    }

    static String request(Context context, String op, String payload, String cookies, Object progress, ImportedSession imported) throws Exception {
        initialize(context);
        try {
            return adapter.callAttr("dispatch", op, payload, cookies, progress,
                    imported == null ? null : imported.updates).toString();
        } finally {
            if (imported != null) imported.commit();
        }
    }
}
