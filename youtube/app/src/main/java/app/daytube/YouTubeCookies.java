package app.daytube;

import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.regex.Pattern;

final class YouTubeCookies {
    static final String KEY = "importedYouTubeCookies";
    private static final String NETSCAPE = "# Netscape HTTP Cookie File\n";
    private static final Pattern YOUTUBE = Pattern.compile("(?:[a-z0-9-]+\\.)*youtube\\.com");
    private static final Pattern PATH = Pattern.compile("/[!-~]*");
    static final Pattern SESSION = Pattern.compile("(?:^|;\\s*)(?:SAPISID|__Secure-3PAPISID|__Secure-1PAPISID)=[^;]+");
    private static final Pattern LOGIN_INFO = Pattern.compile("(?:^|;\\s*)LOGIN_INFO=[^;]+");
    private static final Pattern NAME = Pattern.compile("[a-zA-Z0-9!#$%&'*+.^_`|~-]+");
    private static final Pattern VALUE = Pattern.compile("[!-:<-~]+"); // printable ASCII except ';'

    static final class ImportError extends IllegalArgumentException {
        ImportError(String message) { super(message); }
    }

    // Keep only YouTube rows. Preserve host-only versus domain cookies and
    // path scope so yt-dlp can select the right cookies for each request.
    static String filter(String text, long now) {
        return filter(text, now, true);
    }

    private static String filter(String text, long now, boolean importing) {
        StringBuilder saved = new StringBuilder(NETSCAPE);
        boolean netscape = false, youtube = false, expired = false, root = false;
        if (text.startsWith("\ufeff")) text = text.substring(1);
        for (String line : text.split("\\r\\n|[\\r\\n]")) {
            boolean httpOnly = line.startsWith("#HttpOnly_");
            if (httpOnly) line = line.substring(10);
            else if (line.isEmpty() || line.startsWith("#")) continue;
            String[] fields = line.split("\t", -1);
            if (fields.length != 7 || !isFlag(fields[1]) || !isFlag(fields[3])) continue;
            netscape = true;
            String domain = fields[0].toLowerCase(Locale.ROOT);
            if (domain.startsWith(".")) domain = domain.substring(1);
            if (domain.length() > 253 || !YOUTUBE.matcher(domain).matches()) continue;
            boolean subdomains = Boolean.parseBoolean(fields[1]);
            youtube = true;
            if (!PATH.matcher(fields[2]).matches() || !NAME.matcher(fields[5]).matches() || !VALUE.matcher(fields[6]).matches()) continue;
            long expires;
            try { expires = fields[4].isEmpty() ? 0 : Long.parseLong(fields[4].replaceFirst("\\.\\d+$", "")); }
            catch (NumberFormatException invalid) { continue; }
            if (expires != 0 && expires <= now) {
                expired = true;
                continue;
            }
            if (fields[2].equals("/") && (domain.equals("www.youtube.com") || (subdomains && domain.equals("youtube.com")))) root = true;
            if (httpOnly) saved.append("#HttpOnly_");
            if (subdomains) saved.append('.');
            saved.append(domain).append(subdomains ? "\tTRUE\t" : "\tFALSE\t").append(fields[2])
                    .append(Boolean.parseBoolean(fields[3]) ? "\tTRUE\t" : "\tFALSE\t").append(expires)
                    .append('\t').append(fields[5]).append('\t').append(fields[6]).append('\n');
            if (saved.length() > 65536) throw new ImportError("Too many YouTube cookies. Export just one YouTube session.");
        }
        if (!importing) return saved.toString();
        if (!netscape) throw new ImportError("No Netscape cookie rows found. Export as tab-separated cookies.txt, not JSON.");
        if (!youtube) throw new ImportError("No cookies for www.youtube.com. Open YouTube in your browser and export that site’s cookies.");
        if (!root) throw new ImportError(expired
                ? "No usable YouTube cookies remain. Export a fresh copy from YouTube."
                : "No valid YouTube cookies for the site root. Export a new Netscape cookies.txt.");
        return saved.toString();
    }

    private static Map<String, String> rows(String text) {
        var result = new LinkedHashMap<String, String>();
        for (String line : text.split("\n")) {
            String[] fields = (line.startsWith("#HttpOnly_") ? line.substring(10) : line).split("\t", -1);
            if (fields.length == 7) result.put(fields[0] + "\t" + fields[2] + "\t" + fields[5], line);
        }
        return result;
    }

    // Merge per cookie, not per request. A concurrent response may have already
    // rotated one credential while leaving other rows available for updates.
    static String merge(String original, String current, String changes, long now) {
        if (!scoped(original) || !scoped(current) || changes == null || changes.length() > 65536) return current;
        var before = rows(original);
        var saved = rows(current);
        for (var entry : rows(changes).entrySet()) {
            String key = entry.getKey(), row = entry.getValue();
            if (!Objects.equals(before.get(key), saved.get(key))) continue;
            if (row.endsWith("\t")) saved.remove(key);
            else if (filter(row, now, false).equals(NETSCAPE + row + "\n")) saved.put(key, row);
        }
        try {
            return filter(String.join("\n", saved.values()), now, false);
        } catch (ImportError oversized) {
            return current;
        }
    }

    private static boolean isFlag(String value) {
        return value.equalsIgnoreCase("TRUE") || value.equalsIgnoreCase("FALSE");
    }

    static String status(String saved, long now) {
        if (saved == null) return "";
        String header = header(saved, now);
        if (header.isEmpty()) return "expired";
        return markers(header);
    }

    static boolean scoped(String saved) {
        return saved != null && saved.startsWith(NETSCAPE);
    }

    static String forResolver(String saved, long now) {
        if (!scoped(saved)) return header(saved, now); // Pre-upgrade imports.
        return header(saved, now).isEmpty() ? "" : saved;
    }

    // Match the bundled yt-dlp's local check, not a claim of server authentication.
    static String markers(String header) {
        if (header == null || header.isEmpty()) return "none";
        boolean sid = SESSION.matcher(header).find();
        boolean login = LOGIN_INFO.matcher(header).find();
        if (sid && login) return "session";
        return sid || login ? "incomplete" : "guest";
    }

    static String header(String saved, long now) {
        StringBuilder header = new StringBuilder();
        for (String row : saved.split("\n")) {
            if (scoped(saved)) {
                if (row.startsWith("#HttpOnly_")) row = row.substring(10);
                String[] fields = row.split("\t", -1);
                if (fields.length != 7 || !fields[2].equals("/")) continue;
                if (!fields[0].equals(".youtube.com") && !fields[0].equals("www.youtube.com")
                        && !fields[0].equals(".www.youtube.com")) continue;
                row = fields[4] + "\t" + fields[5] + "=" + fields[6];
            }
            int tab = row.indexOf('\t');
            if (tab < 0) continue;
            long expires = Long.parseLong(row.substring(0, tab));
            if (expires != 0 && expires <= now) continue;
            if (header.length() > 0) header.append("; ");
            header.append(row.substring(tab + 1));
        }
        return header.toString();
    }
}
