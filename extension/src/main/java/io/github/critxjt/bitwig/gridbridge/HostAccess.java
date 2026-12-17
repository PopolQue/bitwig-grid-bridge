package io.github.critxjt.bitwig.gridbridge;

import com.bitwig.extension.controller.api.Application;
import com.bitwig.extension.controller.api.BooleanValue;
import com.bitwig.extension.controller.api.Channel;
import com.bitwig.extension.controller.api.Device;
import com.bitwig.extension.controller.api.DeviceBank;
import com.bitwig.extension.controller.api.IntegerValue;
import com.bitwig.extension.controller.api.Parameter;
import com.bitwig.extension.controller.api.Project;
import com.bitwig.extension.controller.api.Send;
import com.bitwig.extension.controller.api.SendBank;
import com.bitwig.extension.controller.api.StringValue;
import com.bitwig.extension.controller.api.TimeSignatureValue;
import com.bitwig.extension.controller.api.Track;
import com.bitwig.extension.controller.api.TrackBank;
import com.bitwig.extension.controller.api.Transport;
import com.bitwig.extension.controller.api.CursorDevice;
import com.bitwig.extension.controller.api.CursorRemoteControlsPage;
import com.bitwig.extension.controller.api.CursorTrack;
import com.bitwig.extension.controller.api.ControllerHost;
import com.bitwig.extension.controller.api.InsertionPoint;
import com.bitwig.extension.controller.api.RangedValue;
import com.bitwig.extension.controller.api.Value;

import java.lang.ref.WeakReference;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.Locale;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.function.Function;

/**
 * Public Controller API 26 access for the song, mix, track, and selected-device
 * protocol families.
 *
 * <p>This class itself does not reflect into private Bitwig implementation
 * members.  Controller API 26 exposes a UUID-like {@link Channel#channelId()}
 * for tracks/channels, while the installed native proxy additionally exposes
 * the public inherited {@code getDeepestTarget()} identity through a
 * document-thread read.  Device inventory still reports public
 * position/name/type fingerprints; destructive selected-device guards bind to
 * bounded process-local weak native-target identities and fail closed when they
 * cannot be observed.  Insertion and deletion delegate to the verified
 * document-thread guard in {@link GridGraphAccess}, which rechecks native
 * identities before using the native undo-capable operation.</p>
 *
 * <p>The supplied scheduler owns the host-thread hop and returns the callable's
 * JSON string.  Every command in this class is evaluated through that scheduler
 * so public getters and setters are kept on Bitwig's host thread.</p>
 */
public final class HostAccess {
    private static final int DEVICE_WINDOW_CAPACITY = 16;
    private static final int MAX_TRACK_COUNT = 64;
    private static final double VALUE_EPSILON = 1.0e-9;
    private static final ThreadLocal<MessageDigest> DIGEST = ThreadLocal.withInitial(() -> {
        try {
            return MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException error) {
            throw new IllegalStateException("SHA-256 is unavailable", error);
        }
    });

    private final CursorTrack cursorTrack;
    private final CursorDevice cursorDevice;
    private final TrackBank trackBank;
    private final Application application;
    private final Project project;
    private final Transport transport;
    private final Track rootTrack;
    private final Method deepestTargetMethod;
    private final Method trackDeepestTargetMethod;
    private final Method rootDeepestTargetMethod;
    private WeakReference<Object> nativeSelectionTarget = new WeakReference<>(null);
    private String nativeSelectionIdentity;
    private boolean nativeSelectionObservationAvailable;
    private WeakReference<Object> nativeTrackTarget = new WeakReference<>(null);
    private String nativeTrackIdentity;
    private boolean nativeTrackObservationAvailable;
    private WeakReference<Object> nativeDocumentTarget = new WeakReference<>(null);
    private String nativeDocumentGeneration;
    private boolean nativeDocumentObservationAvailable;
    private final DeviceBank siblingDevices;
    private final Function<Callable<String>, String> scheduler;
    private final LiveFeatures live;
    private final ProjectAccess projectFeatures;

    /**
     * Creates public host access.  The proxies are created during extension
     * initialization, before the parent starts dispatching client commands.
     */
    public HostAccess(
            ControllerHost host,
            CursorTrack cursorTrack,
            CursorDevice cursorDevice,
            CursorRemoteControlsPage remotePage,
            TrackBank trackBank,
            Application application,
            Project project,
            Function<Callable<String>, String> scheduler) {
        if (host == null || cursorTrack == null || cursorDevice == null || trackBank == null
                || remotePage == null || application == null || project == null || scheduler == null) {
            throw new IllegalArgumentException("HostAccess requires non-null host proxies and scheduler");
        }
        this.cursorTrack = cursorTrack;
        this.cursorDevice = cursorDevice;
        this.trackBank = trackBank;
        this.application = application;
        this.project = project;
        this.scheduler = scheduler;
        this.transport = host.createTransport();
        this.rootTrack = rootTrack(project);
        this.deepestTargetMethod = findDeepestTargetMethod(cursorDevice);
        this.trackDeepestTargetMethod = findDeepestTargetMethod(cursorTrack);
        this.rootDeepestTargetMethod = findDeepestTargetMethod(rootTrack);
        this.siblingDevices = cursorDevice.createSiblingsDeviceBank(DEVICE_WINDOW_CAPACITY);
        markInterested();
        this.live = Variant.liveFeatures(host, cursorTrack, cursorDevice, trackBank, scheduler, this);
        this.projectFeatures = new ProjectAccess(
                host, trackBank, cursorDevice, remotePage, application, transport, scheduler, this);
    }

    /**
     * Returns whether a first command token belongs to this helper.  The
     * method also accepts a complete command line because the parent may ask
     * before splitting its socket request.
     */
    public boolean handles(String command) {
        if (command == null) {
            return false;
        }
        String trimmed = command.trim();
        if (trimmed.isEmpty()) {
            return false;
        }
        String token = trimmed;
        int separator = trimmed.indexOf(' ');
        if (separator >= 0) {
            token = trimmed.substring(0, separator);
        }
        separator = token.indexOf('\t');
        if (separator >= 0) {
            token = token.substring(0, separator);
        }
        String lowered = lower(token);
        return handlesToken(token) || LiveFeatures.COMMANDS.contains(lowered)
                || ProjectAccess.COMMANDS.contains(lowered);
    }

    /**
     * Dispatches one already split command.  Unknown command families are
     * rejected rather than being treated as an arbitrary host action.
     */
    public String handle(String[] parts) {
        if (parts == null || parts.length == 0 || parts[0] == null || parts[0].isEmpty()) {
            throw new IllegalArgumentException("empty host command");
        }
        String command = lower(parts[0]);
        if (LiveFeatures.COMMANDS.contains(command)) {
            // Live commands schedule their own host tasks: some must wait for
            // Bitwig to publish state between tasks (clip binding, browser).
            return live.handle(command, parts);
        }
        if (ProjectAccess.COMMANDS.contains(command)) {
            return projectFeatures.handle(command, parts);
        }
        if (!handlesToken(command)) {
            throw new IllegalArgumentException("unsupported host command: " + parts[0]);
        }
        return scheduler.apply(() -> dispatch(command, parts));
    }

    /**
     * Returns the current public selection metadata as a JSON object.  This is
     * a host-thread read and intentionally contains no mutation capability.
     */
    public String selectionMetadata() {
        return scheduler.apply(this::selectionMetadataOnHost);
    }

    private String dispatch(String command, String[] parts) {
        return switch (command) {
            case "song-state" -> {
                exact(parts, 1, "song-state takes no arguments");
                yield songStateCommand();
            }
            case "song-transport" -> songTransport(parts, 1);
            case "track-state" -> trackState(parts, 1);
            case "mix-state" -> mixState(parts, 1);
            case "mix-set" -> mixSet(parts, 1);
            case "devices" -> {
                exact(parts, 1, "devices takes no arguments");
                yield devicesCommand();
            }
            case "device-remove" -> deviceRemove(parts, 1);
            case "device-insert" -> deviceInsert(parts, 1);
            default -> throw new IllegalArgumentException("unsupported host command: " + command);
        };
    }

    private static boolean handlesToken(String token) {
        if (token == null) {
            return false;
        }
        return switch (lower(token)) {
            case "song-state",
                    "song-transport",
                    "track-state",
                    "mix-state",
                    "mix-set",
                    "devices",
                    "device-remove",
                    "device-insert" -> true;
            default -> false;
        };
    }

    private String songStateCommand() {
        String projectToken = projectToken();
        String documentGeneration = nativeDocumentGeneration;
        StringBuilder result = new StringBuilder(8192);
        result.append("{\"ok\":true");
        result.append(",\"project_exists\":").append(projectExists());
        result.append(",\"project_name\":").append(json(readString(application.projectName())));
        result.append(",\"project_modified\":").append(readBoolean(project.isModified()));
        result.append(",\"project_token\":").append(json(projectToken));
        result.append(",\"project_identity_source\":\"public_root_track_channel_id+process_local_native_generation\"");
        result.append(",\"native_document_generation\":").append(json(documentGeneration));
        result.append(",\"native_document_generation_available\":")
                .append(nativeDocumentObservationAvailable && documentGeneration != null);
        result.append(",\"native_document_generation_scope\":\"process-local\"");
        result.append(",\"native_document_identity_available\":")
                .append(nativeDocumentObservationAvailable && documentGeneration != null);
        result.append(",\"root_track\":").append(trackIdentity(rootTrack));
        result.append(",\"selected_track\":").append(trackIdentity(cursorTrack));
        result.append(",\"tracks\":[");
        int count = trackCapacity();
        boolean first = true;
        for (int index = 0; index < count; index++) {
            Track track = trackBank.getItemAt(index);
            if (!first) {
                result.append(',');
            }
            first = false;
            result.append(trackStateObject(track, index));
        }
        result.append(']');
        result.append(",\"track_bank_capacity\":").append(trackBank.getCapacityOfBank());
        result.append(",\"track_bank_item_count\":").append(readInteger(trackBank.itemCount()));
        result.append(",\"transport\":").append(transportState());
        result.append(",\"recording\":").append(recordingState());
        result.append(",\"capabilities\":").append(songCapabilities());
        return result.append('}').toString();
    }

    private String songTransport(String[] parts, int argumentOffset) {
        exactAtLeast(parts, argumentOffset + 2,
                "song-transport requires PROJECT_TOKEN OPERATION");
        String token = parts[argumentOffset];
        String operation = lower(parts[argumentOffset + 1]);
        int valueOffset = argumentOffset + 2;
        requireProjectToken(token);
        switch (operation) {
            case "play", "continue", "restart" -> {
                exact(parts, valueOffset, "transport playback operation takes no value");
                if (recordingState()) {
                    throw new IllegalStateException("playback is rejected while recording");
                }
                if (operation.equals("play")) {
                    transport.play();
                } else if (operation.equals("continue")) {
                    transport.continuePlayback();
                } else {
                    transport.restart();
                }
            }
            case "stop" -> {
                exact(parts, valueOffset, "transport stop takes no value");
                transport.stop();
            }
            case "seek" -> {
                exact(parts, valueOffset + 1, "seek requires POSITION_BEATS");
                double position = finiteDouble(parts[valueOffset], "position_beats");
                if (position < 0.0 || position > 24576.0) {
                    throw new IllegalArgumentException("position_beats must be between 0 and 24576");
                }
                if (recordingState()) {
                    throw new IllegalStateException("seek is rejected while recording");
                }
                transport.setPosition(position);
            }
            case "tempo" -> {
                exact(parts, valueOffset + 1, "tempo requires BPM");
                double tempo = finiteDouble(parts[valueOffset], "tempo");
                if (tempo < 40.0 || tempo > 220.0) {
                    throw new IllegalArgumentException("tempo must be between 40 and 220 BPM");
                }
                if (recordingState()) {
                    throw new IllegalStateException("tempo is rejected while recording");
                }
                transport.tempo().setRaw(tempo);
            }
            case "meter" -> {
                exact(parts, valueOffset + 1, "meter requires NUMERATOR/DENOMINATOR");
                Meter meter = parseMeter(parts[valueOffset]);
                if (recordingState()) {
                    throw new IllegalStateException("meter is rejected while recording");
                }
                transport.timeSignature().set(meter.text());
            }
            case "loop" -> {
                if (parts.length != valueOffset + 1 && parts.length != valueOffset + 3) {
                    throw new IllegalArgumentException(
                            "loop requires ENABLED and optional START_BEATS DURATION_BEATS");
                }
                boolean enabled = parseBoolean(parts[valueOffset], "enabled");
                boolean hasRange = parts.length == valueOffset + 3;
                double start = 0.0;
                double duration = 0.0;
                if (hasRange) {
                    start = finiteDouble(parts[valueOffset + 1], "start_beats");
                    duration = finiteDouble(parts[valueOffset + 2], "duration_beats");
                    if (start < 0.0 || duration <= 0.0 || start + duration > 24576.0) {
                        throw new IllegalArgumentException(
                                "loop range must be start >= 0, duration > 0, and end <= 24576");
                    }
                    if (transport.isPlaying().get()) {
                        throw new IllegalStateException("loop range changes require stopped transport");
                    }
                }
                if (recordingState()) {
                    throw new IllegalStateException("loop is rejected while recording");
                }
                if (hasRange) {
                    transport.arrangerLoopStart().set(start);
                    transport.arrangerLoopDuration().set(duration);
                }
                transport.isArrangerLoopEnabled().set(enabled);
            }
            case "root-key", "scale" -> {
                exact(parts, valueOffset + 1, operation + " requires a base64url NAME");
                if (recordingState()) {
                    throw new IllegalStateException(operation + " is rejected while recording");
                }
                live.setHarmony(operation, parts[valueOffset]);
            }
            default -> throw new IllegalArgumentException("unsupported transport operation: " + operation);
        }
        StringBuilder result = new StringBuilder(submitted("transport_" + operation, token));
        result.setLength(result.length() - 1);
        result.append(",\"requested_operation\":").append(json(operation));
        return result.append('}').toString();
    }

    private String trackState(String[] parts, int offset) {
        exactAtLeast(parts, offset + 4,
                "track-state requires PROJECT_TOKEN INDEX MUTED ARMED");
        if (parts.length != offset + 4) {
            throw new IllegalArgumentException("track-state takes PROJECT_TOKEN INDEX MUTED ARMED");
        }
        String token = parts[offset];
        int index = parseInt(parts[offset + 1], "track index");
        TriState muted = parseTriState(parts[offset + 2], "muted");
        TriState armed = parseTriState(parts[offset + 3], "armed");
        if (muted == TriState.KEEP && armed == TriState.KEEP) {
            throw new IllegalArgumentException("track-state must change muted or armed");
        }
        requireProjectToken(token);
        if (recordingState()) {
            throw new IllegalStateException("track-state is rejected while recording");
        }
        Track track = trackAt(index);
        if (!readBoolean(track.exists())) {
            throw new IllegalArgumentException("track does not exist: " + index);
        }
        if (muted != TriState.KEEP) {
            track.mute().set(muted == TriState.TRUE);
        }
        if (armed != TriState.KEEP) {
            track.arm().set(armed == TriState.TRUE);
        }
        StringBuilder result = new StringBuilder(submitted("track_state", token));
        result.setLength(result.length() - 1);
        result.append(",\"index\":").append(index);
        result.append(",\"muted\":").append(triStateJson(muted));
        result.append(",\"armed\":").append(triStateJson(armed));
        result.append(",\"observed_muted\":").append(readBoolean(track.mute()));
        result.append(",\"observed_armed\":").append(readBoolean(track.arm()));
        return result.append('}').toString();
    }

    private String mixState(String[] parts, int offset) {
        if (parts.length > offset + 1) {
            throw new IllegalArgumentException("mix-state takes at most TRACK_INDEX");
        }
        Track track;
        Integer bankIndex = null;
        if (parts.length == offset + 1) {
            int index = parseInt(parts[offset], "track index");
            track = trackAt(index);
            bankIndex = index;
        } else {
            track = cursorTrack;
        }
        if (!readBoolean(track.exists())) {
            throw new IllegalArgumentException("mix target does not exist");
        }
        String trackId = channelId(track);
        if (trackId == null) {
            throw new IllegalStateException("mix target has no public channel identity");
        }
        String projectToken = projectToken();
        MixValues values = readMixValues(track, trackId);
        StringBuilder result = new StringBuilder(4096);
        result.append("{\"ok\":true");
        result.append(",\"project_token\":").append(json(projectToken));
        result.append(",\"mix_revision\":").append(json(values.revision));
        result.append(",\"track\":{");
        result.append("\"track_id\":").append(json(trackId));
        if (bankIndex == null) {
            result.append(",\"bank_index\":null");
        } else {
            result.append(",\"bank_index\":").append(bankIndex);
        }
        result.append(",\"name\":").append(json(readString(track.name())));
        result.append(",\"mute\":").append(readBoolean(track.mute()));
        result.append(",\"arm\":").append(readBoolean(track.arm()));
        result.append('}');
        result.append(",\"controls\":[");
        appendMixControl(result, values.volume);
        result.append(',');
        appendMixControl(result, values.pan);
        for (MixControl send : values.sends) {
            result.append(',');
            appendMixControl(result, send);
        }
        result.append(']');
        result.append(",\"recording\":").append(recordingState());
        result.append(",\"capabilities\":{\"set_gain\":true,\"set_pan\":true,\"set_send\":true")
                .append(",\"automated_targets_rejected\":true,\"normalized_range\":true}");
        return result.append('}').toString();
    }

    private String mixSet(String[] parts, int offset) {
        if (parts.length != offset + 6) {
            throw new IllegalArgumentException(
                    "mix-set requires PROJECT_TOKEN TRACK_INDEX MIX_REVISION CONTROL_ID EXPECTED VALUE");
        }
        String projectToken = parts[offset];
        int trackIndex = parseInt(parts[offset + 1], "track index");
        String expectedRevision = parts[offset + 2];
        String controlId = parts[offset + 3];
        double expected = normalized(parts[offset + 4], "expected");
        double value = normalized(parts[offset + 5], "value");
        requireProjectToken(projectToken);
        if (recordingState()) {
            throw new IllegalStateException("mix-set is rejected while recording");
        }
        MixTarget target = resolveMixTarget(controlId, trackIndex);
        MixValues values = readMixValues(target.track, target.trackId);
        if (!expectedRevision.equals(values.revision)) {
            throw new IllegalStateException("stale mix revision");

        }
        if (target.sendIndex != null && target.sendIndex >= values.sends.length) {
            throw new IllegalArgumentException("send index is outside the current send bank");
        }
        MixControl control = target.control(values, controlId);
        if (control == null) {
            throw new IllegalArgumentException("unknown mix control: " + controlId);
        }
        if (!control.writable) {
            if (control.hasAutomation) {
                throw new IllegalStateException("automated mix targets are read-only");
            }
            throw new IllegalStateException("mix target is unavailable or disabled");
        }
        if (Math.abs(control.value - expected) > VALUE_EPSILON) {
            throw new IllegalStateException("stale mix control value");
        }
        // Programmatic edits must not wait for hardware pickup.
        control.parameter.value().setImmediately(value);
        StringBuilder result = new StringBuilder(submitted("mix_set", projectToken));
        result.setLength(result.length() - 1);
        result.append(",\"track_index\":").append(trackIndex);
        result.append(",\"mix_revision\":").append(json(expectedRevision));
        result.append(",\"control_id\":").append(json(controlId));
        result.append(",\"expected\":").append(number(expected));
        result.append(",\"value\":").append(number(value));
        result.append(",\"observed_value\":").append(number(control.parameter.get()));
        return result.append('}').toString();

    }

    private String devicesCommand() {
        String nativeSelectionIdentity = refreshNativeSelectionIdentity();
        String nativeTrackIdentity = refreshNativeTrackIdentity();
        String projectToken = projectToken();
        String trackId = selectedChannelId();
        String selectedFingerprint = selectedDeviceExists() ? deviceFingerprint(cursorDevice) : null;
        DeviceWindow window = readDeviceWindow();
        String selectionToken = selectionToken(
                projectToken,
                trackId,
                selectedFingerprint,
                nativeSelectionIdentity,
                nativeSelectionObservationAvailable,
                nativeTrackIdentity,
                nativeTrackObservationAvailable,
                window);
        StringBuilder result = new StringBuilder(8192);
        result.append("{\"ok\":true");
        result.append(",\"project_token\":").append(json(projectToken));
        result.append(",\"native_document_generation\":").append(json(nativeDocumentGeneration));
        result.append(",\"native_document_generation_available\":")
                .append(nativeDocumentObservationAvailable && nativeDocumentGeneration != null);
        result.append(",\"native_document_generation_scope\":\"process-local\"");
        result.append(",\"track_id\":").append(json(trackId));
        result.append(",\"selected_device\":").append(deviceObject(cursorDevice, -1));
        result.append(",\"native_selection_identity\":").append(json(nativeSelectionIdentity));
        result.append(",\"native_selection_identity_scope\":\"process-local\"");
        result.append(",\"native_target_observation_available\":")
                .append(nativeSelectionObservationAvailable);
        result.append(",\"native_track_identity\":").append(json(nativeTrackIdentity));
        result.append(",\"native_track_identity_scope\":\"process-local\"");
        result.append(",\"native_track_observation_available\":")
                .append(nativeTrackObservationAvailable);
        result.append(",\"selection_token\":").append(json(selectionToken));
        result.append(",\"selection_guard_available\":").append(selectionToken != null);
        result.append(",\"selection_guard_reason\":")
                .append(json(selectionToken == null
                        ? "native selected-track or selected-device identity unavailable"
                        : null));
        result.append(",\"window_start\":").append(window.scrollPosition);
        result.append(",\"window_capacity\":").append(window.capacity);
        result.append(",\"item_count\":").append(window.itemCount);
        result.append(",\"window_complete\":").append(window.complete);
        result.append(",\"devices\":[");
        for (int i = 0; i < window.capacity; i++) {
            if (i > 0) {
                result.append(',');
            }
            result.append(deviceObject(window.bank.getItemAt(i), window.scrollPosition + i));
        }
        result.append(']');
        result.append(",\"identity_source\":\"public_position_name_type_fingerprint\"");
        result.append(",\"native_device_identity_available\":false");
        result.append(",\"capabilities\":{\"remove\":true,\"insert_before\":true,\"insert_after\":true")
                .append(",\"insert_start\":true,\"insert_end\":true,\"replace\":true}");
        return result.append('}').toString();
    }

    private String deviceRemove(String[] parts, int offset) {
        if (parts.length != offset + 1) {
            throw new IllegalArgumentException("device-remove requires SELECTION_TOKEN");
        }
        String expectedSelectionToken = parts[offset];
        SelectionGuard selection = requireSelectionToken(expectedSelectionToken);
        if (selection.nativeSelectionIdentity == null || selection.deviceTarget == null) {
            throw new IllegalStateException("native selected-target identity is required for removal");
        }
        if (recordingState()) {
            throw new IllegalStateException("device removal is rejected while recording");
        }
        if (!selectedDeviceExists()) {
            throw new IllegalStateException("no selected device to remove");
        }
        String deviceName = readString(cursorDevice.name());
        GridGraphAccess.readOnDocumentThread(() -> {
            GridGraphAccess.removeDevice(
                    rootTrack,
                    selection.documentTarget,
                    cursorTrack,
                    selection.trackTarget,
                    cursorDevice,
                    selection.deviceTarget);
            return null;
        });
        StringBuilder result = new StringBuilder(submitted("device_remove", selection.projectToken));
        result.setLength(result.length() - 1);
        result.append(",\"selection_token\":").append(json(expectedSelectionToken));
        result.append(",\"native_selection_identity\":")
                .append(json(selection.nativeSelectionIdentity));
        result.append(",\"native_track_identity\":").append(json(selection.trackIdentity));
        result.append(",\"device_name\":").append(json(deviceName));
        return result.append('}').toString();

    }

    private String deviceInsert(String[] parts, int offset) {
        if (parts.length != offset + 3) {
            throw new IllegalArgumentException(
                    "device-insert requires POSITION DEVICE_UUID SELECTION_TOKEN");
        }
        String position = lower(parts[offset]);
        if (!position.equals("before") && !position.equals("after") && !position.equals("start")
                && !position.equals("end") && !position.equals("replace")) {
            throw new IllegalArgumentException("position must be before, after, start, end, or replace");
        }
        UUID deviceId;
        try {
            deviceId = UUID.fromString(parts[offset + 1]);
        } catch (IllegalArgumentException error) {
            throw new IllegalArgumentException("device id must be a UUID", error);
        }
        try {
            boolean available = GridGraphAccess.readOnDocumentThread(
                    () -> GridGraphAccess.isDevicePackage(deviceId));
            if (!available) {
                throw new IllegalArgumentException("device id is not an available Bitwig device package");
            }
        } catch (RuntimeException error) {
            if (error instanceof IllegalArgumentException) {
                throw error;
            }
            throw new IllegalStateException("Bitwig device package catalog is unavailable", error);
        }
        String expectedSelectionToken = parts[offset + 2];
        SelectionGuard selection = requireSelectionToken(expectedSelectionToken);
        if (recordingState()) {
            throw new IllegalStateException("device insertion is rejected while recording");
        }
        Track track = cursorTrack;
        if (!readBoolean(track.exists()) || channelId(track) == null) {
            throw new IllegalStateException("no selected track for device insertion");
        }
        boolean selected = selectedDeviceExists();
        boolean needsSelectedDevice = position.equals("before")
                || position.equals("after") || position.equals("replace");
        if (needsSelectedDevice
                && (selection.nativeSelectionIdentity == null
                        || selection.deviceTarget == null || !selected)) {
            throw new IllegalStateException(position + " insertion requires a native selected device");
        }
        InsertionPoint insertionPoint;
        switch (position) {
            case "before" -> insertionPoint = cursorDevice.beforeDeviceInsertionPoint();
            case "after" -> insertionPoint = cursorDevice.afterDeviceInsertionPoint();
            case "replace" -> insertionPoint = cursorDevice.replaceDeviceInsertionPoint();
            case "start" -> insertionPoint = cursorTrack.startOfDeviceChainInsertionPoint();
            case "end" -> insertionPoint = cursorTrack.endOfDeviceChainInsertionPoint();
            default -> throw new IllegalArgumentException("unsupported insertion position");
        }
        GridGraphAccess.readOnDocumentThread(() -> {
            GridGraphAccess.insertDevice(
                    rootTrack,
                    selection.documentTarget,
                    cursorTrack,
                    selection.trackTarget,
                    cursorDevice,
                    selection.deviceTarget,
                    insertionPoint,
                    deviceId);
            return null;
        });
        StringBuilder result = new StringBuilder(submitted("device_insert", selection.projectToken));
        result.setLength(result.length() - 1);
        result.append(",\"position\":").append(json(position));
        result.append(",\"device_id\":").append(json(deviceId.toString()));
        result.append(",\"selection_token\":").append(json(expectedSelectionToken));
        result.append(",\"native_selection_identity\":")
                .append(json(selection.nativeSelectionIdentity));
        result.append(",\"native_track_identity\":").append(json(selection.trackIdentity));
        return result.append('}').toString();
    }

    private String selectionMetadataOnHost() {
        String nativeSelectionIdentity = refreshNativeSelectionIdentity();
        String nativeTrackIdentity = refreshNativeTrackIdentity();
        String projectToken = projectToken();
        String trackId = selectedChannelId();
        String selectedFingerprint = selectedDeviceExists() ? deviceFingerprint(cursorDevice) : null;
        DeviceWindow window = readDeviceWindow();
        String selectionToken = selectionToken(
                projectToken,
                trackId,
                selectedFingerprint,
                nativeSelectionIdentity,
                nativeSelectionObservationAvailable,
                nativeTrackIdentity,
                nativeTrackObservationAvailable,
                window);
        StringBuilder result = new StringBuilder(2048);
        result.append("{\"project_token\":").append(json(projectToken));
        result.append(",\"native_document_generation\":").append(json(nativeDocumentGeneration));
        result.append(",\"native_document_generation_available\":")
                .append(nativeDocumentObservationAvailable && nativeDocumentGeneration != null);
        result.append(",\"native_document_generation_scope\":\"process-local\"");
        result.append(",\"track_id\":").append(json(trackId));
        result.append(",\"track\":").append(trackIdentity(cursorTrack));
        result.append(",\"device\":").append(deviceObject(cursorDevice, -1));
        result.append(",\"native_selection_identity\":").append(json(nativeSelectionIdentity));
        result.append(",\"native_selection_identity_scope\":\"process-local\"");
        result.append(",\"native_target_observation_available\":")
                .append(nativeSelectionObservationAvailable);
        result.append(",\"native_track_identity\":").append(json(nativeTrackIdentity));
        result.append(",\"native_track_identity_scope\":\"process-local\"");
        result.append(",\"native_track_observation_available\":")
                .append(nativeTrackObservationAvailable);
        result.append(",\"selection_token\":").append(json(selectionToken));
        result.append(",\"selection_guard_available\":").append(selectionToken != null);
        result.append(",\"selection_guard_reason\":")
                .append(json(selectionToken == null
                        ? "native selected-track or selected-device identity unavailable"
                        : null));
        result.append(",\"window_complete\":").append(window.complete);
        return result.append('}').toString();
    }

    private String submitted(String operation, String projectToken) {
        StringBuilder result = new StringBuilder("{\"ok\":true");
        result.append(",\"status\":\"submitted\",\"verified\":false");
        result.append(",\"observation\":\"immediate_proxy_read_not_completion\"");
        result.append(",\"operation\":").append(json(operation));
        result.append(",\"project_token\":").append(json(projectToken));
        return result.append('}').toString();
    }

    private String songCapabilities() {
        return "{\"public_controller_api\":true,\"api_version\":" + Variant.API_VERSION
                + ",\"song_state\":true,\"transport\":true,\"track_state\":true"
                + ",\"mix_state\":true,\"mix_set\":true,\"device_inventory\":true"
                + ",\"device_insert\":true,\"device_remove\":true"
                + ",\"project_save\":false,\"native_private_identity\":false"
                + ",\"native_document_generation\":\"process-local-weak-root-target\""
                + ",\"native_document_generation_persistent\":false"
                + ",\"native_selection_identity\":\"process-local-weak-target\""
                + ",\"native_selection_identity_persistent\":false}";
    }

    private String transportState() {
        Parameter tempo = transport.tempo();
        TimeSignatureValue signature = transport.timeSignature();
        StringBuilder result = new StringBuilder(1024);
        result.append("{\"tempo_bpm\":").append(number(tempo.getRaw()));
        result.append(",\"tempo_normalized\":").append(number(tempo.get()));
        result.append(",\"tempo_display\":").append(json(tempo.displayedValue().get()));
        result.append(",\"meter\":").append(json(signature.get()));
        result.append(",\"meter_numerator\":").append(signature.numerator().get());
        result.append(",\"meter_denominator\":").append(signature.denominator().get());
        result.append(",\"position_beats\":").append(number(transport.playPosition().get()));
        result.append(",\"position_seconds\":").append(number(transport.playPositionInSeconds().get()));
        result.append(",\"playing\":").append(transport.isPlaying().get());
        result.append(",\"arranger_record_enabled\":").append(transport.isArrangerRecordEnabled().get());
        result.append(",\"arranger_overdub_enabled\":").append(transport.isArrangerOverdubEnabled().get());
        result.append(",\"launcher_overdub_enabled\":").append(transport.isClipLauncherOverdubEnabled().get());
        result.append(",\"arranger_loop_enabled\":").append(transport.isArrangerLoopEnabled().get());
        result.append(",\"arranger_loop_start_beats\":")
                .append(number(transport.arrangerLoopStart().get()));
        result.append(",\"arranger_loop_duration_beats\":")
                .append(number(transport.arrangerLoopDuration().get()));
        result.append(",\"punch_in_enabled\":").append(transport.isPunchInEnabled().get());
        result.append(",\"punch_out_enabled\":").append(transport.isPunchOutEnabled().get());
        result.append(",\"metronome_enabled\":").append(transport.isMetronomeEnabled().get());
        result.append(",\"automation_override_active\":")
                .append(transport.isAutomationOverrideActive().get());
        live.appendHarmony(result);
        return result.append('}').toString();
    }

    private String projectToken() {
        String documentGeneration = refreshNativeDocumentGeneration();
        if (!projectExists() || documentGeneration == null) {
            return null;
        }
        String rootId = channelId(rootTrack);
        if (rootId == null) {
            return null;
        }
        StringBuilder source = new StringBuilder(8192);
        source.append("public-project-v3|");
        appendPart(source, documentGeneration);
        appendPart(source, rootId);
        appendPart(source, readString(application.projectName()));
        source.append(readBoolean(project.exists())).append('|');
        int count = trackCapacity();
        source.append(count).append('|');
        for (int index = 0; index < count; index++) {
            Track track = trackBank.getItemAt(index);
            appendTrackTokenPart(source, track, index);
        }
        Parameter tempo = transport.tempo();
        appendPart(source, numberValue(tempo.getRaw()));
        appendPart(source, transport.timeSignature().get());
        appendPart(source, Boolean.toString(transport.isArrangerLoopEnabled().get()));
        appendPart(source, numberValue(transport.arrangerLoopStart().get()));
        appendPart(source, numberValue(transport.arrangerLoopDuration().get()));
        return digest(source.toString());
    }

    private void appendTrackTokenPart(StringBuilder source, Track track, int index) {
        source.append(index).append('|');
        appendPart(source, Boolean.toString(readBoolean(track.exists())));
        appendPart(source, channelId(track));
        appendPart(source, readString(track.name()));
        appendPart(source, numberValue(readInteger(track.position())));
        appendPart(source, readString(track.trackType()));
        appendPart(source, Boolean.toString(readBoolean(track.isGroup())));
        appendPart(source, Boolean.toString(readBoolean(track.mute())));
        appendPart(source, Boolean.toString(readBoolean(track.arm())));
    }

    private String trackStateObject(Track track, int index) {
        StringBuilder result = new StringBuilder(768);
        result.append("{\"index\":").append(index);
        result.append(",\"exists\":").append(readBoolean(track.exists()));
        result.append(",\"track_id\":").append(json(channelId(track)));
        result.append(",\"name\":").append(json(readString(track.name())));
        result.append(",\"position\":").append(readInteger(track.position()));
        result.append(",\"track_type\":").append(json(readString(track.trackType())));
        result.append(",\"is_group\":").append(readBoolean(track.isGroup()));
        result.append(",\"muted\":").append(readBoolean(track.mute()));
        result.append(",\"armed\":").append(readBoolean(track.arm()));
        Parameter volume = track.volume();
        Parameter pan = track.pan();
        result.append(",\"gain\":").append(parameterObservation(volume));
        result.append(",\"pan\":").append(parameterObservation(pan));
        return result.append('}').toString();
    }

    private String trackIdentity(Track track) {
        if (track == null) {
            return "null";
        }
        StringBuilder result = new StringBuilder(512);
        result.append("{\"exists\":").append(readBoolean(track.exists()));
        result.append(",\"track_id\":").append(json(channelId(track)));
        result.append(",\"name\":").append(json(readString(track.name())));
        result.append(",\"position\":").append(readInteger(track.position()));
        result.append(",\"track_type\":").append(json(readString(track.trackType())));
        result.append(",\"is_group\":").append(readBoolean(track.isGroup()));
        result.append('}');
        return result.toString();
    }

    private String parameterObservation(Parameter parameter) {
        StringBuilder result = new StringBuilder(256);
        boolean exists = readBoolean(parameter.exists());
        boolean automated = exists && readBoolean(parameter.hasAutomation());
        result.append("{\"exists\":").append(exists);
        result.append(",\"value\":").append(number(parameter.get()));
        result.append(",\"raw\":").append(number(parameter.getRaw()));
        result.append(",\"display\":").append(json(parameter.displayedValue().get()));
        result.append(",\"name\":").append(json(readString(parameter.name())));
        result.append(",\"has_automation\":").append(automated);
        result.append(",\"writable\":").append(exists && !automated);
        return result.append('}').toString();
    }

    private MixValues readMixValues(Track track, String trackId) {
        Parameter volume = track.volume();
        Parameter pan = track.pan();
        MixControl volumeControl = new MixControl(
                "gain:" + trackId, "gain", volume, readBoolean(volume.exists())
                        && !readBoolean(volume.hasAutomation())
                        && readBoolean(track.isActivated()), null);
        MixControl panControl = new MixControl(
                "pan:" + trackId, "pan", pan, readBoolean(pan.exists())
                        && !readBoolean(pan.hasAutomation())
                        && readBoolean(track.isActivated()), null);
        StringBuilder revisionSource = new StringBuilder(2048);
        appendPart(revisionSource, trackId);
        appendPart(revisionSource, mixControlSource(volumeControl));
        appendPart(revisionSource, mixControlSource(panControl));
        SendBank bank = track.sendBank();
        int capacity = bank == null ? 0 : bank.getCapacityOfBank();
        MixControl[] sends = new MixControl[capacity];
        for (int index = 0; index < capacity; index++) {
            Send send = bank.getItemAt(index);
            boolean exists = readBoolean(send.exists());
            boolean automated = exists && readBoolean(send.hasAutomation());
            boolean enabled = exists && readBoolean(send.isEnabled());
            MixControl control = new MixControl(
                    "send:" + trackId + ":" + index,
                    "send",
                    send,
                    exists && enabled && !automated && readBoolean(track.isActivated()),
                    index);
            sends[index] = control;
            appendPart(revisionSource, mixControlSource(control));
            appendPart(revisionSource, readString(send.name()));
            appendPart(revisionSource, Boolean.toString(enabled));
            appendPart(revisionSource, Boolean.toString(readBoolean(send.isPreFader())));
            appendPart(revisionSource, readString(send.sendMode()));
        }
        return new MixValues(volumeControl, panControl, sends, digest(revisionSource.toString()));
    }

    private String mixControlSource(MixControl control) {
        StringBuilder source = new StringBuilder(256);
        appendPart(source, control.controlId);
        appendPart(source, Boolean.toString(readBoolean(control.parameter.exists())));
        appendPart(source, numberValue(control.parameter.get()));
        appendPart(source, numberValue(control.parameter.getRaw()));
        appendPart(source, Boolean.toString(control.hasAutomation));
        appendPart(source, readString(control.parameter.displayedValue()));
        return source.toString();
    }

    private void appendMixControl(StringBuilder result, MixControl control) {
        result.append("{\"control_id\":").append(json(control.controlId));
        result.append(",\"kind\":").append(json(control.kind));
        result.append(",\"index\":").append(control.index == null ? "null" : control.index);
        result.append(",\"name\":").append(json(readString(control.parameter.name())));
        result.append(",\"value\":").append(number(control.value));
        result.append(",\"raw\":").append(number(control.parameter.getRaw()));
        result.append(",\"display\":").append(json(control.parameter.displayedValue().get()));
        result.append(",\"exists\":").append(readBoolean(control.parameter.exists()));
        result.append(",\"has_automation\":").append(control.hasAutomation);
        result.append(",\"writable\":").append(control.writable);
        if (control.index != null) {
            Send send = (Send) control.parameter;
            result.append(",\"destination_identity\":")
                    .append(json(readString(send.name())));
            result.append(",\"enabled\":").append(readBoolean(send.isEnabled()));
            result.append(",\"pre_fader\":").append(readBoolean(send.isPreFader()));
            result.append(",\"send_mode\":").append(json(readString(send.sendMode())));
        }
        result.append('}');
    }

    private MixTarget resolveMixTarget(String controlId, int trackIndex) {
        if (controlId == null) {
            throw new IllegalArgumentException("control id is required");
        }
        Track track = trackAt(trackIndex);
        if (!readBoolean(track.exists())) {
            throw new IllegalArgumentException("mix target does not exist: " + trackIndex);
        }
        String expectedTrackId = channelId(track);
        if (expectedTrackId == null) {
            throw new IllegalStateException("mix target has no public channel identity");
        }
        String trackId;
        Integer sendIndex = null;
        if (controlId.startsWith("gain:")) {
            trackId = controlId.substring("gain:".length());
        } else if (controlId.startsWith("pan:")) {
            trackId = controlId.substring("pan:".length());
        } else if (controlId.startsWith("send:")) {
            int split = controlId.lastIndexOf(':');
            if (split <= "send:".length() || split == controlId.length() - 1) {
                throw new IllegalArgumentException("malformed send control id");
            }
            trackId = controlId.substring("send:".length(), split);
            sendIndex = parseInt(controlId.substring(split + 1), "send index");
        } else {
            throw new IllegalArgumentException("malformed mix control id");
        }
        if (!expectedTrackId.equals(trackId)) {
            throw new IllegalStateException("mix control does not belong to the supplied track index");
        }
        if (sendIndex != null && sendIndex < 0) {
            throw new IllegalArgumentException("send index must be non-negative");
        }
        return new MixTarget(track, trackId, sendIndex);
    }


    private String deviceObject(Device device, int fallbackIndex) {
        if (device == null) {
            return "null";
        }
        boolean exists = readBoolean(device.exists());
        int position = readInteger(device.position());
        if (position < 0 && fallbackIndex >= 0) {
            position = fallbackIndex;
        }
        String fingerprint = exists ? deviceFingerprint(device) : null;
        StringBuilder result = new StringBuilder(512);
        result.append("{\"index\":").append(fallbackIndex < 0 ? "null" : fallbackIndex);
        result.append(",\"instance_id\":").append(json(exists ? Integer.toString(position) : null));
        result.append(",\"position\":").append(position);
        result.append(",\"exists\":").append(exists);
        result.append(",\"name\":").append(json(readString(device.name())));
        result.append(",\"device_type\":").append(json(readString(device.deviceType())));
        result.append(",\"is_plugin\":").append(readBoolean(device.isPlugin()));
        result.append(",\"is_nested\":").append(readBoolean(device.isNested()));
        result.append(",\"has_layers\":").append(readBoolean(device.hasLayers()));
        result.append(",\"has_drum_pads\":").append(readBoolean(device.hasDrumPads()));
        result.append(",\"enabled\":").append(readBoolean(device.isEnabled()));
        result.append(",\"identity\":").append(json(fingerprint == null ? null : digest(fingerprint)));
        result.append(",\"native_identity\":null");
        return result.append('}').toString();
    }

    private String deviceFingerprint(Device device) {
        if (device == null || !readBoolean(device.exists())) {
            return null;
        }
        StringBuilder result = new StringBuilder(256);
        appendPart(result, Integer.toString(readInteger(device.position())));
        appendPart(result, readString(device.name()));
        appendPart(result, readString(device.deviceType()));
        appendPart(result, Boolean.toString(readBoolean(device.isPlugin())));
        appendPart(result, Boolean.toString(readBoolean(device.isNested())));
        appendPart(result, Boolean.toString(readBoolean(device.hasLayers())));
        appendPart(result, Boolean.toString(readBoolean(device.hasDrumPads())));
        appendPart(result, Boolean.toString(readBoolean(device.isEnabled())));
        return result.toString();
    }

    private DeviceWindow readDeviceWindow() {
        int capacity = siblingDevices.getCapacityOfBank();
        int itemCount = readInteger(siblingDevices.itemCount());
        int scrollPosition = readInteger(siblingDevices.scrollPosition());
        boolean complete = scrollPosition == 0 && itemCount <= capacity;
        return new DeviceWindow(siblingDevices, capacity, itemCount, scrollPosition, complete);
    }

    private String selectionToken(
            String projectToken,
            String trackId,
            String selectedFingerprint,
            String nativeSelectionIdentity,
            boolean nativeSelectionAvailable,
            String nativeTrackIdentity,
            boolean nativeTrackAvailable,
            DeviceWindow window) {
        if (projectToken == null || trackId == null || nativeTrackIdentity == null
                || !nativeSelectionAvailable || !nativeTrackAvailable || window == null) {
            return null;
        }
        StringBuilder source = new StringBuilder(4096);
        appendPart(source, projectToken);
        appendPart(source, trackId);
        appendPart(source, selectedFingerprint);
        appendPart(source, Boolean.toString(nativeTrackAvailable));
        appendPart(source, nativeTrackIdentity);
        appendPart(source, Boolean.toString(nativeSelectionAvailable));
        appendPart(source, nativeSelectionIdentity);
        appendPart(source, Integer.toString(window.itemCount));
        appendPart(source, Integer.toString(window.scrollPosition));
        for (int index = 0; index < window.capacity; index++) {
            Device device = window.bank.getItemAt(index);
            appendPart(source, deviceFingerprint(device));
        }
        return digest(source.toString());
    }
    private String selectedChannelId() {
        if (selectedDeviceExists()) {
            Channel channel = cursorDevice.channel();
            String id = channelId(channel);
            if (id != null) {
                return id;
            }
        }
        return channelId(cursorTrack);
    }

    private boolean selectedDeviceExists() {
        return cursorDevice != null && readBoolean(cursorDevice.exists());
    }

    private SelectionGuard requireSelectionToken(String expected) {
        if (expected == null || expected.isEmpty()) {
            throw new IllegalArgumentException("selection token is required");
        }
        String nativeSelectionIdentity = refreshNativeSelectionIdentity();
        String nativeTrackIdentity = refreshNativeTrackIdentity();
        String projectToken = projectToken();
        String trackId = selectedChannelId();
        String fingerprint = selectedDeviceExists() ? deviceFingerprint(cursorDevice) : null;
        DeviceWindow window = readDeviceWindow();
        String actual = selectionToken(
                projectToken,
                trackId,
                fingerprint,
                nativeSelectionIdentity,
                nativeSelectionObservationAvailable,
                nativeTrackIdentity,
                nativeTrackObservationAvailable,
                window);
        if (actual == null) {
            throw new IllegalStateException(
                    "selection guard is unavailable without native selected-track identity");
        }
        if (!expected.equals(actual)) {
            throw new IllegalStateException("stale selection token");
        }
        Object documentTarget = nativeDocumentTarget.get();
        Object trackTarget = nativeTrackTarget.get();
        if (documentTarget == null || trackTarget == null) {
            throw new IllegalStateException(
                    "selection guard is unavailable without native document and track identity");
        }
        return new SelectionGuard(
                projectToken,
                nativeSelectionIdentity,
                nativeTrackIdentity,
                documentTarget,
                trackTarget,
                nativeSelectionTarget.get());
    }

    /** Releases background resources; called when the extension exits. */
    void close() {
        projectFeatures.close();
    }

    /** JSON fragment (leading comma) describing the variant's live features. */
    String liveCapabilities() {
        return live.capabilities() + ProjectAccess.capabilities();
    }

    /** Host-thread project guard for {@link LiveFeatures}. */
    void checkProjectToken(String expected) {
        requireProjectToken(expected);
    }

    /** Host-thread selection guard for {@link LiveFeatures}. */
    void checkSelectionToken(String expected) {
        requireSelectionToken(expected);
    }

    /** Host-thread recording state for {@link LiveFeatures}. */
    boolean isRecording() {
        return recordingState();
    }

    private void requireProjectToken(String expected) {
        if (expected == null || expected.isEmpty()) {
            throw new IllegalArgumentException("project token is required");
        }
        String actual = projectToken();
        if (actual == null) {
            throw new IllegalStateException("project guard is unavailable without a root-track identity");
        }
        if (!expected.equals(actual)) {
            throw new IllegalStateException("stale project token");
        }
    }

    private Track trackAt(int index) {
        int count = trackCapacity();
        if (index < 0 || index >= count) {
            throw new IllegalArgumentException("track index must be between 0 and " + (count - 1));
        }
        return trackBank.getItemAt(index);
    }

    private int trackCapacity() {
        return Math.min(MAX_TRACK_COUNT, trackBank.getCapacityOfBank());
    }


    private boolean recordingState() {
        return transport.isArrangerRecordEnabled().get();
    }

    private boolean projectExists() {
        return readBoolean(project.exists());
    }

    private static Track rootTrack(Project project) {
        try {
            return project.getRootTrackGroup();
        } catch (RuntimeException error) {
            return null;
        }
    }

    private static Method findDeepestTargetMethod(Object proxy) {
        if (proxy == null) {
            return null;
        }
        try {
            Method method = proxy.getClass().getMethod("getDeepestTarget");
            return method.getParameterCount() == 0 ? method : null;
        } catch (NoSuchMethodException | SecurityException error) {
            return null;
        }
    }

    private String refreshNativeSelectionIdentity() {
        if (deepestTargetMethod == null) {
            clearNativeSelectionIdentity(false);
            return null;
        }
        final Object target;
        try {
            target = GridGraphAccess.readOnDocumentThread(
                    () -> deepestTargetMethod.invoke(cursorDevice));
        } catch (RuntimeException error) {
            clearNativeSelectionIdentity(false);
            return null;
        }
        nativeSelectionObservationAvailable = true;
        if (target == null) {
            clearNativeSelectionIdentity(true);
            return null;
        }
        if (nativeSelectionTarget.get() != target || nativeSelectionIdentity == null) {
            nativeSelectionTarget = new WeakReference<>(target);
            nativeSelectionIdentity = "process-local:" + UUID.randomUUID();
        }
        return nativeSelectionIdentity;
    }

    private String refreshNativeTrackIdentity() {
        if (trackDeepestTargetMethod == null) {
            clearNativeTrackIdentity(false);
            return null;
        }
        final Object target;
        try {
            target = GridGraphAccess.readOnDocumentThread(
                    () -> trackDeepestTargetMethod.invoke(cursorTrack));
        } catch (RuntimeException error) {
            clearNativeTrackIdentity(false);
            return null;
        }
        nativeTrackObservationAvailable = true;
        if (target == null) {
            clearNativeTrackIdentity(true);
            return null;
        }
        if (nativeTrackTarget.get() != target || nativeTrackIdentity == null) {
            nativeTrackTarget = new WeakReference<>(target);
            nativeTrackIdentity = "process-local:" + UUID.randomUUID();
        }
        return nativeTrackIdentity;
    }

    private String refreshNativeDocumentGeneration() {
        if (rootDeepestTargetMethod == null || rootTrack == null) {
            clearNativeDocumentGeneration(false);
            return null;
        }
        final Object target;
        try {
            target = GridGraphAccess.readOnDocumentThread(
                    () -> rootDeepestTargetMethod.invoke(rootTrack));
        } catch (RuntimeException error) {
            clearNativeDocumentGeneration(false);
            return null;
        }
        nativeDocumentObservationAvailable = true;
        if (target == null) {
            clearNativeDocumentGeneration(true);
            return null;
        }
        if (nativeDocumentTarget.get() != target || nativeDocumentGeneration == null) {
            nativeDocumentTarget = new WeakReference<>(target);
            nativeDocumentGeneration = "process-local:" + UUID.randomUUID();
        }
        return nativeDocumentGeneration;
    }

    private void clearNativeSelectionIdentity(boolean observed) {
        nativeSelectionTarget.clear();
        nativeSelectionIdentity = null;
        nativeSelectionObservationAvailable = observed;
    }

    private void clearNativeTrackIdentity(boolean observed) {
        nativeTrackTarget.clear();
        nativeTrackIdentity = null;
        nativeTrackObservationAvailable = observed;
    }

    private void clearNativeDocumentGeneration(boolean observed) {
        nativeDocumentTarget.clear();
        nativeDocumentGeneration = null;
        nativeDocumentObservationAvailable = observed;
    }


    private void markInterested() {
        markInterested(project.exists());
        markInterested(project.isModified());
        markInterested(application.projectName());
        markTrack(rootTrack);
        markTrack(cursorTrack);
        markDevice(cursorDevice);
        markInterested(cursorDevice.channel().channelId());
        markTransport();
        markInterested(trackBank.exists());
        markInterested(trackBank.itemCount());
        markInterested(trackBank.scrollPosition());
        int count = trackCapacity();
        for (int index = 0; index < count; index++) {
            markTrack(trackBank.getItemAt(index));
        }
        markInterested(siblingDevices.exists());
        markInterested(siblingDevices.itemCount());
        markInterested(siblingDevices.scrollPosition());
        for (int index = 0; index < siblingDevices.getCapacityOfBank(); index++) {
            markDevice(siblingDevices.getItemAt(index));
        }
    }

    private void markTransport() {
        markInterested(transport.exists());
        markParameter(transport.tempo());
        markInterested(transport.timeSignature());
        markInterested(transport.timeSignature().numerator());
        markInterested(transport.timeSignature().denominator());
        markInterested(transport.playPosition());
        markInterested(transport.playPositionInSeconds());
        markInterested(transport.isPlaying());
        markInterested(transport.isArrangerRecordEnabled());
        markInterested(transport.isArrangerOverdubEnabled());
        markInterested(transport.isClipLauncherOverdubEnabled());
        markInterested(transport.isArrangerLoopEnabled());
        markInterested(transport.arrangerLoopStart());
        markInterested(transport.arrangerLoopDuration());
        markInterested(transport.isPunchInEnabled());
        markInterested(transport.isPunchOutEnabled());
        markInterested(transport.isMetronomeEnabled());
        markInterested(transport.isAutomationOverrideActive());
    }

    private void markTrack(Track track) {
        if (track == null) {
            return;
        }
        markInterested(track.exists());
        markInterested(track.name());
        markInterested(track.channelId());
        markInterested(track.channelIndex());
        markInterested(track.position());
        markInterested(track.trackType());
        markInterested(track.isGroup());
        markInterested(track.isActivated());
        markInterested(track.mute());
        markInterested(track.arm());
        markParameter(track.volume());
        markParameter(track.pan());
        try {
            SendBank bank = track.sendBank();
            if (bank != null) {
                markInterested(bank.exists());
                markInterested(bank.itemCount());
                for (int index = 0; index < bank.getCapacityOfBank(); index++) {
                    markSend(bank.getItemAt(index));
                }
            }
        } catch (RuntimeException ignored) {
            // An empty/unavailable channel may not expose a send bank yet.
        }
    }

    private void markParameter(Parameter parameter) {
        if (parameter == null) {
            return;
        }
        markInterested(parameter.exists());
        markInterested(parameter.name());
        markInterested(parameter.hasAutomation());
        markInterested(parameter);
        markInterested(parameter.displayedValue());
    }

    private void markSend(Send send) {
        if (send == null) {
            return;
        }
        markParameter(send);
        markInterested(send.isEnabled());
        markInterested(send.isPreFader());
        markInterested(send.sendMode());
        markInterested(send.sendChannelColor());
    }

    private void markDevice(Device device) {
        if (device == null) {
            return;
        }
        markInterested(device.exists());
        markInterested(device.position());
        markInterested(device.name());
        markInterested(device.deviceType());
        markInterested(device.isPlugin());
        markInterested(device.isNested());
        markInterested(device.hasLayers());
        markInterested(device.hasDrumPads());
        markInterested(device.isEnabled());
    }

    private static void markInterested(Value<?> value) {
        if (value != null) {
            value.markInterested();
        }
    }

    static String channelId(Channel channel) {
        if (channel == null) {
            return null;
        }
        String id = readString(channel.channelId());
        return id == null || id.isEmpty() ? null : id;
    }

    private static String channelId(Track track) {
        return channelId((Channel) track);
    }

    static boolean readBoolean(BooleanValue value) {
        return value != null && value.get();
    }

    private static int readInteger(IntegerValue value) {
        return value == null ? 0 : value.get();
    }

    static String readString(StringValue value) {
        return value == null ? null : value.get();
    }

    private static String readString(com.bitwig.extension.controller.api.EnumValue value) {
        return value == null ? null : value.get();
    }

    private static String readString(RangedValue value) {
        return value == null ? null : value.displayedValue().get();
    }

    private static String numberValue(double value) {
        return Double.isFinite(value) ? Double.toString(value) : "null";
    }

    static String number(double value) {
        return Double.isFinite(value) ? Double.toString(value) : "null";
    }

    static String json(String value) {
        if (value == null) {
            return "null";
        }
        StringBuilder result = new StringBuilder(value.length() + 2);
        result.append('"');
        for (int index = 0; index < value.length(); index++) {
            char character = value.charAt(index);
            switch (character) {
                case '"' -> result.append("\\\"");
                case '\\' -> result.append("\\\\");
                case '\b' -> result.append("\\b");
                case '\f' -> result.append("\\f");
                case '\n' -> result.append("\\n");
                case '\r' -> result.append("\\r");
                case '\t' -> result.append("\\t");
                default -> {
                    if (character < 0x20) {
                        result.append(String.format(Locale.ROOT, "\\u%04x", (int) character));
                    } else {
                        result.append(character);
                    }
                }
            }
        }
        return result.append('"').toString();
    }

    static String digest(String value) {
        return java.util.HexFormat.of().formatHex(
                DIGEST.get().digest(value.getBytes(StandardCharsets.UTF_8)));
    }

    private static void appendPart(StringBuilder source, String value) {
        if (value == null) {
            source.append("-1:");
            return;
        }
        source.append(value.length()).append(':').append(value);
    }

    static String lower(String value) {
        return value.toLowerCase(Locale.ROOT);
    }

    static void exact(String[] parts, int expectedLength, String message) {
        if (parts.length != expectedLength) {
            throw new IllegalArgumentException(message);
        }
    }

    static void exactAtLeast(String[] parts, int minimumLength, String message) {
        if (parts.length < minimumLength) {
            throw new IllegalArgumentException(message);
        }
    }

    static int parseInt(String value, String label) {
        try {
            return Integer.parseInt(value);
        } catch (NumberFormatException error) {
            throw new IllegalArgumentException(label + " must be an integer", error);
        }
    }

    static double finiteDouble(String value, String label) {
        final double parsed;
        try {
            parsed = Double.parseDouble(value);
        } catch (NumberFormatException error) {
            throw new IllegalArgumentException(label + " must be a finite number", error);
        }
        if (!Double.isFinite(parsed)) {
            throw new IllegalArgumentException(label + " must be a finite number");
        }
        return parsed;
    }

    private static double normalized(String value, String label) {
        double parsed = finiteDouble(value, label);
        if (parsed < 0.0 || parsed > 1.0) {
            throw new IllegalArgumentException(label + " must be normalized between 0 and 1");
        }
        return parsed;
    }

    static boolean parseBoolean(String value, String label) {
        if ("true".equals(value)) {
            return true;
        }
        if ("false".equals(value)) {
            return false;
        }
        throw new IllegalArgumentException(label + " must be true or false");
    }

    private static TriState parseTriState(String value, String label) {
        return switch (value) {
            case "true" -> TriState.TRUE;
            case "false" -> TriState.FALSE;
            case "keep" -> TriState.KEEP;
            default -> throw new IllegalArgumentException(label + " must be true, false, or keep");
        };
    }

    private static String triStateJson(TriState state) {
        return state == TriState.KEEP ? json("keep") : Boolean.toString(state == TriState.TRUE);
    }

    private static Meter parseMeter(String value) {
        int separator = value.indexOf('/');
        if (separator <= 0 || separator != value.lastIndexOf('/') || separator == value.length() - 1) {
            throw new IllegalArgumentException("meter must use NUMERATOR/DENOMINATOR");
        }
        int numerator = parseInt(value.substring(0, separator), "meter numerator");
        int denominator = parseInt(value.substring(separator + 1), "meter denominator");
        if (numerator < 2 || numerator > 12 || (denominator != 4 && denominator != 8)) {
            throw new IllegalArgumentException("meter numerator must be 2-12 and denominator 4 or 8");
        }
        return new Meter(numerator, denominator);
    }

    private record Meter(int numerator, int denominator) {
        String text() {
            return numerator + "/" + denominator;
        }
    }

    private enum TriState {
        TRUE,
        FALSE,
        KEEP
    }

    private static final class SelectionGuard {
        private final String projectToken;
        private final String nativeSelectionIdentity;
        private final String trackIdentity;
        private final Object documentTarget;
        private final Object trackTarget;
        private final Object deviceTarget;

        private SelectionGuard(
                String projectToken,
                String nativeSelectionIdentity,
                String trackIdentity,
                Object documentTarget,
                Object trackTarget,
                Object deviceTarget) {
            this.projectToken = projectToken;
            this.nativeSelectionIdentity = nativeSelectionIdentity;
            this.trackIdentity = trackIdentity;
            this.documentTarget = documentTarget;
            this.trackTarget = trackTarget;
            this.deviceTarget = deviceTarget;
        }
    }

    private static final class DeviceWindow {
        private final DeviceBank bank;
        private final int capacity;
        private final int itemCount;
        private final int scrollPosition;
        private final boolean complete;

        private DeviceWindow(DeviceBank bank, int capacity, int itemCount, int scrollPosition,
                boolean complete) {
            this.bank = bank;
            this.capacity = capacity;
            this.itemCount = itemCount;
            this.scrollPosition = scrollPosition;
            this.complete = complete;
        }
    }

    private static final class MixControl {
        private final String controlId;
        private final String kind;
        private final Parameter parameter;
        private final boolean writable;
        private final boolean hasAutomation;
        private final Integer index;
        private final double value;

        private MixControl(String controlId, String kind, Parameter parameter, boolean writable,
                Integer index) {
            this.controlId = controlId;
            this.kind = kind;
            this.parameter = parameter;
            this.writable = writable;
            this.hasAutomation = readBoolean(parameter.hasAutomation());
            this.index = index;
            this.value = parameter.get();
        }
    }

    private static final class MixValues {
        private final MixControl volume;
        private final MixControl pan;
        private final MixControl[] sends;
        private final String revision;

        private MixValues(MixControl volume, MixControl pan, MixControl[] sends, String revision) {
            this.volume = volume;
            this.pan = pan;
            this.sends = sends;
            this.revision = revision;
        }
    }

    private static final class MixTarget {
        private final Track track;
        private final String trackId;
        private final Integer sendIndex;

        private MixTarget(Track track, String trackId, Integer sendIndex) {
            this.track = track;
            this.trackId = trackId;
            this.sendIndex = sendIndex;
        }

        private MixControl control(MixValues values, String controlId) {
            if (sendIndex != null) {
                return values.sends[sendIndex];
            }
            if (values.volume.controlId.equals(controlId)) {
                return values.volume;
            }
            if (values.pan.controlId.equals(controlId)) {
                return values.pan;
            }
            return null;
        }
    }
}
