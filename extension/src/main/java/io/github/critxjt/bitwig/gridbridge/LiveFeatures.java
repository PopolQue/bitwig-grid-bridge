package io.github.critxjt.bitwig.gridbridge;

import java.util.Set;

/**
 * Features that need a newer Controller API than the shared code compiles
 * against. Each build variant supplies an implementation through
 * {@link Variant#liveFeatures}: the Bitwig 6.2 build (API 26) implements them,
 * the Bitwig 6.1 build (API 25) rejects them with an explanation.
 */
interface LiveFeatures {
    /** Bridge commands owned by this feature set, in every variant. */
    Set<String> COMMANDS = Set.of(
            "clip-slots", "clip-create", "clip-notes", "clip-notes-write", "clip-edit",
            "automation-lanes", "modulation-sources", "modulator-catalog",
            "modulator-insert", "browser-open", "browser-state", "browser-control",
            "arranger-clip", "arranger-notes", "arranger-notes-write", "arranger-clip-edit");

    /** Handles one of {@link #COMMANDS}; schedules its own host tasks. */
    String handle(String command, String[] parts);

    /** Appends project root key/scale fields to a transport-state object (host thread). */
    void appendHarmony(StringBuilder json);

    /** Sets the root key ("root-key") or scale ("scale") by base64url name (host thread). */
    void setHarmony(String operation, String encodedName);

    /** JSON capability fragment starting with a comma. */
    String capabilities();
}
