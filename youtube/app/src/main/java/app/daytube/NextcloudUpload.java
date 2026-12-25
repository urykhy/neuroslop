package app.daytube;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.os.IBinder;
import android.os.ParcelFileDescriptor;
import com.nextcloud.android.sso.Constants;
import com.nextcloud.android.sso.FilesAppTypeRegistry;
import com.nextcloud.android.sso.aidl.IInputStreamService;
import com.nextcloud.android.sso.aidl.NextcloudRequest;
import com.nextcloud.android.sso.aidl.ParcelFileDescriptorUtil;
import com.nextcloud.android.sso.model.SingleSignOnAccount;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.ObjectOutputStream;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;

/** PUT only: Files' V2 binder concatenates headers with a possibly null HTTP 204 body.
 * Its original SSO binder handles empty bodies and still applies conditional headers. */
final class NextcloudUpload implements ServiceConnection {
    private final CompletableFuture<IInputStreamService> connected = new CompletableFuture<>();

    @Override public void onServiceConnected(ComponentName name, IBinder binder) {
        connected.complete(IInputStreamService.Stub.asInterface(binder));
    }

    @Override public void onServiceDisconnected(ComponentName name) {
        connected.completeExceptionally(new IOException());
    }

    @Override public void onBindingDied(ComponentName name) { onServiceDisconnected(name); }
    @Override public void onNullBinding(ComponentName name) { onServiceDisconnected(name); }

    static int send(Context context, SingleSignOnAccount account, NextcloudRequest request, byte[] data) throws Exception {
        var type = FilesAppTypeRegistry.getInstance().findByAccountType(account.type);
        var intent = new Intent().setClassName(type.packageId(), "com.owncloud.android.services.AccountManagerService");
        var connection = new NextcloudUpload();
        boolean bound = context.bindService(intent, connection, Context.BIND_AUTO_CREATE);
        try {
            if (!bound) throw new IOException();
            var service = connection.connected.get(10, TimeUnit.SECONDS);
            request.setAccountName(account.name);
            request.setToken(account.token);
            var encoded = new ByteArrayOutputStream();
            try (var out = new ObjectOutputStream(encoded)) { out.writeObject(request); }
            // Separate pipes keep both the request and the backup outside Binder's size limit.
            try (var metadata = pipe(encoded.toByteArray()); var body = pipe(data)) {
                var reply = service.performNextcloudRequestAndBodyStream(metadata, body);
                if (reply == null) throw new IOException();
                try (var input = new ParcelFileDescriptor.AutoCloseInputStream(reply)) {
                    return UploadReply.errorStatus(input, Constants.EXCEPTION_HTTP_REQUEST_FAILED);
                }
            }
        } finally {
            context.unbindService(connection);
        }
    }

    private static ParcelFileDescriptor pipe(byte[] bytes) throws IOException {
        return ParcelFileDescriptorUtil.pipeFrom(new ByteArrayInputStream(bytes), thread -> {});
    }
}
