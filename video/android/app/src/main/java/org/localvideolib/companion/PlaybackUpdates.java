package org.localvideolib.companion;

import java.util.ArrayList;
import java.util.List;
import java.util.function.Consumer;

/** In-process progress notifications. Accessed only on the main thread. */
final class PlaybackUpdates {
    private static final List<Consumer<String>> listeners = new ArrayList<>();

    static void add(Consumer<String> listener) { listeners.add(listener); }
    static void remove(Consumer<String> listener) { listeners.remove(listener); }
    static void notifySaved(String origin) {
        for (var listener : listeners) listener.accept(origin);
    }
}
