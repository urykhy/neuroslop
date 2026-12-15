package app.pressurelog.mobile;

import android.app.Activity;
import android.content.Intent;
import androidx.activity.result.ActivityResult;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.ActivityCallback;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.io.IOException;
import java.nio.charset.StandardCharsets;

@CapacitorPlugin(name = "PressureFiles")
public class PressureFilesPlugin extends Plugin {
    @PluginMethod public void saveCsv(PluginCall call) {
        try {
            String name = call.getString("name", "pressure-log.csv");
            var intent = new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                .setType("text/csv").putExtra(Intent.EXTRA_TITLE, name);
            startActivityForResult(call, intent, "csvDestination");
        } catch (RuntimeException e) { call.reject("Couldn’t open the Android file picker."); }
    }

    @ActivityCallback private void csvDestination(PluginCall call, ActivityResult result) {
        if (call == null) return;
        if (result.getResultCode() != Activity.RESULT_OK || result.getData() == null || result.getData().getData() == null) {
            call.resolve(new JSObject().put("saved", false));
            return;
        }
        var uri = result.getData().getData();
        var text = call.getString("text", "");
        new Thread(() -> {
            try {
                try (var stream = getContext().getContentResolver().openOutputStream(uri, "wt")) {
                    if (stream == null) throw new IOException("No output stream");
                    stream.write(text.getBytes(StandardCharsets.UTF_8));
                }
                call.resolve(new JSObject().put("saved", true));
            } catch (IOException | RuntimeException e) { call.reject("Couldn’t write the CSV to that location."); }
        }, "Pressure Log CSV export").start();
    }
}
