package com.hireline.core.port;

/** The copies of the app that run on this database: one, or two for a short while when a new version takes over. */
public interface RunningCopies {

    /**
     * Runs the action if this is the only copy. Another copy that starts meanwhile waits until the action is done.
     * False, and nothing was run, when another copy is running or it can't be known right now.
     */
    boolean ifAlone(Runnable action);
}
