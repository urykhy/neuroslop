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
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.function.Consumer;
import java.util.function.Supplier;

final class LibraryApi {
    record Subtitle(String id, String url, String language, String label) {}
    record Release(String id, String label) {}
    enum Mode { AUTO, ORIGINAL, TRANSCODE }
    record Episode(String streamUrl, String title, List<Subtitle> subtitles, long startMillis, String nextId, boolean autoNext,
                   List<Release> alternatives, boolean conversionEnabled, String videoCodec, long durationMillis) {
        boolean convert(Mode mode, boolean decoderFailed) {
            return conversionEnabled && (mode == Mode.TRANSCODE || mode == Mode.AUTO
                    && (decoderFailed || "mpeg4".equals(videoCodec)));
        }
    }

    private final String origin;
    // Both player activities can be alive (e.g. PiP). Only reclaim a saved token
    // after its player has stopped or the process that owned it has died.
    private static final Set<String> liveTokens = new HashSet<>();
    private final Supplier<String> readToken;
    private final Consumer<String> writeToken;

    LibraryApi(String origin, Supplier<String> readToken, Consumer<String> writeToken) {
        this.origin = origin;
        this.readToken = readToken;
        this.writeToken = writeToken;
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
                subtitles.add(new Subtitle(trackId, url, language, track.isNull("label") ? language : track.getString("label")));
            }
        }

        double position = Math.min(31_536_000, Math.max(0, data.optDouble("position", 0)));
        double duration = media.optDouble("duration", 0);
        long startMillis = (duration > 0 && position >= duration) ? 0 : Math.round(position * 1000);
        String nextId = data.optString("next_id");
        if (!PlaybackLink.validId(nextId) || id.equals(nextId)) nextId = null;
        JSONObject status = request("status", null);
        boolean autoNext = nextId != null && status.getBoolean("auto_next");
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
        JSONObject video = media.optJSONObject("video");
        return new Episode(origin + "/api/stream/" + id, title, subtitles, startMillis, nextId, autoNext, alternatives,
                status.optBoolean("transcoding_enabled"), video == null ? "" : video.optString("codec"),
                duration > 0 && duration <= 31_536_000 ? Math.round(duration * 1000) : 0);
    }

    record Stream(String url, List<Subtitle> subtitles, String encoder) {}

    // All operations run in order on the player's network executor, including stop during startup.
    final class Conversion {
        private final String videoId;
        private final long offsetMillis;
        private String token;

        Conversion(String videoId, long offsetMillis) {
            this.videoId = videoId;
            this.offsetMillis = offsetMillis;
        }

        long sourcePosition(long position) { return offsetMillis + position; }

        // A growing event playlist starts at offsetMillis, not at the start of the file.
        long playlistPosition(long sourceMillis, long availableMillis) {
            long relative = sourceMillis - offsetMillis;
            return relative >= 0 && relative < availableMillis ? relative : -1;
        }

        Stream poll(List<Subtitle> subtitles) throws IOException, JSONException {
            JSONObject data;
            if (token == null) {
                var body = new JSONObject().put("profile", "hls").put("offset", offsetMillis / 1000.0);
                synchronized (liveTokens) {
                    String previous = readToken.get();
                    if (previous != null && !liveTokens.contains(previous)) body.put("replace", previous);
                }
                data = request("convert/" + videoId, body, 202);
                String id = data.getString("id");
                if (!id.matches("[0-9a-f]{32}")) throw new IOException("Invalid conversion session.");
                token = id;
                synchronized (liveTokens) {
                    liveTokens.add(token);
                    writeToken.accept(token);
                }
            } else {
                data = request("conversion/" + token, null);
            }
            if ("failed".equals(data.getString("state"))) throw new IOException(data.optString("error", "Conversion failed."));
            if (data.isNull("url")) return null;
            var shifted = new ArrayList<Subtitle>();
            for (Subtitle sub : subtitles) {
                String url = origin + "/api/converted_subtitle/" + token + "/" + sub.id();
                shifted.add(new Subtitle(sub.id(), url, sub.language(), sub.label()));
            }
            return new Stream(origin + "/api/converted/" + token + "/index.m3u8", shifted, data.optString("encoder"));
        }

        void stop() {
            if (token == null) return;
            // A new activity may start before this request finishes. The server
            // checks the exact token for both replacement and stop.
            synchronized (liveTokens) {
                liveTokens.remove(token);
            }
            try {
                request("stop_conversion/" + token, new JSONObject());
                synchronized (liveTokens) {
                    if (token.equals(readToken.get())) writeToken.accept(null);
                }
            } catch (IOException | JSONException ignored) {
                // Keep the token for a retry, even across a process restart.
            }
            token = null;
        }
    }

    void progress(String id, PlaybackProgress.Checkpoint checkpoint) throws IOException, JSONException {
        double seconds = Math.min(checkpoint.millis() / 1000.0, 31_536_000);
        request("progress/" + id, new JSONObject().put("position", seconds).put("finished", checkpoint.finished()));
    }

    private JSONObject request(String path, JSONObject body) throws IOException, JSONException {
        return request(path, body, 200);
    }

    private JSONObject request(String path, JSONObject body, int expectedStatus) throws IOException, JSONException {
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
            if (status == 409 && path.startsWith("convert/")) throw new IOException("Another conversion is active. Try again later.");
            if (status != expectedStatus) throw new IOException("Library returned HTTP " + status + ".");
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
