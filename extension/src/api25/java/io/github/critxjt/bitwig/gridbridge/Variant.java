package io.github.critxjt.bitwig.gridbridge;

import com.bitwig.extension.controller.api.ControllerHost;
import com.bitwig.extension.controller.api.CursorDevice;
import com.bitwig.extension.controller.api.CursorTrack;
import com.bitwig.extension.controller.api.TrackBank;

import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.function.Function;

/**
 * Build variant for Bitwig 6.1.x: Controller API 25. It has its own extension
 * id and name so it can share an Extensions folder with the 6.2 build.
 */
final class Variant {
    static final int API_VERSION = 25;
    static final boolean BETA_API = false;
    static final String NAME = "Bitwig Grid Bridge (Bitwig 6.1)";
    static final UUID ID = UUID.fromString("a0483567-ce22-41f5-9f8e-6ce4d2f2a290");

    private Variant() {
    }

    static LiveFeatures liveFeatures(
            ControllerHost host, CursorTrack cursorTrack, CursorDevice cursorDevice, TrackBank trackBank,
            Function<Callable<String>, String> scheduler, HostAccess guards) {
        return new LiveFeatures() {
            private static final String UNAVAILABLE =
                    "requires the Bitwig 6.2 build of the bridge (Controller API 26); "
                            + "this is the Bitwig 6.1 build";

            @Override
            public String handle(String command, String[] parts) {
                throw new IllegalStateException(command + " " + UNAVAILABLE);
            }

            @Override
            public void appendHarmony(StringBuilder json) {
                json.append(",\"root_key\":null,\"scale\":null");
            }

            @Override
            public void setHarmony(String operation, String encodedName) {
                throw new IllegalStateException(operation + " " + UNAVAILABLE);
            }

            @Override
            public String capabilities() {
                return ",\"api_version\":25,\"launcher_clips\":false,\"clip_notes\":false"
                        + ",\"automation_lanes\":false,\"automation_points\":false"
                        + ",\"device_modulators\":false,\"song_harmony\":false,\"insert_browser\":false"
                        + ",\"arranger_clip_notes\":false";
            }
        };
    }
}
