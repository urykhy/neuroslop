package org.localvideolib.companion;

import static org.junit.Assert.*;

import okhttp3.mockwebserver.MockResponse;
import okhttp3.mockwebserver.MockWebServer;

import org.json.JSONObject;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;

import java.io.IOException;

public class LibraryApiTest {
    private static final String FIRST = "11111111111111111111111111111111";
    private static final String NEXT = "22222222222222222222222222222222";
    private MockWebServer server;
    private String origin;
    private LibraryApi api;

    @Before public void startServer() throws IOException {
        server = new MockWebServer();
        server.start();
        origin = "http://127.0.0.1:" + server.getPort();
        api = new LibraryApi(origin);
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
        var result = api.episode(FIRST);
        assertNull(result.nextId());
        assertFalse(result.autoNext());
        assertEquals(1, server.getRequestCount());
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
