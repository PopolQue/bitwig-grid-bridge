package io.github.critxjt.bitwig.gridbridge;

import com.bitwig.extension.controller.api.Action;
import com.bitwig.extension.controller.api.Application;
import com.bitwig.extension.controller.api.ControllerHost;
import com.bitwig.extension.controller.api.CueMarker;
import com.bitwig.extension.controller.api.CueMarkerBank;
import com.bitwig.extension.controller.api.CursorDevice;
import com.bitwig.extension.controller.api.CursorRemoteControlsPage;
import com.bitwig.extension.controller.api.RemoteControl;
import com.bitwig.extension.controller.api.Scene;
import com.bitwig.extension.controller.api.SceneBank;
import com.bitwig.extension.controller.api.Send;
import com.bitwig.extension.controller.api.SendBank;
import com.bitwig.extension.controller.api.Track;
import com.bitwig.extension.controller.api.TrackBank;
import com.bitwig.extension.controller.api.Transport;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.Callable;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.function.Function;

/**
 * Project structure features available in every build variant (Controller API
 * 25 and 26): track and scene structure, note audition, remote-control pages
 * of the selected device, and arranger cue markers.
 *
 * <p>Every command runs as one host task. Project mutations are guarded by the
 * project token and refused while recording; remote-control edits are guarded
 * by the selection token. Responses report submission, not completion: callers
 * read the state again to observe the result.</p>
 */
final class ProjectAccess {
    /** Bridge commands owned by this class. */
    static final Set<String> COMMANDS = Set.of(
            "track-create", "track-delete", "track-duplicate", "track-rename", "track-color",
            "send-enable", "scenes", "scene-launch", "scene-rename", "scene-duplicate",
            "scene-delete", "scene-create", "audition", "audition-stop", "remote-controls",
            "remote-page-select", "remote-page-create", "remote-page-delete",
            "remote-control-rename", "remote-control-set", "markers", "marker-add",
            "marker-rename", "marker-move", "marker-jump", "marker-delete");

    static final int REMOTE_CONTROLS = 8;
    static final int CUE_MARKERS = 64;
    static final int MAX_AUDITION_NOTES = 16;
    static final int MAX_AUDITION_MILLIS = 8000;
    static final int MAX_NAME_LENGTH = 256;
    private static final int SENDS = 8;
    /** Bitwig action ids for "Create Scene", newest naming first. */
    private static final String[] CREATE_SCENE_ACTIONS = {"create_scene", "Create Scene"};

    private final TrackBank trackBank;
    private final SceneBank sceneBank;
    private final Application application;
    private final Transport transport;
    private final CursorDevice cursorDevice;
    private final CursorRemoteControlsPage remotePage;
    private final CueMarkerBank cueMarkers;
    private final Function<Callable<String>, String> scheduler;
    private final HostAccess guards;
    /** Held audition keys and generation per track index; host thread only. */
    private final Map<Integer, List<Integer>> heldKeys = new HashMap<>();
    private final Map<Integer, Integer> auditionGeneration = new HashMap<>();
    /**
     * Times audition releases. Bitwig runs delayed host tasks up to ~1.5 s late,
     * while zero-delay tasks run promptly, so the delay is measured here and only
     * the release itself is handed to the host thread.
     */
    private final ScheduledExecutorService releaseTimer = Executors.newSingleThreadScheduledExecutor(r -> {
        Thread thread = new Thread(r, "bitwig-grid-bridge-audition");
        thread.setDaemon(true);
        return thread;
    });

    ProjectAccess(
            ControllerHost host,
            TrackBank trackBank,
            CursorDevice cursorDevice,
            CursorRemoteControlsPage remotePage,
            Application application,
            Transport transport,
            Function<Callable<String>, String> scheduler,
            HostAccess guards) {
        this.trackBank = trackBank;
        this.cursorDevice = cursorDevice;
        this.application = application;
        this.transport = transport;
        this.scheduler = scheduler;
        this.guards = guards;

        for (int t = 0; t < trackBank.getCapacityOfBank(); t++) {
            Track track = trackBank.getItemAt(t);
            track.exists().markInterested();
            track.name().markInterested();
            track.color().markInterested();
            SendBank sends = track.sendBank();
            for (int s = 0; s < Math.min(SENDS, sends.getCapacityOfBank()); s++) {
                Send send = sends.getItemAt(s);
                send.exists().markInterested();
                send.isEnabled().markInterested();
            }
        }

        sceneBank = trackBank.sceneBank();
        sceneBank.itemCount().markInterested();
        for (int s = 0; s < sceneBank.getCapacityOfBank(); s++) {
            Scene scene = sceneBank.getItemAt(s);
            scene.exists().markInterested();
            scene.name().markInterested();
            scene.clipCount().markInterested();
        }

        cursorDevice.exists().markInterested();
        // Bitwig allows one selection-following remote-controls page per cursor
        // device, so this shares the extension's page instead of creating one.
        this.remotePage = remotePage;
        remotePage.pageNames().markInterested();
        remotePage.pageCount().markInterested();
        remotePage.selectedPageIndex().markInterested();
        remotePage.getName().markInterested();
        for (int i = 0; i < REMOTE_CONTROLS; i++) {
            RemoteControl control = remotePage.getParameter(i);
            control.exists().markInterested();
            control.name().markInterested();
            control.value().markInterested();
            control.displayedValue().markInterested();
        }

        cueMarkers = host.createArranger().createCueMarkerBank(CUE_MARKERS);
        cueMarkers.itemCount().markInterested();
        for (int i = 0; i < CUE_MARKERS; i++) {
            CueMarker marker = cueMarkers.getItemAt(i);
            marker.exists().markInterested();
            marker.name().markInterested();
            marker.position().markInterested();
            marker.getColor().markInterested();
        }
        transport.playPosition().markInterested();
    }

    /** JSON capability fragment starting with a comma. */
    static String capabilities() {
        return ",\"track_structure\":true,\"scenes\":true,\"audition\":true"
                + ",\"remote_controls\":true,\"cue_markers\":true"
                + ",\"remote_control_mapping\":false,\"arranger_clip_creation\":false";
    }

    String handle(String command, String[] parts) {
        return scheduler.apply(() -> dispatch(command, parts));
    }

    private String dispatch(String command, String[] parts) {
        return switch (command) {
            case "track-create" -> trackCreate(parts);
            case "track-delete", "track-duplicate" -> trackObject(command, parts);
            case "track-rename" -> trackRename(parts);
            case "track-color" -> trackColor(parts);
            case "send-enable" -> sendEnable(parts);
            case "scenes" -> {
                HostAccess.exact(parts, 1, "scenes takes no arguments");
                yield scenes();
            }
            case "scene-launch" -> sceneLaunch(parts);
            case "scene-rename" -> sceneRename(parts);
            case "scene-duplicate", "scene-delete" -> sceneObject(command, parts);
            case "scene-create" -> sceneCreate(parts);
            case "audition" -> audition(parts);
            case "audition-stop" -> {
                HostAccess.exact(parts, 1, "audition-stop takes no arguments");
                int released = releaseAll();
                yield "{\"ok\":true,\"operation\":\"audition_stop\",\"released\":" + released + "}";
            }
            case "remote-controls" -> {
                HostAccess.exact(parts, 1, "remote-controls takes no arguments");
                yield remoteControls();
            }
            case "remote-page-select" -> remotePageSelect(parts);
            case "remote-page-create", "remote-page-delete" -> remotePageEdit(command, parts);
            case "remote-control-rename" -> remoteControlRename(parts);
            case "remote-control-set" -> remoteControlSet(parts);
            case "markers" -> {
                HostAccess.exact(parts, 1, "markers takes no arguments");
                yield markers();
            }
            case "marker-add" -> markerAdd(parts);
            case "marker-rename" -> markerRename(parts);
            case "marker-move" -> markerMove(parts);
            case "marker-jump" -> markerJump(parts);
            case "marker-delete" -> markerDelete(parts);
            default -> throw new IllegalArgumentException("unsupported project command: " + command);
        };
    }

    // --------------------------------------------------------------- tracks

    private String trackCreate(String[] parts) {
        HostAccess.exact(parts, 4, "track-create requires PROJECT_TOKEN KIND POSITION");
        String kind = HostAccess.lower(parts[2]);
        int position = HostAccess.parseInt(parts[3], "position");
        if (position < -1 || position >= trackBank.getCapacityOfBank()) {
            throw new IllegalArgumentException("position must be -1 (end) or a main-bank index");
        }
        guardProject(parts[1], "track creation");
        switch (kind) {
            case "instrument" -> application.createInstrumentTrack(position);
            case "audio" -> application.createAudioTrack(position);
            case "effect" -> application.createEffectTrack(position);
            default -> throw new IllegalArgumentException("kind must be instrument, audio or effect");
        }
        return submitted("track_create").append(",\"kind\":").append(HostAccess.json(kind))
                .append(",\"position\":").append(position).append('}').toString();
    }

    private String trackObject(String command, String[] parts) {
        HostAccess.exact(parts, 3, command + " requires PROJECT_TOKEN TRACK_INDEX");
        int index = trackIndex(parts[2]);
        guardProject(parts[1], command.equals("track-delete") ? "track deletion" : "track duplication");
        Track track = existingTrack(index);
        if (command.equals("track-delete")) {
            track.deleteObject();
        } else {
            track.duplicate();
        }
        String operation = command.equals("track-delete") ? "track_delete" : "track_duplicate";
        return submitted(operation).append(",\"track_index\":").append(index).append('}').toString();
    }

    private String trackRename(String[] parts) {
        HostAccess.exact(parts, 4, "track-rename requires PROJECT_TOKEN TRACK_INDEX NAME");
        int index = trackIndex(parts[2]);
        String name = decodeName(parts[3]);
        guardProject(parts[1], "track renaming");
        existingTrack(index).name().set(name);
        return submitted("track_rename").append(",\"track_index\":").append(index)
                .append(",\"name\":").append(HostAccess.json(name)).append('}').toString();
    }

    private String trackColor(String[] parts) {
        HostAccess.exact(parts, 4, "track-color requires PROJECT_TOKEN TRACK_INDEX RRGGBB");
        int index = trackIndex(parts[2]);
        String hex = HostAccess.lower(parts[3]);
        if (!hex.matches("[0-9a-f]{6}")) {
            throw new IllegalArgumentException("color must be six hex digits RRGGBB");
        }
        int rgb = Integer.parseInt(hex, 16);
        guardProject(parts[1], "track coloring");
        existingTrack(index).color().set(
                ((rgb >> 16) & 0xff) / 255f, ((rgb >> 8) & 0xff) / 255f, (rgb & 0xff) / 255f);
        return submitted("track_color").append(",\"track_index\":").append(index)
                .append(",\"color\":").append(HostAccess.json('#' + hex)).append('}').toString();
    }

    private String sendEnable(String[] parts) {
        HostAccess.exact(parts, 5, "send-enable requires PROJECT_TOKEN TRACK_INDEX SEND_INDEX ENABLED");
        int index = trackIndex(parts[2]);
        int sendIndex = HostAccess.parseInt(parts[3], "send_index");
        boolean enabled = HostAccess.parseBoolean(parts[4], "enabled");
        if (sendIndex < 0 || sendIndex >= SENDS) {
            throw new IllegalArgumentException("send_index must be between 0 and " + (SENDS - 1));
        }
        guardProject(parts[1], "send changes");
        SendBank sends = existingTrack(index).sendBank();
        if (sendIndex >= sends.getCapacityOfBank() || !sends.getItemAt(sendIndex).exists().get()) {
            throw new IllegalArgumentException("send does not exist: " + sendIndex);
        }
        sends.getItemAt(sendIndex).isEnabled().set(enabled);
        return submitted("send_enable").append(",\"track_index\":").append(index)
                .append(",\"send_index\":").append(sendIndex)
                .append(",\"enabled\":").append(enabled).append('}').toString();
    }

    // --------------------------------------------------------------- scenes

    private String scenes() {
        StringBuilder json = new StringBuilder("{\"ok\":true,\"scene_count\":")
                .append(sceneBank.itemCount().get()).append(",\"window\":")
                .append(sceneBank.getCapacityOfBank()).append(",\"scenes\":[");
        boolean first = true;
        for (int s = 0; s < sceneBank.getCapacityOfBank(); s++) {
            Scene scene = sceneBank.getItemAt(s);
            if (!scene.exists().get()) {
                continue;
            }
            json.append(first ? "" : ",").append("{\"scene_index\":").append(s)
                    .append(",\"name\":").append(HostAccess.json(scene.name().get()))
                    .append(",\"clip_count\":").append(scene.clipCount().get()).append('}');
            first = false;
        }
        return json.append("]}").toString();
    }

    private String sceneLaunch(String[] parts) {
        HostAccess.exact(parts, 2, "scene-launch requires SCENE_INDEX");
        int index = sceneIndex(parts[1]);
        existingScene(index).launch();
        return submitted("scene_launch").append(",\"scene_index\":").append(index).append('}').toString();
    }

    private String sceneRename(String[] parts) {
        HostAccess.exact(parts, 4, "scene-rename requires PROJECT_TOKEN SCENE_INDEX NAME");
        int index = sceneIndex(parts[2]);
        String name = decodeName(parts[3]);
        guardProject(parts[1], "scene renaming");
        existingScene(index).name().set(name);
        return submitted("scene_rename").append(",\"scene_index\":").append(index)
                .append(",\"name\":").append(HostAccess.json(name)).append('}').toString();
    }

    private String sceneObject(String command, String[] parts) {
        HostAccess.exact(parts, 3, command + " requires PROJECT_TOKEN SCENE_INDEX");
        int index = sceneIndex(parts[2]);
        boolean delete = command.equals("scene-delete");
        guardProject(parts[1], delete ? "scene deletion" : "scene duplication");
        Scene scene = existingScene(index);
        if (delete) {
            scene.deleteObject();
        } else {
            scene.duplicateObject();
        }
        return submitted(delete ? "scene_delete" : "scene_duplicate")
                .append(",\"scene_index\":").append(index).append('}').toString();
    }

    private String sceneCreate(String[] parts) {
        HostAccess.exact(parts, 2, "scene-create requires PROJECT_TOKEN");
        guardProject(parts[1], "scene creation");
        for (String id : CREATE_SCENE_ACTIONS) {
            Action action = application.getAction(id);
            if (action != null) {
                action.invoke();
                return submitted("scene_create").append(",\"action\":")
                        .append(HostAccess.json(id)).append('}').toString();
            }
        }
        throw new IllegalStateException("this Bitwig build has no Create Scene action");
    }

    // ------------------------------------------------------------- audition

    private String audition(String[] parts) {
        HostAccess.exact(parts, 4, "audition requires TRACK_INDEX DURATION_MS NOTES");
        int index = trackIndex(parts[1]);
        int millis = HostAccess.parseInt(parts[2], "duration_ms");
        if (millis < 10 || millis > MAX_AUDITION_MILLIS) {
            throw new IllegalArgumentException("duration_ms must be between 10 and " + MAX_AUDITION_MILLIS);
        }
        String[] items = parts[3].split(";", -1);
        if (items.length > MAX_AUDITION_NOTES) {
            throw new IllegalArgumentException("at most " + MAX_AUDITION_NOTES + " notes per audition");
        }
        List<int[]> notes = new ArrayList<>();
        for (String item : items) {
            String[] f = item.split(",", -1);
            if (f.length != 2) {
                throw new IllegalArgumentException("each note must be PITCH,VELOCITY");
            }
            int pitch = HostAccess.parseInt(f[0], "pitch");
            int velocity = HostAccess.parseInt(f[1], "velocity");
            if (pitch < 0 || pitch > 127 || velocity < 1 || velocity > 127) {
                throw new IllegalArgumentException("pitch 0-127 and velocity 1-127 required");
            }
            notes.add(new int[]{pitch, velocity});
        }
        Track track = existingTrack(index);
        release(index);
        int generation = auditionGeneration.merge(index, 1, Integer::sum);
        List<Integer> keys = new ArrayList<>();
        for (int[] note : notes) {
            track.playNote(note[0], note[1]);
            keys.add(note[0]);
        }
        heldKeys.put(index, keys);
        releaseTimer.schedule(() -> {
            try {
                scheduler.apply(() -> {
                    if (auditionGeneration.getOrDefault(index, 0) == generation) {
                        release(index);
                    }
                    return null;
                });
            } catch (RuntimeException ignored) {
                // Bitwig is shutting down or busy; audition-stop still releases the notes.
            }
        }, millis, TimeUnit.MILLISECONDS);
        return "{\"ok\":true,\"operation\":\"audition\",\"track_index\":" + index
                + ",\"notes\":" + notes.size() + ",\"duration_ms\":" + millis
                + ",\"observation\":\"notes_sent_release_scheduled\"}";
    }

    private void release(int index) {
        List<Integer> keys = heldKeys.remove(index);
        if (keys == null) {
            return;
        }
        Track track = trackBank.getItemAt(index);
        for (int key : keys) {
            track.stopNote(key, 0);
        }
    }

    private int releaseAll() {
        int released = 0;
        for (Integer index : new ArrayList<>(heldKeys.keySet())) {
            released += heldKeys.get(index).size();
            auditionGeneration.merge(index, 1, Integer::sum);
            release(index);
        }
        return released;
    }

    /** Stops the audition timer; called when the extension exits. */
    void close() {
        releaseTimer.shutdownNow();
    }

    // ------------------------------------------------------ remote controls

    private String remoteControls() {
        StringBuilder json = new StringBuilder("{\"ok\":true,\"device_exists\":")
                .append(cursorDevice.exists().get())
                .append(",\"page_count\":").append(remotePage.pageCount().get())
                .append(",\"selected_page_index\":").append(remotePage.selectedPageIndex().get())
                .append(",\"page_name\":").append(HostAccess.json(remotePage.getName().get()))
                .append(",\"pages\":[");
        String[] names = remotePage.pageNames().get();
        for (int i = 0; i < names.length; i++) {
            json.append(i > 0 ? "," : "").append(HostAccess.json(names[i]));
        }
        json.append("],\"controls\":[");
        for (int i = 0; i < REMOTE_CONTROLS; i++) {
            RemoteControl control = remotePage.getParameter(i);
            json.append(i > 0 ? "," : "").append("{\"slot\":").append(i)
                    .append(",\"mapped\":").append(control.exists().get())
                    .append(",\"name\":").append(HostAccess.json(control.name().get()))
                    .append(",\"value\":").append(HostAccess.number(control.value().get()))
                    .append(",\"display_value\":").append(HostAccess.json(control.displayedValue().get()))
                    .append('}');
        }
        return json.append("]}").toString();
    }

    private String remotePageSelect(String[] parts) {
        HostAccess.exact(parts, 2, "remote-page-select requires PAGE_INDEX");
        int page = HostAccess.parseInt(parts[1], "page_index");
        requireDevice();
        if (page < 0 || page >= remotePage.pageCount().get()) {
            throw new IllegalArgumentException("page_index does not exist: " + page);
        }
        remotePage.selectedPageIndex().set(page);
        return submitted("remote_page_select").append(",\"page_index\":").append(page).append('}').toString();
    }

    private String remotePageEdit(String command, String[] parts) {
        HostAccess.exact(parts, 2, command + " requires SELECTION_TOKEN");
        guardSelection(parts[1]);
        if (command.equals("remote-page-create")) {
            remotePage.createPresetPage();
            return submitted("remote_page_create").append('}').toString();
        }
        if (remotePage.pageCount().get() == 0) {
            throw new IllegalStateException("the selected device has no remote-control page");
        }
        int page = remotePage.selectedPageIndex().get();
        remotePage.deleteObject();
        return submitted("remote_page_delete").append(",\"page_index\":").append(page).append('}').toString();
    }

    private String remoteControlRename(String[] parts) {
        HostAccess.exact(parts, 4, "remote-control-rename requires SELECTION_TOKEN SLOT NAME");
        int slot = remoteSlot(parts[2]);
        String name = decodeName(parts[3]);
        guardSelection(parts[1]);
        requirePage();
        remotePage.getParameter(slot).name().set(name);
        return submitted("remote_control_rename").append(",\"slot\":").append(slot)
                .append(",\"name\":").append(HostAccess.json(name)).append('}').toString();
    }

    private String remoteControlSet(String[] parts) {
        HostAccess.exact(parts, 4, "remote-control-set requires SELECTION_TOKEN SLOT VALUE");
        int slot = remoteSlot(parts[2]);
        double value = HostAccess.finiteDouble(parts[3], "value");
        if (value < 0.0 || value > 1.0) {
            throw new IllegalArgumentException("value must be normalized between 0 and 1");
        }
        guardSelection(parts[1]);
        requirePage();
        RemoteControl control = remotePage.getParameter(slot);
        if (!control.exists().get()) {
            throw new IllegalStateException("remote control slot " + slot + " is not mapped");
        }
        control.value().set(value);
        return submitted("remote_control_set").append(",\"slot\":").append(slot)
                .append(",\"value\":").append(HostAccess.number(value)).append('}').toString();
    }

    // ---------------------------------------------------------- cue markers

    private String markers() {
        StringBuilder json = new StringBuilder("{\"ok\":true,\"marker_count\":")
                .append(cueMarkers.itemCount().get())
                .append(",\"play_position_beats\":").append(HostAccess.number(transport.playPosition().get()))
                .append(",\"markers\":[");
        boolean first = true;
        for (int i = 0; i < CUE_MARKERS; i++) {
            CueMarker marker = cueMarkers.getItemAt(i);
            if (!marker.exists().get()) {
                continue;
            }
            json.append(first ? "" : ",").append("{\"marker_index\":").append(i)
                    .append(",\"name\":").append(HostAccess.json(marker.name().get()))
                    .append(",\"position_beats\":").append(HostAccess.number(marker.position().get()))
                    .append('}');
            first = false;
        }
        return json.append("]}").toString();
    }

    private String markerAdd(String[] parts) {
        HostAccess.exact(parts, 2, "marker-add requires PROJECT_TOKEN");
        guardProject(parts[1], "marker creation");
        transport.addCueMarkerAtPlaybackPosition();
        return submitted("marker_add").append(",\"position_beats\":")
                .append(HostAccess.number(transport.playPosition().get())).append('}').toString();
    }

    private String markerRename(String[] parts) {
        HostAccess.exact(parts, 4, "marker-rename requires PROJECT_TOKEN MARKER_INDEX NAME");
        int index = markerIndex(parts[2]);
        String name = decodeName(parts[3]);
        guardProject(parts[1], "marker renaming");
        existingMarker(index).name().set(name);
        return submitted("marker_rename").append(",\"marker_index\":").append(index)
                .append(",\"name\":").append(HostAccess.json(name)).append('}').toString();
    }

    private String markerMove(String[] parts) {
        HostAccess.exact(parts, 4, "marker-move requires PROJECT_TOKEN MARKER_INDEX POSITION_BEATS");
        int index = markerIndex(parts[2]);
        double position = HostAccess.finiteDouble(parts[3], "position_beats");
        if (position < 0.0 || position > 24576.0) {
            throw new IllegalArgumentException("position_beats must be between 0 and 24576");
        }
        guardProject(parts[1], "marker moving");
        existingMarker(index).position().set(position);
        return submitted("marker_move").append(",\"marker_index\":").append(index)
                .append(",\"position_beats\":").append(HostAccess.number(position)).append('}').toString();
    }

    private String markerJump(String[] parts) {
        HostAccess.exact(parts, 2, "marker-jump requires MARKER_INDEX");
        int index = markerIndex(parts[1]);
        existingMarker(index).launch(false);
        return submitted("marker_jump").append(",\"marker_index\":").append(index).append('}').toString();
    }

    private String markerDelete(String[] parts) {
        HostAccess.exact(parts, 3, "marker-delete requires PROJECT_TOKEN MARKER_INDEX");
        int index = markerIndex(parts[2]);
        guardProject(parts[1], "marker deletion");
        existingMarker(index).deleteObject();
        return submitted("marker_delete").append(",\"marker_index\":").append(index).append('}').toString();
    }

    // -------------------------------------------------------------- helpers

    private void guardProject(String token, String what) {
        guards.checkProjectToken(token);
        if (guards.isRecording()) {
            throw new IllegalStateException(what + " is rejected while recording");
        }
    }

    private void guardSelection(String token) {
        guards.checkSelectionToken(token);
        if (guards.isRecording()) {
            throw new IllegalStateException("remote-control edits are rejected while recording");
        }
    }

    private void requireDevice() {
        if (!cursorDevice.exists().get()) {
            throw new IllegalStateException("no device is selected");
        }
    }

    private void requirePage() {
        requireDevice();
        if (remotePage.pageCount().get() == 0) {
            throw new IllegalStateException("the selected device has no remote-control page");
        }
    }

    private int trackIndex(String value) {
        int index = HostAccess.parseInt(value, "track_index");
        if (index < 0 || index >= trackBank.getCapacityOfBank()) {
            throw new IllegalArgumentException("track_index is outside the main track bank");
        }
        return index;
    }

    private Track existingTrack(int index) {
        Track track = trackBank.getItemAt(index);
        if (!track.exists().get()) {
            throw new IllegalArgumentException("track does not exist: " + index);
        }
        return track;
    }

    private int sceneIndex(String value) {
        int index = HostAccess.parseInt(value, "scene_index");
        if (index < 0 || index >= sceneBank.getCapacityOfBank()) {
            throw new IllegalArgumentException(
                    "scene_index must be between 0 and " + (sceneBank.getCapacityOfBank() - 1));
        }
        return index;
    }

    private Scene existingScene(int index) {
        Scene scene = sceneBank.getItemAt(index);
        if (!scene.exists().get()) {
            throw new IllegalArgumentException("scene does not exist: " + index);
        }
        return scene;
    }

    private static int remoteSlot(String value) {
        int slot = HostAccess.parseInt(value, "slot");
        if (slot < 0 || slot >= REMOTE_CONTROLS) {
            throw new IllegalArgumentException("slot must be between 0 and " + (REMOTE_CONTROLS - 1));
        }
        return slot;
    }

    private static int markerIndex(String value) {
        int index = HostAccess.parseInt(value, "marker_index");
        if (index < 0 || index >= CUE_MARKERS) {
            throw new IllegalArgumentException("marker_index must be between 0 and " + (CUE_MARKERS - 1));
        }
        return index;
    }

    private CueMarker existingMarker(int index) {
        CueMarker marker = cueMarkers.getItemAt(index);
        if (!marker.exists().get()) {
            throw new IllegalArgumentException("cue marker does not exist: " + index);
        }
        return marker;
    }

    static String decodeName(String encoded) {
        String name;
        try {
            name = new String(Base64.getUrlDecoder().decode(encoded), StandardCharsets.UTF_8).strip();
        } catch (IllegalArgumentException error) {
            throw new IllegalArgumentException("name must be base64url encoded");
        }
        if (name.isEmpty() || name.length() > MAX_NAME_LENGTH
                || name.chars().anyMatch(c -> c < 32 || c == 127)) {
            throw new IllegalArgumentException(
                    "name must be 1-" + MAX_NAME_LENGTH + " printable characters");
        }
        return name;
    }

    private static StringBuilder submitted(String operation) {
        return new StringBuilder("{\"ok\":true,\"status\":\"submitted\",\"verified\":false")
                .append(",\"observation\":\"immediate_proxy_read_not_completion\"")
                .append(",\"operation\":").append(HostAccess.json(operation));
    }
}
