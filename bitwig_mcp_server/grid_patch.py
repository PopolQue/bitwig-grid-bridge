"""Read-only Grid analysis and guarded, incremental graph patch workflows.

The patch manager deliberately treats a native graph revision as a capability
boundary.  Recipe aliases are only bound to an explicit instance ID supplied by
the caller or to the module returned by a verified insertion.  Every mutating
operation is one guarded controller call followed by a fresh graph read-back.
"""

from __future__ import annotations

import copy
import math
import re
import secrets
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from threading import RLock
from typing import Any, cast

from mcp.types import Tool


TOOL_NAMES = frozenset(
    {
        "grid_analyze",
        "grid_patch_start",
        "grid_patch_status",
        "grid_patch_step",
        "grid_patch_control",
        "grid_patch_restore",
    }
)

_MAX_NODES = 64
_MAX_OPERATIONS = 256
_MAX_SESSIONS = 32
_SESSION_TTL_SECONDS = 60.0 * 60.0
_COORDINATE_MIN = -4096
_COORDINATE_MAX = 4096
_MISSING = object()

_SIGNAL_WORDS = (
    "audio",
    "signal",
    "sample",
    "voice",
    "left",
    "right",
    "stereo",
    "mono",
)
_CONTROL_WORDS = (
    "cv",
    "control",
    "gate",
    "trigger",
    "clock",
    "phase",
    "pitch",
    "note",
    "velocity",
    "mod",
    "value",
)
_AUDIO_OUT_WORDS = ("audio out", "audio_out", "audioout")


class _PatchError(ValueError):
    """A failure that is safe to report as a frozen session state."""


@dataclass
class _PatchSession:
    session_id: str
    graph_id: Any
    graph_revision: str
    before_graph: dict[str, Any]
    graph: dict[str, Any]
    recipe: dict[str, Any]
    actions: list[dict[str, Any]]
    binding_ids: dict[str, str | None]
    binding_identities: dict[str, tuple[Any, ...] | None]
    original_parameters: dict[tuple[tuple[Any, ...], str], Any]
    controls: Any
    feedback_review: Any
    musical_intent: Any
    revision: int = 1
    status: str = "preview"
    completed: list[dict[str, Any]] = field(default_factory=list)
    failure: dict[str, Any] | None = None
    restore_preview: dict[str, Any] | None = None
    created_at: float = field(default_factory=time.monotonic)
    touched_at: float = field(default_factory=time.monotonic)


# ---------------------------------------------------------------------------
# Graph snapshots and exact native facts


def _as_dict(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{field_name} must be an object")
    return cast(dict[str, Any], value)


def _read_graph(controller: Any) -> dict[str, Any]:
    method = getattr(controller, "get_grid_graph", None)
    if not callable(method):
        raise ValueError("controller does not expose get_grid_graph")
    payload = method()
    if not isinstance(payload, dict):
        raise ValueError("get_grid_graph returned a non-object")
    if payload.get("graph_available") is False:
        raise ValueError("selected device does not expose a readable Grid graph")
    if payload.get("available") is False:
        raise ValueError("Grid graph is unavailable")

    # A few embedders return {graph: {...}} while the bridge returns graph
    # fields at the top level.  Keep graph identity/revision from either layer.
    graph_payload: dict[str, Any] = payload
    for key in ("graph", "state"):
        nested = payload.get(key)
        if isinstance(nested, dict) and "modules" in nested:
            graph_payload = dict(nested)
            for metadata in ("graph_id", "revision", "graph_class"):
                if metadata in payload and metadata not in graph_payload:
                    graph_payload[metadata] = payload[metadata]
            break
    if "modules" not in graph_payload:
        raise ValueError("get_grid_graph returned no module inventory")
    modules = graph_payload.get("modules")
    if isinstance(modules, dict):
        items = modules.get("items")
    else:
        items = modules
    if not isinstance(items, list):
        raise ValueError("Grid graph modules.items must be an array")
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Grid graph contains a non-object module")
        if not isinstance(item.get("instance_id"), (str, int)):
            raise ValueError("Grid graph module is missing instance_id")
        if not isinstance(item.get("native_id"), (str, int)) or not str(item.get("native_id")):
            raise ValueError("Grid graph module is missing native_id")
    revision = graph_payload.get("revision", payload.get("revision"))
    if not isinstance(revision, str) or re.fullmatch(r"[0-9a-f]{64}", revision) is None:
        raise ValueError("Grid graph revision must be a 64-character lowercase hexadecimal digest")
    if "graph_id" not in graph_payload and "graph_id" in payload:
        graph_payload["graph_id"] = payload["graph_id"]
    graph_payload["modules"] = {"count": len(items), "items": copy.deepcopy(items)}
    return copy.deepcopy(graph_payload)


def _modules(graph: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = graph.get("modules")
    if isinstance(raw, dict):
        raw = raw.get("items", [])
    if not isinstance(raw, list):
        raise _PatchError("graph module inventory is not an array")
    for item in raw:
        if not isinstance(item, dict):
            raise _PatchError("graph module inventory contains a non-object")
        if not isinstance(item.get("native_id"), (str, int)) or not str(item.get("native_id")):
            raise _PatchError("graph module is missing native_id")
    return [cast(dict[str, Any], item) for item in raw]


def _module_id(module: Mapping[str, Any]) -> str:
    value = module.get("instance_id")
    if not isinstance(value, (str, int)):
        raise _PatchError("module is missing instance_id")
    return str(value)


def _module_name(module: Mapping[str, Any]) -> str:
    for key in ("module_name", "name", "label", "class"):
        value = module.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _module_package(module: Mapping[str, Any]) -> str | None:
    value = module.get("package_id")
    return str(value) if isinstance(value, (str, int)) else None


def _coordinate(module: Mapping[str, Any], key: str) -> int | None:
    value = module.get(key)
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _module_identity(module: Mapping[str, Any]) -> tuple[Any, ...]:
    """Return the native persistent identity from a protocol-4 snapshot."""
    native_id = module.get("native_id")
    if not isinstance(native_id, (str, int)) or not str(native_id):
        raise _PatchError("module is missing native_id")
    return ("native_id", str(native_id))


def _module_map(graph: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    native_ids: set[str] = set()
    for module in _modules(graph):
        identifier = _module_id(module)
        if identifier in result:
            raise _PatchError(f"ambiguous duplicate module instance_id {identifier!r}")
        native_id = str(module["native_id"])
        if native_id in native_ids:
            raise _PatchError(f"ambiguous duplicate module native_id {native_id!r}")
        native_ids.add(native_id)
        result[identifier] = module
    return result


def _ports(module: Mapping[str, Any], direction: str) -> list[dict[str, Any]]:
    value = module.get(direction, [])
    if not isinstance(value, list):
        raise _PatchError(f"module {_module_id(module)!r} has invalid {direction}")
    result: list[dict[str, Any]] = []
    for port in value:
        if not isinstance(port, dict):
            raise _PatchError(f"module {_module_id(module)!r} has an invalid {direction} port")
        result.append(cast(dict[str, Any], port))
    return result


def _port_name(port: Mapping[str, Any]) -> str:
    for key in ("name", "port_name", "label"):
        value = port.get(key)
        if isinstance(value, str):
            return value
    return ""


def _port_index(port: Mapping[str, Any]) -> int:
    value = port.get("index")
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise _PatchError("Grid port index must be a nonnegative integer")
    return value


def _find_port(module: Mapping[str, Any], direction: str, name: str) -> dict[str, Any]:
    matches = [port for port in _ports(module, direction) if _port_name(port) == name]
    if not matches:
        raise _PatchError(
            f"module {_module_id(module)!r} has no exact {direction[:-1]} port named {name!r}"
        )
    if len(matches) != 1:
        raise _PatchError(
            f"module {_module_id(module)!r} has ambiguous {direction[:-1]} port named {name!r}"
        )
    return matches[0]


def _connection_from_input(module: Mapping[str, Any], port: Mapping[str, Any]) -> dict[str, Any] | None:
    connection = port.get("connection")
    if connection is None:
        return None
    if not isinstance(connection, dict):
        raise _PatchError("Grid input connection is not an object")
    source_module = connection.get("source_module", connection.get("source_module_id"))
    source_port = connection.get("source_port", connection.get("output"))
    if not isinstance(source_module, (str, int)) or not isinstance(source_port, str):
        raise _PatchError("Grid input connection lacks exact source module/port names")
    return {
        "source_module": str(source_module),
        "source_port": source_port,
        "target_module": _module_id(module),
        "target_port": _port_name(port),
        "source_port_index": connection.get("source_port_index"),
        "target_port_index": port.get("index"),
    }


def _edges(graph: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Extract exact symbolic edges from native input connection records."""
    found: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for module in _modules(graph):
        for port in _ports(module, "inputs"):
            target_index = _port_index(port)
            edge = _connection_from_input(module, port)
            if edge is None:
                continue
            edge["target_port_index"] = target_index
            try:
                source = _module_map(graph)[edge["source_module"]]
                source_port_record = _find_port(source, "outputs", edge["source_port"])
                edge["source_port_index"] = _port_index(source_port_record)
            except (KeyError, _PatchError):
                # Preserve the exact symbolic edge. Analyzer reports the uncertainty;
                # patch verification will reject it as ambiguous.
                edge["source_port_index"] = None
            key = (
                edge["source_module"],
                edge["source_port"],
                edge["target_module"],
                edge["target_port"],
            )
            found[key] = edge

    # Some embedders expose a top-level edge list in addition to input records.
    raw_edges = graph.get("connections", graph.get("edges", []))
    if isinstance(raw_edges, list):
        for raw in raw_edges:
            if not isinstance(raw, dict):
                continue
            source_module = raw.get("source_module", raw.get("source_module_id"))
            target_module = raw.get("target_module", raw.get("target_module_id"))
            source_port = raw.get("source_port", raw.get("output"))
            target_port = raw.get("target_port", raw.get("input"))
            if not (
                isinstance(source_module, (str, int))
                and isinstance(target_module, (str, int))
                and isinstance(source_port, str)
                and isinstance(target_port, str)
            ):
                continue
            edge = {
                "source_module": str(source_module),
                "source_port": source_port,
                "target_module": str(target_module),
                "target_port": target_port,
                "source_port_index": raw.get("source_port_index"),
                "target_port_index": raw.get("target_port_index"),
            }
            key = (
                edge["source_module"],
                edge["source_port"],
                edge["target_module"],
                edge["target_port"],
            )
            found.setdefault(key, edge)
    return list(found.values())


def _edge_key(edge: Mapping[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(edge["source_module"]),
        str(edge["source_port"]),
        str(edge["target_module"]),
        str(edge["target_port"]),
    )


def _module_parameter(module: Mapping[str, Any], parameter_id: str) -> dict[str, Any]:
    parameters = module.get("parameters", [])
    if not isinstance(parameters, list):
        raise _PatchError(f"module {_module_id(module)!r} has invalid parameters")
    matches = [
        cast(dict[str, Any], parameter)
        for parameter in parameters
        if isinstance(parameter, dict)
        and str(parameter.get("id", parameter.get("parameter_id", ""))) == parameter_id
    ]
    if not matches:
        raise _PatchError(
            f"module {_module_id(module)!r} has no exact parameter {parameter_id!r}"
        )
    if len(matches) != 1:
        raise _PatchError(f"module {_module_id(module)!r} has ambiguous parameter {parameter_id!r}")
    return matches[0]


def _parameter_value(parameter: Mapping[str, Any]) -> Any:
    return parameter.get("value", _MISSING)


def _values_equal(left: Any, right: Any) -> bool:
    if left is _MISSING or right is _MISSING:
        return left is right
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return math.isclose(float(left), float(right), rel_tol=0.0, abs_tol=1e-9)
    return bool(left == right)


def _validate_native_value(parameter: Mapping[str, Any], value: Any, context: str) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{context} must be finite")
    if parameter.get("editable") is False:
        raise ValueError(f"{context} is not editable")
    type_name = str(parameter.get("type", parameter.get("value_type", ""))).lower()
    options = parameter.get("options")
    option_values: list[Any] = []
    if isinstance(options, list):
        for option in options:
            if isinstance(option, dict):
                if "value" in option:
                    option_values.append(option["value"])
            else:
                option_values.append(option)
    if option_values and not any(_values_equal(value, option) for option in option_values):
        raise ValueError(f"{context} is not one of the live option values")
    if type_name in {"bool", "boolean"}:
        if not isinstance(value, bool):
            raise ValueError(f"{context} must be boolean")
    elif type_name in {"int", "integer"}:
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError(f"{context} must be an integer native value")
    elif type_name in {"enum", "enumeration"}:
        if not option_values:
            raise ValueError(f"{context} has no live enum option domain")
    elif isinstance(value, bool):
        raise ValueError(f"{context} has a numeric native domain")
    elif not isinstance(value, (int, float)):
        raise ValueError(f"{context} must use the live native value domain")

    bounds = parameter.get("range")
    if isinstance(bounds, dict):
        minimum = bounds.get("min")
        maximum = bounds.get("max")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if isinstance(minimum, (int, float)) and value < minimum:
                raise ValueError(f"{context} is below the live native minimum")
            if isinstance(maximum, (int, float)) and value > maximum:
                raise ValueError(f"{context} is above the live native maximum")
    return value


def _reject_display_value(value: Any, path: str = "recipe") -> None:
    if isinstance(value, Mapping):
        for key, child in value.items():
            if key == "display_value":
                raise ValueError(
                    f"{path}.display_value is unsupported until the native musical-unit resolver is confirmed"
                )
            _reject_display_value(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _reject_display_value(child, f"{path}[{index}]")


def _normalize_parameter_specs(node: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = node.get("parameters", [])
    if raw is None:
        return []
    specs: list[dict[str, Any]] = []
    if isinstance(raw, Mapping):
        for parameter_id, value in raw.items():
            if isinstance(value, Mapping):
                spec = dict(value)
                spec.setdefault("parameter_id", str(parameter_id))
            else:
                spec = {"parameter_id": str(parameter_id), "value": value}
            specs.append(spec)
    elif isinstance(raw, list):
        for spec in raw:
            if not isinstance(spec, Mapping):
                raise ValueError("node parameters must contain objects")
            specs.append(dict(spec))
    else:
        raise ValueError("node parameters must be an object or array")
    seen_parameter_ids: set[str] = set()
    for spec in specs:
        unknown = sorted(set(spec) - {"parameter_id", "value", "display_value"})
        if unknown:
            raise ValueError(
                "parameter has unsupported fields: " + ", ".join(map(str, unknown))
            )
        parameter_id = spec.get("parameter_id")
        if not isinstance(parameter_id, str) or not parameter_id:
            raise ValueError("every recipe parameter requires an exact parameter_id")
        if parameter_id in seen_parameter_ids:
            raise ValueError(f"parameter {parameter_id!r} is declared more than once")
        seen_parameter_ids.add(parameter_id)
        has_value = "value" in spec
        if has_value == ("display_value" in spec):
            raise ValueError(
                f"parameter {parameter_id!r} must contain exactly one native value; display_value is unsupported"
            )
    return specs


def _normalize_coordinates(node: Mapping[str, Any]) -> tuple[int | None, int | None]:
    coordinates = node.get("coordinates")
    if coordinates is None:
        return None, None
    if not isinstance(coordinates, Mapping):
        raise ValueError("node coordinates must be an object")
    unknown = sorted(set(coordinates) - {"x", "y"})
    if unknown:
        raise ValueError(
            "node coordinates have unsupported fields: " + ", ".join(map(str, unknown))
        )
    x = coordinates.get("x")
    y = coordinates.get("y")
    if x is None and y is None:
        return None, None
    if (
        not isinstance(x, int)
        or isinstance(x, bool)
        or not isinstance(y, int)
        or isinstance(y, bool)
    ):
        raise ValueError("node x and y coordinates must be integers")
    if not (_COORDINATE_MIN <= x <= _COORDINATE_MAX):
        raise ValueError(f"node x must be between {_COORDINATE_MIN} and {_COORDINATE_MAX}")
    if not (_COORDINATE_MIN <= y <= _COORDINATE_MAX):
        raise ValueError(f"node y must be between {_COORDINATE_MIN} and {_COORDINATE_MAX}")
    return x, y
def _validate_control_declarations(controls: Any) -> None:
    if controls is None:
        return
    if isinstance(controls, Mapping):
        declarations = []
        for name, declaration in controls.items():
            if not isinstance(name, str) or not name:
                raise ValueError("control names must be non-empty strings")
            if not isinstance(declaration, Mapping):
                raise ValueError(f"control {name!r} declaration must be an object")
            declarations.append((name, declaration, False))
    elif isinstance(controls, list):
        declarations = []
        for declaration in controls:
            if not isinstance(declaration, Mapping):
                raise ValueError("controls must contain objects")
            name = declaration.get("name")
            if not isinstance(name, str) or not name:
                raise ValueError("list controls require a non-empty name")
            declarations.append((name, declaration, True))
    else:
        raise ValueError("controls must be an object or array")
    for name, declaration, list_item in declarations:
        allowed = {"minimum", "maximum", "destinations", "scale", "offset"}
        if list_item:
            allowed.add("name")
        unknown = sorted(set(declaration) - allowed)
        if unknown:
            raise ValueError(
                f"control {name!r} has unsupported fields: " + ", ".join(map(str, unknown))
            )
        if not isinstance(declaration.get("minimum"), (int, float)) or isinstance(
            declaration.get("minimum"), bool
        ):
            raise ValueError(f"control {name!r} requires a numeric minimum")
        if not isinstance(declaration.get("maximum"), (int, float)) or isinstance(
            declaration.get("maximum"), bool
        ):
            raise ValueError(f"control {name!r} requires a numeric maximum")
        if float(declaration["minimum"]) > float(declaration["maximum"]):
            raise ValueError(f"control {name!r} minimum exceeds maximum")
        destinations = declaration.get("destinations")
        if not isinstance(destinations, list) or not destinations:
            raise ValueError(f"control {name!r} requires exact parameter destinations")
        for destination in destinations:
            if not isinstance(destination, Mapping):
                raise ValueError(f"control {name!r} destination must be an object")
            destination_unknown = sorted(
                set(destination) - {"alias", "parameter_id", "scale", "offset"}
            )
            if destination_unknown:
                raise ValueError(
                    f"control {name!r} destination has unsupported fields: "
                    + ", ".join(map(str, destination_unknown))
                )
            if not isinstance(destination.get("alias"), str) or not isinstance(
                destination.get("parameter_id"), str
            ):
                raise ValueError(
                    f"control {name!r} destination requires alias and parameter_id"
                )


def _catalog_entries(result: Any) -> list[dict[str, Any]]:
    if not isinstance(result, Mapping):
        raise ValueError("search_grid_modules returned a non-object")
    values = result.get("modules", result.get("items", []))
    if isinstance(values, Mapping):
        values = values.get("items", [])
    if not isinstance(values, list):
        raise ValueError("module catalog result is not an array")
    return [cast(dict[str, Any], value) for value in values if isinstance(value, Mapping)]


def _resolve_catalog_module(controller: Any, package_id: str, module_name: str | None) -> dict[str, Any]:
    method = getattr(controller, "search_grid_modules", None)
    if not callable(method):
        raise ValueError("controller does not expose live Grid module catalog resolution")
    result = method(package_id)
    entries = []
    for entry in _catalog_entries(result):
        identifier = entry.get("package_id", entry.get("id", entry.get("uuid")))
        if str(identifier) == package_id:
            entries.append(entry)
    if len(entries) != 1:
        if not entries:
            raise ValueError(f"package_id {package_id!r} was not returned by the live module catalog")
        raise ValueError(f"package_id {package_id!r} is ambiguous in the live module catalog")
    entry = entries[0]
    if module_name is not None:
        live_name = entry.get("module_name", entry.get("name"))
        if live_name != module_name:
            raise ValueError(
                f"package_id {package_id!r} does not identify requested live module name {module_name!r}"
            )
    return entry


def _is_authorized(arguments: Mapping[str, Any]) -> bool:
    return arguments.get("confirm") is True or arguments.get("cooperative") is True


# ---------------------------------------------------------------------------
# Read-only analysis


def _text(value: Any) -> str:
    return str(value).strip().lower().replace("-", " ").replace("_", " ")


def _lane_for_edge(edge: Mapping[str, Any]) -> str:
    text = f"{_text(edge.get('source_port'))} {_text(edge.get('target_port'))}"
    if any(word in text for word in _CONTROL_WORDS):
        return "control"
    if any(word in text for word in _SIGNAL_WORDS):
        return "signal"
    return "unknown"


def _is_audio_out(module: Mapping[str, Any]) -> bool:
    text = _text(" ".join(str(module.get(key, "")) for key in ("module_name", "name", "package_id")))
    return any(word in text for word in _AUDIO_OUT_WORDS) or text in {"out", "output"}


def _cycles(nodes: Iterable[str], edges: Iterable[Mapping[str, Any]]) -> list[list[str]]:
    adjacency: dict[str, list[str]] = {str(node): [] for node in nodes}
    for edge in edges:
        source = str(edge["source_module"])
        target = str(edge["target_module"])
        adjacency.setdefault(source, []).append(target)
        adjacency.setdefault(target, [])
    visiting: list[str] = []
    active: set[str] = set()
    finished: set[str] = set()
    found: set[tuple[str, ...]] = set()

    def visit(node: str) -> None:
        if node in active:
            try:
                start = visiting.index(node)
            except ValueError:
                start = 0
            cycle = tuple(visiting[start:] + [node])
            # Canonicalize rotation to avoid duplicate reports.
            core = cycle[:-1]
            if core:
                rotations = [tuple(core[i:] + core[:i]) for i in range(len(core))]
                found.add(min(rotations))
            return
        if node in finished:
            return
        active.add(node)
        visiting.append(node)
        for target in adjacency.get(node, []):
            visit(target)
        visiting.pop()
        active.remove(node)
        finished.add(node)

    for node in adjacency:
        visit(node)
    result: list[list[str]] = []
    for item in sorted(found):
        # The canonical tuple may have a repeated terminal omitted above; make
        # the cycle readable while retaining each member once plus closure.
        result.append(list(item) + [item[0]] if item else [])
    return result


def _analysis(controller: Any) -> dict[str, Any]:
    try:
        graph = _read_graph(controller)
    except ValueError as error:
        return {
            "ok": False,
            "available": False,
            "graph_available": False,
            "edges": [],
            "signal_edges": [],
            "control_edges": [],
            "unknown_edges": [],
            "active_nodes": [],
            "orphan_nodes": [],
            "upstream_reachability": {},
            "disconnected_outputs": [],
            "unused_outputs": [],
            "cycles": [],
            "feedback": [],
            "intent_hypotheses": [],
            "uncertainty": [str(error)],
        }

    module_map = _module_map(graph)
    raw_edges = _edges(graph)
    edges: list[dict[str, Any]] = []
    uncertainty: list[str] = []
    for raw in raw_edges:
        edge = dict(raw)
        edge["lane"] = _lane_for_edge(edge)
        source = module_map.get(str(edge["source_module"]))
        target = module_map.get(str(edge["target_module"]))
        if source is None or target is None:
            uncertainty.append(f"edge references an unknown module: {_edge_key(edge)!r}")
        else:
            try:
                _find_port(source, "outputs", str(edge["source_port"]))
                _find_port(target, "inputs", str(edge["target_port"]))
            except _PatchError as error:
                uncertainty.append(str(error))
        edges.append(edge)

    audio_outputs = [module for module in module_map.values() if _is_audio_out(module)]
    upstream: dict[str, set[str]] = {identifier: set() for identifier in module_map}
    for edge in edges:
        upstream.setdefault(str(edge["target_module"]), set()).add(str(edge["source_module"]))
    upstream_reachability: dict[str, list[str]] = {}
    for identifier in module_map:
        reachable: set[str] = set()
        pending = list(upstream.get(identifier, set()))
        while pending:
            source_id = pending.pop()
            if source_id in reachable:
                continue
            reachable.add(source_id)
            pending.extend(upstream.get(source_id, set()))
        upstream_reachability[identifier] = sorted(reachable)
    active: set[str] = {_module_id(module) for module in audio_outputs}
    stack = list(active)
    while stack:
        target_id = stack.pop()
        for source_id in upstream.get(target_id, set()):
            if source_id not in active:
                active.add(source_id)
                stack.append(source_id)
    orphan = sorted(set(module_map) - active)

    disconnected_outputs: list[dict[str, Any]] = []
    for module in audio_outputs:
        for port in _ports(module, "inputs"):
            if port.get("connection") is None:
                disconnected_outputs.append(
                    {
                        "module_id": _module_id(module),
                        "module_name": _module_name(module),
                        "port": _port_name(port),
                        "index": _port_index(port),
                    }
                )
    unused_outputs: list[dict[str, Any]] = []
    for module in module_map.values():
        module_id = _module_id(module)
        for port in _ports(module, "outputs"):
            name = _port_name(port)
            if not any(
                str(edge["source_module"]) == module_id and str(edge["source_port"]) == name
                for edge in edges
            ):
                unused_outputs.append(
                    {
                        "module_id": module_id,
                        "module_name": _module_name(module),
                        "port": name,
                        "index": _port_index(port),
                    }
                )

    cycle_paths = _cycles(module_map.keys(), edges)
    if not audio_outputs:
        uncertainty.append("no recognized Audio Out module; active reachability is empty")
    if any(edge["lane"] == "unknown" for edge in edges):
        uncertainty.append("one or more edges have unknown signal/control port names")
    if cycle_paths:
        uncertainty.append("feedback cycles are present; this is not a stability or gain analysis")
    if not disconnected_outputs and audio_outputs:
        intent = ["all recognized Audio Out inputs are connected"]
    else:
        intent = ["the graph has one or more disconnected recognized Audio Out inputs"] if audio_outputs else []
    signal_edges = [edge for edge in edges if edge["lane"] == "signal"]
    control_edges = [edge for edge in edges if edge["lane"] == "control"]
    unknown_edges = [edge for edge in edges if edge["lane"] == "unknown"]
    return {
        "ok": True,
        "available": True,
        "graph_available": True,
        "graph_id": graph.get("graph_id"),
        "revision": graph["revision"],
        "graph_revision": graph["revision"],
        "modules": copy.deepcopy(graph["modules"]),
        "edges": edges,
        "signal_edges": signal_edges,
        "control_edges": control_edges,
        "unknown_edges": unknown_edges,
        "active_nodes": sorted(active),
        "orphan_nodes": orphan,
        "upstream_reachability": upstream_reachability,
        "disconnected_outputs": disconnected_outputs,
        "unused_outputs": unused_outputs,
        "cycles": cycle_paths,
        "feedback": cycle_paths,
        "intent_hypotheses": intent,
        "uncertainty": uncertainty,
        "sound_quality": "not_analyzed",
    }


# ---------------------------------------------------------------------------
# Recipe normalization and graph invariants


_PATCH_RECIPE_FIELDS = frozenset(
    {
        "nodes",
        "connections",
        "protected_routes",
        "controls",
        "feedback_review",
        "musical_intent",
    }
)


def _recipe_from_arguments(arguments: Mapping[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(arguments) - _PATCH_RECIPE_FIELDS)
    if unknown:
        raise ValueError(f"grid_patch_start has unsupported fields: {', '.join(map(str, unknown))}")
    return {str(key): copy.deepcopy(value) for key, value in arguments.items()}


def _route_fields(route: Mapping[str, Any]) -> tuple[str, str, str, str]:
    unknown = sorted(set(route) - {"source", "output", "target", "input"})
    if unknown:
        raise ValueError("connection has unsupported fields: " + ", ".join(map(str, unknown)))
    source = route.get("source")
    target = route.get("target")
    source_port = route.get("output")
    target_port = route.get("input")
    if not (
        isinstance(source, (str, int))
        and isinstance(target, (str, int))
        and isinstance(source_port, str)
        and isinstance(target_port, str)
    ):
        raise ValueError("connections require exact source/target aliases and symbolic port names")
    return str(source), source_port, str(target), target_port


def _route_matches_ids(route: Mapping[str, Any], edge: Mapping[str, Any], alias_ids: Mapping[str, str]) -> bool:
    source, source_port, target, target_port = _route_fields(route)
    source_id = alias_ids.get(source, source)
    target_id = alias_ids.get(target, target)
    return (
        str(source_id) == str(edge["source_module"])
        and source_port == edge["source_port"]
        and str(target_id) == str(edge["target_module"])
        and target_port == edge["target_port"]
    )


def _planned_cycles(graph: Mapping[str, Any], routes: list[dict[str, Any]], alias_ids: Mapping[str, str | None]) -> list[list[str]]:
    ids: set[str] = {_module_id(module) for module in _modules(graph)}
    edges = _edges(graph)
    aliases: dict[str, str] = {}
    for alias, identifier in alias_ids.items():
        aliases[alias] = str(identifier) if identifier is not None else f"alias:{alias}"
        ids.add(aliases[alias])
    for route in routes:
        source = str(route["source_alias"])
        source_id = aliases.get(source, source)
        source_port = str(route["source_port"])
        target = str(route["target_alias"])
        target_id = aliases.get(target, target)
        target_port = str(route["target_port"])
        edges.append(
            {
                "source_module": source_id,
                "source_port": source_port,
                "target_module": target_id,
                "target_port": target_port,
            }
        )
    return _cycles(ids, edges)


def _stable_map(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, str]:
    """Map old IDs to current IDs without assuming indexes survive insertion."""
    before_modules = _module_map(before)
    after_modules = _module_map(after)
    by_identity: dict[tuple[Any, ...], list[str]] = {}
    for identifier, module in after_modules.items():
        by_identity.setdefault(_module_identity(module), []).append(identifier)
    result: dict[str, str] = {}
    used: set[str] = set()
    for old_id, old_module in before_modules.items():
        same_id = after_modules.get(old_id)
        if same_id is not None and _module_identity(same_id) == _module_identity(old_module):
            result[old_id] = old_id
            used.add(old_id)
            continue
        candidates = [
            identifier
            for identifier in by_identity.get(_module_identity(old_module), [])
            if identifier not in used
        ]
        if len(candidates) != 1:
            raise _PatchError(
                f"module identity for prior instance {old_id!r} is "
                + ("missing" if not candidates else "ambiguous")
            )
        result[old_id] = candidates[0]
        used.add(candidates[0])
    return result


def _mapped_edges(graph: Mapping[str, Any], mapping: Mapping[str, str] | None = None) -> set[tuple[str, str, str, str]]:
    result: set[tuple[str, str, str, str]] = set()
    for edge in _edges(graph):
        source = mapping.get(str(edge["source_module"]), str(edge["source_module"])) if mapping else str(edge["source_module"])
        target = mapping.get(str(edge["target_module"]), str(edge["target_module"])) if mapping else str(edge["target_module"])
        result.add((source, str(edge["source_port"]), target, str(edge["target_port"])))
    return result


def _assert_observable_unchanged(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, str]:
    mapping = _stable_map(before, after)
    if len(_modules(before)) != len(_modules(after)):
        raise _PatchError("unexpected module inventory change")
    before_edges = _mapped_edges(before, mapping)
    after_edges = _mapped_edges(after)
    if before_edges != after_edges:
        raise _PatchError("unexpected routing change")
    before_modules = _module_map(before)
    after_modules = _module_map(after)
    for old_id, current_id in mapping.items():
        before_parameters = {
            str(parameter.get("id", parameter.get("parameter_id", ""))): _parameter_value(parameter)
            for parameter in before_modules[old_id].get("parameters", [])
            if isinstance(parameter, Mapping)
        }
        after_parameters = {
            str(parameter.get("id", parameter.get("parameter_id", ""))): _parameter_value(parameter)
            for parameter in after_modules[current_id].get("parameters", [])
            if isinstance(parameter, Mapping)
        }
        if before_parameters != after_parameters:
            raise _PatchError("unexpected parameter change")
    return mapping


def _assert_preserved_routes(before: Mapping[str, Any], current: Mapping[str, Any]) -> None:
    mapping = _stable_map(before, current)
    expected = _mapped_edges(before, mapping)
    actual = _mapped_edges(current)
    missing = expected - actual
    if missing:
        raise _PatchError(f"protected route disappeared: {sorted(missing)!r}")


def _parameter_specs_by_alias(nodes: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = {}
    for node in nodes:
        result[str(node["alias"])] = _normalize_parameter_specs(node)
    return result


# ---------------------------------------------------------------------------
# Manager


class GridPatchManager:
    """Own bounded, guarded, process-local Grid patch sessions."""

    def __init__(self) -> None:
        self._sessions: dict[str, _PatchSession] = {}
        self._lock = RLock()

    def _purge(self) -> None:
        now = time.monotonic()
        expired = [
            key
            for key, session in self._sessions.items()
            if now - session.touched_at > _SESSION_TTL_SECONDS
        ]
        for key in expired:
            del self._sessions[key]
        if len(self._sessions) > _MAX_SESSIONS:
            oldest = sorted(self._sessions.values(), key=lambda session: session.touched_at)
            for session in oldest[: len(self._sessions) - _MAX_SESSIONS]:
                self._sessions.pop(session.session_id, None)

    def _get(self, session_id: Any) -> _PatchSession:
        if not isinstance(session_id, str) or not session_id:
            raise ValueError("session_id must be a non-empty string")
        self._purge()
        session = self._sessions.get(session_id)
        if session is None:
            raise ValueError(f"unknown Grid patch session: {session_id}")
        session.touched_at = time.monotonic()
        return session

    @staticmethod
    def _bindings_payload(session: _PatchSession) -> dict[str, str | None]:
        return dict(session.binding_ids)

    def _payload(
        self,
        session: _PatchSession,
        graph: Mapping[str, Any] | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        current = graph or session.graph
        next_action = self._next_action(session)
        payload: dict[str, Any] = {
            "ok": session.failure is None,
            "session_id": session.session_id,
            "status": session.status,
            "revision": session.revision,
            "graph_id": session.graph_id,
            "graph_revision": current.get("revision", session.graph_revision),
            "bindings": self._bindings_payload(session),
            "next_action": self._action_payload(next_action) if next_action else None,
            "completed": copy.deepcopy(session.completed),
            "remaining_steps": sum(1 for action in session.actions if not action.get("done")),
            "failure": copy.deepcopy(session.failure),
            "recovery": (
                "Stop this session, re-read the selected Grid, and start a new reviewed patch; "
                "do not replay an ambiguous operation."
                if session.status == "frozen"
                else None
            ),
            "verification_scope": [
                "guarded graph revision",
                "single-operation read-back",
                "protected existing routes",
                "absence of unexpected module, route, or parameter changes",
            ],
        }
        if session.restore_preview is not None:
            payload["restore_preview"] = copy.deepcopy(session.restore_preview)
        payload.update(extra)
        return payload

    @staticmethod
    def _action_payload(action: Mapping[str, Any] | None) -> dict[str, Any] | None:
        if action is None:
            return None
        result: dict[str, Any] = {}
        for key in (
            "index",
            "kind",
            "alias",
            "package_id",
            "x",
            "y",
            "parameter_id",
            "value",
            "source_alias",
            "source_port",
            "target_alias",
            "target_port",
        ):
            if key in action:
                result[key] = copy.deepcopy(action[key])
        result["mutates"] = action.get("kind") in {"insert", "parameter", "connect"}
        return result

    @staticmethod
    def _next_action(session: _PatchSession) -> dict[str, Any] | None:
        return next((action for action in session.actions if not action.get("done")), None)

    def _freeze(
        self,
        session: _PatchSession,
        message: str,
        graph: Mapping[str, Any] | None = None,
        code: str = "frozen",
    ) -> dict[str, Any]:
        session.status = "frozen"
        session.failure = {"code": code, "message": message}
        if graph is not None:
            session.graph = copy.deepcopy(dict(graph))
            session.graph_revision = str(graph.get("revision", session.graph_revision))
        return self._payload(session, graph)

    def analyze(self, controller: Any) -> dict[str, Any]:
        with self._lock:
            return _analysis(controller)

    def start(self, controller: Any, arguments: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            recipe = _recipe_from_arguments(arguments)
            _reject_display_value(recipe)
            _validate_control_declarations(recipe.get("controls"))
            nodes_raw = recipe.get("nodes")
            if not isinstance(nodes_raw, list):
                raise ValueError("grid_patch_start requires recipe.nodes as an array")
            if not nodes_raw:
                raise ValueError("grid_patch_start requires at least one recipe node")
            if len(nodes_raw) > _MAX_NODES:
                raise ValueError(f"grid_patch_start supports at most {_MAX_NODES} nodes")
            graph = _read_graph(controller)
            graph_id = graph.get("graph_id")
            graph_revision = str(graph["revision"])
            module_map = _module_map(graph)
            occupied_coordinates: dict[tuple[int, int], str] = {}
            for occupied_module in module_map.values():
                x = _coordinate(occupied_module, "x")
                y = _coordinate(occupied_module, "y")
                if x is not None and y is not None:
                    occupied_coordinates[(x, y)] = _module_id(occupied_module)

            nodes: list[dict[str, Any]] = []
            alias_to_id: dict[str, str | None] = {}
            alias_identities: dict[str, tuple[Any, ...] | None] = {}
            new_coordinates: set[tuple[int, int]] = set()
            for raw_node in nodes_raw:
                if not isinstance(raw_node, Mapping):
                    raise ValueError("recipe nodes must contain objects")
                unknown = sorted(
                    set(raw_node)
                    - {"alias", "package_id", "coordinates", "existing_instance_id", "parameters"}
                )
                if unknown:
                    raise ValueError(
                        "recipe node has unsupported fields: " + ", ".join(map(str, unknown))
                    )
                node = {str(key): copy.deepcopy(value) for key, value in raw_node.items()}
                alias = node.get("alias")
                if not isinstance(alias, str) or not alias.strip():
                    raise ValueError("every recipe node requires a non-empty alias")
                alias = alias.strip()
                node["alias"] = alias
                if alias in alias_to_id:
                    raise ValueError(f"recipe alias {alias!r} is declared more than once")
                instance = node.get("existing_instance_id")
                package_id = node.get("package_id")
                if package_id is not None and (not isinstance(package_id, str) or not package_id):
                    raise ValueError(f"node {alias!r} package_id must be a non-empty string")
                x, y = _normalize_coordinates(node)
                if instance is not None:
                    if not isinstance(instance, (str, int)) or isinstance(instance, bool):
                        raise ValueError(f"node {alias!r} existing_instance_id must be a string or integer")
                    identifier = str(instance)
                    module = module_map.get(identifier)
                    if module is None:
                        raise ValueError(f"node {alias!r} references unknown instance_id {identifier!r}")
                    if identifier in (bound for bound in alias_to_id.values() if bound is not None):
                        raise ValueError(
                            f"node {alias!r} conflicts with another alias bound to instance_id {identifier!r}"
                        )
                    if package_id is not None and _module_package(module) != package_id:
                        raise ValueError(f"node {alias!r} package_id does not match live instance {identifier!r}")
                    live_x = _coordinate(module, "x")
                    live_y = _coordinate(module, "y")
                    if x is not None and (x, y) != (live_x, live_y):
                        raise ValueError(f"node {alias!r} coordinates do not match live instance {identifier!r}")
                    alias_to_id[alias] = identifier
                    alias_identities[alias] = _module_identity(module)
                    for spec in _normalize_parameter_specs(node):
                        parameter_id = str(spec["parameter_id"])
                        if "value" in spec:
                            _validate_native_value(
                                _module_parameter(module, parameter_id),
                                spec["value"],
                                f"node {alias!r} parameter {parameter_id!r}",
                            )
                else:
                    if not isinstance(package_id, str) or not package_id:
                        raise ValueError(f"new node {alias!r} requires package_id")
                    if x is None or y is None:
                        raise ValueError(f"new node {alias!r} requires explicit x and y coordinates")
                    if (x, y) in occupied_coordinates or (x, y) in new_coordinates:
                        raise ValueError(f"node {alias!r} collides at coordinates {(x, y)!r}")
                    _resolve_catalog_module(controller, package_id, None)
                    new_coordinates.add((x, y))
                    alias_to_id[alias] = None
                    alias_identities[alias] = None
                _normalize_parameter_specs(node)
                nodes.append(node)

            routes_raw = recipe.get("connections", [])
            if routes_raw is None:
                routes_raw = []
            if not isinstance(routes_raw, list):
                raise ValueError("recipe connections must be an array")
            routes: list[dict[str, Any]] = []
            route_keys: set[tuple[str, str, str, str]] = set()
            for raw_route in routes_raw:
                if not isinstance(raw_route, Mapping):
                    raise ValueError("recipe connections must contain objects")
                source_alias, source_port, target_alias, target_port = _route_fields(raw_route)
                if source_alias not in alias_to_id or target_alias not in alias_to_id:
                    raise ValueError("every connection endpoint must reference a declared alias")
                route = {
                    "source_alias": source_alias,
                    "source_port": source_port,
                    "target_alias": target_alias,
                    "target_port": target_port,
                }
                key = (source_alias, source_port, target_alias, target_port)
                if key in route_keys:
                    raise ValueError(f"connection {key!r} is declared more than once")
                route_keys.add(key)
                source_id = alias_to_id[source_alias]
                target_id = alias_to_id[target_alias]
                if source_id is not None and target_id is not None:
                    source_module = module_map[source_id]
                    target_module = module_map[target_id]
                    _find_port(source_module, "outputs", source_port)
                    target_port_record = _find_port(target_module, "inputs", target_port)
                    existing = _connection_from_input(target_module, target_port_record)
                    if existing is not None and _edge_key(existing) != (
                        source_id,
                        source_port,
                        target_id,
                        target_port,
                    ):
                        raise ValueError(
                            f"target {target_alias!r}:{target_port!r} is already connected; "
                            "replacement is not an additive patch"
                        )
                routes.append(route)

            protected_routes = recipe.get("protected_routes", [])
            if protected_routes is None:
                protected_routes = []
            if not isinstance(protected_routes, list):
                raise ValueError("protected_routes must be an array")
            for route in protected_routes:
                if not isinstance(route, Mapping):
                    raise ValueError("protected_routes must contain objects")
                if not any(
                    _route_matches_ids(route, edge, {key: value for key, value in alias_to_id.items() if value is not None})
                    for edge in _edges(graph)
                ):
                    raise ValueError("protected_routes must identify an exact existing route")

            review = recipe.get("feedback_review", False)
            if not isinstance(review, (bool, str)):
                raise ValueError("feedback_review must be a boolean or review note string")
            musical_intent = recipe.get("musical_intent")
            if musical_intent is not None and not isinstance(musical_intent, str):
                raise ValueError("musical_intent must be a string")
            baseline_cycles = _cycles(module_map.keys(), _edges(graph))
            planned_cycles = _planned_cycles(graph, routes, alias_to_id)
            if (baseline_cycles or planned_cycles) and not (
                review is True or (isinstance(review, str) and review.strip())
            ):
                raise ValueError(
                    "recipe introduces or retains feedback; provide explicit feedback_review acknowledgement"
                )

            parameter_specs = _parameter_specs_by_alias(nodes)
            actions: list[dict[str, Any]] = []
            action_index = 0
            for node in nodes:
                alias = str(node["alias"])
                if alias_to_id[alias] is None:
                    x, y = _normalize_coordinates(node)
                    actions.append(
                        {
                            "index": action_index,
                            "kind": "insert",
                            "alias": alias,
                            "package_id": str(node["package_id"]),
                            "x": x,
                            "y": y,
                            "done": False,
                        }
                    )
                    action_index += 1
            original_parameters: dict[tuple[tuple[Any, ...], str], Any] = {}
            for node in nodes:
                alias = str(node["alias"])
                for spec in parameter_specs[alias]:
                    parameter_id = str(spec["parameter_id"])
                    action = {
                        "index": action_index,
                        "kind": "parameter",
                        "alias": alias,
                        "parameter_id": parameter_id,
                        "value": copy.deepcopy(spec["value"]),
                        "done": False,
                    }
                    identity = alias_identities.get(alias)
                    if identity is not None:
                        baseline_key = (identity, parameter_id)
                        if baseline_key not in original_parameters:
                            module = module_map[str(alias_to_id[alias])]
                            original_parameters[baseline_key] = copy.deepcopy(
                                _parameter_value(_module_parameter(module, parameter_id))
                            )
                    actions.append(action)
                    action_index += 1
            for route in routes:
                actions.append(
                    {
                        "index": action_index,
                        "kind": "connect",
                        **route,
                        "done": False,
                    }
                )
                action_index += 1
            if len(actions) > _MAX_OPERATIONS:
                raise ValueError(f"grid_patch_start supports at most {_MAX_OPERATIONS} operations")

            session = _PatchSession(
                session_id=f"patch-{secrets.token_urlsafe(8)}",
                graph_id=graph_id,
                graph_revision=graph_revision,
                before_graph=copy.deepcopy(graph),
                graph=copy.deepcopy(graph),
                recipe=recipe,
                actions=actions,
                binding_ids=dict(alias_to_id),
                binding_identities=dict(alias_identities),
                original_parameters=original_parameters,
                controls=copy.deepcopy(recipe.get("controls", {})),
                feedback_review=copy.deepcopy(review),
                musical_intent=copy.deepcopy(musical_intent),
            )
            if not actions:
                session.status = "completed"
            self._sessions[session.session_id] = session
            self._purge()
            payload = self._payload(
                session,
                graph,
                preview={
                    "mutates": False,
                    "operation_count": len(actions),
                    "protected_route_count": len(protected_routes),
                    "feedback_reviewed": bool(review),
                    "musical_intent": copy.deepcopy(session.musical_intent),
                },
                analysis=_analysis_from_graph(graph),
            )
            return payload

    def status(self, controller: Any, session_id: str) -> dict[str, Any]:
        with self._lock:
            session = self._get(session_id)
            if session.status == "frozen":
                return self._payload(session)
            try:
                graph = _read_graph(controller)
                self._assert_session_current(session, graph)
                self._refresh_bindings(session, graph)
                _assert_preserved_routes(session.before_graph, graph)
                if not _observable_equal(session.graph, graph):
                    raise _PatchError("graph changed outside this patch session")
            except (ValueError, _PatchError) as error:
                return self._freeze(session, str(error), locals().get("graph"))
            session.graph = copy.deepcopy(graph)
            session.graph_revision = str(graph["revision"])
            if not self._next_action(session) and session.status != "frozen":
                session.status = "completed"
            return self._payload(session, graph)

    def step(
        self,
        controller: Any,
        session_id: str,
        revision: Any,
        arguments: Mapping[str, Any],
    ) -> dict[str, Any]:
        with self._lock:
            session = self._get(session_id)
            if not _is_authorized(arguments):
                raise ValueError("confirm must be true or cooperative must be true to apply a Grid patch step")
            if session.status == "frozen":
                raise ValueError("Grid patch session is frozen; do not replay it")
            if not isinstance(revision, int) or isinstance(revision, bool):
                raise ValueError("revision must be the integer patch session revision")
            if revision != session.revision:
                raise ValueError(
                    f"stale patch revision {revision}; current revision is {session.revision}"
                )
            if session.status == "completed":
                return self._payload(session)
            try:
                graph = _read_graph(controller)
                self._assert_session_current(session, graph)
                self._refresh_bindings(session, graph)
                _assert_preserved_routes(session.before_graph, graph)
                if not _observable_equal(session.graph, graph):
                    raise _PatchError("graph changed outside this patch session")
            except (ValueError, _PatchError) as error:
                return self._freeze(session, str(error), locals().get("graph"), "stale_state")
            action = self._next_action(session)
            if action is None:
                session.status = "completed"
                return self._payload(session, graph)

            kind = str(action["kind"])
            try:
                if kind == "insert":
                    result = self._step_insert(controller, session, graph, action)
                elif kind == "parameter":
                    result = self._step_parameter(controller, session, graph, action)
                elif kind == "connect":
                    result = self._step_connect(controller, session, graph, action)
                else:
                    raise _PatchError(f"unsupported patch action kind {kind!r}")
            except Exception as error:
                # A controller exception may be ambiguous.  Never retry it or
                # hide it behind a successful-looking preview.
                return self._freeze(session, str(error), locals().get("graph"), "operation_failed")

            after, detail, mutated = result
            action["done"] = True
            session.completed.append(
                {
                    "index": action["index"],
                    "kind": kind,
                    "mutated": mutated,
                    "verified": True,
                    "detail": detail,
                }
            )
            session.graph = copy.deepcopy(after)
            session.graph_revision = str(after["revision"])
            self._refresh_bindings(session, after)
            session.revision += 1
            if not self._next_action(session):
                session.status = "completed"
            return self._payload(session, after, step=copy.deepcopy(detail))

    def _assert_session_current(self, session: _PatchSession, graph: Mapping[str, Any]) -> None:
        if session.graph_id is not None and graph.get("graph_id") != session.graph_id:
            raise _PatchError("selected Grid graph identity changed during patch session")
        if str(graph.get("revision")) != session.graph_revision:
            raise _PatchError(
                f"stale graph revision {graph.get('revision')!r}; expected {session.graph_revision!r}"
            )

    @staticmethod
    def _refresh_bindings(session: _PatchSession, graph: Mapping[str, Any]) -> None:
        current_modules = _module_map(graph)
        for alias, identity in session.binding_identities.items():
            if identity is None:
                continue
            current_id = session.binding_ids.get(alias)
            if current_id is not None:
                module = current_modules.get(str(current_id))
                if module is not None and _module_identity(module) == identity:
                    continue
            candidates = [
                identifier
                for identifier, module in current_modules.items()
                if _module_identity(module) == identity
            ]
            if len(candidates) != 1:
                raise _PatchError(
                    f"binding for alias {alias!r} is "
                    + ("missing" if not candidates else "ambiguous")
                )
            session.binding_ids[alias] = candidates[0]

    @staticmethod
    def _step_insert(
        controller: Any,
        session: _PatchSession,
        graph: Mapping[str, Any],
        action: Mapping[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any], bool]:
        package_id = str(action["package_id"])
        x = int(action["x"])
        y = int(action["y"])
        result = controller.grid_insert_module(package_id, x, y, str(graph["revision"]))
        if result is not None and not isinstance(result, Mapping):
            raise _PatchError("Grid insertion returned a non-object result")
        after = _read_graph(controller)
        mapping = _stable_map(graph, after)
        if len(_modules(after)) != len(_modules(graph)) + 1:
            raise _PatchError("insertion did not add exactly one module")
        mapped_after_ids = set(mapping.values())
        candidates = [
            module
            for module in _modules(after)
            if _module_id(module) not in mapped_after_ids
            and _module_package(module) == package_id
            and _coordinate(module, "x") == x
            and _coordinate(module, "y") == y
        ]
        if isinstance(result, Mapping):
            returned = result.get("module")
            returned_id = result.get("instance_id")
            if isinstance(returned, Mapping):
                returned_id = returned.get("instance_id", returned.get("native_id"))
            state = result.get("state")
            if isinstance(state, Mapping):
                state_items = state.get("items", state.get("modules"))
                if isinstance(state_items, list):
                    matching_state = [
                        item
                        for item in state_items
                        if isinstance(item, Mapping)
                        and item.get("package_id") == package_id
                        and item.get("x") == x
                        and item.get("y") == y
                    ]
                    if len(matching_state) == 1:
                        state_id = matching_state[0].get("instance_id", matching_state[0].get("native_id"))
                        if isinstance(state_id, (str, int)):
                            returned_id = state_id
            if isinstance(returned_id, (str, int)):
                returned_key = str(returned_id)
                by_id = [
                    module
                    for module in candidates
                    if _module_id(module) == returned_key or str(module["native_id"]) == returned_key
                ]
                if len(by_id) != 1:
                    raise _PatchError("native insertion response did not identify the inserted module")
                candidates = by_id
        if len(candidates) != 1:
            raise _PatchError("inserted module identity is missing or ambiguous")
        added = candidates[0]
        # Existing modules, routes, coordinates and parameters must remain
        # untouched.  The only allowed delta is the inserted module itself.
        _assert_preserved_routes(graph, after)
        before_modules = _module_map(graph)
        after_modules = _module_map(after)
        for old_id, current_id in mapping.items():
            before_module = before_modules[old_id]
            after_module = after_modules[current_id]
            if _module_identity(before_module) != _module_identity(after_module):
                raise _PatchError("insertion changed an existing module")
            if _module_structure(before_module) != _module_structure(after_module):
                raise _PatchError("insertion changed existing module metadata")
            if not _parameters_equal(before_module, after_module):
                raise _PatchError("insertion changed an existing module parameter")
        alias = str(action["alias"])
        session.binding_ids[alias] = _module_id(added)
        session.binding_identities[alias] = _module_identity(added)
        detail = {
            "operation": "insert",
            "alias": alias,
            "package_id": package_id,
            "module": copy.deepcopy(added),
            "graph_revision": after["revision"],
        }
        return after, detail, True

    @staticmethod
    def _step_parameter(
        controller: Any,
        session: _PatchSession,
        graph: Mapping[str, Any],
        action: Mapping[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any], bool]:
        alias = str(action["alias"])
        module_id = session.binding_ids.get(alias)
        if module_id is None:
            raise _PatchError(f"parameter alias {alias!r} is not bound to an inserted module")
        module = _module_map(graph).get(str(module_id))
        if module is None:
            raise _PatchError(f"parameter alias {alias!r} binding is missing")
        parameter_id = str(action["parameter_id"])
        parameter = _module_parameter(module, parameter_id)
        value = _validate_native_value(parameter, action.get("value"), f"parameter {parameter_id!r}")
        before_value = _parameter_value(parameter)
        if _values_equal(before_value, value):
            detail = {
                "operation": "parameter",
                "alias": alias,
                "module_id": str(module_id),
                "parameter_id": parameter_id,
                "before": copy.deepcopy(before_value),
                "after": copy.deepcopy(before_value),
                "mutated": False,
                "graph_revision": graph["revision"],
            }
            return copy.deepcopy(dict(graph)), detail, False
        controller.grid_set_module_parameter(str(module_id), parameter_id, value, str(graph["revision"]))
        after = _read_graph(controller)
        _assert_observable_unchanged_except_parameter(graph, after, str(module_id), parameter_id, value)
        mapping = _stable_map(graph, after)
        after_module_id = mapping.get(str(module_id), str(module_id))
        after_module = _module_map(after).get(after_module_id)
        if after_module is None:
            raise _PatchError("parameter target disappeared after mutation")
        after_value = _parameter_value(_module_parameter(after_module, parameter_id))
        detail = {
            "operation": "parameter",
            "alias": alias,
            "module_id": after_module_id,
            "parameter_id": parameter_id,
            "before": copy.deepcopy(before_value),
            "after": copy.deepcopy(after_value),
            "graph_revision": after["revision"],
        }
        return after, detail, True

    @staticmethod
    def _step_connect(
        controller: Any,
        session: _PatchSession,
        graph: Mapping[str, Any],
        action: Mapping[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any], bool]:
        source_alias = str(action["source_alias"])
        target_alias = str(action["target_alias"])
        source_id = session.binding_ids.get(source_alias)
        target_id = session.binding_ids.get(target_alias)
        if source_id is None or target_id is None:
            raise _PatchError("connection endpoints must be bound before cabling")
        modules = _module_map(graph)
        source_module = modules.get(str(source_id))
        target_module = modules.get(str(target_id))
        if source_module is None or target_module is None:
            raise _PatchError("connection endpoint binding is missing")
        source_port_name = str(action["source_port"])
        target_port_name = str(action["target_port"])
        source_port = _find_port(source_module, "outputs", source_port_name)
        target_port = _find_port(target_module, "inputs", target_port_name)
        source_index = _port_index(source_port)
        target_index = _port_index(target_port)
        expected = (str(source_id), source_port_name, str(target_id), target_port_name)
        existing_edges = {_edge_key(edge) for edge in _edges(graph)}
        if expected in existing_edges:
            detail = {
                "operation": "connect",
                "source_module": str(source_id),
                "source_port": source_port_name,
                "target_module": str(target_id),
                "target_port": target_port_name,
                "source_port_index": source_index,
                "target_port_index": target_index,
                "mutated": False,
                "graph_revision": graph["revision"],
            }
            return copy.deepcopy(dict(graph)), detail, False
        target_existing = [
            edge
            for edge in _edges(graph)
            if str(edge["target_module"]) == str(target_id)
            and str(edge["target_port"]) == target_port_name
        ]
        if target_existing:
            raise _PatchError("target input is already connected to a different source")
        controller.grid_connect_modules(
            str(source_id),
            source_index,
            str(target_id),
            target_index,
            str(graph["revision"]),
        )
        after = _read_graph(controller)
        _assert_observable_unchanged_except_connection(graph, after, expected)
        actual = _edge_by_expected(after, expected)
        if actual is None:
            # IDs can be reindexed after a native operation.  Resolve aliases
            # by their insertion-stable identities and check again.
            mapping = _stable_map(graph, after)
            remapped = (
                mapping.get(str(source_id), str(source_id)),
                source_port_name,
                mapping.get(str(target_id), str(target_id)),
                target_port_name,
            )
            actual = _edge_by_expected(after, remapped)
        if actual is None:
            raise _PatchError("connection operation did not read back the requested exact route")
        detail = {
            "operation": "connect",
            "source_module": str(actual["source_module"]),
            "source_port": source_port_name,
            "target_module": str(actual["target_module"]),
            "target_port": target_port_name,
            "source_port_index": source_index,
            "target_port_index": target_index,
            "graph_revision": after["revision"],
        }
        return after, detail, True

    def control(
        self,
        controller: Any,
        session_id: str,
        revision: Any,
        arguments: Mapping[str, Any],
    ) -> dict[str, Any]:
        with self._lock:
            session = self._get(session_id)
            if session.status == "frozen":
                raise ValueError("Grid patch session is frozen; do not replay it")
            if not isinstance(revision, int) or isinstance(revision, bool):
                raise ValueError("revision must be the integer patch session revision")
            if revision != session.revision:
                raise ValueError(
                    f"stale patch revision {revision}; current revision is {session.revision}"
                )
            if session.status != "completed":
                raise ValueError(
                    "grid_patch_control is available only after a parameter-only workflow completes"
                )
            if any(action.get("kind") != "parameter" for action in session.actions):
                raise ValueError(
                    "grid_patch_control is unavailable for topology-bearing sessions; "
                    "start a parameter-only workflow"
                )
            try:
                graph = _read_graph(controller)
                self._assert_session_current(session, graph)
                self._refresh_bindings(session, graph)
                _assert_preserved_routes(session.before_graph, graph)
                if not _observable_equal(session.graph, graph):
                    raise _PatchError("graph changed outside this patch session")
            except (ValueError, _PatchError) as error:
                return self._freeze(session, str(error), locals().get("graph"), "stale_state")

            control_name = arguments.get("control")
            if not isinstance(control_name, str) or not control_name:
                raise ValueError("grid_patch_control requires an exact control name")
            declaration = _find_control(session.controls, control_name)
            if declaration is None:
                raise ValueError(f"control {control_name!r} is not declared by the patch recipe")
            _reject_display_value(declaration, f"control {control_name}")
            value = arguments.get("value", _MISSING)
            if value is _MISSING:
                raise ValueError("grid_patch_control requires a bounded value")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                raise ValueError("control value must be a finite number")
            minimum = declaration.get("minimum")
            maximum = declaration.get("maximum")
            if not isinstance(minimum, (int, float)) or not isinstance(maximum, (int, float)):
                raise ValueError(f"control {control_name!r} has no live bounded minimum/maximum")
            if float(value) < float(minimum) or float(value) > float(maximum):
                raise ValueError(f"control {control_name!r} is outside its declared bounds")
            destinations = declaration.get("destinations")
            if not isinstance(destinations, list) or not destinations:
                raise ValueError(f"control {control_name!r} has no exact parameter destinations")

            changes: list[dict[str, Any]] = []
            staged: list[dict[str, Any]] = []
            baseline_additions: dict[tuple[tuple[Any, ...], str], Any] = {}
            seen_targets: set[tuple[tuple[Any, ...], str]] = set()
            for destination in destinations:
                if not isinstance(destination, Mapping):
                    raise ValueError(f"control {control_name!r} destination must be an object")
                alias = destination.get("alias")
                parameter_id = destination.get("parameter_id")
                if not isinstance(alias, str) or not isinstance(parameter_id, str):
                    raise ValueError(f"control {control_name!r} destination requires alias and parameter_id")
                module_id = session.binding_ids.get(alias)
                identity = session.binding_identities.get(alias)
                if module_id is None or identity is None:
                    raise ValueError(f"control {control_name!r} destination alias {alias!r} is unbound")
                target_key = (identity, parameter_id)
                if target_key in seen_targets:
                    raise ValueError(
                        f"control {control_name!r} declares destination {alias!r}:{parameter_id!r} more than once"
                    )
                seen_targets.add(target_key)
                module = _module_map(graph).get(str(module_id))
                if module is None:
                    raise ValueError(f"control {control_name!r} destination module is missing")
                parameter = _module_parameter(module, parameter_id)
                scale = destination.get("scale", declaration.get("scale", 1.0))
                offset = destination.get("offset", declaration.get("offset", 0.0))
                if (
                    isinstance(scale, bool)
                    or not isinstance(scale, (int, float))
                    or not math.isfinite(float(scale))
                    or isinstance(offset, bool)
                    or not isinstance(offset, (int, float))
                    or not math.isfinite(float(offset))
                ):
                    raise ValueError(f"control {control_name!r} has invalid scale/offset")
                native_value = float(value) * float(scale) + float(offset)
                if isinstance(parameter.get("type"), str) and parameter["type"].lower() in {
                    "int",
                    "integer",
                    "enum",
                    "enumeration",
                }:
                    if not native_value.is_integer():
                        raise ValueError(f"control {control_name!r} produces a non-integral native value")
                    native_value = int(native_value)
                native_value = _validate_native_value(parameter, native_value, f"control {control_name!r}")
                before = _parameter_value(parameter)
                if target_key not in session.original_parameters and target_key not in baseline_additions:
                    baseline_additions[target_key] = copy.deepcopy(before)
                if _values_equal(before, native_value):
                    continue
                changes.append(
                    {
                        "alias": alias,
                        "module_id": str(module_id),
                        "parameter_id": parameter_id,
                        "before": copy.deepcopy(before),
                        "after": copy.deepcopy(native_value),
                        "delta": _numeric_delta(before, native_value),
                    }
                )
                staged.append(
                    {
                        "kind": "parameter",
                        "alias": alias,
                        "parameter_id": parameter_id,
                        "value": copy.deepcopy(native_value),
                        "done": False,
                        "control": control_name,
                    }
                )

            if len(session.actions) + len(staged) > _MAX_OPERATIONS:
                raise ValueError(f"Grid patch session exceeds the {_MAX_OPERATIONS}-operation limit")
            next_index = max((int(action["index"]) for action in session.actions), default=-1) + 1
            for offset, action in enumerate(staged):
                action["index"] = next_index + offset
            session.actions.extend(staged)
            session.original_parameters.update(baseline_additions)
            if staged:
                session.status = "preview"
            session.revision += 1
            preview = {
                "mutates": False,
                "control": control_name,
                "value": value,
                "changes": changes,
                "change_count": len(changes),
                "staged_action_count": len(staged),
            }
            return self._payload(session, graph, control_preview=preview)

    def restore(
        self,
        controller: Any,
        session_id: str,
        revision: Any,
        arguments: Mapping[str, Any],
    ) -> dict[str, Any]:
        with self._lock:
            session = self._get(session_id)
            if session.status == "frozen":
                raise ValueError("Grid patch session is frozen; do not replay it")
            if not isinstance(revision, int) or isinstance(revision, bool):
                raise ValueError("revision must be the integer patch session revision")
            if revision != session.revision:
                raise ValueError(
                    f"stale patch revision {revision}; current revision is {session.revision}"
                )
            if session.status != "completed" or any(
                action.get("kind") != "parameter" for action in session.actions
            ):
                raise ValueError("grid_patch_restore is available only after a parameter-only workflow completes")
            try:
                graph = _read_graph(controller)
                self._assert_session_current(session, graph)
                self._refresh_bindings(session, graph)
                _assert_preserved_routes(session.before_graph, graph)
                if not _observable_equal(session.graph, graph):
                    raise _PatchError("graph changed outside this patch session")
            except (ValueError, _PatchError) as error:
                return self._freeze(session, str(error), locals().get("graph"), "stale_state")

            changes: list[dict[str, Any]] = []
            seen_targets: set[tuple[tuple[Any, ...], str]] = set()
            for action in session.actions:
                alias = str(action["alias"])
                identity = session.binding_identities.get(alias)
                if identity is None:
                    raise ValueError(f"restore binding identity for alias {alias!r} is missing")
                target_key = (identity, str(action["parameter_id"]))
                if target_key in seen_targets:
                    continue
                seen_targets.add(target_key)
                index = int(action["index"])
                module_id = session.binding_ids.get(alias)
                if module_id is None:
                    raise ValueError(f"restore binding for alias {alias!r} is missing")
                module = _module_map(graph).get(str(module_id))
                if module is None:
                    raise ValueError(f"restore module for alias {alias!r} is missing")
                parameter_id = str(action["parameter_id"])
                parameter = _module_parameter(module, parameter_id)
                before = _parameter_value(parameter)
                original = session.original_parameters.get(target_key, _MISSING)
                if original is _MISSING:
                    raise ValueError(f"original value for parameter action {index} was not captured")
                if not _values_equal(before, original):
                    changes.append(
                        {
                            "action_index": index,
                            "alias": alias,
                            "module_id": str(module_id),
                            "parameter_id": parameter_id,
                            "before": copy.deepcopy(before),
                            "after": copy.deepcopy(original),
                        }
                    )
            preview = {
                "mutates": False,
                "changes": changes,
                "change_count": len(changes),
                "scope": "original values for this parameter-only patch",
            }
            session.restore_preview = preview
            if not _is_authorized(arguments) or not changes:
                return self._payload(session, graph, restore=preview)

            try:
                change = changes[0]
                module_id = str(change["module_id"])
                parameter_id = str(change["parameter_id"])
                value = change["after"]
                controller.grid_set_module_parameter(module_id, parameter_id, value, str(graph["revision"]))
                after = _read_graph(controller)
                _assert_observable_unchanged_except_parameter(graph, after, module_id, parameter_id, value)
            except Exception as error:
                return self._freeze(
                    session,
                    str(error),
                    locals().get("after", graph),
                    "operation_failed",
                )
            mapping = _stable_map(graph, after)
            actual_module_id = mapping.get(module_id, module_id)
            actual_module = _module_map(after).get(actual_module_id)
            if actual_module is None:
                return self._freeze(session, "restore target disappeared", after, "verification_failed")
            actual = _parameter_value(_module_parameter(actual_module, parameter_id))
            if not _values_equal(actual, value):
                return self._freeze(session, "restore value did not read back", after, "verification_failed")
            session.graph = copy.deepcopy(after)
            session.graph_revision = str(after["revision"])
            session.revision += 1
            remaining = [item for item in changes if item["action_index"] != change["action_index"]]
            session.restore_preview = {
                "mutates": False,
                "changes": remaining,
                "change_count": len(remaining),
                "scope": "original values for this parameter-only patch",
            }
            detail = {
                "operation": "restore",
                "mutated": True,
                "change": copy.deepcopy(change),
                "graph_revision": after["revision"],
            }
            return self._payload(session, after, restore=copy.deepcopy(session.restore_preview), restore_step=detail)


# ---------------------------------------------------------------------------
# Manager helpers and operation verification


def _analysis_from_graph(graph: Mapping[str, Any]) -> dict[str, Any]:
    """Run the analyzer against an already-read graph without another read."""
    module_map = _module_map(graph)
    edges = []
    for raw in _edges(graph):
        edge = dict(raw)
        edge["lane"] = _lane_for_edge(edge)
        edges.append(edge)
    audio_outputs = [module for module in module_map.values() if _is_audio_out(module)]
    upstream: dict[str, set[str]] = {identifier: set() for identifier in module_map}
    for edge in edges:
        upstream.setdefault(str(edge["target_module"]), set()).add(str(edge["source_module"]))
    upstream_reachability: dict[str, list[str]] = {}
    for identifier in module_map:
        reachable: set[str] = set()
        pending = list(upstream.get(identifier, set()))
        while pending:
            source = pending.pop()
            if source in reachable:
                continue
            reachable.add(source)
            pending.extend(upstream.get(source, set()))
        upstream_reachability[identifier] = sorted(reachable)
    active = {_module_id(module) for module in audio_outputs}
    stack = list(active)
    while stack:
        target = stack.pop()
        for source in upstream.get(target, set()):
            if source not in active:
                active.add(source)
                stack.append(source)
    disconnected = []
    for module in audio_outputs:
        for port in _ports(module, "inputs"):
            if port.get("connection") is None:
                disconnected.append(
                    {
                        "module_id": _module_id(module),
                        "port": _port_name(port),
                        "index": _port_index(port),
                    }
                )
    cycles = _cycles(module_map.keys(), edges)
    uncertainty = []
    if not audio_outputs:
        uncertainty.append("no recognized Audio Out module; active reachability is empty")
    if any(edge["lane"] == "unknown" for edge in edges):
        uncertainty.append("one or more edges have unknown signal/control port names")
    if cycles:
        uncertainty.append("feedback cycles are present; this is not a stability or gain analysis")
    return {
        "ok": True,
        "available": True,
        "graph_available": True,
        "graph_id": graph.get("graph_id"),
        "revision": graph["revision"],
        "graph_revision": graph["revision"],
        "edges": edges,
        "signal_edges": [edge for edge in edges if edge["lane"] == "signal"],
        "control_edges": [edge for edge in edges if edge["lane"] == "control"],
        "unknown_edges": [edge for edge in edges if edge["lane"] == "unknown"],
        "active_nodes": sorted(active),
        "upstream_reachability": upstream_reachability,
        "orphan_nodes": sorted(set(module_map) - active),
        "disconnected_outputs": disconnected,
        "unused_outputs": [],
        "cycles": cycles,
        "feedback": cycles,
        "intent_hypotheses": [
            "all recognized Audio Out inputs are connected" if audio_outputs and not disconnected else "recognized Audio Out input connectivity is incomplete"
        ]
        if audio_outputs
        else [],
        "uncertainty": uncertainty,
        "sound_quality": "not_analyzed",
    }


def _parameters_equal(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    def values(module: Mapping[str, Any]) -> dict[str, Any]:
        return {
            str(parameter.get("id", parameter.get("parameter_id", ""))): _parameter_value(parameter)
            for parameter in module.get("parameters", [])
            if isinstance(parameter, Mapping)
        }

    return values(left) == values(right)

def _module_structure(module: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize a module for comparisons where routes and parameters are separate."""
    normalized = copy.deepcopy(dict(module))
    normalized.pop("instance_id", None)
    normalized.pop("parameters", None)
    for direction in ("inputs", "outputs"):
        ports = normalized.get(direction)
        if isinstance(ports, list):
            for port in ports:
                if isinstance(port, dict):
                    port.pop("connection", None)
    return normalized


def _edge_by_expected(graph: Mapping[str, Any], expected: tuple[str, str, str, str]) -> dict[str, Any] | None:
    return next((edge for edge in _edges(graph) if _edge_key(edge) == expected), None)


def _assert_observable_unchanged_except_parameter(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    module_id: str,
    parameter_id: str,
    expected_value: Any,
) -> None:
    mapping = _assert_observable_unchanged_except_routes_and_parameters(before, after)
    current_module_id = mapping.get(module_id, module_id)
    module = _module_map(after).get(current_module_id)
    if module is None:
        raise _PatchError("parameter target disappeared after mutation")
    actual = _parameter_value(_module_parameter(module, parameter_id))
    if not _values_equal(actual, expected_value):
        raise _PatchError("parameter write did not read back the requested native value")
    before_modules = _module_map(before)
    after_modules = _module_map(after)
    for old_id, new_id in mapping.items():
        before_params = {
            str(parameter.get("id", parameter.get("parameter_id", ""))): _parameter_value(parameter)
            for parameter in before_modules[old_id].get("parameters", [])
            if isinstance(parameter, Mapping)
        }
        after_params = {
            str(parameter.get("id", parameter.get("parameter_id", ""))): _parameter_value(parameter)
            for parameter in after_modules[new_id].get("parameters", [])
            if isinstance(parameter, Mapping)
        }
        if old_id == module_id:
            before_params.pop(parameter_id, None)
            after_params.pop(parameter_id, None)
        if before_params != after_params:
            raise _PatchError("parameter write changed an unexpected parameter")


def _assert_observable_unchanged_except_routes_and_parameters(
    before: Mapping[str, Any], after: Mapping[str, Any]
) -> dict[str, str]:
    mapping = _stable_map(before, after)
    if len(_modules(before)) != len(_modules(after)):
        raise _PatchError("operation changed the module inventory unexpectedly")
    if _mapped_edges(before, mapping) != _mapped_edges(after):
        raise _PatchError("operation changed an unexpected route")
    before_modules = _module_map(before)
    after_modules = _module_map(after)
    for old_id, new_id in mapping.items():
        if _module_structure(before_modules[old_id]) != _module_structure(after_modules[new_id]):
            raise _PatchError("operation changed unexpected module metadata")
    return mapping


def _assert_observable_unchanged_except_connection(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    expected: tuple[str, str, str, str],
) -> None:
    mapping = _stable_map(before, after)
    before_edges = _mapped_edges(before, mapping)
    after_edges = _mapped_edges(after)
    if not before_edges.issubset(after_edges):
        raise _PatchError("connection operation removed an existing route")
    if len(after_edges) != len(before_edges) + 1:
        raise _PatchError("connection operation changed more than one route")
    remapped_expected = (
        mapping.get(expected[0], expected[0]),
        expected[1],
        mapping.get(expected[2], expected[2]),
        expected[3],
    )
    if remapped_expected not in after_edges:
        raise _PatchError("connection operation did not produce the requested route")
    before_modules = _module_map(before)
    after_modules = _module_map(after)
    for old_id, new_id in mapping.items():
        if _module_structure(before_modules[old_id]) != _module_structure(after_modules[new_id]):
            raise _PatchError("connection operation changed unexpected module metadata")
        if not _parameters_equal(before_modules[old_id], after_modules[new_id]):
            raise _PatchError("connection operation changed an unexpected parameter")


def _assert_observable_topology_equal(before: Mapping[str, Any], after: Mapping[str, Any]) -> None:
    mapping = _stable_map(before, after)
    if _mapped_edges(before, mapping) != _mapped_edges(after):
        raise _PatchError("topology changed outside this patch session")
    before_modules = _module_map(before)
    after_modules = _module_map(after)
    for old_id, new_id in mapping.items():
        if _module_structure(before_modules[old_id]) != _module_structure(after_modules[new_id]):
            raise _PatchError("module metadata changed outside this patch session")


def _observable_equal(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    try:
        mapping = _stable_map(left, right)
        if _mapped_edges(left, mapping) != _mapped_edges(right):
            return False
        left_modules = _module_map(left)
        right_modules = _module_map(right)
        for old_id, new_id in mapping.items():
            if _module_structure(left_modules[old_id]) != _module_structure(right_modules[new_id]):
                return False
            if not _parameters_equal(left_modules[old_id], right_modules[new_id]):
                return False
        return True
    except (ValueError, _PatchError):
        return False


def _edge_by_alias(
    graph: Mapping[str, Any],
    source_id: str,
    source_port: str,
    target_id: str,
    target_port: str,
) -> dict[str, Any] | None:
    return _edge_by_expected(graph, (source_id, source_port, target_id, target_port))


def _find_control(controls: Any, name: str) -> dict[str, Any] | None:
    if isinstance(controls, Mapping):
        direct = controls.get(name)
        if isinstance(direct, Mapping):
            result = dict(direct)
            result.setdefault("name", name)
            return result
        return None
    if isinstance(controls, list):
        for item in controls:
            if isinstance(item, Mapping) and item.get("name") == name:
                return dict(item)
    return None


def _numeric_delta(before: Any, after: Any) -> float | None:
    if isinstance(before, (int, float)) and not isinstance(before, bool) and isinstance(after, (int, float)) and not isinstance(after, bool):
        return float(after) - float(before)
    return None


def get_grid_patch_manager(controller: Any) -> GridPatchManager:
    """Return the process-local patch manager attached to ``controller``."""
    manager = getattr(controller, "grid_patch_manager", None)
    if not isinstance(manager, GridPatchManager):
        manager = GridPatchManager()
        controller.grid_patch_manager = manager
    return manager


# ---------------------------------------------------------------------------
# MCP surface


def get_tools() -> list[Tool]:
    return [
        Tool(
            name="grid_analyze",
            description=(
                "Read the selected Grid topology and report exact edges, signal/control "
                "lanes, upstream reachability, disconnected outputs, cycles and uncertainty."
            ),
            inputSchema={"type": "object", "properties": {}, "additionalProperties": False},
        ),
        Tool(
            name="grid_patch_start",
            description=(
                "Preview a bounded additive Grid recipe. Nodes use explicit aliases, live "
                "package IDs or existing instance IDs, coordinates, native parameter values, "
                "and exact symbolic port names; this never mutates the graph."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "nodes": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "properties": {
                                "alias": {"type": "string"},
                                "package_id": {"type": "string"},
                                "coordinates": {
                                    "type": "object",
                                    "properties": {
                                        "x": {"type": "integer"},
                                        "y": {"type": "integer"},
                                    },
                                    "required": ["x", "y"],
                                    "additionalProperties": False,
                                },
                                "existing_instance_id": {"type": ["string", "integer"]},
                                "parameters": {
                                    "oneOf": [
                                        {"type": "object"},
                                        {
                                            "type": "array",
                                            "items": {
                                                "type": "object",
                                                "properties": {
                                                    "parameter_id": {"type": "string"},
                                                    "value": {},
                                                },
                                                "required": ["parameter_id", "value"],
                                                "additionalProperties": False,
                                            },
                                        },
                                    ]
                                },
                            },
                            "required": ["alias"],
                            "additionalProperties": False,
                        },
                    },
                    "connections": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "source": {"type": ["string", "integer"]},
                                "output": {"type": "string"},
                                "target": {"type": ["string", "integer"]},
                                "input": {"type": "string"},
                            },
                            "required": ["source", "output", "target", "input"],
                            "additionalProperties": False,
                        },
                    },
                    "protected_routes": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "source": {"type": ["string", "integer"]},
                                "output": {"type": "string"},
                                "target": {"type": ["string", "integer"]},
                                "input": {"type": "string"},
                            },
                            "required": ["source", "output", "target", "input"],
                            "additionalProperties": False,
                        },
                    },
                    "controls": {"type": ["object", "array"]},
                    "musical_intent": {"type": "string"},
                    "feedback_review": {"type": ["boolean", "string"]},
                },
                "required": ["nodes"],
                "additionalProperties": False,
            },
        ),
        Tool(
            name="grid_patch_status",
            description="Read and verify a Grid patch session without mutation.",
            inputSchema={
                "type": "object",
                "properties": {"session_id": {"type": "string"}},
                "required": ["session_id"],
                "additionalProperties": False,
            },
        ),
        Tool(
            name="grid_patch_step",
            description=(
                "Apply at most one reviewed, guarded Grid patch operation—including one staged "
                "control destination—and read back the actual graph. Confirm or explicitly "
                "authorized cooperative work is required."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "session_id": {"type": "string"},
                    "revision": {"type": "integer", "minimum": 1},
                    "confirm": {"type": "boolean"},
                    "cooperative": {"type": "boolean"},
                },
                "required": ["session_id", "revision"],
                "additionalProperties": False,
            },
        ),
        Tool(
            name="grid_patch_control",
            description=(
                "Preview and stage a bounded named control change against live native parameter "
                "metadata. This call never writes; an authorized grid_patch_step applies one "
                "staged destination."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "session_id": {"type": "string"},
                    "revision": {"type": "integer", "minimum": 1},
                    "control": {"type": "string"},
                    "value": {"type": "number"},
                },
                "required": ["session_id", "revision", "control", "value"],
                "additionalProperties": False,
            },
        ),
        Tool(
            name="grid_patch_restore",
            description=(
                "Preview exact original values for a completed parameter-only patch. A "
                "separately authorized call may restore one parameter at a time."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "session_id": {"type": "string"},
                    "revision": {"type": "integer", "minimum": 1},
                    "confirm": {"type": "boolean"},
                    "cooperative": {"type": "boolean"},
                },
                "required": ["session_id", "revision"],
                "additionalProperties": False,
            },
        ),
    ]


def _reject_tool_unknown(arguments: Mapping[str, Any], allowed: set[str], tool_name: str) -> None:
    unknown = sorted(set(arguments) - allowed)
    if unknown:
        raise ValueError(f"{tool_name} has unsupported fields: {', '.join(map(str, unknown))}")


def execute(controller: Any, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name not in TOOL_NAMES:
        raise ValueError(f"unknown Grid patch tool: {name}")
    if not isinstance(arguments, dict):
        raise ValueError("tool arguments must be an object")
    manager = get_grid_patch_manager(controller)
    if name == "grid_analyze":
        _reject_tool_unknown(arguments, set(), name)
        return manager.analyze(controller)
    if name == "grid_patch_start":
        return manager.start(controller, arguments)
    if name == "grid_patch_status":
        _reject_tool_unknown(arguments, {"session_id"}, name)
        return manager.status(controller, cast(str, arguments.get("session_id")))
    if name == "grid_patch_step":
        _reject_tool_unknown(arguments, {"session_id", "revision", "confirm", "cooperative"}, name)
        return manager.step(
            controller,
            cast(str, arguments.get("session_id")),
            arguments.get("revision"),
            arguments,
        )
    if name == "grid_patch_control":
        _reject_tool_unknown(arguments, {"session_id", "revision", "control", "value"}, name)
        return manager.control(
            controller,
            cast(str, arguments.get("session_id")),
            arguments.get("revision"),
            arguments,
        )
    if name == "grid_patch_restore":
        _reject_tool_unknown(arguments, {"session_id", "revision", "confirm", "cooperative"}, name)
        return manager.restore(
            controller,
            cast(str, arguments.get("session_id")),
            arguments.get("revision"),
            arguments,
        )
    raise AssertionError("unreachable Grid patch dispatch")


__all__ = ["TOOL_NAMES", "GridPatchManager", "execute", "get_grid_patch_manager", "get_tools"]
