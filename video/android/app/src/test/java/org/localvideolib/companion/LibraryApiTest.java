package org.localvideolib.companion;

import static org.junit.Assert.*;

import okhttp3.mockwebserver.MockResponse;
import okhttp3.mockwebserver.MockWebServer;

import org.json.JSONObject;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;

import java.io.IOException;
import java.util.concurrent.atomic.AtomicReference;

public class LibraryApiTest {
    private static final String FIRST = "11111111111111111111111111111111";
    private static final String NEXT = "22222222222222222222222222222222";
    private MockWebServer server;
    private String origin;
    private LibraryApi api;
    private final AtomicReference<String> savedToken = new AtomicReference<>();

    @Before public void startServer() throws IOException {
        server = new MockWebServer();
        server.start();
        origin = "http://127.0.0.1:" + server.getPort();
        api = new LibraryApi(origin, savedToken::get, savedToken::set);
    }

    @After public void stopServer() throws IOException {
        server.shutdown();
    }

    @Test public void opensOriginalWithSavedPositionAndServerChosenNextVideo() throws Exception {
        episode(12.345);
        server.enqueue(new MockResponse().setBody("{\"auto_next\":true}"));
        var result = api.episode(FIRST);
        assertEquals(origin + "/api/stream/" + FIRST, result.streamUrl());
        assertEquals("Sample S01E01.mp4", result.title());
        assertEquals(12_345, result.startMillis());
        assertEquals(90_000, result.durationMillis());
        assertEquals(NEXT, result.nextId());
        assertTrue(result.autoNext());
        assertEquals(1, result.subtitles().size());
        assertEquals(origin + "/api/subtitle/" + FIRST + "/s0", result.subtitles().get(0).url());
        assertEquals(1, result.alternatives().size());
        assertEquals(new LibraryApi.Release(NEXT, "media/Alternate.mkv · 720p · H.264"), result.alternatives().get(0));
        assertEquals("/api/video/" + FIRST, server.takeRequest().getPath());
        assertEquals("/api/status", server.takeRequest().getPath());
    }

    @Test public void retainsManualNextWhenAutoNextIsDisabled() throws Exception {
        episode(90);
        server.enqueue(new MockResponse().setBody("{\"auto_next\":false}"));
        var result = api.episode(FIRST);
        assertEquals(0, result.startMillis());
        assertEquals(NEXT, result.nextId());
        assertFalse(result.autoNext());
    }

    @Test public void rejectsASelfReferentialNextEpisode() throws Exception {
        episode(12, FIRST);
        server.enqueue(new MockResponse().setBody("{}"));
        var result = api.episode(FIRST);
        assertNull(result.nextId());
        assertFalse(result.autoNext());
        assertFalse(result.convert(LibraryApi.Mode.AUTO, true));
        assertFalse(result.convert(LibraryApi.Mode.TRANSCODE, false));
    }

    @Test public void autoConvertsMpeg4BeforeDistortionButOnlyRetriesH264AfterDecoderFailure() throws Exception {
        for (String codec : new String[]{"mpeg4", "h264"}) {
            server.enqueue(new MockResponse().setBody("""
                    {"media":{"video":{"codec":"%s"},"audio":[{"codec":"ac3"}]}}
                    """.formatted(codec)));
            server.enqueue(new MockResponse().setBody("{\"transcoding_enabled\":true}"));
            var video = api.episode(FIRST);
            assertEquals(0, video.durationMillis());
            assertEquals(codec.equals("mpeg4"), video.convert(LibraryApi.Mode.AUTO, false));
            assertTrue(video.convert(LibraryApi.Mode.AUTO, true));
            assertFalse(video.convert(LibraryApi.Mode.ORIGINAL, true));
            assertTrue(video.convert(LibraryApi.Mode.TRANSCODE, false));
        }
    }

    @Test public void conversionUsesSourceTimelineAndStopsOnlyItsOwnJob() throws Exception {
        server.enqueue(new MockResponse().setResponseCode(202).setBody("""
                {"id":"%s","state":"working","url":null}
                """.formatted(NEXT)));
        server.enqueue(new MockResponse().setBody("""
                {"id":"%s","state":"working","url":"/api/converted/%s/index.m3u8","encoder":"h264_nvenc"}
                """.formatted(NEXT, NEXT)));
        server.enqueue(new MockResponse().setBody("{}"));
        var job = api.new Conversion(FIRST, 12_345);
        var tracks = java.util.List.of(new LibraryApi.Subtitle("s0", "original", "en", "English"));
        assertNull(job.poll(tracks));
        var start = server.takeRequest();
        assertEquals("/api/convert/" + FIRST, start.getPath());
        var body = new JSONObject(start.getBody().readUtf8());
        assertEquals("hls", body.getString("profile"));
        assertEquals(12.345, body.getDouble("offset"), 0.001);
        assertFalse(body.has("replace"));
        var stream = job.poll(tracks);
        assertEquals("/api/conversion/" + NEXT, server.takeRequest().getPath());
        assertEquals(origin + "/api/converted/" + NEXT + "/index.m3u8", stream.url());
        assertEquals(origin + "/api/converted_subtitle/" + NEXT + "/s0", stream.subtitles().get(0).url());
        assertEquals("h264_nvenc", stream.encoder());
        assertEquals(16_345, job.sourcePosition(4000));
        job.stop();
        assertEquals("/api/stop_conversion/" + NEXT, server.takeRequest().getPath());
    }

    @Test public void busyServerDoesNotCancelAnotherClientsConversion() throws Exception {
        server.enqueue(new MockResponse().setResponseCode(409));
        var job = api.new Conversion(FIRST, 0);
        assertThrows(IOException.class, () -> job.poll(java.util.List.of()));
        job.stop();
        assertEquals(1, server.getRequestCount());
    }

    @Test public void reclaimsAnAbandonedJobButNotOneStillPlayingInAnotherActivity() throws Exception {
        savedToken.set(FIRST); // Saved by the previous process before it was killed.
        server.enqueue(new MockResponse().setResponseCode(202).setBody("""
                {"id":"%s","state":"working","url":null}
                """.formatted(NEXT)));
        server.enqueue(new MockResponse().setResponseCode(409));
        server.enqueue(new MockResponse().setBody("{}"));
        var job = api.new Conversion(FIRST, 0);
        assertNull(job.poll(java.util.List.of()));
        assertEquals(FIRST, new JSONObject(server.takeRequest().getBody().readUtf8()).getString("replace"));
        assertEquals(NEXT, savedToken.get());

        var other = new LibraryApi(origin, savedToken::get, savedToken::set);
        var competing = other.new Conversion(NEXT, 0);
        assertThrows(IOException.class, () -> competing.poll(java.util.List.of()));
        assertFalse(new JSONObject(server.takeRequest().getBody().readUtf8()).has("replace"));
        competing.stop();
        assertEquals(NEXT, savedToken.get());
        job.stop();
        assertEquals("/api/stop_conversion/" + NEXT, server.takeRequest().getPath());
        assertNull(savedToken.get());
    }

    @Test public void failedStopPreservesTheTokenForTheNextAttempt() throws Exception {
        server.enqueue(new MockResponse().setResponseCode(202).setBody("""
                {"id":"%s","state":"working","url":null}
                """.formatted(NEXT)));
        server.enqueue(new MockResponse().setResponseCode(503));
        server.enqueue(new MockResponse().setResponseCode(409));
        var job = api.new Conversion(FIRST, 0);
        job.poll(java.util.List.of());
        job.stop();
        server.takeRequest();
        server.takeRequest();
        assertEquals(NEXT, savedToken.get());
        var retry = api.new Conversion(FIRST, 0);
        assertThrows(IOException.class, () -> retry.poll(java.util.List.of()));
        assertEquals(NEXT, new JSONObject(server.takeRequest().getBody().readUtf8()).getString("replace"));
    }

    @Test public void sourceTimeSeeksStayInsideTheGeneratedPlaylistOrRequestANewOffset() {
        var job = api.new Conversion(FIRST, 12_345);
        assertEquals(-1, job.playlistPosition(12_344, 5000));
        assertEquals(0, job.playlistPosition(12_345, 5000));
        assertEquals(4999, job.playlistPosition(17_344, 5000));
        assertEquals(-1, job.playlistPosition(17_345, 5000));
        assertEquals(5000, job.playlistPosition(17_345, 6000));
    }

    @Test public void postsResumeAndCompletionToExistingProgressEndpoint() throws Exception {
        server.enqueue(new MockResponse().setBody("{}"));
        server.enqueue(new MockResponse().setBody("{}"));
        api.progress(FIRST, new PlaybackProgress.Checkpoint(12_345, false));
        var saved = server.takeRequest();
        assertEquals("/api/progress/" + FIRST, saved.getPath());
        assertEquals("POST", saved.getMethod());
        assertEquals("application/json", saved.getHeader("Content-Type"));
        var body = new JSONObject(saved.getBody().readUtf8());
        assertEquals(12.345, body.getDouble("position"), 0.001);
        assertFalse(body.getBoolean("finished"));
        api.progress(FIRST, new PlaybackProgress.Checkpoint(90_000, true));
        assertTrue(new JSONObject(server.takeRequest().getBody().readUtf8()).getBoolean("finished"));
    }

    private void episode(double position) {
        episode(position, NEXT);
    }

    private void episode(double position, String next) {
        server.enqueue(new MockResponse().setBody("""
                {"filename":"Sample S01E01.mp4", "position":%s, "next_id":"%s", "variants":[
                  {"id":"%s", "source":"media/Sample S01E01.mp4"},
                  {"id":"%s", "source":"media/Alternate.mkv", "quality":"720p · H.264"},
                  {"id":"invalid"}
                ], "media":{
                  "duration":90, "error":null, "subtitles":[
                    {"id":"s0", "supported":true, "language":"en"},
                    {"id":"e1", "supported":false, "language":"en"}]
                }}
                """.formatted(position, next, FIRST, NEXT)));
    }
}
