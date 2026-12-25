package app.daytube;

import android.content.Context;
import com.google.gson.Gson;
import com.nextcloud.android.sso.AccountImporter;
import com.nextcloud.android.sso.aidl.NextcloudRequest;
import com.nextcloud.android.sso.api.NextcloudAPI;
import com.nextcloud.android.sso.exceptions.NextcloudHttpRequestFailedException;
import com.nextcloud.android.sso.helper.SingleAccountHelper;
import com.nextcloud.android.sso.model.SingleSignOnAccount;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import org.json.JSONObject;

final class Nextcloud {
    static final int LIMIT = 2 * 1024 * 1024;
    private static final String PATH = "/remote.php/webdav/Daytube.json";

    private Nextcloud() {}

    static void clearOldDirectLogin(Context context) {
        var old = context.getSharedPreferences("nextcloud", Context.MODE_PRIVATE);
        if (old.contains("sealed")) old.edit().clear().apply();
    }

    static boolean configured(Context context) {
        return context.getSharedPreferences("daytube-sso", Context.MODE_PRIVATE).getBoolean("connected", false);
    }

    static void connect(Context context, String accountName) {
        SingleAccountHelper.commitCurrentAccount(context, accountName);
        context.getSharedPreferences("daytube-sso", Context.MODE_PRIVATE).edit().putBoolean("connected", true).apply();
    }

    static void disconnect(Context context) {
        AccountImporter.clearAllAuthTokens(context);
        context.getSharedPreferences("daytube-sso", Context.MODE_PRIVATE).edit().clear().apply();
    }

    private static SingleSignOnAccount account(Context context) throws Exception {
        if (!configured(context)) throw new IllegalStateException("Nextcloud is not connected.");
        try {
            return SingleAccountHelper.getCurrentSingleSignOnAccount(context);
        } catch (com.nextcloud.android.sso.exceptions.NextcloudFilesAppAccountNotFoundException
                | com.nextcloud.android.sso.exceptions.NoCurrentAccountSelectedException error) {
            throw new CloudError("Open Nextcloud Files and sign in, then reconnect from Daytube Settings.");
        }
    }

    private static NextcloudRequest.Builder request(String method) {
        return new NextcloudRequest.Builder().setMethod(method).setUrl(PATH).setFollowRedirects(false);
    }

    static JSONObject download(Context context) throws Exception {
        try (NextcloudAPI api = new NextcloudAPI(context.getApplicationContext(), account(context), new Gson())) {
            var response = api.performNetworkRequestV2(request("GET").build());
            try (InputStream input = response.getBody()) {
                String etag = null;
                for (var header : response.getPlainHeaders()) {
                    if ("etag".equalsIgnoreCase(header.getName())) { etag = header.getValue(); break; }
                }
                validateEtag(etag);
                return new JSONObject().put("etag", etag).put("data", new JSONObject(read(input)));
            }
        } catch (NextcloudHttpRequestFailedException error) {
            if (error.getStatusCode() == 404) return new JSONObject().put("etag", "").put("data", JSONObject.NULL);
            throw new CloudError(error.getStatusCode());
        }
    }

    static JSONObject upload(Context context, JSONObject args) throws Exception {
        String etag = args.getString("etag");
        byte[] data = args.getJSONObject("data").toString().getBytes(StandardCharsets.UTF_8);
        if (data.length > LIMIT) throw new CloudError("The Daytube backup is larger than 2 MB.");
        var headers = new HashMap<String, List<String>>();
        headers.put("Content-Type", Collections.singletonList("application/json; charset=utf-8"));
        if (etag.isEmpty()) headers.put("If-None-Match", Collections.singletonList("*"));
        else {
            validateEtag(etag);
            headers.put("If-Match", Collections.singletonList(etag));
        }
        int error = NextcloudUpload.send(context.getApplicationContext(), account(context),
                request("PUT").setHeader(headers).build(), data);
        if (error != 0 && error != 412) throw new CloudError(error);
        return new JSONObject().put("conflict", error == 412);
    }

    private static void validateEtag(String etag) throws CloudError {
        if (etag == null || !etag.matches("\"[^\"\\r\\n]{1,256}\"")) {
            throw new CloudError("Nextcloud did not provide a usable file version. Nothing was overwritten.");
        }
    }

    static String read(InputStream input) throws Exception {
        var out = new ByteArrayOutputStream();
        byte[] buffer = new byte[8192];
        for (int count; (count = input.read(buffer)) != -1;) {
            if (out.size() + count > LIMIT) throw new CloudError("The Daytube backup is larger than 2 MB.");
            out.write(buffer, 0, count);
        }
        return new String(out.toByteArray(), StandardCharsets.UTF_8);
    }

    static final class CloudError extends Exception {
        CloudError(String message) { super(message); }
        CloudError(int status) {
            this(switch (status) {
                case 401, 403 -> "Nextcloud rejected the connection. Reconnect using the Nextcloud Files app.";
                case 423 -> "The Nextcloud backup is temporarily locked.";
                default -> "Nextcloud returned HTTP " + status + ".";
            });
        }
    }
}
