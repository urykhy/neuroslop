package org.localvideolib.companion;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

final class LibraryApi {
    record Subtitle(String url, String language, String label) {}
    record Release(String id, String label) {}
    record Episode(String streamUrl, String title, List<Subtitle> subtitles, long startMillis, String nextId, boolean autoNext,
                   List<Release> alternatives) {}

    private final String origin;

    LibraryApi(String origin) {
        this.origin = origin;
    }

    Episode episode(String id) throws IOException, JSONException {
        JSONObject data = request("video/" + id, null);
        JSONObject media = data.getJSONObject("media");
        if (!media.isNull("error")) throw new IOException(media.getString("error"));

        String title = data.optString("filename", id);
        var subtitles = new ArrayList<Subtitle>();
        JSONArray tracks = media.optJSONArray("subtitles");
        for (int i = 0; tracks != null && i < tracks.length(); i++) {
            JSONObject track = tracks.getJSONObject(i);
            String trackId = track.optString("id");
            if (track.optBoolean("supported") && trackId.matches("[es][0-9]+")) {
                String url = origin + "/api/subtitle/" + id + "/" + trackId;
                String language = track.optString("language", "und");
                subtitles.add(new Subtitle(url, language, track.isNull("label") ? language : track.getString("label")));
            }
        }

        double position = Math.min(31_536_000, Math.max(0, data.optDouble("position", 0)));
        double duration = media.optDouble("duration", 0);
        long startMillis = (duration > 0 && position >= duration) ? 0 : Math.round(position * 1000);
        String nextId = data.optString("next_id");
        if (!PlaybackLink.validId(nextId) || id.equals(nextId)) nextId = null;
        boolean autoNext = nextId != null && request("status", null).getBoolean("auto_next");
        var alternatives = new ArrayList<Release>();
        JSONArray variants = data.optJSONArray("variants");
        for (int i = 0; variants != null && i < variants.length(); i++) {
            JSONObject variant = variants.getJSONObject(i);
            String variantId = variant.optString("id");
            if (!PlaybackLink.validId(variantId) || id.equals(variantId)) continue;
            String label = variant.optString("source", variant.optString("filename", variantId));
            if (!variant.isNull("quality")) label += " · " + variant.getString("quality");
            alternatives.add(new Release(variantId, label));
        }
        return new Episode(origin + "/api/stream/" + id, title, subtitles, startMillis, nextId, autoNext, alternatives);
    }

    void progress(String id, PlaybackProgress.Checkpoint checkpoint) throws IOException, JSONException {
        double seconds = Math.min(checkpoint.millis() / 1000.0, 31_536_000);
        request("progress/" + id, new JSONObject().put("position", seconds).put("finished", checkpoint.finished()));
    }

    private JSONObject request(String path, JSONObject body) throws IOException, JSONException {
        var connection = (HttpURLConnection) new URL(origin + "/api/" + path).openConnection();
        try {
            connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(6000);
            connection.setReadTimeout(10000);
            connection.setUseCaches(false);
            connection.setRequestProperty("Accept", "application/json");
            if (body != null) {
                byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
                connection.setRequestMethod("POST");
                connection.setRequestProperty("Content-Type", "application/json");
                connection.setDoOutput(true);
                connection.setFixedLengthStreamingMode(bytes.length);
                try (OutputStream out = connection.getOutputStream()) {
                    out.write(bytes);
                }
            }
            int status = connection.getResponseCode();
            if (status != 200) throw new IOException("Library returned HTTP " + status + ".");
            try (InputStream in = connection.getInputStream(); var out = new ByteArrayOutputStream()) {
                byte[] buffer = new byte[8192];
                for (int n; (n = in.read(buffer)) != -1;) {
                    if (out.size() + n > 4 * 1024 * 1024) throw new IOException("Library response is too large.");
                    out.write(buffer, 0, n);
                }
                return new JSONObject(new String(out.toByteArray(), StandardCharsets.UTF_8));
            }
        } finally {
            connection.disconnect();
        }
    }
}
