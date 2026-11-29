package org.localvideolib.companion;

import java.net.URI;
import java.util.Locale;
import java.util.regex.Pattern;

record PlaybackLink(String origin, String id) {
    private static final Pattern ID = Pattern.compile("[a-f0-9]{32}");

    static boolean validId(String id) {
        return id != null && ID.matcher(id).matches();
    }

    static PlaybackLink parse(String origin, String id) {
        if (!validId(id)) throw new IllegalArgumentException("Invalid video link.");
        return new PlaybackLink(serverOrigin(origin), id);
    }

    static String serverOrigin(String address) {
        if (address == null) throw new IllegalArgumentException("Missing library address.");
        URI uri = URI.create(address.trim());
        // Only accept a server origin. The application constructs all API paths itself.
        if (!("http".equals(uri.getScheme()) || "https".equals(uri.getScheme())) || uri.getHost() == null
                || uri.getRawUserInfo() != null || !(uri.getRawPath().isEmpty() || "/".equals(uri.getRawPath())) || uri.getRawQuery() != null
                || uri.getRawFragment() != null || uri.getPort() == 0 || uri.getPort() > 65535) {
            throw new IllegalArgumentException("Invalid library address.");
        }
        int port = uri.getPort();
        int defaultPort = "http".equals(uri.getScheme()) ? 80 : 443;
        return uri.getScheme() + "://" + uri.getHost().toLowerCase(Locale.ROOT)
                + (port == -1 || port == defaultPort ? "" : ":" + port);
    }

    static boolean allowsNavigation(String origin, String destination) {
        URI uri;
        try {
            uri = URI.create(destination);
            if (uri.getRawAuthority() == null) return false;
            return origin.equals(serverOrigin(uri.getScheme() + "://" + uri.getRawAuthority()));
        } catch (IllegalArgumentException ex) {
            return false;
        }
    }
}
