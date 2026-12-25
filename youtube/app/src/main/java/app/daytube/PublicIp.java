package app.daytube;

import android.net.InetAddresses;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONObject;

final class PublicIp {
    private static final int RESPONSE_LIMIT = 8192;

    private PublicIp() {}

    static JSONObject lookup() throws Exception {
        var connection = (HttpsURLConnection) URI.create("https://ifconfig.co/json").toURL().openConnection();
        connection.setInstanceFollowRedirects(false);
        connection.setConnectTimeout(8000);
        connection.setReadTimeout(8000);
        connection.setUseCaches(false);
        connection.setRequestProperty("Accept", "application/json");
        try {
            if (connection.getResponseCode() != 200) throw new IOException("IP lookup failed");
            var bytes = new ByteArrayOutputStream();
            try (var input = connection.getInputStream()) {
                byte[] chunk = new byte[1024];
                for (int count; (count = input.read(chunk)) != -1;) {
                    if (bytes.size() + count > RESPONSE_LIMIT) throw new IOException("IP lookup response too large");
                    bytes.write(chunk, 0, count);
                }
            }
            JSONObject response = new JSONObject(new String(bytes.toByteArray(), StandardCharsets.UTF_8));
            String ip = field(response, "ip");
            if (!InetAddresses.isNumericAddress(ip)) throw new IOException("Invalid IP lookup response");
            return new JSONObject().put("ip", ip).put("city", field(response, "city"))
                    .put("region", field(response, "region_name")).put("country", field(response, "country"));
        } finally {
            connection.disconnect();
        }
    }

    private static String field(JSONObject response, String key) {
        if (!(response.opt(key) instanceof String value)) return "";
        value = value.trim();
        return value.length() <= 120 && value.chars().noneMatch(Character::isISOControl) ? value : "";
    }
}
