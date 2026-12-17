package io.github.critxjt.bitwig.gridbridge;

import com.bitwig.extension.controller.ControllerExtension;
import com.bitwig.extension.controller.api.ControllerHost;
import com.bitwig.extension.controller.api.CursorDevice;
import com.bitwig.extension.controller.api.CursorRemoteControlsPage;
import com.bitwig.extension.controller.api.CursorDeviceFollowMode;
import com.bitwig.extension.controller.api.CursorTrack;
import com.bitwig.extension.controller.api.DeviceBank;
import com.bitwig.extension.controller.api.TrackBank;
import com.bitwig.extension.controller.api.Parameter;
import com.bitwig.extension.controller.api.Action;
import com.bitwig.extension.controller.api.Application;
import com.bitwig.extension.controller.api.Project;

import java.io.BufferedReader;
import java.io.BufferedWriter;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.Locale;
import java.util.function.Consumer;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Local line-oriented bridge for selected-device and Grid document access.
 *
 * Stable Controller API operations and version-gated private Grid operations
 * share one host-thread scheduler and Bitwig's native undo history.
 */
public final class GridBridgeExtension extends ControllerExtension {
    private static final int PORT = 8765;
    private static final int CONTROL_COUNT = 8;
    private static final int UNDO_RESTORE_DEVICES = 64;

    private final ControllerHost host;
    private CursorDevice cursorDevice;
    private CursorDevice primaryDevice;
    private CursorRemoteControlsPage remotePage;
    private Application application;
    private Project project;
    private CursorTrack cursorTrack;
    private TrackBank trackBank;
    /** Top-level devices of the cursor track, used to restore selection after undo. */
    private DeviceBank trackDevices;
    private HostAccess hostAccess;
    private ServerSocket serverSocket;
    private ExecutorService clients;
    private Thread acceptThread;

    GridBridgeExtension(GridBridgeExtensionDefinition definition, ControllerHost host) {
        super(definition, host);
        this.host = host;
    }

    @Override
    public void init() {
        GridGraphAccess.initialize(host.getHostVersion());
        cursorTrack = host.createCursorTrack(
                "BitwigGridBridgeTrack", "Bitwig Grid Bridge cursor", 0, 0, true);
        trackBank = host.createMainTrackBank(64, 8, 16);
        for (int i = 0; i < trackBank.getCapacityOfBank(); i++) {
            trackBank.getItemAt(i).exists().markInterested();
            trackBank.getItemAt(i).name().markInterested();
            trackBank.getItemAt(i).channelId().markInterested();
        }
        cursorTrack.channelId().markInterested();
        trackDevices = cursorTrack.createDeviceBank(UNDO_RESTORE_DEVICES);
        for (int i = 0; i < UNDO_RESTORE_DEVICES; i++) {
            trackDevices.getDevice(i).exists().markInterested();
        }
        cursorDevice = cursorTrack.createCursorDevice(
                "BitwigGridBridgeDevice", "Bitwig Grid Bridge device", 0,
                CursorDeviceFollowMode.FOLLOW_SELECTION);
        primaryDevice = cursorTrack.createCursorDevice(
                "BitwigGridBridgePrimary", "Bitwig Grid Bridge primary device", 0,
                CursorDeviceFollowMode.FIRST_INSTRUMENT_OR_DEVICE);
        primaryDevice.exists().markInterested();
        application = host.createApplication();
        project = host.getProject();
        application.projectName().markInterested();
        application.panelLayout().markInterested();
        application.canUndo().markInterested();
        application.canRedo().markInterested();
        project.isModified().markInterested();
        remotePage = cursorDevice.createCursorRemoteControlsPage(CONTROL_COUNT);
        cursorDevice.name().markInterested();
        cursorDevice.deviceType().markInterested();
        cursorDevice.exists().markInterested();
        cursorDevice.position().markInterested();
        cursorDevice.isNested().markInterested();
        cursorDevice.isPlugin().markInterested();
        cursorDevice.isNested().markInterested();
        cursorDevice.hasLayers().markInterested();
        cursorDevice.hasDrumPads().markInterested();
        cursorDevice.hasSlots().markInterested();
        cursorDevice.slotNames().markInterested();
        for (int i = 0; i < CONTROL_COUNT; i++) {
            Parameter parameter = remotePage.getParameter(i);
            parameter.exists().markInterested();
            parameter.name().markInterested();
            parameter.value().markInterested();
            parameter.displayedValue().markInterested();
        }
        hostAccess = new HostAccess(
                host, cursorTrack, cursorDevice, remotePage, trackBank, application, project,
                this::runOnHost);

        clients = Executors.newCachedThreadPool(r -> {
            Thread thread = new Thread(r, "bitwig-grid-bridge-client");
            thread.setDaemon(true);
            return thread;
        });
        try {
            serverSocket = new ServerSocket(PORT, 16, java.net.InetAddress.getLoopbackAddress());
        } catch (IOException error) {
            host.errorln("Bitwig Grid Bridge could not bind 127.0.0.1:" + PORT + ": " + error);
            return;
        }
        acceptThread = new Thread(this::acceptClients, "bitwig-grid-bridge-accept");
        acceptThread.setDaemon(true);
        acceptThread.start();
        host.println("Bitwig Grid Bridge listening on 127.0.0.1:" + PORT);
    }

    private void acceptClients() {
        while (serverSocket != null && !serverSocket.isClosed()) {
            try {
                Socket socket = serverSocket.accept();
                clients.submit(() -> serve(socket));
            } catch (IOException error) {
                if (serverSocket != null && !serverSocket.isClosed()) {
                    host.errorln("Bitwig Grid Bridge accept failed: " + error);
                }
            }
        }
    }

    private void serve(Socket socket) {
        try (socket;
             BufferedReader reader = new BufferedReader(new InputStreamReader(
                     socket.getInputStream(), StandardCharsets.UTF_8));
             BufferedWriter writer = new BufferedWriter(new OutputStreamWriter(
                     socket.getOutputStream(), StandardCharsets.UTF_8))) {
            String line;
            while ((line = reader.readLine()) != null) {
                writer.write(handle(line));
                writer.newLine();
                writer.flush();
            }
        } catch (IOException error) {
            host.println("Bitwig Grid Bridge client closed: " + error.getMessage());
        }
    }

    private String handle(String command) {
        String[] parts = command.trim().split("\\s+");
        if (parts.length == 0 || parts[0].isEmpty()) {
            return error("empty command");
        }
        try {
            if (hostAccess.handles(parts[0])) {
                return hostAccess.handle(parts);
            }
            return switch (parts[0].toLowerCase(Locale.ROOT)) {
                case "state" -> state();
                case "set" -> {
                    require(parts, 3);
                    int index = Integer.parseInt(parts[1]);
                    double value = Double.parseDouble(parts[2]);
                    set(index, value);
                    yield "{\"ok\":true,\"changed\":[" + index + "]}";
                }
                case "history" -> history();
                case "actions" -> actions(parts);
                case "action" -> invokeAction(parts);
                case "undo" -> undoRedo(true);
                case "redo" -> undoRedo(false);
                case "capabilities" -> capabilities();
                case "inspect" -> inspect();
                case "graph-capabilities" ->
                        GridGraphAccess.capabilities(cursorDevice);
                case "graph-state" -> GridGraphAccess.readOnDocumentThread(
                        () -> GridGraphAccess.snapshot(cursorDevice));
                case "graph-edit" -> graphEdit(parts);
                case "graph-modulators" -> graphModulators(parts);
                case "graph-host-modulators" ->
                        runOnHost(() -> GridGraphAccess.hostModulators(cursorDevice));
                case "graph-catalog" -> graphCatalog(parts);
                case "device-catalog" -> GridGraphAccess.readOnDocumentThread(
                        () -> GridGraphAccess.deviceCatalog(query(parts)));
                case "graph-resolve" -> {
                    require(parts, 5);
                    if (parts[4].length() > 1368) {
                        throw new IllegalArgumentException("display_value is too long");
                    }
                    String display = new String(java.util.Base64.getUrlDecoder().decode(parts[4]),
                            StandardCharsets.UTF_8);
                    yield GridGraphAccess.readOnDocumentThread(
                            () -> GridGraphAccess.resolveParameter(
                                    cursorDevice, parts[1], parts[2], parts[3], display));
                }
                case "batch" -> batch(parts);
                case "tracks" -> tracks();
                case "track" -> track(parts);
                case "track-first" -> runOnHost(() -> {
                    cursorTrack.selectChannel(trackBank.getItemAt(0));
                    return "{\"ok\":true,\"selection\":\"track-first\"}";
                });
                case "track-next" -> runOnHost(() -> {
                    cursorTrack.selectNext();
                    return "{\"ok\":true,\"selection\":\"track-next\"}";
                });
                case "track-previous" -> runOnHost(() -> {
                    cursorTrack.selectPrevious();
                    return "{\"ok\":true,\"selection\":\"track-previous\"}";
                });
                case "device-first" -> runOnHost(() -> {
                    cursorDevice.selectFirst();
                    return "{\"ok\":true,\"selection\":\"device-first\"}";
                });
                case "device-primary" -> runOnHost(() -> {
                    if (!primaryDevice.exists().get()) {
                        throw new IllegalStateException("cursor track has no primary device");
                    }
                    cursorDevice.selectDevice(primaryDevice);
                    return "{\"ok\":true,\"selection\":\"device-primary\"}";
                });
                case "device-editor" -> runOnHost(() -> {
                    cursorDevice.selectInEditor();
                    return "{\"ok\":true,\"selection\":\"device-editor\"}";
                });
                case "next" -> runOnHost(() -> { cursorDevice.selectNext(); return "{\"ok\":true}"; });
                case "previous" -> runOnHost(() -> { cursorDevice.selectPrevious(); return "{\"ok\":true}"; });
                case "parent" -> runOnHost(() -> { cursorDevice.selectParent(); return "{\"ok\":true}"; });
                case "ping" -> "{\"ok\":true,\"bridge\":\"bitwig-grid-bridge\"}";
                default -> error("unknown command: " + parts[0]);
            };
        } catch (IllegalArgumentException error) {
            return error(error.getMessage());
        } catch (RuntimeException error) {
            host.errorln("Bitwig Grid Bridge command failed: " + error);
            return error(error.toString());
        }
    }
    private String capabilities() {
        String graph = GridGraphAccess.capabilities(cursorDevice);
        boolean graphAvailable = graph.contains("\"graph_available\":true");
        return "{\"ok\":true,\"protocol\":4,\"graph_available\":"
                + graphAvailable
                + ",\"selected_device\":true,\"remote_controls\":true"
                + ",\"host_version\":" + json(host.getHostVersion())
                + ",\"host_platform\":" + json(host.getPlatformType().name())
                + ",\"container_inspection\":true,\"batch_writes\":true"
                + ",\"host_thread_scheduling\":true,\"application_actions\":true"
                + ",\"device_insertion\":true,\"undo_redo\":true"
                + ",\"song_state\":true,\"transport_control\":true"
                + ",\"mix_controls\":true,\"device_inventory\":true"
                + ",\"guarded_device_mutations\":true,\"track_bank_capacity\":64"
                + ",\"max_remote_controls\":" + CONTROL_COUNT
                + hostAccess.liveCapabilities()
                + ",\"grid_graph\":" + graph + "}";
    }

    private String history() {
        return runOnHost(() -> "{\"ok\":true"
                + ",\"project_name\":" + json(application.projectName().get())
                + ",\"project_modified\":" + project.isModified().get()
                + ",\"can_undo\":" + application.canUndo().get()
                + ",\"can_redo\":" + application.canRedo().get()
                + ",\"panel_layout\":" + json(application.panelLayout().get())
                + "}");
    }

    private String tracks() {
        return runOnHost(() -> {
            StringBuilder result = new StringBuilder("{\"ok\":true,\"tracks\":[");
            boolean first = true;
            for (int i = 0; i < trackBank.getCapacityOfBank(); i++) {
                var track = trackBank.getItemAt(i);
                if (!track.exists().get()) {
                    continue;
                }
                if (!first) {
                    result.append(',');
                }
                first = false;
                result.append("{\"index\":").append(i);
                result.append(",\"name\":").append(json(track.name().get())).append('}');
            }
            return result.append("]}").toString();
        });
    }

    private String track(String[] parts) {
        require(parts, 2);
        int index = Integer.parseInt(parts[1]);
        if (index < 0 || index >= trackBank.getCapacityOfBank()) {
            throw new IllegalArgumentException("track index is outside the main track bank");
        }
        return runOnHost(() -> {
            var selected = trackBank.getItemAt(index);
            if (!selected.exists().get()) {
                throw new IllegalArgumentException("track does not exist: " + index);
            }
            cursorTrack.selectChannel(selected);
            return "{\"ok\":true,\"selection\":\"track\",\"index\":" + index
                    + ",\"name\":" + json(selected.name().get()) + "}";
        });
    }
    private static String query(String[] parts) {
        if (parts.length == 1) {
            return "";
        }
        StringBuilder joined = new StringBuilder(parts[1]);
        for (int i = 2; i < parts.length; i++) {
            joined.append(' ').append(parts[i]);
        }
        return joined.toString();
    }

    private String graphCatalog(String[] parts) {
        return GridGraphAccess.readOnDocumentThread(() -> GridGraphAccess.catalog(query(parts)));
    }

    private String graphModulators(String[] parts) {
        return GridGraphAccess.readOnDocumentThread(() -> GridGraphAccess.modulatorCatalog(query(parts)));
    }

    private String graphEdit(String[] parts) {
        if (parts.length < 3) {
            throw new IllegalArgumentException("graph-edit requires a revision and operation");
        }
        String revision = parts[1];
        String operation = parts[2];
        switch (operation) {
            case "insert", "insert-modulator" -> {
                requireExact(parts, 6);
                java.util.UUID packageId = java.util.UUID.fromString(parts[3]);
                int x = Integer.parseInt(parts[4]);
                int y = Integer.parseInt(parts[5]);
                requireCoordinates(x, y);
                return awaitGraphMutation("inserting a Grid module", revision, completion -> {
                    if (operation.equals("insert-modulator")) {
                        GridGraphAccess.insertModulator(cursorDevice, packageId, x, y, completion);
                    } else {
                        GridGraphAccess.insert(cursorDevice, packageId, x, y, completion);
                    }
                });
            }
            case "set", "set-modulator" -> {
                requireExact(parts, 6);
                String parameterId = new String(
                        Base64.getUrlDecoder().decode(parts[4]), StandardCharsets.UTF_8);
                if (parameterId.isEmpty()) {
                    throw new IllegalArgumentException("parameter ID must not be empty");
                }
                return awaitGraphMutation("setting a Grid parameter", revision, completion -> {
                    if (operation.equals("set-modulator")) {
                        GridGraphAccess.setModulatorParameter(
                                cursorDevice, parts[3], parameterId, parts[5], completion);
                    } else {
                        GridGraphAccess.setParameter(
                                cursorDevice, parts[3], parameterId, parts[5], completion);
                    }
                });
            }
            case "connect", "connect-modulator" -> {
                requireExact(parts, 7);
                int sourcePort = Integer.parseInt(parts[4]);
                int targetPort = Integer.parseInt(parts[6]);
                return awaitGraphMutation("connecting Grid ports", revision, completion -> {
                    if (operation.equals("connect-modulator")) {
                        GridGraphAccess.connectModulator(
                                cursorDevice, parts[3], sourcePort, parts[5], targetPort, completion);
                    } else {
                        GridGraphAccess.connect(
                                cursorDevice, parts[3], sourcePort, parts[5], targetPort, completion);
                    }
                });
            }
            case "disconnect" -> {
                requireExact(parts, 5);
                int targetPort = Integer.parseInt(parts[4]);
                return awaitGraphMutation("disconnecting Grid ports", revision, completion ->
                        GridGraphAccess.disconnect(cursorDevice, parts[3], targetPort, completion));
            }
            case "move" -> {
                requireExact(parts, 6);
                int x = Integer.parseInt(parts[4]);
                int y = Integer.parseInt(parts[5]);
                requireCoordinates(x, y);
                return awaitGraphMutation("moving a Grid module", revision, completion ->
                        GridGraphAccess.move(cursorDevice, parts[3], x, y, completion));
            }
            case "clear" -> {
                requireExact(parts, 3);
                return awaitGraphMutation("clearing the Grid graph", revision, completion ->
                        GridGraphAccess.clear(cursorDevice, completion));
            }
            default -> throw new IllegalArgumentException("unknown graph edit: " + operation);
        }
    }

    private static void requireExact(String[] parts, int length) {
        if (parts.length != length) {
            throw new IllegalArgumentException("unexpected number of command arguments");
        }
    }

    private static void requireCoordinates(int x, int y) {
        if (x < -4096 || x > 4096 || y < -4096 || y > 4096) {
            throw new IllegalArgumentException("Grid coordinates must be between -4096 and 4096");
        }
    }
    private String awaitGraphMutation(
            String description,
            String expectedRevision,
            Consumer<Consumer<String>> start) {
        AtomicReference<String> response = new AtomicReference<>();
        CountDownLatch completed = new CountDownLatch(1);
        Consumer<String> finish = value -> {
            if (response.compareAndSet(null, value)) {
                completed.countDown();
            }
        };
        GridGraphAccess.dispatch(() -> {
            try {
                GridGraphAccess.requireRevision(cursorDevice, expectedRevision);
                start.accept(finish);
            } catch (Exception failure) {
                finish.accept(error(failure.toString()));
            }
        });
        try {
            if (!completed.await(10, TimeUnit.SECONDS)) {
                throw new IllegalStateException(
                        "Timed out " + description + "; observe the graph before any further write");
            }
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("Interrupted " + description, error);
        }
        return response.get();
    }



    private String actions(String[] parts) {
        String filter = query(parts).toLowerCase(Locale.ROOT);
        return runOnHost(() -> {
            StringBuilder result = new StringBuilder("{\"ok\":true,\"actions\":[");
            boolean first = true;
            for (Action action : application.getActions()) {
                String id = action.getId();
                String name = action.getName();
                String menu = action.getMenuItemText();
                String searchable = (id + " " + name + " " + menu).toLowerCase(Locale.ROOT);
                if (!filter.isEmpty() && !searchable.contains(filter)) continue;
                if (!first) result.append(',');
                first = false;
                result.append("{\"id\":").append(json(id));
                result.append(",\"name\":").append(json(name));
                result.append(",\"menu\":").append(json(menu)).append('}');
            }
            return result.append("]}").toString();
        });
    }

    /** Remembered device selection: track channel id and top-level chain position. */
    private record Selection(String trackId, int position) {
    }

    /**
     * Runs undo/redo and restores the device selection Bitwig drops when the
     * undone change replaced the selected device's document target. Only
     * top-level devices can be restored; nested selections report false.
     */
    private String undoRedo(boolean undo) {
        Selection before = runOnHost(() -> {
            if (!cursorDevice.exists().get() || cursorDevice.isNested().get()) {
                return null;
            }
            String trackId = cursorTrack.channelId().get();
            return trackId == null || trackId.isEmpty()
                    ? null : new Selection(trackId, cursorDevice.position().get());
        });
        runOnHost(() -> {
            if (undo) {
                application.undo();
            } else {
                application.redo();
            }
            return null;
        });
        String restored = "null";
        if (before != null) {
            restored = String.valueOf(waitForTarget() || restoreSelection(before));
        }
        return "{\"ok\":true,\"selection_restored\":" + restored + "}";
    }

    private boolean waitForTarget() {
        for (int i = 0; i < 4; i++) {
            pause(50);
            if (GridGraphAccess.hasSelectedTarget(cursorDevice)) {
                return true;
            }
        }
        return false;
    }

    private boolean restoreSelection(Selection selection) {
        boolean selected = runOnHost(() -> {
            for (int i = 0; i < trackBank.getCapacityOfBank(); i++) {
                var track = trackBank.getItemAt(i);
                if (track.exists().get() && selection.trackId().equals(track.channelId().get())) {
                    cursorTrack.selectChannel(track);
                    return true;
                }
            }
            return false;
        });
        if (!selected || selection.position() < 0 || selection.position() >= UNDO_RESTORE_DEVICES) {
            return false;
        }
        for (int attempt = 0; attempt < 20; attempt++) {
            pause(50);
            boolean done = runOnHost(() -> {
                if (!selection.trackId().equals(cursorTrack.channelId().get())) {
                    return false;
                }
                var device = trackDevices.getDevice(selection.position());
                if (!device.exists().get()) {
                    return false;
                }
                cursorDevice.selectDevice(device);
                return true;
            });
            if (done) {
                return waitForTarget();
            }
        }
        return false;
    }

    private static void pause(long millis) {
        try {
            Thread.sleep(millis);
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("interrupted while restoring selection", error);
        }
    }

    private String invokeAction(String[] parts) {
        require(parts, 2);
        // Many action ids contain single spaces ("Select All"); the command
        // line is split on whitespace, so rejoin every word after "action".
        String id = String.join(" ", java.util.Arrays.copyOfRange(parts, 1, parts.length));
        return runOnHost(() -> {
            Action action = application.getAction(id);
            if (action == null) throw new IllegalArgumentException("unknown action: " + id);
            action.invoke();
            return "{\"ok\":true,\"action\":" + json(id) + "}";
        });
    }



    private String inspect() {
        return runOnHost(() -> {
            StringBuilder result = new StringBuilder("{\"ok\":true");
            result.append(",\"exists\":").append(cursorDevice.exists().get());
            result.append(",\"name\":").append(json(cursorDevice.name().get()));
            result.append(",\"device_type\":").append(json(cursorDevice.deviceType().get()));
            result.append(",\"is_plugin\":").append(cursorDevice.isPlugin().get());
            result.append(",\"is_nested\":").append(cursorDevice.isNested().get());
            result.append(",\"has_layers\":").append(cursorDevice.hasLayers().get());
            result.append(",\"has_drum_pads\":").append(cursorDevice.hasDrumPads().get());
            result.append(",\"has_slots\":").append(cursorDevice.hasSlots().get());
            result.append(",\"slot_names\":").append(jsonArray(cursorDevice.slotNames().get()));
            return result.append('}').toString();
        });
    }

    private String batch(String[] parts) {
        require(parts, 2);
        int[][] indexes = new int[parts.length - 1][1];
        double[][] values = new double[parts.length - 1][1];
        for (int i = 1; i < parts.length; i++) {
            String[] assignment = parts[i].split("=", 2);
            if (assignment.length != 2) {
                throw new IllegalArgumentException("batch items must use index=value");
            }
            indexes[i - 1][0] = Integer.parseInt(assignment[0]);
            values[i - 1][0] = Double.parseDouble(assignment[1]);
            validateValue(values[i - 1][0]);
        }
        return runOnHost(() -> {
            StringBuilder changed = new StringBuilder("[");
            for (int i = 0; i < indexes.length; i++) {
                if (i > 0) changed.append(',');
                setImmediate(indexes[i][0], values[i][0]);
                changed.append(indexes[i][0]);
            }
            return "{\"ok\":true,\"changed\":" + changed.append(']') + "}";
        });
    }

    private String state() {
        boolean graphAvailable = GridGraphAccess.graphAvailable(cursorDevice);
        String selection = hostAccess.selectionMetadata();
        return runOnHost(() -> {
            StringBuilder result = new StringBuilder("{\"ok\":true,\"graph_available\":")
                    .append(graphAvailable);
            result.append(",\"exists\":").append(cursorDevice.exists().get());
            result.append(",\"name\":").append(json(cursorDevice.name().get()));
            result.append(",\"device_type\":").append(json(cursorDevice.deviceType().get()));
            result.append(",\"selection\":").append(selection);
            result.append(",\"parameters\":[");
            for (int i = 0; i < CONTROL_COUNT; i++) {
                if (i > 0) result.append(',');
                Parameter parameter = remotePage.getParameter(i);
                result.append("{\"index\":").append(i + 1);
                result.append(",\"exists\":").append(parameter.exists().get());
                result.append(",\"name\":").append(json(parameter.name().get()));
                result.append(",\"value\":").append(parameter.value().get());
                result.append(",\"display\":").append(json(parameter.displayedValue().get()));
                result.append('}');
            }
            return result.append("]}").toString();
        });
    }

    private void set(int index, double value) {
        validateValue(value);
        runOnHost(() -> {
            setImmediate(index, value);
            return null;
        });
    }

    private void setImmediate(int index, double value) {
        if (index < 1 || index > CONTROL_COUNT) {
            throw new IllegalArgumentException("index must be 1-8");
        }
        validateValue(value);
        Parameter parameter = remotePage.getParameter(index - 1);
        if (!parameter.exists().get()) {
            throw new IllegalArgumentException("parameter does not exist");
        }
        parameter.value().setImmediately(value);
    }

    private static void validateValue(double value) {
        if (!Double.isFinite(value) || value < 0 || value > 1) {
            throw new IllegalArgumentException("value must be normalized between 0 and 1");
        }
    }

    private <T> T runOnHost(Callable<T> action) {
        CountDownLatch completed = new CountDownLatch(1);
        AtomicReference<T> result = new AtomicReference<>();
        AtomicReference<RuntimeException> failure = new AtomicReference<>();
        host.scheduleTask(() -> {
            try {
                result.set(action.call());
            } catch (Exception error) {
                failure.set(error instanceof RuntimeException runtime
                        ? runtime
                        : new RuntimeException(error));
            } finally {
                completed.countDown();
            }
        }, 0);
        try {
            if (!completed.await(2, TimeUnit.SECONDS)) {
                throw new IllegalStateException("Bitwig host task timed out");
            }
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("Interrupted waiting for Bitwig host task", error);
        }
        if (failure.get() != null) throw failure.get();
        return result.get();
    }


    private static void require(String[] parts, int count) {
        if (parts.length < count) throw new IllegalArgumentException("missing command arguments");
    }

    private static String error(String message) {
        return "{\"ok\":false,\"error\":" + json(message == null ? "error" : message) + "}";
    }

    private static String json(String value) {
        if (value == null) return "null";
        return "\"" + value.replace("\\", "\\\\").replace("\"", "\\\"")
                .replace("\n", "\\n").replace("\r", "\\r") + "\"";
    }

    private static String jsonArray(String[] values) {
        if (values == null) return "null";
        StringBuilder result = new StringBuilder("[");
        for (int i = 0; i < values.length; i++) {
            if (i > 0) result.append(',');
            result.append(json(values[i]));
        }
        return result.append(']').toString();
    }

    @Override
    public void exit() {
        if (serverSocket != null) {
            try { serverSocket.close(); } catch (IOException ignored) { }
        }
        if (clients != null) clients.shutdownNow();
        if (hostAccess != null) hostAccess.close();
        cursorDevice = null;
        remotePage = null;
        application = null;
        project = null;
    }

    @Override
    public void flush() {
        // State is read directly from subscribed API values.
    }
}
