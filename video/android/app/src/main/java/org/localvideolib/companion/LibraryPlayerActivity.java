package org.localvideolib.companion;

/** Internal entry point; browsable links still go through PlayerActivity's confirmation. */
public final class LibraryPlayerActivity extends PlayerActivity {
    @Override protected boolean openedByLibrary() { return true; }
}
