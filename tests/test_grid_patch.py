from __future__ import annotations

import copy

import pytest

from bitwig_mcp_server.grid_patch import execute


class FakeGridController:
    def __init__(self) -> None:
        self.write_calls: list[tuple[str, tuple[object, ...]]] = []
        self.revision_number = 0
        self.fail_next_write = False
        self.ambiguous_next_write = False
        self.modules = [
            {
                "instance_id": "0",
                "native_id": "native-source",
                "package_id": "pkg.source",
                "module_name": "Source",
                "x": 0,
                "y": 0,
                "outputs": [{"name": "Out", "index": 0}],
                "inputs": [],
                "parameters": [
                    {
                        "id": "gain",
                        "value": 0.25,
                        "type": "float",
                        "range": {"min": 0.0, "max": 1.0},
                    },
                    {
                        "id": "other",
                        "value": 0.5,
                        "type": "float",
                        "range": {"min": 0.0, "max": 1.0},
                    },
                ],
            },
            {
                "instance_id": "1",
                "native_id": "native-out",
                "package_id": "pkg.audio-out",
                "module_name": "Audio Out",
                "x": 4,
                "y": 0,
                "outputs": [],
                "inputs": [
                    {
                        "name": "In",
                        "index": 0,
                        "connection": {
                            "source_module": "0",
                            "source_port": "Out",
                            "source_port_index": 0,
                        },
                    }
                ],
                "parameters": [],
            },
        ]

    @property
    def revision(self) -> str:
        return f"{self.revision_number:064x}"

    def get_grid_graph(self) -> dict[str, object]:
        modules = copy.deepcopy(self.modules)
        return {
            "ok": True,
            "graph_id": "test-document",
            "revision": self.revision,
            "modules": {"count": len(modules), "items": modules},
        }

    def search_grid_modules(self, package_id: str) -> dict[str, object]:
        entries = {
            "pkg.filter": {"package_id": "pkg.filter", "module_name": "Filter"},
            "pkg.mod": {"package_id": "pkg.mod", "module_name": "Mod"},
        }
        entry = entries.get(package_id)
        return {"modules": [entry] if entry else []}

    def _check_revision(self, expected_revision: str) -> None:
        if expected_revision != self.revision:
            raise RuntimeError("stale native graph revision")

    def _reindex(self) -> None:
        for index, module in enumerate(self.modules):
            module["instance_id"] = str(index)
        for module in self.modules:
            for port in module.get("inputs", []):
                connection = port.get("connection")
                if connection and connection.get("source_module") is not None:
                    source = next(
                        item
                        for item in self.modules
                        if item["native_id"] == connection.pop("source_native_id", "native-source")
                    )
                    connection["source_module"] = source["instance_id"]

    def _bump(self) -> None:
        self.revision_number += 1

    def grid_insert_module(self, package_id: str, x: int, y: int, expected_revision: str) -> dict[str, object]:
        self._check_revision(expected_revision)
        self.write_calls.append(("insert", (package_id, x, y, expected_revision)))
        if self.fail_next_write:
            self.fail_next_write = False
            raise RuntimeError("native insertion failed")
        module_name = "Filter" if package_id == "pkg.filter" else "Mod"
        native_id = f"native-{len(self.modules)}"
        self.modules.append(
            {
                "instance_id": str(len(self.modules)),
                "native_id": native_id,
                "package_id": package_id,
                "module_name": module_name,
                "x": x,
                "y": y,
                "outputs": [{"name": "Out", "index": 0}],
                "inputs": [{"name": "In", "index": 0}],
                "parameters": [
                    {
                        "id": "cutoff",
                        "value": 0.5,
                        "type": "float",
                        "range": {"min": 0.0, "max": 1.0},
                    }
                ],
            }
        )
        self._bump()
        self._reindex()
        added = copy.deepcopy(self.modules[-1])
        return {"instance_id": added["instance_id"], "package_id": package_id, "state": {"items": [added]}}

    def grid_set_module_parameter(
        self, module_id: str, parameter_id: str, value: object, expected_revision: str
    ) -> dict[str, object]:
        self._check_revision(expected_revision)
        self.write_calls.append(("parameter", (module_id, parameter_id, value, expected_revision)))
        if self.fail_next_write:
            self.fail_next_write = False
            raise RuntimeError("native parameter failed")
        module = next(module for module in self.modules if module["instance_id"] == module_id)
        parameter = next(parameter for parameter in module["parameters"] if parameter["id"] == parameter_id)
        parameter["value"] = value
        if self.ambiguous_next_write:
            self.ambiguous_next_write = False
            other = next(parameter for parameter in module["parameters"] if parameter["id"] == "other")
            other["value"] = 0.75
        self._bump()
        self._reindex()
        return {"ok": True}

    def grid_connect_modules(
        self,
        source_module_id: str,
        source_port: int,
        target_module_id: str,
        target_port: int,
        expected_revision: str,
    ) -> dict[str, object]:
        self._check_revision(expected_revision)
        self.write_calls.append(
            ("connect", (source_module_id, source_port, target_module_id, target_port, expected_revision))
        )
        source = next(module for module in self.modules if module["instance_id"] == source_module_id)
        target = next(module for module in self.modules if module["instance_id"] == target_module_id)
        source_name = source["outputs"][source_port]["name"]
        target_input = target["inputs"][target_port]
        target_input["connection"] = {
            "source_module": source_module_id,
            "source_port": source_name,
            "source_port_index": source_port,
        }
        self._bump()
        self._reindex()
        return {"ok": True}


def _existing_parameter_recipe(value: float = 0.75) -> dict[str, object]:
    return {
        "nodes": [
            {
                "alias": "source",
                "existing_instance_id": "0",
                "package_id": "pkg.source",
                "parameters": [{"parameter_id": "gain", "value": value}],
            }
        ]
    }


def test_analyze_reports_exact_edges_reachability_and_no_sound_quality_claim() -> None:
    controller = FakeGridController()

    result = execute(controller, "grid_analyze", {})

    assert result["ok"] is True
    assert [
        {
            key: edge[key]
            for key in (
                "source_module",
                "source_port",
                "target_module",
                "target_port",
                "source_port_index",
                "target_port_index",
            )
        }
        for edge in result["edges"]
    ] == [
        {
            "source_module": "0",
            "source_port": "Out",
            "target_module": "1",
            "target_port": "In",
            "source_port_index": 0,
            "target_port_index": 0,
        }
    ]
    assert result["active_nodes"] == ["0", "1"]
    assert result["upstream_reachability"] == {"0": [], "1": ["0"]}
    assert result["sound_quality"] == "not_analyzed"


def test_start_is_preview_only_and_rejects_display_values_and_collisions() -> None:
    controller = FakeGridController()

    result = execute(
        controller,
        "grid_patch_start",
        {
            "nodes": [
                {
                    "alias": "filter",
                    "package_id": "pkg.filter",
                    "coordinates": {"x": 2, "y": 0},
                }
            ]
        },
    )

    assert result["status"] == "preview"
    assert result["preview"]["mutates"] is False
    assert controller.write_calls == []
    with pytest.raises(ValueError, match="display_value"):
        execute(
            controller,
            "grid_patch_start",
            {
                "nodes": [
                    {
                        "alias": "source",
                        "existing_instance_id": "0",
                        "parameters": [{"parameter_id": "gain", "display_value": "-6 dB"}],
                    }
                ]
            },
        )
    with pytest.raises(ValueError, match="collides"):
        execute(
            controller,
            "grid_patch_start",
            {
                "nodes": [
                    {
                        "alias": "filter",
                        "package_id": "pkg.filter",
                        "coordinates": {"x": 0, "y": 0},
                    }
                ]
            },
        )


def test_stale_graph_freezes_before_forwarding_a_write() -> None:
    controller = FakeGridController()
    start = execute(controller, "grid_patch_start", _existing_parameter_recipe())
    controller.modules[1]["native_id"] = "replacement-out"
    controller._bump()
    result = execute(
        controller,
        "grid_patch_step",
        {
            "session_id": start["session_id"],
            "revision": start["revision"],
            "confirm": True,
        },
    )

    assert result["status"] == "frozen"
    assert result["failure"]["code"] == "stale_state"
    assert controller.write_calls == []


def test_each_step_is_one_transition_and_preserves_existing_route() -> None:
    controller = FakeGridController()
    recipe = {
        "nodes": [
            {
                "alias": "source",
                "existing_instance_id": "0",
                "parameters": [
                    {"parameter_id": "gain", "value": 0.75},
                    {"parameter_id": "other", "value": 0.25},
                ],
            }
        ]
    }
    start = execute(controller, "grid_patch_start", recipe)
    first = execute(
        controller,
        "grid_patch_step",
        {"session_id": start["session_id"], "revision": 1, "confirm": True},
    )
    assert first["status"] == "preview"
    assert len(controller.write_calls) == 1
    assert controller.modules[1]["inputs"][0]["connection"]["source_port"] == "Out"
    second = execute(
        controller,
        "grid_patch_step",
        {"session_id": start["session_id"], "revision": first["revision"], "confirm": True},
    )
    assert second["status"] == "completed"
    assert len(controller.write_calls) == 2
    assert controller.modules[0]["parameters"][1]["value"] == 0.25


def test_unexpected_parameter_change_freezes_after_ambiguous_write() -> None:
    controller = FakeGridController()
    controller.ambiguous_next_write = True
    start = execute(controller, "grid_patch_start", _existing_parameter_recipe())

    result = execute(
        controller,
        "grid_patch_step",
        {"session_id": start["session_id"], "revision": start["revision"], "confirm": True},
    )

    assert result["status"] == "frozen"
    assert result["failure"]["code"] == "operation_failed"
    assert len(controller.write_calls) == 1


def test_native_parameter_domain_is_checked_at_start() -> None:
    controller = FakeGridController()

    with pytest.raises(ValueError, match="above"):
        execute(
            controller,
            "grid_patch_start",
            _existing_parameter_recipe(value=1.5),
        )


def test_insert_then_connect_binds_aliases_by_native_identity() -> None:
    controller = FakeGridController()
    start = execute(
        controller,
        "grid_patch_start",
        {
            "nodes": [
                {
                    "alias": "source",
                    "existing_instance_id": "0",
                    "package_id": "pkg.source",
                },
                {
                    "alias": "filter",
                    "package_id": "pkg.filter",
                    "coordinates": {"x": 2, "y": 0},
                },
            ],
            "connections": [
                {
                    "source": "source",
                    "output": "Out",
                    "target": "filter",
                    "input": "In",
                }
            ],
        },
    )
    first = execute(
        controller,
        "grid_patch_step",
        {"session_id": start["session_id"], "revision": 1, "confirm": True},
    )
    assert len(controller.write_calls) == 1
    second = execute(
        controller,
        "grid_patch_step",
        {"session_id": start["session_id"], "revision": first["revision"], "confirm": True},
    )
    assert second["status"] == "completed"
    assert len(controller.write_calls) == 2
    filter_module = next(module for module in controller.modules if module["native_id"] == "native-2")
    assert filter_module["inputs"][0]["connection"]["source_port"] == "Out"


def test_parameter_only_restore_is_scoped_and_preview_does_not_write() -> None:
    controller = FakeGridController()
    start = execute(controller, "grid_patch_start", _existing_parameter_recipe())
    done = execute(
        controller,
        "grid_patch_step",
        {"session_id": start["session_id"], "revision": 1, "confirm": True},
    )
    preview = execute(
        controller,
        "grid_patch_restore",
        {"session_id": start["session_id"], "revision": done["revision"]},
    )
    assert preview["restore"]["change_count"] == 1
    assert len(controller.write_calls) == 1
    restored = execute(
        controller,
        "grid_patch_restore",
        {
            "session_id": start["session_id"],
            "revision": done["revision"],
            "confirm": True,
        },
    )
    assert restored["restore_step"]["mutated"] is True
    assert len(controller.write_calls) == 2
    assert controller.modules[0]["parameters"][0]["value"] == 0.25


def test_control_preview_stages_steps_and_scoped_restore_uses_session_baseline() -> None:
    controller = FakeGridController()
    start = execute(
        controller,
        "grid_patch_start",
        {
            "nodes": [
                {
                    "alias": "source",
                    "existing_instance_id": "0",
                    "package_id": "pkg.source",
                }
            ],
            "controls": {
                "amount": {
                    "minimum": 0.0,
                    "maximum": 1.0,
                    "destinations": [{"alias": "source", "parameter_id": "gain"}],
                }
            },
        },
    )
    assert start["status"] == "completed"
    with pytest.raises(ValueError, match="outside"):
        execute(
            controller,
            "grid_patch_control",
            {
                "session_id": start["session_id"],
                "revision": start["revision"],
                "control": "amount",
                "value": 1.5,
            },
        )

    first_preview = execute(
        controller,
        "grid_patch_control",
        {
            "session_id": start["session_id"],
            "revision": start["revision"],
            "control": "amount",
            "value": 0.8,
        },
    )
    assert first_preview["control_preview"]["mutates"] is False
    assert first_preview["control_preview"]["changes"][0]["after"] == 0.8
    assert first_preview["control_preview"]["staged_action_count"] == 1
    assert controller.write_calls == []
    first_step = execute(
        controller,
        "grid_patch_step",
        {
            "session_id": start["session_id"],
            "revision": first_preview["revision"],
            "confirm": True,
        },
    )
    assert first_step["status"] == "completed"
    assert len(controller.write_calls) == 1
    assert controller.modules[0]["parameters"][0]["value"] == 0.8

    second_preview = execute(
        controller,
        "grid_patch_control",
        {
            "session_id": start["session_id"],
            "revision": first_step["revision"],
            "control": "amount",
            "value": 0.4,
        },
    )
    assert second_preview["control_preview"]["changes"][0]["before"] == 0.8
    assert second_preview["control_preview"]["changes"][0]["after"] == 0.4
    assert second_preview["control_preview"]["staged_action_count"] == 1
    assert len(controller.write_calls) == 1
    second_step = execute(
        controller,
        "grid_patch_step",
        {
            "session_id": start["session_id"],
            "revision": second_preview["revision"],
            "confirm": True,
        },
    )
    assert second_step["status"] == "completed"
    assert len(controller.write_calls) == 2
    assert controller.modules[0]["parameters"][0]["value"] == 0.4

    restore_preview = execute(
        controller,
        "grid_patch_restore",
        {"session_id": start["session_id"], "revision": second_step["revision"]},
    )
    assert restore_preview["restore"]["change_count"] == 1
    assert restore_preview["restore"]["changes"][0]["before"] == 0.4
    assert restore_preview["restore"]["changes"][0]["after"] == 0.25
    assert len(controller.write_calls) == 2
    restored = execute(
        controller,
        "grid_patch_restore",
        {
            "session_id": start["session_id"],
            "revision": second_step["revision"],
            "confirm": True,
        },
    )
    assert restored["restore_step"]["mutated"] is True
    assert len(controller.write_calls) == 3
    assert controller.modules[0]["parameters"][0]["value"] == 0.25
    assert controller.modules[0]["parameters"][1]["value"] == 0.5
    assert controller.modules[1]["inputs"][0]["connection"]["source_port"] == "Out"
