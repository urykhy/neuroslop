package app.pressurelog.mobile;

import android.Manifest;
import android.accounts.Account;
import android.accounts.AccountManager;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;
import com.google.gson.Gson;
import com.nextcloud.android.sso.AccountImporter;
import com.nextcloud.android.sso.Constants;
import com.nextcloud.android.sso.aidl.NextcloudRequest;
import com.nextcloud.android.sso.api.NextcloudAPI;
import com.nextcloud.android.sso.exceptions.NextcloudFilesAppNotInstalledException;
import com.nextcloud.android.sso.exceptions.NextcloudFilesAppNotSupportedException;
import com.nextcloud.android.sso.exceptions.NextcloudHttpRequestFailedException;
import com.nextcloud.android.sso.model.SingleSignOnAccount;

import org.json.JSONObject;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.concurrent.Executors;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

@CapacitorPlugin(name = "NextcloudSync", permissions = @Permission(alias = "legacyAccounts", strings = Manifest.permission.GET_ACCOUNTS))
public class NextcloudSyncPlugin extends Plugin {
    private static final String KEY = "pressure_log_nextcloud_sso_v1";
    private static final String OLD_KEY = "pressure_log_nextcloud_v1";
    private static final String FILE = "/remote.php/webdav/pressure-log-sync-v1.json";
    private static final int LIMIT = 10 * 1024 * 1024;
    private final java.util.concurrent.ExecutorService worker = Executors.newSingleThreadExecutor();
    private PluginCall pairing;
    private Account selected;
    private NextcloudAPI api; // worker thread only

    private android.content.SharedPreferences prefs() {
        return getContext().getSharedPreferences(KEY, Context.MODE_PRIVATE);
    }

    private KeyStore keyStore() throws Exception {
        var ks = KeyStore.getInstance("AndroidKeyStore");
        ks.load(null);
        return ks;
    }

    private SecretKey secret(boolean create) throws Exception {
        var existing = keyStore().getKey(KEY, null);
        if (existing instanceof SecretKey) return (SecretKey) existing;
        if (!create) throw new IllegalStateException("Saved Nextcloud access is unavailable. Reconnect in settings.");
        var generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(KEY, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
        return generator.generateKey();
    }

    private void save(SingleSignOnAccount account) throws Exception {
        var data = new JSONObject().put("name", account.name).put("userId", account.userId).put("token", account.token)
            .put("url", account.url).put("type", account.type);
        var cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, secret(true));
        var ciphertext = cipher.doFinal(data.toString().getBytes(StandardCharsets.UTF_8));
        String sealed = Base64.encodeToString(cipher.getIV(), Base64.NO_WRAP) + ":" + Base64.encodeToString(ciphertext, Base64.NO_WRAP);
        if (!prefs().edit().putString("sealed", sealed).commit()) throw new IOException();
    }

    private SingleSignOnAccount loadAccount() throws Exception {
        String encoded = prefs().getString("sealed", null);
        if (encoded == null) throw new IllegalStateException("Nextcloud is not connected.");
        String[] parts = encoded.split(":", 2);
        var cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, secret(false), new GCMParameterSpec(128, Base64.decode(parts[0], Base64.NO_WRAP)));
        var data = new JSONObject(new String(cipher.doFinal(Base64.decode(parts[1], Base64.NO_WRAP)), StandardCharsets.UTF_8));
        return new SingleSignOnAccount(data.getString("name"), data.getString("userId"), data.getString("token"), data.getString("url"), data.getString("type"));
    }

    private static JSObject info(SingleSignOnAccount account) {
        return new JSObject().put("connected", true).put("server", account.url).put("username", account.userId);
    }

    private void discardLegacyPassword() {
        var old = getContext().getSharedPreferences(OLD_KEY, Context.MODE_PRIVATE);
        if (!old.contains("sealed")) return;
        old.edit().remove("sealed").apply();
        try { keyStore().deleteEntry(OLD_KEY); } catch (Exception ignored) { /* Token and password use distinct keys. */ }
    }

    @PluginMethod public void status(PluginCall call) {
        worker.execute(() -> {
            discardLegacyPassword();
            if (!prefs().contains("sealed")) { call.resolve(new JSObject().put("connected", false)); return; }
            try { call.resolve(info(loadAccount())); }
            catch (Exception e) { call.reject("Saved Nextcloud access is unavailable. Reconnect in settings."); }
        });
    }

    @PluginMethod public void connect(PluginCall call) {
        getActivity().runOnUiThread(() -> {
            if (pairing != null) { call.reject("The Nextcloud account picker is already open."); return; }
            pairing = call;
            if (Build.VERSION.SDK_INT < 26 && getPermissionState("legacyAccounts") != PermissionState.GRANTED) {
                requestPermissionForAlias("legacyAccounts", call, "legacyAccountPermission");
            } else pickAccount();
        });
    }

    @PermissionCallback private void legacyAccountPermission(PluginCall call) {
        getActivity().runOnUiThread(() -> {
            if (pairing != call) return;
            if (getPermissionState("legacyAccounts") == PermissionState.GRANTED) pickAccount();
            else pairingError("Allow Android account access to choose a Nextcloud account.");
        });
    }

    private void pickAccount() {
        try { AccountImporter.pickNewAccount(getActivity()); }
        catch (NextcloudFilesAppNotInstalledException e) { pairingError("Install Nextcloud Files and sign in there first."); }
        catch (Exception e) { pairingError("Couldn’t open the Nextcloud account picker."); }
    }

    // AccountImporter 1.3.4 uses these two fixed request codes. Keep the token out of the
    // library's unencrypted shared preferences by reading the explicit activity's result here.
    void accountResult(int requestCode, int resultCode, Intent data) {
        if (pairing == null) return;
        if (resultCode != Activity.RESULT_OK || data == null) {
            var call = pairing;
            pairing = null; selected = null;
            call.resolve(new JSObject().put("connected", false).put("cancelled", true));
            return;
        }
        try {
            if (requestCode == AccountImporter.CHOOSE_ACCOUNT_SSO) {
                String name = data.getStringExtra(AccountManager.KEY_ACCOUNT_NAME);
                String type = data.getStringExtra(AccountManager.KEY_ACCOUNT_TYPE);
                selected = AccountImporter.getAccountForName(getContext(), name);
                if (selected == null || !selected.type.equals(type)) throw new IllegalArgumentException();
                AccountImporter.requestAuthToken(getActivity(), data);
                return;
            }
            var response = data.getBundleExtra(Constants.NEXTCLOUD_SSO);
            if (response == null || selected == null) throw new IllegalArgumentException();
            String name = response.getString(AccountManager.KEY_ACCOUNT_NAME);
            String user = response.getString(Constants.SSO_USER_ID, response.getString("username"));
            String token = response.getString(Constants.SSO_TOKEN);
            String url = response.getString(Constants.SSO_SERVER_URL);
            String type = response.getString("accountType");
            if (!selected.name.equals(name) || !selected.type.equals(type) || user == null || user.isEmpty() ||
                    token == null || token.isEmpty() || url == null || url.isEmpty()) throw new IllegalArgumentException();
            if (!"https".equalsIgnoreCase(android.net.Uri.parse(url).getScheme())) {
                pairingError("Use an HTTPS account in Nextcloud Files before syncing health data.");
                return;
            }

            var account = new SingleSignOnAccount(name, user, token, url, type);
            var call = pairing;
            pairing = null; selected = null;
            worker.execute(() -> {
                try { discardLegacyPassword(); save(account); closeApi(); call.resolve(info(account)); }
                catch (Exception e) { call.reject("Couldn’t save access to the selected Nextcloud account."); }
            });
        } catch (NextcloudFilesAppNotSupportedException e) { pairingError("Update the Nextcloud Files app and try again."); }
        catch (Exception e) { pairingError("Couldn’t connect to the selected Nextcloud account. Sign in to Nextcloud Files and try again."); }
    }

    private void pairingError(String message) {
        var call = pairing;
        pairing = null; selected = null;
        if (call != null) call.reject(message);
    }

    @PluginMethod public void disconnect(PluginCall call) {
        worker.execute(() -> {
            closeApi();
            if (prefs().edit().remove("sealed").commit()) call.resolve();
            else call.reject("Couldn’t remove the Nextcloud connection.");
        });
    }

    @PluginMethod public void read(PluginCall call) { worker.execute(() -> transfer(call, false)); }
    @PluginMethod public void write(PluginCall call) { worker.execute(() -> transfer(call, true)); }

    private void transfer(PluginCall call, boolean write) {
        try {
            var request = new NextcloudRequest.Builder().setMethod(write ? "PUT" : "GET").setUrl(FILE).setFollowRedirects(false);
            if (write) {
                boolean exists = call.getBoolean("exists", false);
                String etag = call.getString("etag", "");
                if (exists && !etag.matches("\"[^\r\n\"]+\"")) throw new IllegalStateException("Nextcloud did not provide a file version. Nothing was overwritten.");
                byte[] bytes = call.getString("text", "").getBytes(StandardCharsets.UTF_8);
                if (bytes.length > LIMIT) throw new IllegalArgumentException("The sync file is too large.");
                var headers = new HashMap<String, List<String>>();
                headers.put(exists ? "If-Match" : "If-None-Match", new ArrayList<>(List.of(exists ? etag : "*")));
                headers.put("Content-Type", new ArrayList<>(List.of("application/json; charset=utf-8")));
                request.setHeader(headers).setRequestBodyAsStream(new ByteArrayInputStream(bytes));
            }
            if (api == null) api = new NextcloudAPI(getContext().getApplicationContext(), loadAccount(), new Gson(), e -> {});
            var result = api.performNetworkRequestV2(request.build());
            if (write) {
                var body = result.getBody();
                if (body != null) body.close();
                call.resolve(new JSObject().put("retry", false));
            } else {
                var bytes = new ByteArrayOutputStream();
                try (var in = result.getBody()) {
                    byte[] buffer = new byte[8192];
                    int count;
                    while ((count = in.read(buffer)) != -1) {
                        if (bytes.size() + count > LIMIT) throw new IllegalArgumentException("The sync file is too large.");
                        bytes.write(buffer, 0, count);
                    }
                }
                String etag = null;
                for (var header : result.getPlainHeaders()) if ("etag".equalsIgnoreCase(header.getName())) { etag = header.getValue(); break; }
                call.resolve(new JSObject().put("exists", true).put("etag", etag)
                    .put("text", new String(bytes.toByteArray(), StandardCharsets.UTF_8)));
            }
        } catch (NextcloudHttpRequestFailedException e) {
            int code = e.getStatusCode();
            if (!write && code == 404) call.resolve(new JSObject().put("exists", false));
            else if (write && code == 412) call.resolve(new JSObject().put("retry", true));
            else if (code == 401 || code == 403) call.reject("Nextcloud denied access. Reconnect and allow Pressure Log in Nextcloud Files.");
            else if (code >= 300 && code < 400) call.reject("Nextcloud redirected the request. Check the server address in Nextcloud Files.");
            else call.reject("Nextcloud request failed (HTTP " + code + ").");
        } catch (IllegalArgumentException | IllegalStateException e) { call.reject(e.getMessage()); }
        catch (Exception e) {
            closeApi();
            call.reject("Couldn’t sync through Nextcloud Files. Check its connection or reconnect your account.");
        }
    }

    private void closeApi() {
        if (api != null) {
            try { api.close(); } catch (RuntimeException ignored) { /* A stopped Files app can already be unbound. */ }
            api = null;
        }
    }

    @Override protected void handleOnDestroy() {
        pairingError("The Nextcloud account picker was closed.");
        worker.execute(this::closeApi);
        worker.shutdown();
    }
}
