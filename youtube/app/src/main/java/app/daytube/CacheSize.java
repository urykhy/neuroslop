package app.daytube;

import android.content.Context;
import java.io.IOException;
import java.nio.file.FileVisitResult;
import java.nio.file.Files;
import java.nio.file.NoSuchFileException;
import java.nio.file.Path;
import java.nio.file.SimpleFileVisitor;
import java.nio.file.attribute.BasicFileAttributes;

final class CacheSize extends SimpleFileVisitor<Path> {
    private long bytes;

    static long measure(Context context) throws IOException {
        CacheSize tally = new CacheSize();
        Files.walkFileTree(context.getCacheDir().toPath(), tally);
        Files.walkFileTree(context.getCodeCacheDir().toPath(), tally);
        Files.walkFileTree(context.getNoBackupFilesDir().toPath().resolve("deno"), tally);
        return tally.bytes;
    }

    @Override public FileVisitResult visitFile(Path file, BasicFileAttributes attributes) {
        if (attributes.isRegularFile()) bytes += attributes.size();
        return FileVisitResult.CONTINUE;
    }

    @Override public FileVisitResult visitFileFailed(Path file, IOException error) throws IOException {
        if (error instanceof NoSuchFileException) return FileVisitResult.CONTINUE;
        throw error;
    }
}
