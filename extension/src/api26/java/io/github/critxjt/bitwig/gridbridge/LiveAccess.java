package io.github.critxjt.bitwig.gridbridge;

import com.bitwig.extension.controller.api.AutomationLane;
import com.bitwig.extension.controller.api.AutomationLaneBank;
import com.bitwig.extension.controller.api.AutomationLaneBankContentFilter;
import com.bitwig.extension.controller.api.BrowserItem;
import com.bitwig.extension.controller.api.BrowserResultsItemBank;
import com.bitwig.extension.controller.api.Clip;
import com.bitwig.extension.controller.api.ClipLauncherSlot;
import com.bitwig.extension.controller.api.ClipLauncherSlotBank;
import com.bitwig.extension.controller.api.ControllerHost;
import com.bitwig.extension.controller.api.CursorDevice;
import com.bitwig.extension.controller.api.CursorTrack;
import com.bitwig.extension.controller.api.InsertionPoint;
import com.bitwig.extension.controller.api.ModulationSource;
import com.bitwig.extension.controller.api.ModulationSourceBank;
import com.bitwig.extension.controller.api.NoteStep;
import com.bitwig.extension.controller.api.Parameter;
import com.bitwig.extension.controller.api.PopupBrowser;
import com.bitwig.extension.controller.api.Track;
import com.bitwig.extension.controller.api.TrackBank;
import com.bitwig.extension.controller.api.Transport;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.TreeMap;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.function.Function;

/**
 * Controller API 26 (Bitwig 6.2) features: launcher clips and notes, automation
 * lane inventory, device modulators, and the insertion browser.
 *
 * <p>Unlike {@link HostAccess}, commands here schedule their own host tasks.
 * Some operations change a Bitwig selection and must wait for Bitwig to publish
 * the new state, which only happens between host tasks. Waiting therefore
 * happens on the client thread, and every write re-verifies its target inside
 * the same host task that performs it.</p>
 */
final class LiveAccess implements LiveFeatures {
    /** Read grid: 1/16-note steps, 2048 steps = 512 beats, all 128 keys. */
    static final double READ_STEP_BEATS = 0.25;
    static final int GRID_STEPS = 2048;
    private static final int GRID_KEYS = 128;
    private static final int MAX_NOTES = 4096;
    private static final int AUTOMATION_LANES = 64;
    private static final int MODULATION_SOURCES = 32;
    private static final int BROWSER_RESULTS = 32;
    private static final int BIND_POLLS = 40;
    private static final long POLL_MILLIS = 50;

    private final TrackBank trackBank;
    private final CursorTrack cursorTrack;
    private final CursorDevice cursorDevice;
    private final Function<Callable<String>, String> scheduler;
    private final HostAccess guards;
    private final Transport transport;
    private final Clip cursorClip;
    private final AutomationLaneBank automationLanes;
    private final ModulationSourceBank modulationSources;
    private final PopupBrowser browser;
    private final BrowserResultsItemBank browserResults;
    /** Observed note steps of the cursor clip keyed by channel/x/key; host thread only. */
    private final Map<Long, NoteStep> steps = new HashMap<>();
    /** The arranger clip the user selected, and its observed note steps. */
    private final Clip arrangerClip;
    private final Map<Long, NoteStep> arrangerSteps = new HashMap<>();

    LiveAccess(
            ControllerHost host,
            CursorTrack cursorTrack,
            CursorDevice cursorDevice,
            TrackBank trackBank,
            Function<Callable<String>, String> scheduler,
            HostAccess guards) {
        this.trackBank = trackBank;
        this.cursorTrack = cursorTrack;
        this.cursorDevice = cursorDevice;
        this.scheduler = scheduler;
        this.guards = guards;

        transport = host.createTransport();
        for (Parameter harmony : new Parameter[]{transport.rootKey(), transport.scale()}) {
            harmony.displayedValue().markInterested();
            harmony.discreteValueNames().markInterested();
            harmony.discreteValueCount().markInterested();
            harmony.value().markInterested();
        }

        cursorClip = host.createLauncherCursorClip(GRID_STEPS, GRID_KEYS);
        cursorClip.setStepSize(READ_STEP_BEATS);
        cursorClip.scrollToKey(0);
        cursorClip.scrollToStep(0);
        cursorClip.exists().markInterested();
        cursorClip.getTrack().channelId().markInterested();
        cursorClip.getTrack().name().markInterested();
        cursorClip.clipLauncherSlot().sceneIndex().markInterested();
        cursorClip.clipLauncherSlot().name().markInterested();
        cursorClip.getLoopStart().markInterested();
        cursorClip.getLoopLength().markInterested();
        cursorClip.isLoopEnabled().markInterested();
        cursorClip.getPlayStart().markInterested();
        cursorClip.getPlayStop().markInterested();
        observeSteps(cursorClip, steps);

        arrangerClip = host.createArrangerCursorClip(GRID_STEPS, GRID_KEYS);
        arrangerClip.setStepSize(READ_STEP_BEATS);
        arrangerClip.scrollToKey(0);
        arrangerClip.scrollToStep(0);
        arrangerClip.exists().markInterested();
        arrangerClip.getTrack().channelId().markInterested();
        arrangerClip.getTrack().name().markInterested();
        arrangerClip.getLoopStart().markInterested();
        arrangerClip.getLoopLength().markInterested();
        arrangerClip.isLoopEnabled().markInterested();
        arrangerClip.getPlayStart().markInterested();
        arrangerClip.getPlayStop().markInterested();
        observeSteps(arrangerClip, arrangerSteps);

        for (int t = 0; t < trackBank.getCapacityOfBank(); t++) {
            Track track = trackBank.getItemAt(t);
            track.channelId().markInterested();
            ClipLauncherSlotBank slots = track.clipLauncherSlotBank();
            for (int s = 0; s < slots.getCapacityOfBank(); s++) {
                ClipLauncherSlot slot = slots.getItemAt(s);
                slot.exists().markInterested();
                slot.name().markInterested();
                slot.hasContent().markInterested();
                slot.isPlaying().markInterested();
                slot.isPlaybackQueued().markInterested();
                slot.isRecording().markInterested();
                slot.isSelected().markInterested();
                slot.color().markInterested();
            }
        }

        automationLanes = cursorTrack.createAutomationLaneBank(AUTOMATION_LANES);
        automationLanes.setContentFilter(AutomationLaneBankContentFilter.ALL_LANES);
        for (int i = 0; i < AUTOMATION_LANES; i++) {
            AutomationLane lane = automationLanes.getItemAt(i);
            lane.exists().markInterested();
            lane.name().markInterested();
            Parameter parameter = lane.parameter();
            parameter.exists().markInterested();
            parameter.name().markInterested();
            parameter.value().markInterested();
            parameter.displayedValue().markInterested();
        }

        modulationSources = cursorDevice.createModulationSourceBank(MODULATION_SOURCES);
        for (int i = 0; i < MODULATION_SOURCES; i++) {
            ModulationSource source = modulationSources.getItemAt(i);
            source.exists().markInterested();
            source.name().markInterested();
            source.isMapped().markInterested();
            source.isMapping().markInterested();
            source.outputValue().markInterested();
        }

        browser = host.createPopupBrowser();
        browser.exists().markInterested();
        browser.title().markInterested();
        browser.searchText().markInterested();
        browser.contentTypeNames().markInterested();
        browser.selectedContentTypeIndex().markInterested();
        browser.selectedContentTypeName().markInterested();
        browser.resultsColumn().entryCount().markInterested();
        browserResults = browser.resultsColumn().createItemBank(BROWSER_RESULTS);
        for (int i = 0; i < BROWSER_RESULTS; i++) {
            BrowserItem item = browserResults.getItemAt(i);
            item.exists().markInterested();
            item.name().markInterested();
            item.isSelected().markInterested();
        }
    }

    @Override
    public String capabilities() {
        return ",\"api_version\":26,\"launcher_clips\":true,\"clip_notes\":true"
                + ",\"automation_lanes\":true,\"automation_points\":false"
                + ",\"device_modulators\":true,\"song_harmony\":true,\"insert_browser\":true"
                + ",\"arranger_clip_notes\":true";
    }

    // ------------------------------------------------------------- harmony

    @Override
    public void appendHarmony(StringBuilder result) {
        appendHarmony(result, "root_key", transport.rootKey());
        appendHarmony(result, "scale", transport.scale());
    }

    /** Sets the project root key or scale by name; runs on the host thread. */
    @Override
    public void setHarmony(String operation, String encodedName) {
        String name = new String(Base64.getUrlDecoder().decode(encodedName), StandardCharsets.UTF_8).strip();
        Parameter parameter = operation.equals("root-key") ? transport.rootKey() : transport.scale();
        String[] names = parameter.discreteValueNames().get();
        for (int i = 0; i < names.length; i++) {
            if (harmonyNameMatches(names[i], name)) {
                parameter.set(i, names.length);
                return;
            }
        }
        throw new IllegalArgumentException(operation + " must be one of: " + String.join(", ", names));
    }

    /** Matches "C♯ / D♭" against C#, Db, c♯ and the full label. */
    private static boolean harmonyNameMatches(String option, String requested) {
        String wanted = harmonySpelling(requested);
        if (harmonySpelling(option).equals(wanted)) {
            return true;
        }
        for (String alias : option.split("/")) {
            if (harmonySpelling(alias).equals(wanted)) {
                return true;
            }
        }
        return false;
    }

    private static String harmonySpelling(String value) {
        return value.strip().replace('♯', '#').replace('♭', 'b')
                .replaceAll("\\s+", " ").toLowerCase(java.util.Locale.ROOT);
    }

    private static void appendHarmony(StringBuilder result, String key, Parameter parameter) {
        result.append(",\"").append(key).append("\":").append(HostAccess.json(parameter.displayedValue().get()));
        result.append(",\"").append(key).append("_options\":[");
        String[] names = parameter.discreteValueNames().get();
        for (int i = 0; i < names.length; i++) {
            result.append(i > 0 ? "," : "").append(HostAccess.json(names[i]));
        }
        result.append(']');
    }

    @Override
    public String handle(String command, String[] parts) {
        return switch (command) {
            case "clip-slots" -> clipSlots(parts);
            case "clip-create" -> clipCreate(parts);
            case "clip-notes" -> clipNotes(parts);
            case "clip-notes-write" -> clipNotesWrite(parts);
            case "clip-edit" -> clipEdit(parts);
            case "automation-lanes" -> automationLanes(parts);
            case "modulation-sources" -> {
                HostAccess.exact(parts, 1, "modulation-sources takes no arguments");
                yield host(this::modulationSourcesOnHost);
            }
            case "modulator-catalog" -> GridGraphAccess.readOnDocumentThread(
                    () -> GridGraphAccess.deviceModulatorCatalog(joined(parts, 1)));
            case "modulator-insert" -> modulatorInsert(parts);
            case "browser-open" -> browserOpen(parts);
            case "browser-state" -> {
                HostAccess.exact(parts, 1, "browser-state takes no arguments");
                yield host(this::browserStateOnHost);
            }
            case "browser-control" -> browserControl(parts);
            case "arranger-clip" -> {
                HostAccess.exact(parts, 1, "arranger-clip takes no arguments");
                yield host(() -> arrangerClipState(new StringBuilder("{\"ok\":true")).append('}').toString());
            }
            case "arranger-notes" -> arrangerNotes(parts);
            case "arranger-notes-write" -> arrangerNotesWrite(parts);
            case "arranger-clip-edit" -> arrangerClipEdit(parts);
            default -> throw new IllegalArgumentException("unsupported live command: " + command);
        };
    }

    // ---------------------------------------------------------------- clips

    private String clipSlots(String[] parts) {
        HostAccess.exact(parts, 2, "clip-slots requires TRACK_INDEX");
        int trackIndex = trackIndex(parts[1]);
        return host(() -> {
            Track track = existingTrack(trackIndex);
            ClipLauncherSlotBank slots = track.clipLauncherSlotBank();
            StringBuilder json = new StringBuilder("{\"ok\":true,\"track_index\":").append(trackIndex);
            json.append(",\"track_name\":").append(HostAccess.json(track.name().get()));
            json.append(",\"slots\":[");
            for (int s = 0; s < slots.getCapacityOfBank(); s++) {
                ClipLauncherSlot slot = slots.getItemAt(s);
                if (s > 0) {
                    json.append(',');
                }
                json.append("{\"slot_index\":").append(s)
                        .append(",\"exists\":").append(slot.exists().get())
                        .append(",\"has_content\":").append(slot.hasContent().get())
                        .append(",\"name\":").append(HostAccess.json(slot.name().get()))
                        .append(",\"playing\":").append(slot.isPlaying().get())
                        .append(",\"playback_queued\":").append(slot.isPlaybackQueued().get())
                        .append(",\"recording\":").append(slot.isRecording().get())
                        .append(",\"selected\":").append(slot.isSelected().get())
                        .append('}');
            }
            return json.append("]}").toString();
        });
    }

    private String clipCreate(String[] parts) {
        HostAccess.exact(parts, 5, "clip-create requires PROJECT_TOKEN TRACK SLOT LENGTH_BEATS");
        String token = parts[1];
        int trackIndex = trackIndex(parts[2]);
        int slotIndex = slotIndex(parts[3]);
        int length = HostAccess.parseInt(parts[4], "length_beats");
        if (length < 1 || length > 512) {
            throw new IllegalArgumentException("length_beats must be between 1 and 512");
        }
        return host(() -> {
            guards.checkProjectToken(token);
            rejectWhileRecording("clip creation");
            Track track = existingTrack(trackIndex);
            ClipLauncherSlot slot = existingSlot(track, slotIndex);
            if (slot.hasContent().get()) {
                throw new IllegalStateException("slot already has a clip; clip-create only fills empty slots");
            }
            track.clipLauncherSlotBank().createEmptyClip(slotIndex, length);
            return submitted("clip_create", trackIndex, slotIndex)
                    .append(",\"length_beats\":").append(length).append('}').toString();
        });
    }

    private String clipNotes(String[] parts) {
        HostAccess.exact(parts, 3, "clip-notes requires TRACK SLOT");
        int trackIndex = trackIndex(parts[1]);
        int slotIndex = slotIndex(parts[2]);
        bindClip(trackIndex, slotIndex);
        settle();
        return host(() -> {
            requireBound(trackIndex, slotIndex);
            StringBuilder json = new StringBuilder("{\"ok\":true");
            json.append(",\"track_index\":").append(trackIndex);
            json.append(",\"slot_index\":").append(slotIndex);
            json.append(",\"clip_name\":").append(HostAccess.json(cursorClip.clipLauncherSlot().name().get()));
            json.append(",\"loop_enabled\":").append(cursorClip.isLoopEnabled().get());
            json.append(",\"loop_start_beats\":").append(HostAccess.number(cursorClip.getLoopStart().get()));
            json.append(",\"loop_length_beats\":").append(HostAccess.number(cursorClip.getLoopLength().get()));
            json.append(",\"play_start_beats\":").append(HostAccess.number(cursorClip.getPlayStart().get()));
            json.append(",\"play_stop_beats\":").append(HostAccess.number(cursorClip.getPlayStop().get()));
            appendNotes(json, steps);
            json.append("],\"observation\":\"settled_proxy_read\"}");
            return json.toString();
        });
    }

    private record NoteSpec(int step, int pitch, int velocity, double duration, int channel) {
    }

    private String clipNotesWrite(String[] parts) {
        HostAccess.exact(parts, 7,
                "clip-notes-write requires PROJECT_TOKEN TRACK SLOT MODE STEP_BEATS NOTES");
        String token = parts[1];
        int trackIndex = trackIndex(parts[2]);
        int slotIndex = slotIndex(parts[3]);
        String mode = HostAccess.lower(parts[4]);
        if (!mode.equals("replace") && !mode.equals("add")) {
            throw new IllegalArgumentException("mode must be replace or add");
        }
        double stepBeats = HostAccess.finiteDouble(parts[5], "step_beats");
        if (stepBeats < 1.0 / 64.0 || stepBeats > 4.0) {
            throw new IllegalArgumentException("step_beats must be between 1/64 and 4");
        }
        List<NoteSpec> notes = parseNotes(parts[6]);
        bindClip(trackIndex, slotIndex);
        return host(() -> {
            guards.checkProjectToken(token);
            rejectWhileRecording("note writing");
            requireBound(trackIndex, slotIndex);
            writeNotes(cursorClip, mode, stepBeats, notes);
            return submitted("clip_notes_write", trackIndex, slotIndex)
                    .append(",\"mode\":").append(HostAccess.json(mode))
                    .append(",\"step_beats\":").append(HostAccess.number(stepBeats))
                    .append(",\"written\":").append(notes.size()).append('}').toString();
        });
    }

    private static List<NoteSpec> parseNotes(String encoded) {
        List<NoteSpec> notes = new ArrayList<>();
        if (encoded.equals("-")) {
            return notes;
        }
        String[] items = encoded.split(";", -1);
        if (items.length > MAX_NOTES) {
            throw new IllegalArgumentException("at most " + MAX_NOTES + " notes per write");
        }
        for (String item : items) {
            String[] f = item.split(",", -1);
            if (f.length != 5) {
                throw new IllegalArgumentException("each note must be STEP,PITCH,VELOCITY,DURATION,CHANNEL");
            }
            int step = HostAccess.parseInt(f[0], "step");
            int pitch = HostAccess.parseInt(f[1], "pitch");
            int velocity = HostAccess.parseInt(f[2], "velocity");
            double duration = HostAccess.finiteDouble(f[3], "duration_beats");
            int channel = HostAccess.parseInt(f[4], "channel");
            if (step < 0 || step >= GRID_STEPS) {
                throw new IllegalArgumentException("step must be between 0 and " + (GRID_STEPS - 1));
            }
            if (pitch < 0 || pitch > 127 || velocity < 1 || velocity > 127
                    || channel < 0 || channel > 15) {
                throw new IllegalArgumentException("pitch 0-127, velocity 1-127, channel 0-15 required");
            }
            if (duration <= 0.0 || duration > 512.0) {
                throw new IllegalArgumentException("duration_beats must be > 0 and <= 512");
            }
            notes.add(new NoteSpec(step, pitch, velocity, duration, channel));
        }
        return notes;
    }

    private String clipEdit(String[] parts) {
        HostAccess.exactAtLeast(parts, 5, "clip-edit requires PROJECT_TOKEN TRACK SLOT OPERATION");
        String token = parts[1];
        int trackIndex = trackIndex(parts[2]);
        int slotIndex = slotIndex(parts[3]);
        String operation = HostAccess.lower(parts[4]);
        double amount;
        if (operation.equals("quantize")) {
            HostAccess.exact(parts, 6, "quantize requires AMOUNT");
            amount = HostAccess.finiteDouble(parts[5], "amount");
            if (amount < 0.0 || amount > 1.0) {
                throw new IllegalArgumentException("quantize amount must be between 0 and 1");
            }
            bindClip(trackIndex, slotIndex);
        } else {
            HostAccess.exact(parts, 5, operation + " takes no value");
            amount = 0.0;
        }
        return host(() -> {
            guards.checkProjectToken(token);
            Track track = existingTrack(trackIndex);
            ClipLauncherSlot slot = existingSlot(track, slotIndex);
            ClipLauncherSlotBank bank = track.clipLauncherSlotBank();
            boolean needsContent = !operation.equals("stop") && !operation.equals("select");
            if (needsContent && !slot.hasContent().get()) {
                throw new IllegalStateException("slot has no clip");
            }
            switch (operation) {
                case "launch" -> slot.launch();
                case "stop" -> track.stop();
                case "select" -> {
                    slot.select();
                    slot.showInEditor();
                }
                case "clear" -> {
                    rejectWhileRecording("clip clearing");
                    bank.clearSteps(slotIndex);
                }
                case "duplicate" -> {
                    rejectWhileRecording("clip duplication");
                    bank.duplicateContent(slotIndex);
                }
                case "quantize" -> {
                    rejectWhileRecording("quantization");
                    requireBound(trackIndex, slotIndex);
                    cursorClip.quantize(amount);
                }
                default -> throw new IllegalArgumentException(
                        "operation must be launch, stop, select, clear, duplicate or quantize");
            }
            return submitted("clip_" + operation, trackIndex, slotIndex).append('}').toString();
        });
    }

    /** Appends step grid, count and sorted notes of one observed clip (host thread). */
    private static void appendNotes(StringBuilder json, Map<Long, NoteStep> observed) {
        List<NoteStep> notes = new ArrayList<>(new TreeMap<>(observed).values());
        notes.sort((a, b) -> a.x() != b.x() ? Integer.compare(a.x(), b.x())
                : a.y() != b.y() ? Integer.compare(a.y(), b.y())
                : Integer.compare(a.channel(), b.channel()));
        json.append(",\"step_beats\":").append(HostAccess.number(READ_STEP_BEATS));
        json.append(",\"window_beats\":").append(HostAccess.number(GRID_STEPS * READ_STEP_BEATS));
        json.append(",\"count\":").append(notes.size());
        json.append(",\"notes\":[");
        for (int i = 0; i < notes.size(); i++) {
            NoteStep note = notes.get(i);
            if (i > 0) {
                json.append(',');
            }
            json.append("{\"start_beats\":").append(HostAccess.number(
                            (note.x() + note.offset()) * READ_STEP_BEATS))
                    .append(",\"step\":").append(note.x())
                    .append(",\"step_offset\":").append(HostAccess.number(note.offset()))
                    .append(",\"pitch\":").append(note.y())
                    .append(",\"channel\":").append(note.channel())
                    .append(",\"velocity\":").append(HostAccess.number(note.velocity()))
                    .append(",\"duration_beats\":").append(HostAccess.number(note.duration()))
                    .append(",\"muted\":").append(note.isMuted())
                    .append(",\"gain\":").append(HostAccess.number(note.gain()))
                    .append(",\"pan\":").append(HostAccess.number(note.pan()))
                    .append(",\"timbre\":").append(HostAccess.number(note.timbre()))
                    .append(",\"pressure\":").append(HostAccess.number(note.pressure()))
                    .append(",\"transpose\":").append(HostAccess.number(note.transpose()))
                    .append(",\"chance\":").append(note.isChanceEnabled()
                            ? HostAccess.number(note.chance()) : "null")
                    .append('}');
        }
    }

    // -------------------------------------------------------- arranger clip

    /** Appends the selected arranger clip's identity and timing fields (host thread). */
    private StringBuilder arrangerClipState(StringBuilder json) {
        boolean exists = arrangerClip.exists().get();
        json.append(",\"exists\":").append(exists);
        if (!exists) {
            return json.append(",\"hint\":\"select an arranger clip in Bitwig; the API cannot select or create one by position\"");
        }
        json.append(",\"track_id\":").append(HostAccess.json(HostAccess.channelId(arrangerClip.getTrack())));
        json.append(",\"track_name\":").append(HostAccess.json(arrangerClip.getTrack().name().get()));
        json.append(",\"loop_enabled\":").append(arrangerClip.isLoopEnabled().get());
        json.append(",\"loop_start_beats\":").append(HostAccess.number(arrangerClip.getLoopStart().get()));
        json.append(",\"loop_length_beats\":").append(HostAccess.number(arrangerClip.getLoopLength().get()));
        json.append(",\"play_start_beats\":").append(HostAccess.number(arrangerClip.getPlayStart().get()));
        json.append(",\"play_stop_beats\":").append(HostAccess.number(arrangerClip.getPlayStop().get()));
        json.append(",\"arranger_clip_token\":").append(HostAccess.json(arrangerClipToken()));
        return json;
    }

    /** Identity of the selected arranger clip: its track and timing; null without a clip. */
    private String arrangerClipToken() {
        if (!arrangerClip.exists().get()) {
            return null;
        }
        return HostAccess.digest("arranger-clip-v1|" + HostAccess.channelId(arrangerClip.getTrack())
                + '|' + arrangerClip.getPlayStart().get() + '|' + arrangerClip.getPlayStop().get()
                + '|' + arrangerClip.getLoopStart().get() + '|' + arrangerClip.getLoopLength().get()
                + '|' + arrangerClip.isLoopEnabled().get());
    }

    private void requireArrangerClip(String expectedToken) {
        String actual = arrangerClipToken();
        if (actual == null) {
            throw new IllegalStateException("no arranger clip is selected");
        }
        if (!actual.equals(expectedToken)) {
            throw new IllegalStateException("stale arranger clip token: the selected arranger clip changed");
        }
    }

    private String arrangerNotes(String[] parts) {
        HostAccess.exact(parts, 1, "arranger-notes takes no arguments");
        if (!Boolean.parseBoolean(host(() -> String.valueOf(arrangerClip.exists().get())))) {
            throw new IllegalStateException("no arranger clip is selected");
        }
        settle(arrangerSteps);
        return host(() -> {
            StringBuilder json = arrangerClipState(new StringBuilder("{\"ok\":true"));
            if (!arrangerClip.exists().get()) {
                throw new IllegalStateException("arranger clip selection changed; retry the request");
            }
            appendNotes(json, arrangerSteps);
            return json.append("],\"observation\":\"settled_proxy_read\"}").toString();
        });
    }

    private String arrangerNotesWrite(String[] parts) {
        HostAccess.exact(parts, 6,
                "arranger-notes-write requires PROJECT_TOKEN CLIP_TOKEN MODE STEP_BEATS NOTES");
        String token = parts[1];
        String clipToken = parts[2];
        String mode = HostAccess.lower(parts[3]);
        if (!mode.equals("replace") && !mode.equals("add")) {
            throw new IllegalArgumentException("mode must be replace or add");
        }
        double stepBeats = HostAccess.finiteDouble(parts[4], "step_beats");
        if (stepBeats < 1.0 / 64.0 || stepBeats > 4.0) {
            throw new IllegalArgumentException("step_beats must be between 1/64 and 4");
        }
        List<NoteSpec> notes = parseNotes(parts[5]);
        return host(() -> {
            guards.checkProjectToken(token);
            rejectWhileRecording("note writing");
            requireArrangerClip(clipToken);
            writeNotes(arrangerClip, mode, stepBeats, notes);
            return arrangerSubmitted("arranger_notes_write")
                    .append(",\"mode\":").append(HostAccess.json(mode))
                    .append(",\"step_beats\":").append(HostAccess.number(stepBeats))
                    .append(",\"written\":").append(notes.size()).append('}').toString();
        });
    }

    private String arrangerClipEdit(String[] parts) {
        HostAccess.exactAtLeast(parts, 4, "arranger-clip-edit requires PROJECT_TOKEN CLIP_TOKEN OPERATION");
        String token = parts[1];
        String clipToken = parts[2];
        String operation = HostAccess.lower(parts[3]);
        double amount = 0.0;
        int semitones = 0;
        switch (operation) {
            case "quantize" -> {
                HostAccess.exact(parts, 5, "quantize requires AMOUNT");
                amount = HostAccess.finiteDouble(parts[4], "amount");
                if (amount < 0.0 || amount > 1.0) {
                    throw new IllegalArgumentException("quantize amount must be between 0 and 1");
                }
            }
            case "transpose" -> {
                HostAccess.exact(parts, 5, "transpose requires SEMITONES");
                semitones = HostAccess.parseInt(parts[4], "semitones");
                if (semitones == 0 || Math.abs(semitones) > 48) {
                    throw new IllegalArgumentException("semitones must be between -48 and 48 and not 0");
                }
            }
            case "clear", "duplicate_content" -> HostAccess.exact(parts, 4, operation + " takes no value");
            default -> throw new IllegalArgumentException(
                    "operation must be quantize, transpose, clear or duplicate_content");
        }
        double quantizeAmount = amount;
        int transposeBy = semitones;
        return host(() -> {
            guards.checkProjectToken(token);
            rejectWhileRecording("arranger clip editing");
            requireArrangerClip(clipToken);
            switch (operation) {
                case "quantize" -> arrangerClip.quantize(quantizeAmount);
                case "transpose" -> arrangerClip.transpose(transposeBy);
                case "clear" -> arrangerClip.clearSteps();
                default -> arrangerClip.duplicateContent();
            }
            return arrangerSubmitted("arranger_" + operation).append('}').toString();
        });
    }

    private StringBuilder arrangerSubmitted(String operation) {
        return new StringBuilder("{\"ok\":true,\"status\":\"submitted\",\"verified\":false")
                .append(",\"observation\":\"immediate_proxy_read_not_completion\"")
                .append(",\"operation\":").append(HostAccess.json(operation))
                .append(",\"track_name\":").append(HostAccess.json(arrangerClip.getTrack().name().get()));
    }

    private static void observeSteps(Clip clip, Map<Long, NoteStep> observed) {
        clip.addNoteStepObserver(step -> {
            long key = stepKey(step.channel(), step.x(), step.y());
            if (step.state() == NoteStep.State.NoteOn) {
                observed.put(key, step);
            } else {
                observed.remove(key);
            }
        });
    }

    /** Clears (replace mode) and writes notes at STEP_BEATS, then restores the read grid. */
    private static void writeNotes(Clip clip, String mode, double stepBeats, List<NoteSpec> notes) {
        if (mode.equals("replace")) {
            clip.clearSteps();
        }
        clip.setStepSize(stepBeats);
        for (NoteSpec note : notes) {
            clip.setStep(note.channel(), note.step(), note.pitch(), note.velocity(), note.duration());
        }
        clip.setStepSize(READ_STEP_BEATS);
    }

    /** Selects the slot, then waits until the launcher cursor clip follows it. */
    private void bindClip(int trackIndex, int slotIndex) {
        host(() -> {
            Track track = existingTrack(trackIndex);
            ClipLauncherSlot slot = existingSlot(track, slotIndex);
            if (!slot.hasContent().get()) {
                throw new IllegalStateException("slot has no clip");
            }
            if (!isBound(trackIndex, slotIndex)) {
                slot.select();
            }
            return null;
        });
        for (int i = 0; i < BIND_POLLS; i++) {
            if (Boolean.parseBoolean(host(() -> String.valueOf(isBound(trackIndex, slotIndex))))) {
                return;
            }
            sleep(POLL_MILLIS);
        }
        throw new IllegalStateException("Bitwig did not bind the launcher clip cursor to track "
                + trackIndex + " slot " + slotIndex);
    }

    /** Lets Bitwig publish note-step observations after a binding change. */
    private void settle() {
        settle(steps);
    }

    private void settle(Map<Long, NoteStep> observed) {
        int previous = -1;
        for (int i = 0; i < 10; i++) {
            sleep(POLL_MILLIS);
            int count = Integer.parseInt(host(() -> String.valueOf(observed.size())));
            if (count == previous && i >= 2) {
                return;
            }
            previous = count;
        }
    }

    private boolean isBound(int trackIndex, int slotIndex) {
        String expected = HostAccess.channelId(trackBank.getItemAt(trackIndex));
        return cursorClip.exists().get()
                && expected != null
                && Objects.equals(expected, HostAccess.channelId(cursorClip.getTrack()))
                && cursorClip.clipLauncherSlot().sceneIndex().get() == slotIndex;
    }

    private void requireBound(int trackIndex, int slotIndex) {
        if (!isBound(trackIndex, slotIndex)) {
            throw new IllegalStateException("launcher clip selection changed; retry the request");
        }
    }

    // ----------------------------------------------------------- automation

    private String automationLanes(String[] parts) {
        HostAccess.exactAtLeast(parts, 1, "automation-lanes takes an optional FILTER");
        if (parts.length > 2) {
            throw new IllegalArgumentException("automation-lanes takes an optional FILTER");
        }
        if (parts.length == 2) {
            AutomationLaneBankContentFilter filter = switch (HostAccess.lower(parts[1])) {
                case "all" -> AutomationLaneBankContentFilter.ALL_LANES;
                case "mixer" -> AutomationLaneBankContentFilter.LANES_SHOWN_IN_MIXER;
                default -> throw new IllegalArgumentException("filter must be all or mixer");
            };
            host(() -> {
                automationLanes.setContentFilter(filter);
                return null;
            });
            settle();
        }
        return host(() -> {
            StringBuilder json = new StringBuilder("{\"ok\":true");
            json.append(",\"track_name\":").append(HostAccess.json(cursorTrack.name().get()));
            json.append(",\"track_id\":").append(HostAccess.json(HostAccess.channelId(cursorTrack)));
            json.append(",\"lanes\":[");
            int emitted = 0;
            for (int i = 0; i < AUTOMATION_LANES; i++) {
                AutomationLane lane = automationLanes.getItemAt(i);
                if (!lane.exists().get()) {
                    continue;
                }
                Parameter parameter = lane.parameter();
                if (emitted++ > 0) {
                    json.append(',');
                }
                json.append("{\"index\":").append(i)
                        .append(",\"name\":").append(HostAccess.json(lane.name().get()))
                        .append(",\"parameter\":").append(HostAccess.json(
                                parameter.exists().get() ? parameter.name().get() : null))
                        .append(",\"normalized\":").append(HostAccess.number(parameter.value().get()))
                        .append(",\"display\":").append(HostAccess.json(parameter.displayedValue().get()))
                        .append('}');
            }
            json.append("],\"count\":").append(emitted);
            json.append(",\"points_available\":false}");
            return json.toString();
        });
    }

    // ----------------------------------------------------------- modulators

    private String modulationSourcesOnHost() {
        StringBuilder json = new StringBuilder("{\"ok\":true");
        json.append(",\"device_exists\":").append(cursorDevice.exists().get());
        json.append(",\"device_name\":").append(HostAccess.json(cursorDevice.name().get()));
        json.append(",\"sources\":[");
        int emitted = 0;
        for (int i = 0; i < MODULATION_SOURCES; i++) {
            ModulationSource source = modulationSources.getItemAt(i);
            if (!source.exists().get()) {
                continue;
            }
            if (emitted++ > 0) {
                json.append(',');
            }
            json.append("{\"index\":").append(i)
                    .append(",\"name\":").append(HostAccess.json(source.name().get()))
                    .append(",\"mapped\":").append(source.isMapped().get())
                    .append(",\"mapping_mode\":").append(source.isMapping().get())
                    .append(",\"output\":").append(HostAccess.number(source.outputValue().get()))
                    .append('}');
        }
        return json.append("],\"count\":").append(emitted).append('}').toString();
    }

    private String modulatorInsert(String[] parts) {
        HostAccess.exact(parts, 3, "modulator-insert requires SELECTION_TOKEN MODULATOR_UUID");
        String token = parts[1];
        UUID modulator;
        try {
            modulator = UUID.fromString(parts[2]);
        } catch (IllegalArgumentException error) {
            throw new IllegalArgumentException("modulator id must be a UUID");
        }
        boolean known = Boolean.parseBoolean(GridGraphAccess.readOnDocumentThread(
                () -> String.valueOf(GridGraphAccess.isDeviceModulatorPackage(modulator))));
        if (!known) {
            throw new IllegalArgumentException("id is not an installed Bitwig modulator");
        }
        return host(() -> {
            guards.checkSelectionToken(token);
            rejectWhileRecording("modulator insertion");
            if (!cursorDevice.exists().get()) {
                throw new IllegalStateException("modulator insertion requires a selected device");
            }
            cursorDevice.modulatorInsertionPoint().insertBitwigDevice(modulator);
            return "{\"ok\":true,\"status\":\"submitted\",\"verified\":false"
                    + ",\"operation\":\"modulator_insert\""
                    + ",\"modulator_id\":" + HostAccess.json(modulator.toString())
                    + ",\"device_name\":" + HostAccess.json(cursorDevice.name().get()) + "}";
        });
    }

    // -------------------------------------------------------------- browser

    private String browserOpen(String[] parts) {
        HostAccess.exact(parts, 3, "browser-open requires SELECTION_TOKEN TARGET");
        String token = parts[1];
        String target = HostAccess.lower(parts[2]);
        return host(() -> {
            guards.checkSelectionToken(token);
            rejectWhileRecording("browser insertion");
            if (browser.exists().get()) {
                throw new IllegalStateException("a browser is already open; commit or cancel it first");
            }
            boolean device = cursorDevice.exists().get();
            InsertionPoint point = switch (target) {
                case "before" -> requireDevice(device, target, cursorDevice.beforeDeviceInsertionPoint());
                case "after" -> requireDevice(device, target, cursorDevice.afterDeviceInsertionPoint());
                case "replace" -> requireDevice(device, target, cursorDevice.replaceDeviceInsertionPoint());
                case "modulator" -> requireDevice(device, target, cursorDevice.modulatorInsertionPoint());
                case "start" -> cursorTrack.startOfDeviceChainInsertionPoint();
                case "end" -> cursorTrack.endOfDeviceChainInsertionPoint();
                default -> throw new IllegalArgumentException(
                        "target must be before, after, replace, modulator, start or end");
            };
            point.browse();
            return "{\"ok\":true,\"status\":\"submitted\",\"operation\":\"browser_open\",\"target\":"
                    + HostAccess.json(target) + "}";
        });
    }

    private static InsertionPoint requireDevice(boolean exists, String target, InsertionPoint point) {
        if (!exists) {
            throw new IllegalStateException(target + " requires a selected device");
        }
        return point;
    }

    private String browserStateOnHost() {
        StringBuilder json = new StringBuilder("{\"ok\":true");
        boolean open = browser.exists().get();
        json.append(",\"open\":").append(open);
        if (!open) {
            return json.append('}').toString();
        }
        json.append(",\"title\":").append(HostAccess.json(browser.title().get()));
        json.append(",\"search_text\":").append(HostAccess.json(browser.searchText().get()));
        json.append(",\"content_types\":[");
        String[] types = browser.contentTypeNames().get();
        for (int i = 0; i < types.length; i++) {
            json.append(i > 0 ? "," : "").append(HostAccess.json(types[i]));
        }
        json.append("],\"content_type_index\":").append(browser.selectedContentTypeIndex().get());
        json.append(",\"result_count\":").append(browser.resultsColumn().entryCount().get());
        json.append(",\"results\":[");
        int emitted = 0;
        for (int i = 0; i < BROWSER_RESULTS; i++) {
            BrowserItem item = browserResults.getItemAt(i);
            if (!item.exists().get()) {
                continue;
            }
            if (emitted++ > 0) {
                json.append(',');
            }
            json.append("{\"index\":").append(i)
                    .append(",\"name\":").append(HostAccess.json(item.name().get()))
                    .append(",\"selected\":").append(item.isSelected().get()).append('}');
        }
        return json.append("]}").toString();
    }

    private String browserControl(String[] parts) {
        HostAccess.exactAtLeast(parts, 2, "browser-control requires OPERATION");
        String operation = HostAccess.lower(parts[1]);
        String value = parts.length > 2 ? parts[2] : null;
        if (parts.length > 3) {
            throw new IllegalArgumentException("browser-control takes at most one value");
        }
        String result = host(() -> {
            if (!browser.exists().get()) {
                throw new IllegalStateException("no browser is open; call browser-open first");
            }
            switch (operation) {
                case "search" -> {
                    String text = value == null ? "" : new String(
                            Base64.getUrlDecoder().decode(value), StandardCharsets.UTF_8);
                    if (text.length() > 256) {
                        throw new IllegalArgumentException("search text is too long");
                    }
                    browser.searchText().set(text);
                }
                case "content-type" -> {
                    int index = HostAccess.parseInt(Objects.requireNonNull(value, "index"), "index");
                    if (index < 0 || index >= browser.contentTypeNames().get().length) {
                        throw new IllegalArgumentException("content type index out of range");
                    }
                    browser.selectedContentTypeIndex().set(index);
                }
                case "select" -> {
                    int index = HostAccess.parseInt(Objects.requireNonNull(value, "index"), "index");
                    if (index < 0 || index >= BROWSER_RESULTS
                            || !browserResults.getItemAt(index).exists().get()) {
                        throw new IllegalArgumentException("result index is not a visible result");
                    }
                    browserResults.getItemAt(index).isSelected().set(true);
                }
                case "commit" -> browser.commit();
                case "cancel" -> browser.cancel();
                default -> throw new IllegalArgumentException(
                        "operation must be search, content-type, select, commit or cancel");
            }
            return null;
        });
        if (operation.equals("commit") || operation.equals("cancel")) {
            return "{\"ok\":true,\"status\":\"submitted\",\"operation\":"
                    + HostAccess.json("browser_" + operation) + "}";
        }
        settle();
        return host(this::browserStateOnHost);
    }

    // -------------------------------------------------------------- helpers

    private String host(Callable<String> action) {
        return scheduler.apply(action);
    }

    private Track existingTrack(int index) {
        Track track = trackBank.getItemAt(index);
        if (!track.exists().get()) {
            throw new IllegalArgumentException("track does not exist: " + index);
        }
        return track;
    }

    private static ClipLauncherSlot existingSlot(Track track, int index) {
        ClipLauncherSlotBank slots = track.clipLauncherSlotBank();
        if (index < 0 || index >= slots.getCapacityOfBank() || !slots.getItemAt(index).exists().get()) {
            throw new IllegalArgumentException("slot does not exist: " + index);
        }
        return slots.getItemAt(index);
    }

    private int trackIndex(String value) {
        int index = HostAccess.parseInt(value, "track_index");
        if (index < 0 || index >= trackBank.getCapacityOfBank()) {
            throw new IllegalArgumentException("track_index is outside the main track bank");
        }
        return index;
    }

    private int slotIndex(String value) {
        int index = HostAccess.parseInt(value, "slot_index");
        int capacity = trackBank.getItemAt(0).clipLauncherSlotBank().getCapacityOfBank();
        if (index < 0 || index >= capacity) {
            throw new IllegalArgumentException("slot_index must be between 0 and " + (capacity - 1));
        }
        return index;
    }

    private void rejectWhileRecording(String what) {
        if (guards.isRecording()) {
            throw new IllegalStateException(what + " is rejected while recording");
        }
    }

    private static StringBuilder submitted(String operation, int track, int slot) {
        return new StringBuilder("{\"ok\":true,\"status\":\"submitted\",\"verified\":false")
                .append(",\"observation\":\"immediate_proxy_read_not_completion\"")
                .append(",\"operation\":").append(HostAccess.json(operation))
                .append(",\"track_index\":").append(track)
                .append(",\"slot_index\":").append(slot);
    }

    private static long stepKey(int channel, int x, int y) {
        return ((long) channel << 40) | ((long) x << 8) | y;
    }

    private static String joined(String[] parts, int from) {
        StringBuilder text = new StringBuilder();
        for (int i = from; i < parts.length; i++) {
            text.append(i > from ? " " : "").append(parts[i]);
        }
        return text.toString();
    }

    private static void sleep(long millis) {
        try {
            Thread.sleep(millis);
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("interrupted waiting for Bitwig", error);
        }
    }
}
