package app.daytube;

import java.io.IOException;
import java.io.InputStream;
import java.io.ObjectInputStream;

final class UploadReply {
    // Files V1 sends one serialized exception (null on success), then an optional body.
    static int errorStatus(InputStream input, String httpFailure) throws IOException, ClassNotFoundException {
        Object result = new ObjectInputStream(input).readObject();
        if (result == null) return 0;
        if (result instanceof IllegalStateException error && httpFailure.equals(error.getMessage())
                && error.getCause() instanceof IllegalStateException cause) {
            String code = cause.getMessage();
            if (code != null && code.matches("[345][0-9]{2}")) return Integer.parseInt(code);
        }
        throw new IOException();
    }
}
