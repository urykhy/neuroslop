package lan.receipts.ledger;

import android.content.Context;
import android.util.AtomicFile;
import androidx.work.BackoffPolicy;
import androidx.work.Data;
import androidx.work.ExistingWorkPolicy;
import androidx.work.OneTimeWorkRequest;
import androidx.work.WorkManager;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.TimeUnit;

final class Outbox {
    static final Object LOCK = new Object();
    static final String ID = "[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}";
    private final Context context;
    private final File directory;

    Outbox(Context context) {
        this.context = context.getApplicationContext();
        directory = new File(context.getFilesDir(), "outbox");
        directory.mkdirs();
    }

    String server() { return context.getSharedPreferences("ledger", 0).getString("server", ""); }

    String configure(String value) {
        try {
            URI uri = URI.create(value);
            if (!("http".equals(uri.getScheme()) || "https".equals(uri.getScheme())) || uri.getHost() == null
                || uri.getUserInfo() != null || uri.getQuery() != null || uri.getFragment() != null
                || !(uri.getPath().isEmpty() || uri.getPath().equals("/")) || uri.getPort() > 65535) {
                return "Enter a server address, for example http://192.168.1.10:8080";
            }
            String base = new URI(uri.getScheme(), null, uri.getHost(), uri.getPort(), null, null, null).toString();
            synchronized (LOCK) {
                for (String id : ids()) {
                    JSONObject item = read(id);
                    if (item != null && !item.optString("server").isEmpty() && !base.equals(item.optString("server"))) {
                        return "Finish uploading to the previous server first";
                    }
                }
                context.getSharedPreferences("ledger", 0).edit().putString("server", base).apply();
            }
            kick();
            return "";
        } catch (Exception ignored) { return "Invalid server address"; }
    }

    File captureFile(String id) { File dir = new File(context.getFilesDir(), "capture"); dir.mkdirs(); return new File(dir, id + ".jpg"); }
    File photo(String id) { return new File(directory, id + ".jpg"); }
    private AtomicFile state(String id) { return new AtomicFile(new File(directory, id + ".json")); }
    private String[] ids() {
        String[] files = directory.list((d, n) -> n.matches(ID + "\\.json"));
        if (files == null) return new String[0];
        for (int i = 0; i < files.length; i++) files[i] = files[i].substring(0, files[i].length() - 5);
        return files;
    }
    JSONObject read(String id) {
        if (!id.matches(ID)) return null;
        try { return new JSONObject(new String(state(id).readFully(), StandardCharsets.UTF_8)); }
        catch (Exception ignored) { return null; }
    }

    void write(String id, JSONObject item) throws IOException {
        AtomicFile metadata = state(id);
        FileOutputStream stream = metadata.startWrite();
        try {
            stream.write(item.toString().getBytes(StandardCharsets.UTF_8));
            metadata.finishWrite(stream);
        } catch (IOException e) { metadata.failWrite(stream); throw e; }
    }

    void enqueue(String id) throws Exception {
        File capture = captureFile(id);
        if (capture.length() == 0) throw new IOException("The camera did not save the photo");
        if (capture.length() > 20L * 1024 * 1024) throw new IOException("Photo exceeds 20 MB");
        synchronized (LOCK) {
            if (!capture.renameTo(photo(id))) throw new IOException("Could not save the photo");
            try { write(id, new JSONObject().put("id", id).put("state", "queued")); }
            catch (Exception e) { photo(id).renameTo(capture); throw e; }
        }
        kick();
    }

    void remove(String id) { state(id).delete(); photo(id).delete(); }

    String discard(String id) {
        synchronized (LOCK) {
            JSONObject item = read(id);
            if (item == null) return "";
            String status = item.optString("state");
            if (status.equals("uploading") || status.equals("retry")) return "The upload has already started";
            remove(id);
        }
        return "";
    }

    String list() {
        synchronized (LOCK) {
            JSONArray result = new JSONArray();
            for (String id : ids()) { JSONObject item = read(id); if (item != null) result.put(item); }
            return result.toString();
        }
    }

    void retry(String id) {
        synchronized (LOCK) {
            JSONObject item = read(id);
            if (item == null || !item.optString("state").equals("failed")) return;
            try { write(id, item.put("state", "queued").put("error", "")); }
            catch (Exception ignored) { return; }
        }
        kick();
    }

    void kick() {
        synchronized (LOCK) {
            if (server().isEmpty()) return;
            for (String id : ids()) {
                JSONObject item = read(id);
                if (item == null || item.optString("state").equals("failed")) continue;
                // No validated-internet constraint: a LAN can be reachable without internet.
                OneTimeWorkRequest request = new OneTimeWorkRequest.Builder(UploadWorker.class)
                    .setInputData(new Data.Builder().putString("id", id).build())
                    .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 15, TimeUnit.SECONDS).build();
                WorkManager.getInstance(context).enqueueUniqueWork("receipt:" + id, ExistingWorkPolicy.KEEP, request);
            }
        }
    }

    static HttpURLConnection connect(String base, String path) throws IOException {
        if (base.isEmpty()) throw new IOException("Server is not configured");
        HttpURLConnection conn = (HttpURLConnection) URI.create(base + path).toURL().openConnection();
        conn.setConnectTimeout(3500);
        conn.setReadTimeout(7000);
        conn.setInstanceFollowRedirects(false);
        return conn;
    }

    static void copy(InputStream input, OutputStream output) throws IOException {
        byte[] buffer = new byte[16384];
        int n;
        while ((n = input.read(buffer)) != -1) output.write(buffer, 0, n);
    }

    static String readText(InputStream input, int limit) throws IOException {
        java.io.ByteArrayOutputStream output = new java.io.ByteArrayOutputStream();
        byte[] buffer = new byte[16384];
        int n;
        while ((n = input.read(buffer)) != -1) {
            if (n > limit - output.size()) throw new IOException("Response too large");
            output.write(buffer, 0, n);
        }
        return new String(output.toByteArray(), StandardCharsets.UTF_8);
    }
}
