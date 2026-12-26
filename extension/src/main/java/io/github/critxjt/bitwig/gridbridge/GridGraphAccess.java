package io.github.critxjt.bitwig.gridbridge;

import com.bitwig.extension.controller.api.CursorDevice;
import com.bitwig.extension.controller.api.DeleteableObject;
import com.bitwig.extension.controller.api.InsertionPoint;
import java.io.File;
import java.lang.ref.WeakReference;
import java.lang.reflect.Constructor;
import java.lang.reflect.Method;
import java.lang.reflect.Modifier;
import java.lang.reflect.Proxy;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Collection;
import java.util.EnumSet;
import java.util.HashMap;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.Iterator;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;
import java.util.regex.Pattern;
import java.util.function.Consumer;
import java.util.stream.Stream;

/**
 * Version-gated access to Bitwig's in-process Grid document model.
 *
 * The Controller API has no Grid graph surface. This adapter deliberately keeps
 * all private access reflective and reports capability failures instead of
 * pretending that remote controls are graph nodes.
 */
final class GridGraphAccess {
    /**
     * Obfuscated private symbols per exact Bitwig build, keyed by role. Bitwig
     * regenerates these names on every release, so each supported host version
     * needs its own verified table; unknown versions fail closed.
     */
    private static final Map<String, Map<String, String>> LAYOUTS = Map.of(
            "6.1.1", layout(
                    "catalogClass", "com.bitwig.flt.packaging.core.YPS",
                    "applicationClass", "com.bitwig.flt.app.ERr",
                    "graphClass", "com.bitwig.flt.document.core.master.device.aXX",
                    "callbackClass", "com.bitwig.base.async.xsv",
                    "managerClass", "KVE",
                    "deviceClass", "com.bitwig.flt.document.core.master.device.fIY",
                    "moduleClass", "com.bitwig.flt.document.core.master.device.gof",
                    "inputClass", "com.bitwig.flt.document.core.master.device.nqT",
                    "outputClass", "Y1f",
                    "objectClass", "com.bitwig.ramona.core.OLV",
                    "catalogMethod", "Qrv",
                    "applicationAccessor", "bFD",
                    "resourceManager", "tvx",
                    "graphAccessor", "KR3",
                    "graphEdit", "Qrv",
                    "connect", "Qrv",
                    "owner", "WFU",
                    "graphModules", "cg_",
                    "id", "ax_",
                    "nativeId", "ftm",
                    "x", "xtC",
                    "y", "zRF",
                    "outputs", "ENU",
                    "inputs", "psx",
                    "parameters", "nQH",
                    "moduleGraph", "VhA",
                    "moduleUserTitle", "zdj",
                    "descriptor", "hMc",
                    "descriptorPackage", "zRF",
                    "descriptorName", "liL",
                    "inputSource", "kqY",
                    "path", "jYf",
                    "display", "DN1",
                    "hostModulatorClass", "com.bitwig.flt.document.core.master.device.HME",
                    "hostNameClass", "nKp",
                    "hostMappingClass", "com.bitwig.ramona.core.rIZ",
                    "hostModulatorList", "nLL",
                    "hostModulatorName", "Qrv",
                    "hostModulatorMapping", "Grz",
                    "hostMappingCount", "kAn",
                    "hostMappingItems", "jqb",
                    "doubleModel", "lDA",
                    "booleanModel", "vhD",
                    "intModel", "wHf",
                    "enumModel", "fLb",
                    "observerClass", "DtT",
                    "parameterSetter", "kAn",
                    "doubleGetter", "liL",
                    "booleanGetter", "liL",
                    "intGetter", "ReS",
                    "enumGetter", "zRF",
                    "doubleDefinition", "BKQ",
                    "intDefinition", "BKQ",
                    "enumDefinition", "lnt",
                    "doubleMin", "sQf",
                    "doubleMax", "MEp",
                    "intMin", "zRF",
                    "intMax", "gMQ",
                    "enumOptions", "gMQ",
                    "optionLabel", "WFU",
                    "optionValue", "Qrv",
                    "formatterClass", "eE",
                    "definitionClass", "JNI",
                    "flagsClass", "ez",
                    "formatMethod", "Qrv",
                    "libraryClass", "com.bitwig.flt.app.zwt",
                    "libraryAccessor", "kua",
                    "libraryFile", "Qrv",
                    "insertionPointClass", "ARq",
                    "fileHandleClass", "com.bitwig.base.io.kJW",
                    "catalogKind", "Sze",
                    "catalogId", "Qrv",
                    "catalogName", "kAn"),
            "6.1.4", layout(
                    "catalogClass", "com.bitwig.flt.packaging.core.Wkj",
                    "applicationClass", "com.bitwig.flt.app.TL",
                    "graphClass", "com.bitwig.flt.document.core.master.device.IcG",
                    "callbackClass", "com.bitwig.base.async.oRV",
                    "managerClass", "PRZ",
                    "deviceClass", "com.bitwig.flt.document.core.master.device.xlG",
                    "moduleClass", "com.bitwig.flt.document.core.master.device.rSf",
                    "inputClass", "com.bitwig.flt.document.core.master.device.cXR",
                    "outputClass", "led",
                    "objectClass", "com.bitwig.ramona.core.AVL",
                    "catalogMethod", "cfM",
                    "applicationAccessor", "hIO",
                    "resourceManager", "rC",
                    "graphAccessor", "zmH",
                    "graphEdit", "cfM",
                    "connect", "cfM",
                    "owner", "IwV",
                    "graphModules", "cg_",
                    "id", "ax_",
                    "nativeId", "kFU",
                    "x", "FzB",
                    "y", "UNj",
                    "outputs", "Cuu",
                    "inputs", "BBT",
                    "parameters", "tB1",
                    "moduleGraph", "sut",
                    "moduleUserTitle", "Ai",
                    "descriptor", "QOl",
                    "descriptorPackage", "UNj",
                    "descriptorName", "hUR",
                    "inputSource", "Scv",
                    "path", "veO",
                    "display", "qFI",
                    "hostModulatorClass", "com.bitwig.flt.document.core.master.device.xMq",
                    "hostNameClass", "LJt",
                    "hostMappingClass", "com.bitwig.ramona.core.brd",
                    "hostModulatorList", "FHQ",
                    "hostModulatorName", "cfM",
                    "hostModulatorMapping", "Nnn",
                    "hostMappingCount", "MRY",
                    "hostMappingItems", "TtY",
                    "doubleModel", "Opy",
                    "booleanModel", "Qe",
                    "intModel", "Igl",
                    "enumModel", "RSJ",
                    "observerClass", "sw3",
                    "parameterSetter", "MRY",
                    "doubleGetter", "hUR",
                    "booleanGetter", "hUR",
                    "intGetter", "kIh",
                    "enumGetter", "UNj",
                    "doubleDefinition", "jHi",
                    "intDefinition", "jHi",
                    "enumDefinition", "DNo",
                    "doubleMin", "wGc",
                    "doubleMax", "qoU",
                    "intMin", "UNj",
                    "intMax", "TMF",
                    "enumOptions", "TMF",
                    "optionLabel", "IwV",
                    "optionValue", "cfM",
                    "formatterClass", "fY",
                    "definitionClass", "gDs",
                    "flagsClass", "fU",
                    "formatMethod", "cfM",
                    "libraryClass", "com.bitwig.flt.app.CHR",
                    "libraryAccessor", "Grk",
                    "libraryFile", "cfM",
                    "insertionPointClass", "GRZ",
                    "fileHandleClass", "com.bitwig.base.io.z2y",
                    "catalogKind", "Hnt",
                    "catalogId", "cfM",
                    "catalogName", "MRY"),
            "6.2 Beta 1", layout(
                    "catalogClass", "com.bitwig.flt.packaging.core.Emk",
                    "applicationClass", "com.bitwig.flt.app.ZDe",
                    "graphClass", "com.bitwig.flt.document.core.master.device.BXV",
                    "callbackClass", "com.bitwig.base.async.Emk",
                    "managerClass", "X1K",
                    "deviceClass", "com.bitwig.flt.document.core.master.device.NQV",
                    "moduleClass", "com.bitwig.flt.document.core.master.device.DZh",
                    "inputClass", "com.bitwig.flt.document.core.master.device.LXX",
                    "outputClass", "dlu",
                    "objectClass", "com.bitwig.ramona.core.ySf",
                    "catalogMethod", "dHm",
                    "applicationAccessor", "F3r",
                    "resourceManager", "nWv",
                    "graphAccessor", "sGi",
                    "graphEdit", "dHm",
                    "connect", "dHm",
                    "owner", "KYe",
                    "graphModules", "cx_",
                    "id", "aA_",
                    "nativeId", "TQN",
                    "x", "Ori",
                    "y", "yIz",
                    "outputs", "dqG",
                    "inputs", "jI2",
                    "parameters", "qED",
                    "moduleGraph", "xql",
                    "moduleUserTitle", "aWP",
                    "descriptor", "lLG",
                    "descriptorPackage", "yIz",
                    "descriptorName", "dvY",
                    "inputSource", "IAH",
                    "path", "KoW",
                    "display", "ERk",
                    "hostModulatorClass", "com.bitwig.flt.document.core.master.device.PXl",
                    "hostNameClass", "Mlr",
                    "hostMappingClass", "com.bitwig.ramona.core.tXq",
                    "hostModulatorList", "haM",
                    "hostModulatorName", "dHm",
                    "hostModulatorMapping", "uca",
                    "hostMappingCount", "emA",
                    "hostMappingItems", "qyC",
                    "doubleModel", "VZU",
                    "booleanModel", "lal",
                    "intModel", "zNo",
                    "enumModel", "flj",
                    "observerClass", "ZUV",
                    "parameterSetter", "emA",
                    "doubleGetter", "dvY",
                    "booleanGetter", "dvY",
                    "intGetter", "PeJ",
                    "enumGetter", "yIz",
                    "doubleDefinition", "Q3",
                    "intDefinition", "iWQ",
                    "enumDefinition", "Wug",
                    "doubleMin", "KXC",
                    "doubleMax", "sWl",
                    "intMin", "yIz",
                    "intMax", "zT",
                    "enumOptions", "zT",
                    "optionLabel", "KYe",
                    "optionValue", "dHm",
                    "formatterClass", "hpa",
                    "definitionClass", "e1k",
                    "flagsClass", "vjc",
                    "formatMethod", "dHm",
                    "libraryClass", "com.bitwig.flt.app.qtr",
                    "libraryAccessor", "EtF",
                    "libraryFile", "dHm",
                    "insertionPointClass", "ySX",
                    "fileHandleClass", "com.bitwig.base.io.sLI",
                    "catalogKind", "Yri",
                    "catalogId", "dHm",
                    "catalogName", "emA"),
            "6.2 Beta 3", layout(
                    "catalogClass", "com.bitwig.flt.packaging.core.yef",
                    "applicationClass", "com.bitwig.flt.app.HJJ",
                    "graphClass", "com.bitwig.flt.document.core.master.device.scg",
                    "callbackClass", "com.bitwig.base.async.yef",
                    "managerClass", "jzm",
                    "deviceClass", "com.bitwig.flt.document.core.master.device.Rlc",
                    "moduleClass", "com.bitwig.flt.document.core.master.device.QGB",
                    "inputClass", "com.bitwig.flt.document.core.master.device.BMv",
                    "outputClass", "fCO",
                    "objectClass", "com.bitwig.ramona.core.b",
                    "catalogMethod", "DkT",
                    "applicationAccessor", "rts",
                    "resourceManager", "orQ",
                    "graphAccessor", "BQx",
                    "graphEdit", "DkT",
                    "connect", "DkT",
                    "owner", "gfE",
                    "graphModules", "cx_",
                    "id", "aA_",
                    "nativeId", "BQz",
                    "x", "gDu",
                    "y", "Daj",
                    "outputs", "zXc",
                    "inputs", "OWB",
                    "parameters", "TJI",
                    "moduleGraph", "gNc",
                    "moduleUserTitle", "Kbl",
                    "descriptor", "aMd",
                    "descriptorPackage", "Daj",
                    "descriptorName", "acJ",
                    "inputSource", "GuS",
                    "path", "Mmy",
                    "display", "Zab",
                    "hostModulatorClass", "com.bitwig.flt.document.core.master.device.Nbf",
                    "hostNameClass", "X3S",
                    "hostMappingClass", "com.bitwig.ramona.core.oVD",
                    "hostModulatorList", "gGy",
                    "hostModulatorName", "DkT",
                    "hostModulatorMapping", "tHJ",
                    "hostMappingCount", "EsT",
                    "hostMappingItems", "MFM",
                    "doubleModel", "WTD",
                    "booleanModel", "cdx",
                    "intModel", "ExY",
                    "enumModel", "mZr",
                    "observerClass", "dOl",
                    "parameterSetter", "EsT",
                    "doubleGetter", "acJ",
                    "booleanGetter", "acJ",
                    "intGetter", "xcC",
                    "enumGetter", "Daj",
                    "doubleDefinition", "qNx",
                    "intDefinition", "UML",
                    "enumDefinition", "apG",
                    "doubleMin", "CX",
                    "doubleMax", "JnO",
                    "intMin", "Daj",
                    "intMax", "fab",
                    "enumOptions", "fab",
                    "optionLabel", "gfE",
                    "optionValue", "DkT",
                    "formatterClass", "Zu2",
                    "definitionClass", "WC",
                    "flagsClass", "swq",
                    "formatMethod", "DkT",
                    "libraryClass", "com.bitwig.flt.app.WRT",
                    "libraryAccessor", "frz",
                    "libraryFile", "DkT",
                    "insertionPointClass", "tbG",
                    "fileHandleClass", "com.bitwig.base.io.rkz",
                    "catalogKind", "pjD",
                    "catalogId", "DkT",
                    "catalogName", "EsT"));
    private static volatile Map<String, String> symbols = Map.of();
    private static final UUID REFERENCE_MODULE =
            UUID.fromString("ca05aebd-ecaf-4d57-b0f6-c04ce81674c4");
    private static String runtimeVersion = "unknown";
    private static volatile String runtimeProblem = "private runtime has not been initialized";
    private static Class<?> graphType;
    private static Class<?> deviceType;
    private static Class<?> moduleType;
    private static Method graphAccessor;
    private static Method insertMethod;
    private static Method moveMethod;
    private static Method clearMethod;
    private static Method connectMethod;
    private static Method ownerMethod;
    private static Method catalogMethod;
    private static Method resourceMethod;
    private static Method applicationMethod;
    private static Method resourceManagerMethod;
    private static Method documentThreadMethod;
    private static Method dispatchMethod;
    private static List<CatalogEntry> cachedCatalog;
    private static List<CatalogEntry> cachedDevices;
    private static List<CatalogEntry> cachedDeviceModulators;
    private static Method parseDisplayMethod;
    private static Method formatDisplayMethod;
    private static EnumSet<?> numberFormatFlags;
    private static Method deleteDeviceObjectsMethod;
    private static Method deviceLibraryMethod;
    private static Method deviceFileMethod;
    private static Method insertDeviceFileMethod;
    private static Constructor<?> fileHandleConstructor;
    private static Method hostModulatorListMethod;
    private static Method hostModulatorNameMethod;
    private static Method hostModulatorNameValueMethod;
    private static Method hostModulatorMappingMethod;
    private static Method hostMappingCountMethod;
    private static Method hostMappingItemsMethod;
    private static boolean hostModulatorsAvailable;
    private static String hostModulatorProblem = "host-modulator reader has not been initialized";
    private static final String DECIMAL = "(?:\\d+(?:[.,]\\d*)?|[.,]\\d+)";
    private static final Pattern DISPLAY_NUMBER = Pattern.compile(
            "[+\\-\\u2212]?" + DECIMAL + "(?:\\s*/\\s*" + DECIMAL + ")?\\s*"
                    + "(?:khz|hz|ms|s|st|oct|db|%|bpm|beats|bars|k|m|cents|c)?",
            Pattern.CASE_INSENSITIVE);
    private static ParameterBinding[] parameterBindings;
    private static WeakReference<Object> observedGraph = new WeakReference<>(null);
    private static String observedGraphId;
    private static final HexFormat HEX = HexFormat.of();
    private static final ThreadLocal<MessageDigest> DIGEST = ThreadLocal.withInitial(() -> {
        try {
            return MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException error) {
            throw new ExceptionInInitializerError(error);
        }
    });
    private static final ClassValue<Map<String, Method>> READERS = new ClassValue<>() {
        @Override
        protected Map<String, Method> computeValue(Class<?> type) {
            Map<String, Method> readers = new HashMap<>();
            for (Method method : type.getMethods()) {
                if (method.getParameterCount() == 0
                        && !Modifier.isStatic(method.getModifiers()) && !method.isBridge()) {
                    method.setAccessible(true);
                    readers.put(method.getName(), method);
                }
            }
            return readers;
        }
    };

    private record ParameterBinding(
            Class<?> model, Method setter, Class<?> valueType, String getter,
            String definition, String minimum, String maximum, boolean enumeration) {
    }

    private static Map<String, String> layout(String... pairs) {
        Map<String, String> table = new HashMap<>();
        for (int i = 0; i < pairs.length; i += 2) {
            if (table.put(pairs[i], pairs[i + 1]) != null) {
                throw new IllegalArgumentException("duplicate private symbol: " + pairs[i]);
            }
        }
        return Map.copyOf(table);
    }

    private static String sym(String role) {
        String name = symbols.get(role);
        if (name == null) {
            throw new IllegalStateException("no private symbol for " + role
                    + " in Bitwig " + runtimeVersion);
        }
        return name;
    }

    static Set<String> supportedVersions() {
        return LAYOUTS.keySet();
    }

    static void initialize(String version) {
        runtimeVersion = version;
        runtimeProblem = "unsupported Bitwig private runtime: expected one of "
                + String.join(", ", new java.util.TreeSet<>(LAYOUTS.keySet()))
                + ", got " + version;
        symbols = LAYOUTS.getOrDefault(version, Map.of());
        cachedCatalog = null;
        cachedDevices = null;
        cachedDeviceModulators = null;
        hostModulatorProblem = "host-modulator hierarchy binding is unavailable";
        hostModulatorsAvailable = false;
        hostModulatorListMethod = null;
        hostModulatorNameMethod = null;
        hostModulatorNameValueMethod = null;
        hostModulatorMappingMethod = null;
        hostMappingCountMethod = null;
        hostMappingItemsMethod = null;
        if (symbols.isEmpty()) {
            return;
        }
        try {
            ClassLoader loader = GridGraphAccess.class.getClassLoader();
            Class<?> catalog = Class.forName(
                    sym("catalogClass"), false, loader);
            Class<?> application = Class.forName(sym("applicationClass"), false, loader);
            Class<?> graph = Class.forName(
                    sym("graphClass"), false, loader);
            Class<?> callback = Class.forName(sym("callbackClass"), false, loader);
            Class<?> manager = Class.forName(sym("managerClass"), false, loader);
            Class<?> device = Class.forName(
                    sym("deviceClass"), false, loader);
            Class<?> module = Class.forName(
                    sym("moduleClass"), false, loader);
            Class<?> input = Class.forName(
                    sym("inputClass"), false, loader);
            Class<?> output = Class.forName(sym("outputClass"), false, loader);
            Class<?> object = Class.forName(sym("objectClass"), false, loader);
            catalogMethod = catalog.getDeclaredMethod(sym("catalogMethod"));
            resourceMethod = catalog.getDeclaredMethod(sym("catalogMethod"), UUID.class, manager);
            applicationMethod = application.getDeclaredMethod(sym("applicationAccessor"));
            resourceManagerMethod = application.getMethod(sym("resourceManager"));
            dispatchMethod = application.getMethod("asyncExec", Runnable.class);
            documentThreadMethod = application.getMethod("isEventDispatchThread");
            requireReturnType(catalogMethod, List.class);
            requireReturnType(resourceMethod, File.class);
            requireReturnType(applicationMethod, application);
            requireReturnType(resourceManagerMethod, manager);
            requireReturnType(dispatchMethod, void.class);
            requireReturnType(documentThreadMethod, boolean.class);
            graphAccessor = device.getMethod(sym("graphAccessor"));
            insertMethod = graph.getDeclaredMethod(
                    sym("graphEdit"), String.class, int.class, int.class, callback);
            moveMethod = graph.getDeclaredMethod(
                    sym("graphEdit"), module, Collection.class, int.class, int.class, callback);
            moveMethod.setAccessible(true);
            clearMethod = graph.getMethod(sym("graphEdit"), List.class);
            connectMethod = input.getMethod(sym("connect"), output);
            ownerMethod = object.getMethod(sym("owner"), Class.class);
            requireReturnType(graphAccessor, graph);
            requireReturnType(insertMethod, void.class);
            requireReturnType(moveMethod, void.class);
            requireReturnType(clearMethod, void.class);
            requireReturnType(connectMethod, void.class);
            requireReturnType(graph.getMethod(sym("graphModules")), Stream.class);
            requireReturnType(module.getMethod(sym("id")), String.class);
            requireReturnType(module.getMethod(sym("nativeId")), UUID.class);
            requireReturnType(module.getMethod(sym("x")), int.class);
            requireReturnType(module.getMethod(sym("y")), int.class);
            requireReturnType(module.getMethod(sym("outputs")), Stream.class);
            requireReturnType(module.getMethod(sym("inputs")), Stream.class);
            // The device exposes its attached host-modulator hierarchy;
            // each modulator exposes its name and modulation mappings.
            try {
                Class<?> hostModulator = Class.forName(
                        sym("hostModulatorClass"), false, loader);
                Class<?> hostName = Class.forName(sym("hostNameClass"), false, loader);
                Class<?> hostMapping = Class.forName(
                        sym("hostMappingClass"), false, loader);
                hostModulatorListMethod = device.getMethod(sym("hostModulatorList"));
                hostModulatorNameMethod = hostModulator.getMethod(sym("hostModulatorName"));
                hostModulatorNameValueMethod = hostName.getMethod("getValue");
                hostModulatorMappingMethod = hostModulator.getMethod(sym("hostModulatorMapping"));
                hostMappingCountMethod = hostMapping.getMethod(sym("hostMappingCount"));
                hostMappingItemsMethod = hostMapping.getMethod(sym("hostMappingItems"));
                hostModulatorListMethod.setAccessible(true);
                hostModulatorNameMethod.setAccessible(true);
                hostModulatorNameValueMethod.setAccessible(true);
                hostModulatorMappingMethod.setAccessible(true);
                hostMappingCountMethod.setAccessible(true);
                hostMappingItemsMethod.setAccessible(true);
                requireReturnType(hostModulatorListMethod, List.class);
                requireReturnType(hostModulatorNameMethod, hostName);
                requireReturnType(hostModulatorNameValueMethod, Object.class);
                requireReturnType(hostModulatorMappingMethod, hostMapping);
                requireReturnType(hostMappingCountMethod, int.class);
                requireReturnType(hostMappingItemsMethod, List.class);
                hostModulatorsAvailable = true;
            } catch (ReflectiveOperationException | LinkageError error) {
                hostModulatorProblem = "unsupported host-modulator hierarchy: "
                        + rootMessage(error);
                hostModulatorsAvailable = false;
            }
            parameterBindings = new ParameterBinding[]{
                    parameterBinding(sym("doubleModel"), double.class, sym("doubleGetter"), sym("doubleDefinition"), sym("doubleMin"), sym("doubleMax"), false),
                    parameterBinding(sym("booleanModel"), boolean.class, sym("booleanGetter"), null, null, null, false),
                    parameterBinding(sym("intModel"), int.class, sym("intGetter"), sym("intDefinition"), sym("intMin"), sym("intMax"), false),
                    parameterBinding(sym("enumModel"), int.class, sym("enumGetter"), sym("enumDefinition"), null, null, true)
            };
            Class<?> formatter = Class.forName(sym("formatterClass"), false, loader);
            Class<?> definition = Class.forName(sym("definitionClass"), false, loader);
            Class<?> flags = Class.forName(sym("flagsClass"), false, loader);
            parseDisplayMethod = formatter.getMethod(sym("formatMethod"), String.class, definition);
            formatDisplayMethod = formatter.getMethod(sym("formatMethod"), definition, double.class, EnumSet.class);
            requireReturnType(parseDisplayMethod, double.class);
            requireReturnType(formatDisplayMethod, String.class);
            @SuppressWarnings({"rawtypes", "unchecked"})
            EnumSet<?> displayFlags = EnumSet.of(
                    Enum.valueOf((Class) flags, "ADD_UNIT_LABEL"),
                    Enum.valueOf((Class) flags, "LIMITED_LENGTH"));
            numberFormatFlags = displayFlags;
            Class<?> nativeHost = Class.forName(
                    "com.bitwig.flt.control_surface.proxy.BitwigStudioHost", false, loader);
            deleteDeviceObjectsMethod = nativeHost.getDeclaredMethod(
                    "doDeleteObjects", String.class, DeleteableObject[].class);
            deleteDeviceObjectsMethod.setAccessible(true);
            requireReturnType(deleteDeviceObjectsMethod, void.class);
            Class<?> library = Class.forName(sym("libraryClass"), false, loader);
            deviceLibraryMethod = library.getMethod(sym("libraryAccessor"));
            deviceFileMethod = library.getMethod(sym("libraryFile"), UUID.class);
            requireReturnType(deviceLibraryMethod, library);
            requireReturnType(deviceFileMethod, File.class);
            Class<?> insertionPoint = Class.forName(sym("insertionPointClass"), false, loader);
            Class<?> fileHandle = Class.forName(sym("fileHandleClass"), false, loader);
            fileHandleConstructor = fileHandle.getConstructor(File.class);
            insertDeviceFileMethod = insertionPoint.getDeclaredMethod("doInsertFile", fileHandle);
            insertDeviceFileMethod.setAccessible(true);
            requireReturnType(insertDeviceFileMethod, void.class);
            deviceType = device;
            moduleType = module;
            graphType = graph;
            runtimeProblem = null;
        } catch (ReflectiveOperationException | LinkageError error) {
            runtimeProblem = "unsupported Bitwig " + version + " private layout: "
                    + rootMessage(error);
        }
    }

    private static ParameterBinding parameterBinding(
            String modelName, Class<?> valueType, String getter, String definition,
            String minimum, String maximum, boolean enumeration)
            throws ReflectiveOperationException {
        ClassLoader loader = GridGraphAccess.class.getClassLoader();
        Class<?> model = Class.forName(modelName, false, loader);
        Class<?> observer = Class.forName(sym("observerClass"), false, loader);
        Method setter = model.getMethod(sym("parameterSetter"), int.class, valueType, observer);
        requireReturnType(setter, void.class);
        requireReturnType(model.getMethod(getter), valueType);
        requireReturnType(model.getMethod(sym("id")), String.class);
        requireReturnType(model.getMethod(sym("path")), String.class);
        if (definition != null) {
            Class<?> descriptor = model.getMethod(definition).getReturnType();
            if (enumeration) {
                requireReturnType(descriptor.getMethod(sym("enumOptions")), List.class);
            } else {
                requireReturnType(descriptor.getMethod(minimum), valueType);
                requireReturnType(descriptor.getMethod(maximum), valueType);
            }
        }
        return new ParameterBinding(
                model, setter, valueType, getter, definition, minimum, maximum, enumeration);
    }

    private static void requireReturnType(Method method, Class<?> expected)
            throws NoSuchMethodException {
        if (method.getReturnType() != expected) {
            throw new NoSuchMethodException(method + " must return " + expected.getName());
        }
    }

    private static void requireSupportedRuntime() {
        if (runtimeProblem != null) {
            throw new IllegalStateException(runtimeProblem);
        }
    }

    static <T> T readOnDocumentThread(Callable<T> action) {
        AtomicReference<T> result = new AtomicReference<>();
        AtomicReference<Throwable> failure = new AtomicReference<>();
        CountDownLatch completed = new CountDownLatch(1);
        try {
            onUiThread(() -> {
                try {
                    result.set(action.call());
                } catch (Throwable error) {
                    failure.set(error);
                } finally {
                    completed.countDown();
                }
            });
            if (!completed.await(3, TimeUnit.SECONDS)) {
                throw new IllegalStateException("Bitwig document read timed out");
            }
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("Interrupted waiting for Bitwig document", error);
        } catch (ReflectiveOperationException error) {
            throw new IllegalStateException(rootMessage(error), error);
        }
        if (failure.get() != null) {
            throw new IllegalStateException(rootMessage(failure.get()), failure.get());
        }
        return result.get();
    }

    static void dispatch(Runnable action) {
        try {
            onUiThread(action);
        } catch (ReflectiveOperationException error) {
            throw new IllegalStateException(rootMessage(error), error);
        }
    }

    private GridGraphAccess() {
    }
    private record ModulatorSpec(
            String category,
            String role,
            String guidance,
            List<String> tuningParameters,
            List<String> inputHints,
            List<String> outputHints) {
    }

    private record CatalogEntry(UUID packageId, String name) {
    }

    /**
     * Grid does not expose a stable public "modulator" type. Keep the semantic
     * catalog name-based, but always intersect it with Bitwig's current package
     * catalog before exposing or inserting an entry.
     */
    private static ModulatorSpec modulatorSpec(String name) {
        return switch (name) {
            case "AD", "ADSR", "AR" -> new ModulatorSpec(
                    "envelope",
                    "source",
                    "Envelope source. Drive GATE_IN when triggered, then route OUT or MOD_OUT to a Grid control input.",
                    List.of("ATTACK", "DECAY", "SUSTAIN", "RELEASE", "MODEL"),
                    List.of("GATE_IN", "IN"),
                    List.of("OUT", "MOD_OUT", "BIASED_OUT"));
            case "Segments" -> new ModulatorSpec(
                    "envelope",
                    "source",
                    "Multi-segment envelope. Drive GATE_IN or PHASE_IN, then route OUT or MOD_OUT to a Grid control input.",
                    List.of("RATE", "TIMEBASE", "CURVE", "GATE"),
                    List.of("PHASE_IN", "IN", "GATE_IN"),
                    List.of("OUT", "MOD_OUT"));
            case "Curves", "Slopes" -> new ModulatorSpec(
                    "periodic",
                    "source",
                    "Clocked curve source. Use RATE_IN or GATE_IN for synchronization and route OUT to a Grid control input.",
                    List.of("TIMEBASE", "RETRIGGER", "BIPOLAR"),
                    List.of("RATE_IN", "GATE_IN", "PHASE_IN"),
                    List.of("OUT"));
            case "Follower", "Follower RF" -> new ModulatorSpec(
                    "follower",
                    "source",
                    "Audio envelope follower. Feed IN from audio and route OUT to a Grid control input.",
                    List.of("TIME", "RMS", "ATTACK", "DECAY", "MODE"),
                    List.of("IN"),
                    List.of("OUT"));
            case "LFO", "S/H LFO", "Wavetable LFO" -> new ModulatorSpec(
                    "lfo",
                    "source",
                    "Low-frequency source. Tune TIMEBASE, WAVE or table input, then route OUT to a Grid control input.",
                    List.of("RATE_MOD", "TIMEBASE", "WAVE", "BIPOLAR", "RETRIGGER"),
                    List.of("RATE_IN", "GATE_IN", "PHASE_IN", "TABLE_IN"),
                    List.of("OUT"));
            case "Steps", "Scale Steps", "Step Access", "Shift Register" -> new ModulatorSpec(
                    "sequencer",
                    "source",
                    "Stepped control source. Tune step count or scale behavior and route OUT to a Grid control input.",
                    List.of("STEPS", "BIPOLAR", "INTERPOLATION", "DEVICE_PHASE"),
                    List.of("PHASE_IN", "IN"),
                    List.of("OUT"));
            case "Sample / Hold", "Dice", "Chance", "Probabilities" -> new ModulatorSpec(
                    "random",
                    "source",
                    "Random or sampled control source. Add a trigger when available and route OUT to a Grid control input.",
                    List.of("BIPOLAR", "NOTE_TRIGGER"),
                    List.of("IN", "GATE_IN"),
                    List.of("OUT"));
            case "Noise" -> new ModulatorSpec(
                    "random",
                    "source",
                    "Noise source. Tune TYPE or STEREO, then route OUT through a scaler or directly to a Grid control input.",
                    List.of("TYPE", "STEREO"),
                    List.of(),
                    List.of("OUT"));
            case "Clock", "Clock Divide", "Clock Quantize", "Gate Length", "Gate Repeat",
                    "Gates", "Triggers", "Transport", "Transport Playing" -> new ModulatorSpec(
                    "timing",
                    "source",
                    "Timing source. Use its gate or clock output to synchronize envelopes, sequencers, or Grid controls.",
                    List.of("RATE", "RETRIGGER", "TIMEBASE", "LENGTH"),
                    List.of("GATE_IN"),
                    List.of("OUT", "GATE_OUT"));
            case "Key On", "Keys Held", "Note In", "Pressure In", "Timbre In",
                    "Velocity In", "Root Key", "Voice Stack Info" -> new ModulatorSpec(
                    "note",
                    "source",
                    "Note or expression source. Route the relevant output to a Grid pitch, gate, or control input.",
                    List.of("MIDI_KEY", "MIDI_CHANNEL", "VELOCITY_MODE"),
                    List.of(),
                    List.of("OUT", "GATE_OUT", "PITCH_OUT", "VELOCITY_OUT", "PRESSURE_OUT"));
            case "Audio In", "Audio Sidechain", "CC In", "CV In", "HW In",
                    "Phase In", "Pitch In", "Select In", "Gate In" -> new ModulatorSpec(
                    "external",
                    "source",
                    "External control source. Route its output to a Grid device input or an envelope/follower input.",
                    List.of(),
                    List.of(),
                    List.of("OUT", "GATE_OUT"));
            case "Constant", "Value", "Value Scaler" -> new ModulatorSpec(
                    "utility",
                    "source",
                    "Static or scaled control source. Use it as a stable modulation baseline or range limiter.",
                    List.of("VALUE", "STEREOIZE"),
                    List.of("IN"),
                    List.of("OUT"));
            case "Modulator Out" -> new ModulatorSpec(
                    "output",
                    "sink",
                    "Modulation destination. Connect a Grid control source to IN to expose it as a Poly Grid modulator.",
                    List.of("SOURCE"),
                    List.of("IN"),
                    List.of());
            default -> null;
        };
    }

    private static List<CatalogEntry> moduleCatalogEntries()
            throws ReflectiveOperationException {
        requireSupportedRuntime();
        if (cachedCatalog != null) {
            return cachedCatalog;
        }
        Object value = catalogMethod.invoke(null, (Object[]) null);
        if (!(value instanceof List<?> entries)) {
            throw new IllegalStateException("module catalog unavailable");
        }
        List<CatalogEntry> modules = new ArrayList<>();
        List<CatalogEntry> devices = new ArrayList<>();
        List<CatalogEntry> deviceModulators = new ArrayList<>();
        for (Object entry : entries) {
            String kind = String.valueOf(invokeNoArg(entry, sym("catalogKind")));
            List<CatalogEntry> destination = switch (kind) {
                case "MODULE" -> modules;
                case "DEVICE" -> devices;
                case "MODULATOR" -> deviceModulators;
                default -> null;
            };
            if (destination != null) {
                destination.add(new CatalogEntry(
                        (UUID) invokeNoArg(entry, sym("catalogId")),
                        String.valueOf(invokeNoArg(entry, sym("catalogName")))));
            }
        }
        cachedCatalog = List.copyOf(modules);
        cachedDevices = List.copyOf(devices);
        cachedDeviceModulators = List.copyOf(deviceModulators);
        return cachedCatalog;
    }

    static String modulatorCatalog(String query) {
        try {
            String needle = query == null ? "" : query.strip().toLowerCase(Locale.ROOT);
            StringBuilder json = new StringBuilder("{\"ok\":true,\"modulators\":[");
            int emitted = 0;
            for (CatalogEntry entry : moduleCatalogEntries()) {
                ModulatorSpec spec = modulatorSpec(entry.name());
                if (spec == null
                        || (!needle.isEmpty()
                        && !entry.name().toLowerCase(Locale.ROOT).contains(needle)
                        && !entry.packageId().toString().contains(needle)
                        && !spec.category().contains(needle))) {
                    continue;
                }
                if (emitted++ > 0) {
                    json.append(',');
                }
                json.append("{\"package_id\":").append(string(entry.packageId()))
                        .append(",\"name\":").append(string(entry.name()))
                        .append(",\"category\":").append(string(spec.category()))
                        .append(",\"role\":").append(string(spec.role()))
                        .append(",\"guidance\":").append(string(spec.guidance()));
                appendStringArray(json, "tuning_parameters", spec.tuningParameters());
                appendStringArray(json, "input_hints", spec.inputHints());
                appendStringArray(json, "output_hints", spec.outputHints());
                json.append('}');
            }
            return json.append("],\"count\":").append(emitted).append('}').toString();
        } catch (Throwable error) {
            return "{\"ok\":false,\"error\":" + string(rootMessage(error)) + "}";
        }
    }

    private static void appendStringArray(
            StringBuilder json,
            String key,
            List<String> values) {
        json.append(",\"").append(key).append("\":[");
        for (int i = 0; i < values.size(); i++) {
            if (i > 0) {
                json.append(',');
            }
            json.append(string(values.get(i)));
        }
        json.append(']');
    }

    private static boolean isModulatorModule(UUID moduleId) {
        try {
            return moduleCatalogEntries().stream()
                    .anyMatch(entry -> entry.packageId().equals(moduleId)
                            && modulatorSpec(entry.name()) != null);
        } catch (Throwable error) {
            return false;
        }
    }

    static void insertModulator(
            CursorDevice cursorDevice,
            UUID moduleId,
            int x,
            int y,
            Consumer<String> completion) {
        if (!isModulatorModule(moduleId)) {
            completion.accept("{\"ok\":false,\"error\":"
                    + string("unknown Grid modulator package: " + moduleId) + "}");
            return;
        }
        insert(cursorDevice, moduleId, x, y, completion, false);
    }

    static void connectModulator(
            CursorDevice cursorDevice,
            String sourceModuleId,
            int sourcePortIndex,
            String targetModuleId,
            int targetPortIndex,
            Consumer<String> completion) {
        try {
            Object graph = selectedGraph(cursorDevice);
            Object sourceModule = requireModule(graph, sourceModuleId);
            Object descriptor = invokeNoArg(sourceModule, sym("descriptor"));
            UUID packageId = UUID.fromString(
                    String.valueOf(invokeNoArg(descriptor, sym("descriptorPackage"))));
            if (!isModulatorModule(packageId)) {
                throw new IllegalArgumentException(
                        "source module is not a supported Grid modulator: " + sourceModuleId);
            }
        } catch (Throwable error) {
            completion.accept("{\"ok\":false,\"error\":" + string(rootMessage(error)) + "}");
            return;
        }
        connect(
                cursorDevice,
                sourceModuleId,
                sourcePortIndex,
                targetModuleId,
                targetPortIndex,
                completion,
                false);
    }
    static void setModulatorParameter(
            CursorDevice cursorDevice,
            String moduleId,
            String parameterId,
            String rawValue,
            Consumer<String> completion) {
        try {
            Object graph = selectedGraph(cursorDevice);
            Object module = requireModule(graph, moduleId);
            Object descriptor = invokeNoArg(module, sym("descriptor"));
            UUID packageId = UUID.fromString(
                    String.valueOf(invokeNoArg(descriptor, sym("descriptorPackage"))));
            if (!isModulatorModule(packageId)) {
                throw new IllegalArgumentException(
                        "module is not a supported Grid modulator: " + moduleId);
            }
        } catch (Throwable error) {
            completion.accept("{\"ok\":false,\"error\":" + string(rootMessage(error)) + "}");
            return;
        }
        setParameter(cursorDevice, moduleId, parameterId, rawValue, completion, false);
    }


    static boolean graphAvailable(CursorDevice cursorDevice) {
        if (runtimeProblem != null) {
            return false;
        }
        try {
            return readOnDocumentThread(() -> {
                Object target = invokeNoArg(cursorDevice, "getDeepestTarget");
                return target != null && findGraph(target) != null;
            });
        } catch (RuntimeException error) {
            // Public remote controls remain readable; capabilities carries the native failure.
            return false;
        }
    }

    static String capabilities(CursorDevice cursorDevice) {
        try {
            return readOnDocumentThread(() -> {
                boolean catalogAvailable = !moduleCatalogEntries().isEmpty();
                Object target = invokeNoArg(cursorDevice, "getDeepestTarget");
                Object graph = target == null ? null : findGraph(target);
                boolean graphAvailable = graph != null;
                boolean insertionAvailable = graphAvailable
                        && resolveModuleFile(REFERENCE_MODULE) != null;
                String hostModulatorDetails = hostModulatorsAvailable
                        ? "" : ",\"host_modulators_reason\":" + string(hostModulatorProblem);
                return "{\"ok\":true,\"protocol\":4,\"private_api\":true"
                        + ",\"runtime_version\":" + string(runtimeVersion)
                        + ",\"runtime_supported\":true"
                        + ",\"graph_available\":" + graphAvailable
                        + ",\"graph_class\":" + (graph == null
                                ? "null" : string(graph.getClass().getName()))
                        + ",\"graph_inspection\":" + graphAvailable
                        + ",\"revision_guards\":" + graphAvailable
                        + ",\"host_modulators\":" + hostModulatorsAvailable
                        + hostModulatorDetails
                        + ",\"module_catalog\":" + catalogAvailable
                        + ",\"module_insertion\":" + insertionAvailable
                        + ",\"module_parameters\":" + graphAvailable
                        + ",\"display_value_resolution\":" + graphAvailable
                        + ",\"port_connections\":" + graphAvailable
                        + ",\"native_undo\":true}";
            });
        } catch (Throwable error) {
            return "{\"ok\":true,\"protocol\":4,\"private_api\":true"
                    + ",\"runtime_version\":" + string(runtimeVersion)
                    + ",\"runtime_supported\":" + (runtimeProblem == null)
                    + ",\"graph_available\":false,\"graph_inspection\":false"
                    + ",\"revision_guards\":false"
                    + ",\"host_modulators\":" + (runtimeProblem == null && hostModulatorsAvailable)
                    + ",\"module_catalog\":false"
                    + ",\"module_insertion\":false,\"module_parameters\":false"
                    + ",\"display_value_resolution\":false"
                    + ",\"port_connections\":false,\"native_undo\":true"
                    + ",\"reason\":" + string(rootMessage(error)) + "}";
        }
    }

    static String snapshot(CursorDevice cursorDevice) {
        try {
            Object graph = selectedGraph(cursorDevice);
            String id = graphIdentity(graph);
            String state = modules(graph);
            return "{\"ok\":true,\"graph_id\":" + string(id)
                    + ",\"revision\":" + string(digest(id, state))
                    + ",\"graph_class\":" + string(graph.getClass().getName())
                    + ",\"modules\":" + state + "}";
        } catch (Throwable error) {
            throw new IllegalStateException(rootMessage(error), error);
        }
    }

    static void requireRevision(CursorDevice cursorDevice, String expected)
            throws ReflectiveOperationException {
        boolean valid = expected != null && expected.length() == 64;
        for (int i = 0; valid && i < 64; i++) {
            char digit = expected.charAt(i);
            valid = (digit >= '0' && digit <= '9') || (digit >= 'a' && digit <= 'f');
        }
        if (!valid) {
            throw new IllegalArgumentException("expected_revision must be a 64-hex graph revision");
        }
        Object graph = selectedGraph(cursorDevice);
        if (!expected.equals(digest(graphIdentity(graph), modules(graph)))) {
            throw new IllegalStateException("Grid graph changed; re-read and review before mutation");
        }
    }

    private static String graphIdentity(Object graph) {
        if (observedGraph.get() != graph) {
            observedGraph = new WeakReference<>(graph);
            observedGraphId = UUID.randomUUID().toString();
        }
        return observedGraphId;
    }

    private static String digest(String identity, String state) {
        MessageDigest digest = DIGEST.get();
        digest.reset();
        digest.update(identity.getBytes(StandardCharsets.UTF_8));
        digest.update((byte) 0);
        return HEX.formatHex(digest.digest(state.getBytes(StandardCharsets.UTF_8)));
    }
    static void clear(CursorDevice cursorDevice, Consumer<String> completion) {
        try {
            Object graph = selectedGraph(cursorDevice);
            List<?> modules = moduleObjects(graph);
            onUiThread(() -> {
                try {
                    clearMethod.invoke(graph, modules);
                    int remaining = moduleObjects(graph).size();
                    if (remaining != 0) {
                        throw new IllegalStateException("Bitwig did not clear the Grid graph");
                    }
                    int removed = modules.size() - remaining;
                    completion.accept("{\"ok\":true,\"operation\":\"clear\""
                            + ",\"removed\":" + removed
                            + ",\"state\":" + modules(graph) + "}");
                } catch (Throwable error) {
                    completion.accept("{\"ok\":false,\"error\":"
                            + string(rootMessage(error)) + "}");
                }
            });
        } catch (Throwable error) {
            completion.accept("{\"ok\":false,\"error\":"
                    + string(rootMessage(error)) + "}");
        }
    }

    static String hostModulators(CursorDevice cursorDevice) {
        if (runtimeProblem != null) {
            return "{\"ok\":false,\"unsupported\":true,\"capabilities\":[],\"sources\":[]"
                    + ",\"error\":" + string(runtimeProblem) + "}";
        }
        if (!hostModulatorsAvailable) {
            return "{\"ok\":false,\"unsupported\":true,\"capabilities\":[],\"sources\":[]"
                    + ",\"error\":" + string(hostModulatorProblem) + "}";
        }
        try {
            return readOnDocumentThread(() -> {
                Object target = invokeNoArg(cursorDevice, "getDeepestTarget");
                if (target == null) {
                    throw new IllegalStateException("no selected native device");
                }
                if (!deviceType.isInstance(target)) {
                    throw new IllegalStateException(
                            "selected target is not a native Bitwig device: "
                                    + target.getClass().getName());
                }
                return hostModulatorState(target);
            });
        } catch (Throwable error) {
            return "{\"ok\":false,\"unsupported\":true,\"capabilities\":[],\"sources\":[]"
                    + ",\"error\":" + string(rootMessage(error)) + "}";
        }
    }

    private static String hostModulatorState(Object target)
            throws ReflectiveOperationException {
        Object value = hostModulatorListMethod.invoke(target);
        if (!(value instanceof List<?> sources)) {
            throw new IllegalStateException("Bitwig host-modulator list unavailable");
        }
        List<String> encodedSources = new ArrayList<>(sources.size());
        boolean namesObserved = true;
        for (int index = 0; index < sources.size(); index++) {
            Object source = sources.get(index);
            if (source == null) {
                throw new IllegalStateException(
                        "Bitwig host-modulator list contains a null source at " + index);
            }
            StringBuilder encoded = new StringBuilder("{\"source_index\":").append(index);
            Object label = hostModulatorNameMethod.invoke(source);
            Object nameValue = label == null ? null : hostModulatorNameValueMethod.invoke(label);
            if (nameValue == null) {
                namesObserved = false;
            } else {
                encoded.append(",\"name\":").append(string(nameValue));
            }
            Object mapping = hostModulatorMappingMethod.invoke(source);
            if (mapping == null) {
                throw new IllegalStateException(
                        "Bitwig host-modulator mapping list unavailable at " + index);
            }
            int mappingCount = ((Number) hostMappingCountMethod.invoke(mapping)).intValue();
            if (mappingCount < 0) {
                throw new IllegalStateException(
                        "Bitwig host-modulator mapping count is negative at " + index);
            }
            Object mappingItems = hostMappingItemsMethod.invoke(mapping);
            if (!(mappingItems instanceof List<?> items)) {
                throw new IllegalStateException(
                        "Bitwig host-modulator mapping items unavailable at " + index);
            }
            encoded.append(",\"mapped\":").append(mappingCount > 0)
                    .append(",\"mapping\":[");
            for (int mappingIndex = 0; mappingIndex < items.size(); mappingIndex++) {
                if (mappingIndex > 0) {
                    encoded.append(',');
                }
                encoded.append(string(items.get(mappingIndex)));
            }
            encoded.append("]}");
            encodedSources.add(encoded.toString());
        }
        StringBuilder json = new StringBuilder("{\"ok\":true,\"capabilities\":[");
        if (namesObserved) {
            json.append(string("name")).append(',');
        }
        json.append(string("mapped")).append(',');
        json.append(string("mapping"));
        json.append("],\"sources\":[");
        for (int index = 0; index < encodedSources.size(); index++) {
            if (index > 0) {
                json.append(',');
            }
            json.append(encodedSources.get(index));
        }
        return json.append("]}").toString();
    }


    static String catalog(String query) throws ReflectiveOperationException {
        return catalog(query, moduleCatalogEntries(), "modules");
    }

    static String deviceCatalog(String query) throws ReflectiveOperationException {
        moduleCatalogEntries();
        return catalog(query, cachedDevices, "devices");
    }

    /** Device-level modulators (LFO, ADSR, ...) for a device's modulator slots. */
    static String deviceModulatorCatalog(String query) throws ReflectiveOperationException {
        moduleCatalogEntries();
        return catalog(query, cachedDeviceModulators, "modulators");
    }

    static boolean isDeviceModulatorPackage(UUID packageId) throws ReflectiveOperationException {
        moduleCatalogEntries();
        for (CatalogEntry entry : cachedDeviceModulators) {
            if (packageId.equals(entry.packageId())) {
                return true;
            }
        }
        return false;
    }

    static boolean isDevicePackage(UUID packageId) throws ReflectiveOperationException {
        moduleCatalogEntries();
        for (CatalogEntry entry : cachedDevices) {
            if (packageId.equals(entry.packageId())) {
                return true;
            }
        }
        return false;
    }

    private static void requireDeviceSelection(
            Object rootProxy, Object expectedRoot, Object trackProxy, Object expectedTrack,
            CursorDevice cursorDevice, Object expectedDevice) throws ReflectiveOperationException {
        requireSupportedRuntime();
        if (expectedRoot == null || expectedTrack == null
                || invokeNoArg(rootProxy, "getDeepestTarget") != expectedRoot
                || invokeNoArg(trackProxy, "getDeepestTarget") != expectedTrack
                || invokeNoArg(cursorDevice, "getDeepestTarget") != expectedDevice) {
            throw new IllegalStateException("native project, track or device selection changed");
        }
    }

    static void removeDevice(
            Object rootProxy, Object expectedRoot, Object trackProxy, Object expectedTrack,
            CursorDevice cursorDevice, Object expectedDevice) throws ReflectiveOperationException {
        requireDeviceSelection(
                rootProxy, expectedRoot, trackProxy, expectedTrack, cursorDevice, expectedDevice);
        if (expectedDevice == null) {
            throw new IllegalStateException("no native selected device to remove");
        }
        Object proxy = invokeNoArg(cursorDevice, "getDeepestProxy");
        Object nativeHost = invokeNoArg(proxy, "getHost");
        // The public delete queues a later proxy lookup. This document-thread
        // hook binds the checked target and completes its native undo operation.
        deleteDeviceObjectsMethod.invoke(nativeHost, "Delete Device From Grid Bridge",
                new DeleteableObject[]{(DeleteableObject) proxy});
    }

    static void insertDevice(
            Object rootProxy, Object expectedRoot, Object trackProxy, Object expectedTrack,
            CursorDevice cursorDevice, Object expectedDevice, InsertionPoint insertionPoint,
            UUID packageId) throws ReflectiveOperationException {
        requireDeviceSelection(
                rootProxy, expectedRoot, trackProxy, expectedTrack, cursorDevice, expectedDevice);
        if (!isDevicePackage(packageId)) {
            throw new IllegalArgumentException("unknown factory device package");
        }
        File file = (File) deviceFileMethod.invoke(deviceLibraryMethod.invoke(null), packageId);
        if (file == null || !file.isFile()) {
            throw new IllegalStateException("factory device resource is unavailable");
        }
        // Capture the insertion point on the same document callback as the guard,
        // rather than resolving a possibly changed cursor in a later public queue.
        insertDeviceFileMethod.invoke(insertionPoint, fileHandleConstructor.newInstance(file));
    }

    private static String catalog(String query, List<CatalogEntry> entries, String field) {
        String needle = query == null ? "" : query.strip().toLowerCase(Locale.ROOT);
        StringBuilder json = new StringBuilder("{\"ok\":true,\"")
                .append(field).append("\":[");
        int emitted = 0;
        for (CatalogEntry entry : entries) {
            if (!needle.isEmpty()
                    && !entry.name().toLowerCase(Locale.ROOT).contains(needle)
                    && !entry.packageId().toString().contains(needle)) {
                continue;
            }
            if (emitted++ > 0) {
                json.append(',');
            }
            json.append("{\"package_id\":").append(string(entry.packageId()))
                    .append(",\"name\":").append(string(entry.name())).append('}');
        }
        return json.append("],\"count\":").append(emitted).append('}').toString();
    }

    static void insert(
            CursorDevice cursorDevice,
            UUID moduleId,
            int x,
            int y,
            Consumer<String> completion) {
        insert(cursorDevice, moduleId, x, y, completion, true);
    }

    private static void insert(
            CursorDevice cursorDevice,
            UUID moduleId,
            int x,
            int y,
            Consumer<String> completion,
            boolean includeState) {
        try {
            if (!isGridModule(moduleId)) {
                throw new IllegalArgumentException("unknown Grid module package: " + moduleId);
            }
            Object graph = selectedGraph(cursorDevice);
            File moduleFile = resolveModuleFile(moduleId);
            if (moduleFile == null) {
                throw new IllegalStateException("Grid module resource is unavailable: " + moduleId);
            }
            Method insert = insertMethod;
            Set<UUID> before = moduleIdentities(graph);
            Class<?> callbackType = insert.getParameterTypes()[3];
            AtomicBoolean completed = new AtomicBoolean();
            Object callback = Proxy.newProxyInstance(
                    callbackType.getClassLoader(),
                    new Class<?>[]{callbackType},
                    (proxy, method, arguments) -> {
                        if (method.getDeclaringClass() == Object.class) {
                            return switch (method.getName()) {
                                case "toString" -> "Grid module insertion callback";
                                case "hashCode" -> System.identityHashCode(proxy);
                                case "equals" -> proxy == arguments[0];
                                default -> null;
                            };
                        }
                        Class<?> parameter = method.getParameterTypes()[0];
                        Object argument = arguments == null || arguments.length == 0
                                ? null : arguments[0];
                        if (parameter == String.class || Exception.class.isAssignableFrom(parameter)) {
                            if (completed.compareAndSet(false, true)) {
                                completion.accept("{\"ok\":false,\"error\":"
                                        + string(argument) + "}");
                            }
                        } else if (completed.compareAndSet(false, true)) {
                            try {
                                String insertedId = firstNewModuleId(graph, before);
                                if (insertedId == null) {
                                    throw new IllegalStateException("Bitwig did not insert a Grid module");
                                }
                                completion.accept("{\"ok\":true,\"operation\":\"insert\""
                                        + ",\"package_id\":" + string(moduleId)
                                        + ",\"instance_id\":" + string(insertedId)
                                        + ",\"state\":" + (includeState ? modules(graph) : "{}") + "}");
                            } catch (Throwable error) {
                                completion.accept("{\"ok\":false,\"error\":"
                                        + string(rootMessage(error)) + "}");
                            }
                        }
                        return null;
                    });
            insert.setAccessible(true);
            onUiThread(() -> {
                try {
                    insert.invoke(graph, moduleFile.getAbsolutePath(), x, y, callback);
                } catch (Throwable error) {
                    if (completed.compareAndSet(false, true)) {
                        completion.accept("{\"ok\":false,\"error\":"
                                + string(rootMessage(error)) + "}");
                    }
                }
            });
        } catch (Throwable error) {
            completion.accept("{\"ok\":false,\"error\":" + string(rootMessage(error)) + "}");
        }
    }

    static void move(
            CursorDevice cursorDevice,
            String instanceId,
            int x,
            int y,
            Consumer<String> completion) {
        try {
            Object graph = selectedGraph(cursorDevice);
            Object module = requireModule(graph, instanceId);
            int dx = Math.subtractExact(x, ((Number) invokeNoArg(module, sym("x"))).intValue());
            int dy = Math.subtractExact(y, ((Number) invokeNoArg(module, sym("y"))).intValue());
            onUiThread(() -> {
                try {
                    if (dx != 0 || dy != 0) {
                        moveMethod.invoke(graph, module, List.of(module), dx, dy, null);
                    }
                    if (((Number) invokeNoArg(module, sym("x"))).intValue() != x
                            || ((Number) invokeNoArg(module, sym("y"))).intValue() != y) {
                        throw new IllegalStateException("Bitwig did not move the Grid module");
                    }
                    completion.accept("{\"ok\":true,\"operation\":\"move\""
                            + ",\"instance_id\":" + string(instanceId)
                            + ",\"x\":" + x + ",\"y\":" + y
                            + ",\"state\":" + modules(graph) + "}");
                } catch (Throwable error) {
                    completion.accept("{\"ok\":false,\"error\":"
                            + string(rootMessage(error)) + "}");
                }
            });
        } catch (Throwable error) {
            completion.accept("{\"ok\":false,\"error\":"
                    + string(rootMessage(error)) + "}");
        }
    }

    static void connect(
            CursorDevice cursorDevice,
            String sourceModuleId,
            int sourcePortIndex,
            String targetModuleId,
            int targetPortIndex,
            Consumer<String> completion) {
        connect(
                cursorDevice,
                sourceModuleId,
                sourcePortIndex,
                targetModuleId,
                targetPortIndex,
                completion,
                true);
    }

    private static void connect(
            CursorDevice cursorDevice,
            String sourceModuleId,
            int sourcePortIndex,
            String targetModuleId,
            int targetPortIndex,
            Consumer<String> completion,
            boolean includeState) {
        try {
            Object graph = selectedGraph(cursorDevice);
            Object sourceModule = requireModule(graph, sourceModuleId);
            Object targetModule = requireModule(graph, targetModuleId);
            Object sourcePort = requirePort(sourceModule, sym("outputs"), sourcePortIndex, "output");
            Object targetPort = requirePort(targetModule, sym("inputs"), targetPortIndex, "input");
            onUiThread(() -> {
                try {
                    setInputSource(targetPort, sourcePort);
                    completion.accept("{\"ok\":true,\"operation\":\"connect\",\"state\":"
                            + (includeState ? modules(graph) : "{}") + "}");
                } catch (Throwable error) {
                    completion.accept("{\"ok\":false,\"error\":"
                            + string(rootMessage(error)) + "}");
                }
            });
        } catch (Throwable error) {
            completion.accept("{\"ok\":false,\"error\":" + string(rootMessage(error)) + "}");
        }
    }

    static void disconnect(
            CursorDevice cursorDevice,
            String targetModuleId,
            int targetPortIndex,
            Consumer<String> completion) {
        try {
            Object graph = selectedGraph(cursorDevice);
            Object targetModule = requireModule(graph, targetModuleId);
            Object targetPort = requirePort(targetModule, sym("inputs"), targetPortIndex, "input");
            onUiThread(() -> {
                try {
                    setInputSource(targetPort, null);
                    completion.accept("{\"ok\":true,\"operation\":\"disconnect\",\"state\":"
                            + modules(graph) + "}");
                } catch (Throwable error) {
                    completion.accept("{\"ok\":false,\"error\":"
                            + string(rootMessage(error)) + "}");
                }
            });
        } catch (Throwable error) {
            completion.accept("{\"ok\":false,\"error\":" + string(rootMessage(error)) + "}");
        }
    }
    static String resolveParameter(
            CursorDevice cursorDevice, String revision, String moduleId,
            String parameterId, String text) throws ReflectiveOperationException {
        if (text == null || text.isBlank() || text.length() > 256) {
            throw new IllegalArgumentException("display_value must contain 1..256 characters");
        }
        text = text.strip();
        requireRevision(cursorDevice, revision);
        Object graph = selectedGraph(cursorDevice);
        Object module = requireModule(graph, moduleId);
        Object parameter = requireParameter(module, parameterId);
        ParameterBinding binding = findParameterBinding(parameter);
        Object value;
        String display;
        if (binding.enumeration()) {
            Object found = null;
            for (Object option : discreteOptions(parameter, binding)) {
                if (text.equals(invokeNoArg(option, sym("optionLabel")))) {
                    if (found != null) {
                        throw new IllegalArgumentException("native enum label is ambiguous");
                    }
                    found = option;
                }
            }
            if (found == null) {
                throw new IllegalArgumentException("display_value must match an exact native enum label");
            }
            value = ((Number) invokeNoArg(found, sym("optionValue"))).doubleValue();
            display = text;
        } else if (binding.valueType() == double.class) {
            // Bitwig silently ignores unknown suffixes; reject them before native parsing.
            if (!DISPLAY_NUMBER.matcher(text).matches()) {
                throw new IllegalArgumentException("unsupported numeric display notation or unit");
            }
            Object definition = invokeNoArg(parameter, binding.definition());
            value = parseDisplayMethod.invoke(null, text, definition);
            display = (String) formatDisplayMethod.invoke(
                    null, definition, value, numberFormatFlags);
        } else {
            value = parseParameterValue(text);
            display = text;
        }
        value = validateParameterValue(parameter, binding, value);
        return "{\"ok\":true,\"mutates\":false,\"revision\":" + string(revision)
                + ",\"module_id\":" + string(moduleId)
                + ",\"native_id\":" + string(invokeNoArg(module, sym("nativeId")))
                + ",\"parameter_id\":" + string(parameterId)
                + ",\"type\":" + string(parameterType(binding))
                + ",\"value\":" + value + ",\"display\":" + string(display) + "}";
    }

    static void setParameter(
            CursorDevice cursorDevice,
            String moduleId,
            String parameterId,
            String rawValue,
            Consumer<String> completion) {
        setParameter(cursorDevice, moduleId, parameterId, rawValue, completion, true);
    }

    private static void setParameter(
            CursorDevice cursorDevice,
            String moduleId,
            String parameterId,
            String rawValue,
            Consumer<String> completion,
            boolean includeState) {
        try {
            Object graph = selectedGraph(cursorDevice);
            Object module = requireModule(graph, moduleId);
            Object parameter = requireParameter(module, parameterId);
            Object value = parseParameterValue(rawValue);
            onUiThread(() -> {
                try {
                    setParameterValue(parameter, value);
                    completion.accept("{\"ok\":true,\"operation\":\"set_parameter\""
                            + ",\"module_id\":" + string(moduleId)
                            + ",\"parameter_id\":" + string(parameterId)
                            + ",\"state\":" + (includeState ? modules(graph) : "{}") + "}");
                } catch (Throwable error) {
                    completion.accept("{\"ok\":false,\"error\":"
                            + string(rootMessage(error)) + "}");
                }
            });
        } catch (Throwable error) {
            completion.accept("{\"ok\":false,\"error\":" + string(rootMessage(error)) + "}");
        }
    }


    /** Whether the cursor device currently resolves to a document target. */
    static boolean hasSelectedTarget(CursorDevice cursorDevice) {
        try {
            return readOnDocumentThread(() -> invokeNoArg(cursorDevice, "getDeepestTarget") != null);
        } catch (RuntimeException error) {
            return false;
        }
    }

    private static Object selectedTarget(CursorDevice cursorDevice)
            throws ReflectiveOperationException {
        requireSupportedRuntime();
        Object target = invokeNoArg(cursorDevice, "getDeepestTarget");
        if (target == null) {
            throw new IllegalStateException("no selected document target");
        }
        return target;
    }

    private static Object selectedGraph(CursorDevice cursorDevice)
            throws ReflectiveOperationException {
        Object graph = findGraph(selectedTarget(cursorDevice));
        if (graph == null) {
            throw new IllegalStateException("selected device has no editable Grid graph");
        }
        return graph;
    }

    private static Object findGraph(Object target) throws ReflectiveOperationException {
        if (!deviceType.isInstance(target)) {
            return null;
        }
        Object graph = graphAccessor.invoke(target);
        if (graph != null && !graphType.isInstance(graph)) {
            throw new IllegalStateException("Bitwig returned an unsupported Grid graph");
        }
        return graph;
    }




    private static boolean isGridModule(UUID moduleId) throws ReflectiveOperationException {
        for (CatalogEntry entry : moduleCatalogEntries()) {
            if (moduleId.equals(entry.packageId())) {
                return true;
            }
        }
        return false;
    }

    private static Set<UUID> moduleIdentities(Object graph) throws ReflectiveOperationException {
        Set<UUID> ids = new HashSet<>();
        for (Object module : moduleObjects(graph)) {
            ids.add((UUID) invokeNoArg(module, sym("nativeId")));
        }
        return ids;
    }

    private static String firstNewModuleId(Object graph, Set<UUID> before)
            throws ReflectiveOperationException {
        for (Object module : moduleObjects(graph)) {
            if (!before.contains((UUID) invokeNoArg(module, sym("nativeId")))) {
                return String.valueOf(invokeNoArg(module, sym("id")));
            }
        }
        return null;
    }

    private static List<?> moduleObjects(Object graph) throws ReflectiveOperationException {
        Object value = invokeNoArg(graph, sym("graphModules"));
        if (!(value instanceof Stream<?> stream)) {
            throw new IllegalStateException("Grid module stream unavailable");
        }
        return stream.toList();
    }

    private static Object requireModule(Object graph, String instanceId)
            throws ReflectiveOperationException {
        for (Object module : moduleObjects(graph)) {
            if (instanceId.equals(String.valueOf(invokeNoArg(module, sym("id"))))) {
                return module;
            }
        }
        throw new IllegalArgumentException("Grid module instance does not exist: " + instanceId);
    }

    private static Object requireParameter(Object module, String parameterId)
            throws ReflectiveOperationException {
        try (Stream<?> stream = (Stream<?>) invokeNoArg(module, sym("parameters"))) {
            for (Iterator<?> it = stream.iterator(); it.hasNext();) {
                Object parameter = it.next();
                if (findParameterBinding(parameter) != null
                        && parameterId.equals(invokeNoArg(parameter, sym("id")))
                        && !String.valueOf(invokeNoArg(parameter, sym("path"))).isEmpty()) {
                    return parameter;
                }
            }
        }
        throw new IllegalArgumentException(
                "Grid parameter does not exist or is read-only: " + parameterId);
    }

    private static Object parseParameterValue(String rawValue) {
        if ("true".equalsIgnoreCase(rawValue)) {
            return Boolean.TRUE;
        }
        if ("false".equalsIgnoreCase(rawValue)) {
            return Boolean.FALSE;
        }
        double value = Double.parseDouble(rawValue);
        if (!Double.isFinite(value)) {
            throw new IllegalArgumentException("Grid numeric parameter must be finite");
        }
        return value;
    }

    private static void setParameterValue(Object parameter, Object value)
            throws ReflectiveOperationException {
        ParameterBinding binding = findParameterBinding(parameter);
        if (binding == null) {
            throw new NoSuchMethodException("Grid parameter setter is unavailable");
        }
        value = validateParameterValue(parameter, binding, value);
        // Native operation: updates persistent state, observers and undo together.
        // Single-argument setters only change transient staging fields.
        binding.setter().invoke(parameter, 0, value, null);
    }

    private static Object validateParameterValue(
            Object parameter, ParameterBinding binding, Object value)
            throws ReflectiveOperationException {
        if (binding.valueType() == boolean.class) {
            if (!(value instanceof Boolean)) {
                throw new IllegalArgumentException("Grid parameter requires a boolean value");
            }
        } else {
            if (!(value instanceof Double number)) {
                throw new IllegalArgumentException("Grid parameter requires a numeric value");
            }
            if (binding.valueType() == int.class) {
                if (Math.rint(number) != number
                        || number < Integer.MIN_VALUE || number > Integer.MAX_VALUE) {
                    throw new IllegalArgumentException("Grid parameter requires a 32-bit whole number");
                }
                value = number.intValue();
            }
            validateParameterRange(parameter, binding, number);
        }
        return value;
    }
    private static void validateParameterRange(
            Object parameter, ParameterBinding binding, double value)
            throws ReflectiveOperationException {
        if (!Double.isFinite(value)) {
            throw new IllegalArgumentException("Grid numeric parameter must be finite");
        }
        if (binding.enumeration()) {
            for (Object option : discreteOptions(parameter, binding)) {
                if (((Number) invokeNoArg(option, sym("optionValue"))).intValue() == value) {
                    return;
                }
            }
            throw new IllegalArgumentException("Grid parameter value is not a native enum option");
        }
        Object definition = invokeNoArg(parameter, binding.definition());
        double minimum = ((Number) invokeNoArg(definition, binding.minimum())).doubleValue();
        double maximum = ((Number) invokeNoArg(definition, binding.maximum())).doubleValue();
        if (!Double.isFinite(minimum) || !Double.isFinite(maximum)
                || value < minimum || value > maximum) {
            throw new IllegalArgumentException(
                    "Grid parameter must be between " + minimum + " and " + maximum);
        }
    }

    private static List<?> discreteOptions(Object parameter, ParameterBinding binding)
            throws ReflectiveOperationException {
        Object definition = invokeNoArg(parameter, binding.definition());
        return (List<?>) invokeNoArg(definition, sym("enumOptions"));
    }

    private static ParameterBinding findParameterBinding(Object parameter) {
        for (ParameterBinding binding : parameterBindings) {
            if (binding.model().isInstance(parameter)) {
                return binding;
            }
        }
        return null;
    }

    private static String parameterType(ParameterBinding binding) {
        return switch (binding.valueType().getName()) {
            case "boolean" -> "boolean";
            case "int" -> "integer";
            default -> "float";
        };
    }

    private static Object requirePort(
            Object module,
            String methodName,
            int index,
            String direction) throws ReflectiveOperationException {
        if (index < 0) {
            throw new IllegalArgumentException(direction + " port index must be non-negative");
        }
        Object value = invokeNoArg(module, methodName);
        if (!(value instanceof Stream<?> stream)) {
            throw new IllegalStateException("Grid " + direction + " port stream unavailable");
        }
        List<?> ports = stream.toList();
        if (index >= ports.size()) {
            throw new IllegalArgumentException(direction + " port index " + index
                    + " is outside 0-" + Math.max(ports.size() - 1, 0));
        }
        return ports.get(index);
    }

    private static void setInputSource(Object input, Object output)
            throws ReflectiveOperationException {
        connectMethod.invoke(input, output);
        if (invokeNoArg(input, sym("inputSource")) != output) {
            throw new IllegalStateException("Bitwig did not update the Grid connection");
        }
    }


    private static String modules(Object graph) throws ReflectiveOperationException {
        List<?> modules = moduleObjects(graph);
        StringBuilder json = new StringBuilder("{\"count\":").append(modules.size())
                .append(",\"items\":[");
        for (int i = 0; i < modules.size(); i++) {
            if (i > 0) {
                json.append(',');
            }
            json.append(module(modules.get(i)));
        }
        return json.append("]}").toString();
    }

    private static String module(Object module) throws ReflectiveOperationException {
        StringBuilder json = new StringBuilder("{\"class\":")
                .append(string(module.getClass().getName()));
        appendString(json, module, "instance_id", sym("id"));
        appendString(json, module, "native_id", sym("nativeId"));
        // Optional: user-set module name ("" when unset).
        String title = optionalString(module, sym("moduleUserTitle"));
        if (title != null) {
            json.append(",\"title\":").append(string(title));
        }
        String moduleName = null;
        try {
            Object descriptor = invokeNoArg(module, sym("descriptor"));
            appendString(json, descriptor, "package_id", sym("descriptorPackage"));
            moduleName = optionalString(descriptor, sym("descriptorName"));
            if (moduleName != null) {
                json.append(",\"module_name\":").append(string(moduleName));
            }
        } catch (Throwable ignored) {
            // The fixed Grid input/output modules have no package descriptor.
        }
        // The name Bitwig shows: the user title, else the module type's name.
        String displayTitle = title != null && !title.isEmpty() ? title : moduleName;
        if (displayTitle != null) {
            json.append(",\"display_title\":").append(string(displayTitle));
        }
        appendInt(json, module, "x", sym("x"));
        appendInt(json, module, "y", sym("y"));
        appendPorts(json, module, "outputs", sym("outputs"));
        appendPorts(json, module, "inputs", sym("inputs"));
        appendParameters(json, module);
        return json.append('}').toString();
    }

    private static void appendParameters(StringBuilder json, Object module)
            throws ReflectiveOperationException {
        try (Stream<?> stream = (Stream<?>) invokeNoArg(module, sym("parameters"))) {
            json.append(",\"parameters\":[");
            int index = 0;
            for (Iterator<?> it = stream.iterator(); it.hasNext();) {
                Object parameter = it.next();
                ParameterBinding binding = findParameterBinding(parameter);
                if (binding == null
                        || String.valueOf(invokeNoArg(parameter, sym("path"))).isEmpty()) {
                    continue;
                }
                Object current = invokeNoArg(parameter, binding.getter());
                if (index++ > 0) {
                    json.append(',');
                }
                json.append("{\"id\":").append(string(invokeNoArg(parameter, sym("id"))))
                        .append(",\"type\":").append(string(parameterType(binding)))
                        .append(",\"label\":").append(string(current))
                        .append(",\"value\":").append(current);
                appendParameterMetadata(json, parameter, binding);
                json.append(",\"display\":").append(string(invokeNoArg(parameter, sym("display"))));
                json.append('}');
            }
            json.append(']');
        }
    }


    private static void appendParameterMetadata(
            StringBuilder json, Object parameter, ParameterBinding binding)
            throws ReflectiveOperationException {
        if (binding.valueType() == boolean.class) {
            json.append(",\"options\":[false,true]");
        } else if (binding.enumeration()) {
            appendDiscreteOptions(json, parameter, binding);
        } else {
            Object definition = invokeNoArg(parameter, binding.definition());
            Number minimum = (Number) invokeNoArg(definition, binding.minimum());
            Number maximum = (Number) invokeNoArg(definition, binding.maximum());
            if (!Double.isFinite(minimum.doubleValue()) || !Double.isFinite(maximum.doubleValue())) {
                throw new IllegalStateException("Grid parameter range is unavailable");
            }
            json.append(",\"range\":{\"min\":").append(minimum)
                    .append(",\"max\":").append(maximum).append('}');
        }
    }

    private static void appendDiscreteOptions(
            StringBuilder json, Object parameter, ParameterBinding binding)
            throws ReflectiveOperationException {
        json.append(",\"options\":[");
        int index = 0;
        for (Object option : discreteOptions(parameter, binding)) {
            if (index++ > 0) {
                json.append(',');
            }
            json.append("{\"value\":").append(invokeNoArg(option, sym("optionValue")))
                    .append(",\"label\":").append(string(invokeNoArg(option, sym("optionLabel"))))
                    .append('}');
        }
        json.append(']');
    }

    private static void appendPorts(
            StringBuilder json, Object module, String key, String methodName)
            throws ReflectiveOperationException {
        try (Stream<?> stream = (Stream<?>) invokeNoArg(module, methodName)) {
            json.append(',').append(string(key)).append(':').append('[');
            int index = 0;
            for (Iterator<?> it = stream.iterator(); it.hasNext();) {
                Object port = it.next();
                if (index > 0) {
                    json.append(',');
                }
                json.append("{\"index\":").append(index)
                        .append(",\"class\":").append(string(port.getClass().getName()))
                        .append(",\"path\":").append(string(invokeNoArg(port, sym("path"))))
                        .append(",\"name\":").append(string(invokeNoArg(port, sym("id"))));
                if ("inputs".equals(key)) {
                    appendConnection(json, port, module);
                }
                json.append('}');
                index++;
            }
            json.append(']');
        }
    }

    private static void appendConnection(StringBuilder json, Object input, Object targetModule)
            throws ReflectiveOperationException {
        Object source = invokeNoArg(input, sym("inputSource"));
        if (source == null) {
            json.append(",\"connection\":null");
            return;
        }
        Object owner = ownerMethod.invoke(source, moduleType);
        if (owner == null
                || invokeNoArg(owner, sym("moduleGraph")) != invokeNoArg(targetModule, sym("moduleGraph"))) {
            throw new IllegalStateException("Grid connection has no source module in this graph");
        }
        json.append(",\"connection\":{\"source_port\":")
                .append(string(invokeNoArg(source, sym("id"))))
                .append(",\"source_module\":")
                .append(string(invokeNoArg(owner, sym("id"))))
                .append('}');
    }

    private static File resolveModuleFile(UUID moduleId) {
        try {
            requireSupportedRuntime();
            Object application = applicationMethod.invoke(null, (Object[]) null);
            Object manager = resourceManagerMethod.invoke(application, (Object[]) null);
            File file = (File) resourceMethod.invoke(null, moduleId, manager);
            return file != null && file.isFile() ? file : null;
        } catch (ReflectiveOperationException | LinkageError error) {
            return null;
        }
    }
    private static void onUiThread(Runnable action) throws ReflectiveOperationException {
        requireSupportedRuntime();
        Object application = applicationMethod.invoke(null, (Object[]) null);
        if ((boolean) documentThreadMethod.invoke(application, (Object[]) null)) {
            action.run();
        } else {
            dispatchMethod.invoke(application, action);
        }
    }



    private static void appendString(StringBuilder json, Object target, String key, String methodName) {
        try {
            Object value = invokeNoArg(target, methodName);
            json.append(',').append(string(key)).append(':').append(string(value));
        } catch (Throwable ignored) {
            // Optional property.
        }
    }

    private static String optionalString(Object target, String methodName) {
        try {
            Object value = invokeNoArg(target, methodName);
            return value == null ? null : String.valueOf(value);
        } catch (Throwable ignored) {
            return null;
        }
    }

    private static void appendInt(StringBuilder json, Object target, String key, String methodName) {
        try {
            int value = ((Number) invokeNoArg(target, methodName)).intValue();
            json.append(',').append(string(key)).append(':').append(value);
        } catch (Throwable ignored) {
            // Optional property.
        }
    }


    private static Object invokeNoArg(Object target, String name) throws ReflectiveOperationException {
        Method method = READERS.get(target.getClass()).get(name);
        if (method == null) {
            throw new NoSuchMethodException(target.getClass().getName() + '.' + name + "()");
        }
        return method.invoke(target, (Object[]) null);
    }


    private static String rootMessage(Throwable error) {
        Throwable current = error;
        while (current.getCause() != null) {
            current = current.getCause();
        }
        return current.toString();
    }

    private static String string(Object value) {
        if (value == null) {
            return "null";
        }
        String text = value instanceof UUID ? value.toString() : String.valueOf(value);
        return '"' + text.replace("\\", "\\\\").replace("\"", "\\\"") + '"';
    }
}
