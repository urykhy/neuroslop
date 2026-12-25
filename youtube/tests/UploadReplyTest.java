package app.daytube;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.ObjectOutputStream;

public final class UploadReplyTest {
    private static byte[] reply(Object error) throws IOException {
        var buffer = new ByteArrayOutputStream();
        try (var out = new ObjectOutputStream(buffer)) { out.writeObject(error); }
        return buffer.toByteArray();
    }

    private static int status(byte[] bytes) throws Exception {
        return UploadReply.errorStatus(new ByteArrayInputStream(bytes), "CE_5");
    }

    public static void main(String[] args) throws Exception {
        assert status(reply(null)) == 0 : "204 has no body after the success marker";
        for (int code : new int[]{403, 412, 423, 500}) {
            var failure = new IllegalStateException("CE_5", new IllegalStateException(String.valueOf(code)));
            assert status(reply(failure)) == code : code;
        }
        for (byte[] bytes : new byte[][]{new byte[0], reply("unexpected"), reply(new IllegalStateException("CE_5")),
                reply(new IllegalStateException("other", new IllegalStateException("412")))}) {
            try {
                status(bytes);
                throw new AssertionError("Unexpected reply accepted");
            } catch (IOException expected) { }
        }
    }
}
