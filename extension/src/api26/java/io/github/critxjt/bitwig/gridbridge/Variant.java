package io.github.critxjt.bitwig.gridbridge;

import com.bitwig.extension.controller.api.ControllerHost;
import com.bitwig.extension.controller.api.CursorDevice;
import com.bitwig.extension.controller.api.CursorTrack;
import com.bitwig.extension.controller.api.TrackBank;

import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.function.Function;

/** Build variant for Bitwig 6.2: Controller API 26 with the beta-API flag. */
final class Variant {
    static final int API_VERSION = 26;
    static final boolean BETA_API = true;
    static final String NAME = "Bitwig Grid Bridge";
    static final UUID ID = UUID.fromString("1c2d6d57-0d14-4d4d-9f2d-2a67bf7d89b1");

    private Variant() {
    }

    static LiveFeatures liveFeatures(
            ControllerHost host, CursorTrack cursorTrack, CursorDevice cursorDevice, TrackBank trackBank,
            Function<Callable<String>, String> scheduler, HostAccess guards) {
        return new LiveAccess(host, cursorTrack, cursorDevice, trackBank, scheduler, guards);
    }
}
