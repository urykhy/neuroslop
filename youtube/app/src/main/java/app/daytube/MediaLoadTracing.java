package app.daytube;

import android.os.Handler;
import android.os.SystemClock;
import android.util.Log;
import androidx.annotation.Nullable;
import androidx.annotation.OptIn;
import androidx.media3.common.C;
import androidx.media3.common.MediaItem;
import androidx.media3.common.util.UnstableApi;
import androidx.media3.datasource.DataSpec;
import androidx.media3.datasource.HttpDataSource;
import androidx.media3.exoplayer.source.LoadEventInfo;
import androidx.media3.exoplayer.source.MediaLoadData;
import androidx.media3.exoplayer.source.MediaSource;
import androidx.media3.exoplayer.source.MediaSourceEventListener;
import java.io.EOFException;
import java.io.IOException;
import java.net.ConnectException;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;
import java.util.HashMap;

/** Observes Media3 loads without changing its buffering or retry policy. */
@OptIn(markerClass = UnstableApi.class)
final class MediaLoadTracing implements MediaSourceEventListener {
    private static final String TAG = "DaytubeLoad";
    private static final int MAX_STARTS = 32;
    private static final int MAX_ERRORS = 24;
    private final StartupTiming startup;
    private final int requestId;
    private final long requestedMs;
    private final String stream;
    private final HashMap<Long, Integer> activeLoads = new HashMap<>();
    private int starts;
    private int errors;

    private MediaLoadTracing(StartupTiming startup, int requestId, long requestedMs, String stream) {
        this.startup = startup;
        this.requestId = requestId;
        this.requestedMs = requestedMs;
        this.stream = stream;
    }

    static void attach(MediaSource source, MediaItem item, Handler handler, StartupTiming startup, String stream) {
        long[] milestones = StartupTiming.milestones(item);
        if (milestones != null) {
            source.addEventListener(handler, new MediaLoadTracing(startup, StartupTiming.requestId(item), milestones[0], stream));
        }
    }

    @Override public void onLoadStarted(int windowIndex, @Nullable MediaSource.MediaPeriodId period,
                                       LoadEventInfo load, MediaLoadData data, int retryCount) {
        if (starts >= MAX_STARTS || (!activeLoads.containsKey(load.loadTaskId)
                && !startup.canTraceLoad(requestId, requestedMs))) return;
        starts++;
        activeLoads.putIfAbsent(load.loadTaskId, 0);
        report(retryCount == 0 ? "load_start" : "load_retry", load, data, " retry_count=" + retryCount);
    }

    @Override public void onLoadCompleted(int windowIndex, @Nullable MediaSource.MediaPeriodId period,
                                         LoadEventInfo load, MediaLoadData data) {
        Integer priorErrors = activeLoads.remove(load.loadTaskId);
        if (priorErrors != null) {
            report("load_end", load, data, " retries_observed=" + priorErrors);
        }
    }

    @Override public void onLoadCanceled(int windowIndex, @Nullable MediaSource.MediaPeriodId period,
                                        LoadEventInfo load, MediaLoadData data) {
        Integer priorErrors = activeLoads.remove(load.loadTaskId);
        if (priorErrors != null) {
            report("load_cancel", load, data, " prior_errors=" + priorErrors);
        }
    }

    @Override public void onLoadError(int windowIndex, @Nullable MediaSource.MediaPeriodId period,
                                     LoadEventInfo load, MediaLoadData data, IOException error, boolean wasCanceled) {
        Integer priorErrors = activeLoads.get(load.loadTaskId);
        if (priorErrors == null && (errors >= MAX_ERRORS || !startup.canTraceLoad(requestId, requestedMs))) return;
        int errorCount = priorErrors == null ? 1 : priorErrors + 1;
        if (wasCanceled) activeLoads.remove(load.loadTaskId);
        else activeLoads.put(load.loadTaskId, errorCount);
        if (errors >= MAX_ERRORS) return;
        errors++;
        var http = httpError(error);
        StartupReport history = StartupReport.find(requestId, requestedMs);
        if (http != null && history != null) {
            history.event(SystemClock.elapsedRealtime() - requestedMs, "HTTP " + http.responseCode
                    + " · " + stream + " · " + range(http.dataSpec));
        }
        report("load_error", load, data, " attempt=" + errorCount + " canceled=" + wasCanceled + describe(error),
                http == null ? load.dataSpec : http.dataSpec);
    }

    private void report(String event, LoadEventInfo load, MediaLoadData data, String extra) {
        report(event, load, data, extra, load.dataSpec);
    }

    private void report(String event, LoadEventInfo load, MediaLoadData data, String extra, DataSpec spec) {
        String kind = switch (data.dataType) {
            case C.DATA_TYPE_MEDIA -> "media";
            case C.DATA_TYPE_MEDIA_INITIALIZATION -> "init";
            case C.DATA_TYPE_MANIFEST -> "manifest";
            default -> "other";
        };
        String track = switch (data.trackType) {
            case C.TRACK_TYPE_AUDIO -> "audio";
            case C.TRACK_TYPE_VIDEO -> "video";
            case C.TRACK_TYPE_TEXT -> "text";
            default -> "unspecified";
        };
        Log.i(TAG, "request=" + requestId + " event=" + event + " elapsed_ms="
                + (SystemClock.elapsedRealtime() - requestedMs) + " load=" + load.loadTaskId
                + " source=" + stream + " track=" + track + " kind=" + kind + " load_ms=" + load.loadDurationMs
                + " bytes=" + load.bytesLoaded + " " + range(spec) + extra);
    }

    static HttpDataSource.InvalidResponseCodeException httpError(Throwable cause) {
        for (int i = 0; i < 6 && cause != null; i++, cause = cause.getCause()) {
            if (cause instanceof HttpDataSource.InvalidResponseCodeException http) return http;
        }
        return null;
    }

    private static String range(DataSpec spec) {
        return "offset_bytes=" + spec.position + " length_bytes="
                + (spec.length == C.LENGTH_UNSET ? "open" : Long.toString(spec.length));
    }

    private static String describe(IOException error) {
        // Never log exception messages, headers, DataSpec, or Uri: they can contain stream credentials.
        String phase = "";
        if (error instanceof HttpDataSource.HttpDataSourceException http) {
            phase = " phase=" + switch (http.type) {
                case HttpDataSource.HttpDataSourceException.TYPE_OPEN -> "open";
                case HttpDataSource.HttpDataSourceException.TYPE_READ -> "read";
                case HttpDataSource.HttpDataSourceException.TYPE_CLOSE -> "close";
                default -> "other";
            };
        }
        Throwable cause = error;
        for (int i = 0; i < 6 && cause != null; i++, cause = cause.getCause()) {
            if (cause instanceof HttpDataSource.InvalidResponseCodeException http) return phase + " http_status=" + http.responseCode;
            if (cause instanceof SocketTimeoutException) return phase + " reason=timeout";
            if (cause instanceof UnknownHostException) return phase + " reason=dns";
            if (cause instanceof ConnectException) return phase + " reason=connect";
            if (cause instanceof EOFException) return phase + " reason=eof";
        }
        return phase + " reason=io";
    }
}
