package lan.receipts.ledger;

import android.content.Context;
import androidx.annotation.NonNull;
import androidx.work.Worker;
import androidx.work.WorkerParameters;
import org.json.JSONObject;
import java.io.File;
import java.io.FileInputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;

public final class UploadWorker extends Worker {
    public UploadWorker(@NonNull Context context, @NonNull WorkerParameters parameters) { super(context, parameters); }

    @Override @NonNull public Result doWork() {
        Outbox outbox = new Outbox(getApplicationContext());
        String id = getInputData().getString("id");
        if (id == null || !id.matches(Outbox.ID)) return Result.failure();
        JSONObject item;
        String base;
        boolean mayHaveUploaded = false;
        HttpURLConnection conn = null;
        try {
            synchronized (Outbox.LOCK) {
                item = outbox.read(id);
                if (item == null) return Result.success();
                if (item.optString("state").equals("failed")) return Result.failure();
                base = item.optString("server", outbox.server());
                if (base.isEmpty()) return Result.retry();
                mayHaveUploaded = item.optBoolean("uncertain");
                outbox.write(id, item.put("state", "uploading").put("server", base));
            }
            File photo = outbox.photo(id);
            if (photo.length() == 0) return fail(outbox, id, "Photo is missing");
            conn = Outbox.connect(base, "/api/upload?id=" + id);
            conn.setRequestMethod("POST");
            conn.setDoOutput(true);
            conn.setRequestProperty("Content-Type", "image/jpeg");
            conn.setFixedLengthStreamingMode(photo.length());
            // A failed TCP connection hasn't sent a receipt. Once connected, keep
            // retrying the same ID until the server confirms the outcome.
            conn.connect();
            mayHaveUploaded = true;
            synchronized (Outbox.LOCK) { outbox.write(id, item.put("uncertain", true)); }
            try (FileInputStream input = new FileInputStream(photo); OutputStream body = conn.getOutputStream()) {
                Outbox.copy(input, body);
            }
            int status = conn.getResponseCode();
            if (status == 200) {
                try (java.io.InputStream body = conn.getInputStream()) {
                    JSONObject ack = new JSONObject(Outbox.readText(body, 1024));
                    if (!id.equals(ack.optString("id"))) throw new java.io.IOException("Unexpected receipt ID");
                }
                synchronized (Outbox.LOCK) { outbox.remove(id); }
                return Result.success();
            }
            if (status >= 400 && status < 500 && status != 408 && status != 429) return fail(outbox, id, "Server rejected the photo (" + status + ")");
            throw new java.io.IOException("Upload returned " + status);
        } catch (Exception error) {
            synchronized (Outbox.LOCK) {
                item = outbox.read(id);
                if (item == null) return Result.success();
                try { outbox.write(id, item.put("state", mayHaveUploaded ? "retry" : "queued")
                    .put("uncertain", mayHaveUploaded).put("server", mayHaveUploaded ? item.optString("server") : "")); }
                catch (Exception ignored) { return Result.retry(); }
            }
            return Result.retry();
        } finally { if (conn != null) conn.disconnect(); }
    }

    private Result fail(Outbox outbox, String id, String error) throws Exception {
        synchronized (Outbox.LOCK) {
            JSONObject item = outbox.read(id);
            if (item != null) outbox.write(id, item.put("state", "failed").put("error", error).put("server", "").put("uncertain", false));
        }
        return Result.failure();
    }
}
