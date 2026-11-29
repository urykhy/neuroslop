package org.localvideolib.companion;

import static org.junit.Assert.*;

import org.junit.Test;

public class PlaybackLinkTest {
    private static final String ID = "0123456789abcdef0123456789abcdef";

    @Test public void acceptsLanAndHttpsOrigins() {
        for (String origin : new String[]{"http://192.168.1.50:8080", "http://[fd00::1]:8080", "https://video.local"}) {
            assertEquals(new PlaybackLink(origin, ID), PlaybackLink.parse(origin, ID));
        }
    }

    @Test public void normalizesServerSettingsAndOnlyAllowsSameOriginNavigation() {
        String origin = PlaybackLink.serverOrigin(" https://Video.Local:443/ ");
        assertEquals("https://video.local", origin);
        assertEquals("http://[fd00::1]:8080", PlaybackLink.serverOrigin("http://[fd00::1]:8080/"));
        assertTrue(PlaybackLink.allowsNavigation(origin, "https://video.local:443/api/status?version=1"));
        assertFalse(PlaybackLink.allowsNavigation(origin, "http://video.local"));
        assertFalse(PlaybackLink.allowsNavigation(origin, "https://video.local:8443"));
        assertFalse(PlaybackLink.allowsNavigation(origin, "https://video.local.evil.example"));
        assertFalse(PlaybackLink.allowsNavigation(origin, "https://other.example@video.local/"));
        assertFalse(PlaybackLink.allowsNavigation(origin, "file:///storage/media"));
    }

    @Test public void rejectsSuppliedPathsCredentialsAndInvalidIds() {
        for (String origin : new String[]{"file:///foo", "http:foo", "//host", "http://user@host", "http://host/extra",
                "http://host?spoof=1", "http://host#fragment", "http://host:65536"}) {
            assertThrows(origin, IllegalArgumentException.class, () -> PlaybackLink.parse(origin, ID));
        }
        assertThrows(IllegalArgumentException.class, () -> PlaybackLink.parse("http://host", "../status"));
    }
}
