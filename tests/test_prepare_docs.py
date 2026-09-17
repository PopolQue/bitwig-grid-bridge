"""Regression coverage for the ReGen documentation preparation pipeline."""

import re

from tools.prepare_docs import _layer_ranks, flow_diagram


def test_feedback_keeps_the_authored_live_set_branch_with_its_siblings():
    """A later feedback edge must not push the macro branch below review."""
    nodes = {
        "brief": "Brief",
        "plan": "Plan",
        "roles": "Roles",
        "scene": "Scene",
        "macros": "Macros",
        "observe": "Observe",
        "preview": "Preview",
        "listen": "Listen",
    }
    edges = [
        ("brief", "plan", ""),
        ("plan", "roles", ""),
        ("plan", "scene", ""),
        ("plan", "macros", ""),
        ("roles", "observe", ""),
        ("observe", "preview", ""),
        ("macros", "preview", ""),
        ("preview", "listen", ""),
        ("listen", "macros", ""),
    ]

    ranks = _layer_ranks(nodes, edges)

    assert ranks["macros"] == ranks["roles"] == ranks["scene"]
    assert ranks["macros"] < ranks["preview"] < ranks["listen"]


def test_capability_branch_labels_stay_with_their_respective_edges():
    """Opposing capability branches receive distinct nearby annotations."""
    svg = flow_diagram(
        """\
flowchart LR
    C[get_grid_capabilities] --> D[get_selected_device_state]
    D -->|graph_available = true| G[Inspect graph and use live modules / ports]
    D -->|graph_available = false| E[Use exposed controls only]
    G --> P[Plan → preview → apply one mutation]
    E --> P2[Plan → shape preview → apply exposed values]
    P --> V[Read back and listen]
    P2 --> V
"""
    )

    label_boxes = {
        text: (float(x), float(width))
        for x, width, text in re.findall(
            r'<g class="flow-edge-annotation"><rect class="flow-edge-label-bg" '
            r'x="([0-9.]+)" y="[0-9.]+" width="([0-9.]+)".*?<tspan[^>]*>([^<]+)</tspan>',
            svg,
        )
    }

    true_x, true_width = label_boxes["graph_available = true"]
    false_x, _ = label_boxes["graph_available = false"]
    assert true_x + true_width < false_x
    assert "flow-label-leader" not in svg
