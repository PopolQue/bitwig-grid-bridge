#!/usr/bin/env python3
"""Prepare the Bitwig Grid Bridge documentation site for ReGen.

Enumerated authored Markdown becomes a temporary ReGen site (localized YAML +
Tera templates + assets), then the production binary builds it. Repository-link
rewriting, heading anchors, code highlighting, badge and button transforms,
mermaid-to-SVG rendering, and section search stay here rather than expanding
ReGen's input contract. The checkout and its raw HTML/templates are trusted
and must remain unchanged. Requires --base-url and a new --output directory.

Usage:
    .venv/bin/python tools/prepare_docs.py \
        --base-url https://bgb.jeti.cc/ \
        --output site_dist
"""
from __future__ import annotations

import argparse
import json
import posixpath
import re
import shutil
import subprocess
import tempfile
from html import unescape
from pathlib import Path
from typing import Any


from markdown_it import MarkdownIt
from markdown_it.token import Token
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_by_name, guess_lexer

REPOSITORY_URL = "https://github.com/critx-jt/bitwig-grid-bridge"
REPO_ROOT = Path(__file__).resolve().parent.parent
REGEN_BIN = REPO_ROOT / ".tools" / "regen"
SITE_DIR = REPO_ROOT / "site"
VERSION = "0.2.1"

FORMATTER = HtmlFormatter(nowrap=True, classprefix="pyg-")
BRAND_ASSETS = ("bridge-logo.svg", "bridge-logo-static.svg", "bridge-mark.svg", "github-mark.svg")
PARAGRAPH_CLASSES = {"bridge-lead": "lead-line"}
MAX_FLOW_NODES = 20
CHAR_W = 6.6
BOX_PAD = 26
BOX_H = 34
ROW_H = 54
GAP_X = 58
GAP_Y = 40


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Prepare ReGen docs site")
    parser.add_argument("--base-url", required=True, help="deployment origin and optional prefix")
    parser.add_argument("--output", required=True, help="new output directory")
    parser.add_argument("--regen", type=Path, default=REGEN_BIN, help="regen binary path")
    return parser.parse_args()


def slug_heading(title: str) -> str:
    slug = re.sub(r"[^\w\s-]", "", title.lower()).strip()
    slug = re.sub(r"[\s_]+", "-", slug)
    return slug or "section"


def flatten_text(token: Token) -> str:
    if token.type in ("text", "code_inline", "html_inline"):
        return token.content
    if token.children:
        return "".join(flatten_text(child) for child in token.children)
    return ""


def html_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ---------------------------------------------------------------- code fences


def highlight_code(code: str, lang: str) -> str:
    """Pygments-render one code block into bare spans (no wrapping pre)."""
    try:
        lexer = get_lexer_by_name(lang or "text")
    except Exception:
        try:
            lexer = guess_lexer(code)
        except Exception:
            lexer = get_lexer_by_name("text")
    return highlight(code, lexer, FORMATTER)


def fence_rule(self: MarkdownIt, tokens: list[Token], idx: int, options: dict[str, Any], env: dict[str, Any]) -> str:
    token = tokens[idx]
    parts = (token.info or "").split()
    lang = parts[0].lower() if parts else ""
    code = token.content
    if lang == "mermaid":
        return flow_diagram(code)
    rendered = highlight_code(code, lang)
    inner = f'<code class="pyg-highlight">{rendered}</code>'
    return f"<pre>{inner}</pre>\n"


def build_md() -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": True, "typographer": False, "linkify": False})
    md.enable(["table", "strikethrough"])
    md.add_render_rule("fence", fence_rule)
    return md


# ------------------------------------------------------------ mermaid → SVG


def _node_ref(part: str, nodes: dict[str, str]) -> str:
    """Register one edge endpoint; return its node id."""
    text = part.strip()
    m = re.match(r"^([\w.\-]+)\s*[\[(\{]\s*([^\]\)\}]*)\s*[\])\}]\s*$", text)
    if m:
        node_id, label = m.group(1), m.group(2).strip() or m.group(1)
    else:
        node_id, label = text, text
    nodes.setdefault(node_id, label)
    return node_id


def parse_flow(code: str) -> tuple[dict[str, str], list[tuple[str, str, str]], str]:
    """Parse the flowchart/stateDiagram subset the docs actually use."""
    nodes: dict[str, str] = {}
    edges: list[tuple[str, str, str]] = []
    direction = "LR"
    mode = "flow"
    for raw in code.splitlines():
        line = raw.strip()
        if not line:
            continue
        low = line.lower()
        if low.startswith(("flowchart", "graph")):
            words = line.split()
            direction = {"TD": "TB", "RL": "LR"}.get(words[1].upper(), words[1].upper()) if len(words) > 1 else "LR"
            continue
        if low.startswith("statediagram"):
            mode, direction = "state", "TB"
            continue
        if low.startswith(("subgraph", "end", "classdef", "class ", "style ", "note")):
            continue
        if mode == "state":
            m = re.match(r"^(\S+)\s*->>\s*([^\s:]+)\s*(?::\s*(.+))?$", line) or re.match(
                r"^(\S+)\s*-->\s*([^\s:]+)\s*(?::\s*(.+))?$", line
            )
            if not m:
                continue
            src, dst, label = m.group(1), m.group(2), (m.group(3) or "").strip()
            src = "state-start" if src == "[*]" else _node_ref(src, nodes)
            dst = "state-end" if dst == "[*]" else _node_ref(dst, nodes)
            if src == "state-start":
                nodes[src] = "Start"
            if dst == "state-end":
                nodes[dst] = "End"
            edges.append((src, dst, label))
            continue
        m = re.match(r"^(.*?)-{2,3}>\s*(?:\|([^|]*)\|\s*)?(.*)$", line)
        if not m:
            # A standalone declaration like `SI[Sine: fundamental]` is a node
            # with no edges; register it so its label survives rendering.
            _node_ref(line, nodes)
            continue
        src_part, label, dst_part = m.group(1), (m.group(2) or "").strip(), m.group(3).strip()
        # One edge per hop: chained `A --> B --> C`; combined `K & B --> M`
        # fans out into one edge per source.
        segments = [src_part.strip()] + re.split(r"\s*-{2,3}>\s*", dst_part)
        chain_ids = [_node_ref(segment, nodes) for segment in segments]
        sources = [part.strip() for part in chain_ids[0].replace("(", "").replace(")", "").split("&")] if "&" in chain_ids[0] else [chain_ids[0]]
        for i in range(len(chain_ids) - 1):
            for source in sources if i == 0 else [chain_ids[i]]:
                edges.append((source, chain_ids[i + 1], label))
    return nodes, edges, direction


def _layer_ranks(nodes: dict[str, str], edges: list[tuple[str, str, str]]) -> dict[str, int]:
    """Longest-path ranking that keeps authored feedback out of the main flow.

    Mermaid declarations establish a useful reading order.  In a cycle, an edge
    that returns to an earlier declared node is feedback; removing it before
    relaxation keeps its source in the branch where the author placed it.
    """
    order = {node_id: index for index, node_id in enumerate(nodes)}
    adjacency: dict[str, list[str]] = {node_id: [] for node_id in nodes}
    for src, dst, _label in edges:
        if src != dst:
            adjacency[src].append(dst)

    def reaches(start: str, target: str, blocked: tuple[str, str]) -> bool:
        pending = [start]
        seen: set[str] = set()
        while pending:
            node_id = pending.pop()
            if node_id == target:
                return True
            if node_id in seen:
                continue
            seen.add(node_id)
            pending.extend(
                nxt for nxt in adjacency[node_id] if (node_id, nxt) != blocked and nxt not in seen
            )
        return False

    feedback = {
        (src, dst)
        for src, dst, _label in edges
        if src != dst and order[src] > order[dst] and reaches(dst, src, (src, dst))
    }
    state: dict[str, int] = {}

    def visit(node_id: str) -> None:
        state[node_id] = 0
        for nxt in adjacency[node_id]:
            if (node_id, nxt) in feedback:
                continue
            if state.get(nxt) == 0:
                feedback.add((node_id, nxt))
            elif nxt not in state:
                visit(nxt)
        state[node_id] = 1

    for node_id in nodes:
        if node_id not in state:
            visit(node_id)

    rank: dict[str, int] = {node_id: 0 for node_id in nodes}
    for _ in range(len(nodes)):
        changed = False
        for src, dst, _label in edges:
            if src == dst or (src, dst) in feedback:
                continue
            if rank[dst] < rank[src] + 1:
                rank[dst] = rank[src] + 1
                changed = True
        if not changed:
            break
    return rank


def _wrap_label(text: str, width: int = 22) -> list[str]:
    """Wrap a node label into lines that fit a readable box."""
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) > width and current:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines or [""]


FLOW_MARGIN = 30.0
FLOW_ROW_GAP = 36.0
FLOW_RANK_GAP = 64.0
FLOW_COL_GAP = 48.0
FLOW_CHAR_W = 8.4
FLOW_LINE_H = 17.0
FLOW_MAX_WIDTH = 900.0
FLOW_ROW_LIMIT = 820.0


def _boxes_overlap(
    first: tuple[float, float, float, float],
    second: tuple[float, float, float, float],
    gap: float = 0.0,
) -> bool:
    """Return whether two SVG-space rectangles collide, including a small gap."""
    fx, fy, fw, fh = first
    sx, sy, sw, sh = second
    return fx < sx + sw + gap and sx < fx + fw + gap and fy < sy + sh + gap and sy < fy + fh + gap


def _edge_label_box(label: str) -> tuple[list[str], float, float]:
    """Wrap one edge label into a compact opaque annotation."""
    lines = _wrap_label(label, 24)
    width = min(202.0, max(44.0, max(len(line) for line in lines) * 7.2 + 16.0))
    height = len(lines) * 15.0 + 10.0
    return lines, width, height


def _edge_label_svg(x: float, y: float, lines: list[str], width: float, height: float) -> str:
    """Render one edge annotation over its route; the backing hides the line."""
    baseline = y + (height - len(lines) * 15.0) / 2 + 11.0
    tspans = "".join(
        f'<tspan x="{x + 8:.1f}" dy="{0 if index == 0 else 15:.1f}">{html_escape(line)}</tspan>'
        for index, line in enumerate(lines)
    )
    return (
        f'<g class="flow-edge-annotation"><rect class="flow-edge-label-bg" '
        f'x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{height:.1f}" rx="3"/>'
        f'<text class="flow-edge-label" x="{x + 8:.1f}" y="{baseline:.1f}">{tspans}</text></g>'
    )
_fig_seq = 0


def render_flow_svg(nodes: dict[str, str], edges: list[tuple[str, str, str]], direction: str) -> str:
    """Lay out rank-based diagrams with distinct, collision-free edge annotations."""
    global _fig_seq
    _fig_seq += 1
    seq = _fig_seq

    boxes: dict[str, tuple[list[str], float, float]] = {}
    for node_id, label in nodes.items():
        lines = _wrap_label(label)
        width = min(220.0, max(96.0, max(len(line) for line in lines) * FLOW_CHAR_W + 26.0))
        height = 48.0 + (len(lines) - 1) * FLOW_LINE_H
        boxes[node_id] = (lines, width, height)

    rank = _layer_ranks(nodes, edges)
    columns: dict[int, list[str]] = {}
    for node_id in nodes:
        columns.setdefault(rank[node_id], []).append(node_id)
    keys = sorted(columns)

    direction = direction.upper() if direction.upper() in ("TB", "LR") else "TB"
    if direction == "LR":
        estimated = sum(max(boxes[node_id][1] for node_id in columns[key]) for key in keys)
        estimated += FLOW_COL_GAP * (len(keys) - 1) + 2 * FLOW_MARGIN
        if estimated > FLOW_MAX_WIDTH:
            direction = "TB"

    positions: dict[str, tuple[float, float, float, float]] = {}
    if direction == "TB":
        packed: list[list[list[str]]] = []
        for key in keys:
            subrows: list[list[str]] = []
            current: list[str] = []
            current_w = 0.0
            for node_id in columns[key]:
                width = boxes[node_id][1]
                added_width = width if not current else width + FLOW_ROW_GAP
                if current and current_w + added_width > FLOW_ROW_LIMIT:
                    subrows.append(current)
                    current, current_w = [node_id], width
                else:
                    current.append(node_id)
                    current_w += added_width
            if current:
                subrows.append(current)
            packed.append(subrows)
        span_w = max(
            sum(boxes[node_id][1] for node_id in subrow) + FLOW_ROW_GAP * (len(subrow) - 1)
            for subrows in packed
            for subrow in subrows
        ) + 2 * FLOW_MARGIN
        cursor = FLOW_MARGIN
        for subrows in packed:
            for subrow in subrows:
                subrow_width = sum(boxes[node_id][1] for node_id in subrow) + FLOW_ROW_GAP * (len(subrow) - 1)
                x = (span_w - subrow_width) / 2
                for node_id in subrow:
                    lines, width, height = boxes[node_id]
                    positions[node_id] = (x, cursor, width, height)
                    x += width + FLOW_ROW_GAP
                cursor += max(boxes[node_id][2] for node_id in subrow) + 30.0
            cursor += FLOW_RANK_GAP - 30.0
        span_h = cursor - FLOW_RANK_GAP + FLOW_MARGIN
    else:
        column_widths = [max(boxes[node_id][1] for node_id in columns[key]) for key in keys]
        span_w = sum(column_widths) + FLOW_COL_GAP * (len(keys) - 1) + 2 * FLOW_MARGIN
        x = FLOW_MARGIN
        span_h = 0.0
        for key, column_width in zip(keys, column_widths):
            y = FLOW_MARGIN
            for node_id in columns[key]:
                lines, width, height = boxes[node_id]
                positions[node_id] = (x + (column_width - width) / 2, y, width, height)
                y += height + 20.0
            span_h = max(span_h, y - 20.0)
            x += column_width + FLOW_COL_GAP
        span_h += FLOW_MARGIN

    pair_counts: dict[frozenset[str], int] = {}
    for src, dst, _label in edges:
        pair = frozenset((src, dst))
        pair_counts[pair] = pair_counts.get(pair, 0) + 1

    node_rectangles = list(positions.values())
    lane_base = max(x + width for x, _y, width, _height in positions.values()) + 30.0
    elbow_count = 0
    edge_parts: list[str] = []
    label_records: list[
        tuple[list[str], float, float, list[tuple[float, float]], tuple[float, float]]
    ] = []
    label_extent = 0.0
    height_extent = span_h

    def queue_label(
        label: str, candidates: list[tuple[float, float]], anchor: tuple[float, float]
    ) -> None:
        if label:
            lines, width, height = _edge_label_box(label)
            label_records.append((lines, width, height, candidates, anchor))

    for src, dst, label in edges:
        sx, sy, sw, sh = positions[src]
        dx, dy, dw, dh = positions[dst]
        if src == dst:
            right = sx + sw
            center_y = sy + sh / 2
            loop_x = right + 26.0
            edge_parts.append(
                f'<path class="flow-line" marker-end="url(#arw{seq})" '
                f'd="M{right:.1f} {center_y - 9:.1f} H{loop_x:.1f} '
                f'V{center_y + 9:.1f} H{right:.1f}"/>'
            )
            queue_label(
                label,
                [
                    (loop_x + 8.0, center_y - 18.0),
                    (loop_x + 8.0, center_y + 12.0),
                    (sx - 210.0, center_y - 18.0),
                ],
                (loop_x, center_y),
            )
            continue

        pair = frozenset((src, dst))
        paired = pair_counts[pair] > 1
        if direction == "TB":
            forward = sy <= dy
            offset = -13.0 if forward and paired else 13.0 if paired else 0.0
            x1 = sx + sw / 2 + offset
            x2 = dx + dw / 2 + offset
            y1, y2 = (sy + sh, dy) if forward else (sy, dy + dh)
        else:
            forward = sx <= dx
            offset = -13.0 if forward and paired else 13.0 if paired else 0.0
            y1 = sy + sh / 2 + offset
            y2 = dy + dh / 2 + offset
            x1, x2 = (sx + sw, dx) if forward else (sx, dx + dw)

        adjacent = abs(rank[dst] - rank[src]) <= 1
        if adjacent:
            edge_parts.append(
                f'<path class="flow-line" marker-end="url(#arw{seq})" d="M{x1:.1f} {y1:.1f} L{x2:.1f} {y2:.1f}"/>'
            )
            if label:
                midpoint_x, midpoint_y = (x1 + x2) / 2, (y1 + y2) / 2
                lines, width, height = _edge_label_box(label)
                if direction == "TB":
                    right_of_edge = (midpoint_x + 10.0, midpoint_y - height / 2)
                    left_of_edge = (midpoint_x - width - 10.0, midpoint_y - height / 2)
                    side_candidates = (
                        [right_of_edge, left_of_edge]
                        if x2 >= x1
                        else [left_of_edge, right_of_edge]
                    )
                    candidates = [
                        *side_candidates,
                        (midpoint_x + 10.0, midpoint_y - height - 12.0),
                        (midpoint_x - width - 10.0, midpoint_y + 12.0),
                    ]
                else:
                    candidates = [
                        (midpoint_x - width / 2, midpoint_y - height - 10.0),
                        (midpoint_x - width / 2, midpoint_y + 10.0),
                        (midpoint_x + 12.0, midpoint_y - height / 2),
                        (midpoint_x - width - 12.0, midpoint_y - height / 2),
                    ]
                label_records.append((lines, width, height, candidates, (midpoint_x, midpoint_y)))
        elif direction == "TB":
            lane = lane_base + elbow_count * 28.0
            elbow_count += 1
            if forward:
                d_attr = (
                    f"M{x1:.1f} {y1:.1f} V{y1 + 26:.1f} H{lane:.1f} "
                    f"V{y2 - 26:.1f} H{x2:.1f} V{y2:.1f}"
                )
                label_y = (y1 + 26.0 + y2 - 26.0) / 2
            else:
                d_attr = (
                    f"M{x1:.1f} {y1:.1f} V{y1 - 26:.1f} H{lane:.1f} "
                    f"V{y2 + 26:.1f} H{x2:.1f} V{y2:.1f}"
                )
                label_y = (y1 - 26.0 + y2 + 26.0) / 2
            edge_parts.append(f'<path class="flow-line" marker-end="url(#arw{seq})" d="{d_attr}"/>')
            queue_label(
                label,
                [(lane + 8.0, label_y - 18.0), (lane - 210.0, label_y - 18.0)],
                (lane, label_y),
            )
        else:
            lane_y = span_h + 30.0 + elbow_count * 28.0
            elbow_count += 1
            if forward:
                d_attr = (
                    f"M{x1:.1f} {y1:.1f} H{x1 + 26:.1f} V{lane_y:.1f} "
                    f"H{x2 - 26:.1f} V{y2:.1f} H{x2:.1f}"
                )
                label_x = (x1 + x2) / 2
            else:
                d_attr = (
                    f"M{x1:.1f} {y1:.1f} H{x1 - 26:.1f} V{lane_y:.1f} "
                    f"H{x2 + 26:.1f} V{y2:.1f} H{x2:.1f}"
                )
                label_x = (x1 + x2) / 2
            edge_parts.append(f'<path class="flow-line" marker-end="url(#arw{seq})" d="{d_attr}"/>')
            if label:
                lines, width, height = _edge_label_box(label)
                label_records.append(
                    (
                        lines,
                        width,
                        height,
                        [(label_x - width / 2, lane_y - height - 10.0), (label_x - width / 2, lane_y + 10.0)],
                        (label_x, lane_y),
                    )
                )
                height_extent = max(height_extent, lane_y + height + 18.0)

    label_parts: list[str] = []
    leader_parts: list[str] = []
    placed: list[tuple[float, float, float, float]] = []
    label_gutter = lane_base + elbow_count * 28.0 + 12.0
    for lines, width, height, candidates, anchor in label_records:
        label_box: tuple[float, float, float, float] | None = None
        for x, y in candidates:
            candidate = (max(FLOW_MARGIN, x), max(FLOW_MARGIN, y), width, height)
            if not any(_boxes_overlap(candidate, node, 5.0) for node in node_rectangles) and not any(
                _boxes_overlap(candidate, other, 5.0) for other in placed
            ):
                label_box = candidate
                break
        needs_leader = label_box is None
        if label_box is None:
            x, y = label_gutter, max(FLOW_MARGIN, candidates[0][1])
            label_box = (x, y, width, height)
            while any(_boxes_overlap(label_box, other, 5.0) for other in placed):
                label_box = (x, label_box[1] + height + 8.0, width, height)
        placed.append(label_box)
        x, y, width, height = label_box
        if needs_leader:
            leader_parts.append(
                f'<path class="flow-label-leader" d="M{anchor[0]:.1f} {anchor[1]:.1f} '
                f'L{x:.1f} {y + height / 2:.1f}"/>'
            )
        label_parts.append(_edge_label_svg(x, y, lines, width, height))
        label_extent = max(label_extent, x + width + FLOW_MARGIN)
        height_extent = max(height_extent, y + height + FLOW_MARGIN)

    span_w = max(span_w, label_extent, lane_base + elbow_count * 28.0 + FLOW_MARGIN)
    span_h = max(span_h, height_extent)
    parts = [
        f'<svg class="bridge-flow" width="{span_w:.0f}" height="{span_h:.0f}" '
        f'viewBox="0 0 {span_w:.0f} {span_h:.0f}" role="img" aria-label="Signal flow diagram">',
        f'<defs><marker id="arw{seq}" viewBox="0 0 10 10" refX="8.5" refY="5" '
        f'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        f'<path d="M0 0L10 5L0 10z" class="flow-arrowhead"/></marker></defs>',
    ]
    parts.extend(edge_parts)
    parts.extend(leader_parts)
    parts.extend(label_parts)
    for node_id, (px, py, width, height) in positions.items():
        lines, _width, _height = boxes[node_id]
        terminal = node_id in ("state-start", "state-end")
        rx = 14 if terminal else 4
        parts.append(
            f'<rect class="flow-node" x="{px:.1f}" y="{py:.1f}" width="{width:.1f}" height="{height:.1f}" rx="{rx}"/>'
        )
        base = py + height / 2 - (len(lines) - 1) * FLOW_LINE_H / 2 + 5
        tspans = "".join(
            f'<tspan x="{px + width / 2:.1f}" dy="{0 if index == 0 else FLOW_LINE_H:.1f}">{html_escape(line)}</tspan>'
            for index, line in enumerate(lines)
        )
        parts.append(
            f'<text class="flow-node-label" x="{px + width / 2:.1f}" y="{base:.1f}" '
            f'text-anchor="middle">{tspans}</text>'
        )
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def flow_diagram(code: str) -> str:
    """Static, mobile-legible projection of one mermaid diagram."""
    nodes, edges, direction = parse_flow(code)
    svg = render_flow_svg(nodes, edges, direction)
    return f'<figure class="bridge-flow-figure">\n{svg}\n</figure>\n'



def space_em_dashes(tokens: list[Token]) -> list[Token]:
    """Set spaces around em-dashes in prose text (code is never touched)."""
    for token in tokens:
        if token.type == "text" and "—" in token.content:
            token.content = re.sub(r"\s*—\s*", " — ", token.content)
        if token.children:
            space_em_dashes(token.children)
    return tokens


def rewrite_internal_links(tokens: list[Token], routes: dict[str, str], assets: dict[str, str], source: str, from_slug: str) -> None:
    for token in tokens:
        if token.type in ("link_open", "image"):
            rewrite_link_destination(token, routes, assets, source, from_slug)
        if token.children:
            rewrite_internal_links(token.children, routes, assets, source, from_slug)


# --------------------------------------------------------------- transforms



def relative_href(from_slug: str, to_slug: str) -> str:
    """Relative href from one page route to another (slugs are directories)."""
    if from_slug == to_slug:
        return ""
    from_parts = [part for part in from_slug.split("/") if part]
    to_parts = [part for part in to_slug.split("/") if part]
    common = 0
    while common < len(from_parts) and common < len(to_parts) and from_parts[common] == to_parts[common]:
        common += 1
    segments = [".."] * (len(from_parts) - common) + to_parts[common:]
    return "/".join(segments) + "/"


def rewrite_link_destination(token: Token, routes: dict[str, str], assets: dict[str, str], source: str, from_slug: str) -> None:
    value = token.attrGet("href") or token.attrGet("src") or ""
    if not isinstance(value, str) or not value or value.startswith(("http://", "https://", "//", "mailto:", "#")):
        return
    base, _, fragment = value.partition("#")
    fragment = "#" + fragment if fragment else ""
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(source), base))
    target = routes.get(resolved.removeprefix("docs/"))
    if target is None:
        target = routes.get(base)
    if target is not None:
        token.attrSet("href", relative_href(from_slug, target) + fragment)
        return
    asset = assets.get(resolved.removeprefix("docs/")) or assets.get(base)
    if asset is not None:
        if base.endswith((".svg", ".png")):
            token.attrSet("src", asset + fragment)
        else:
            token.attrSet("href", asset + fragment)




def drop_attr_paragraphs(tokens: list[Token]) -> list[Token]:
    """Remove paragraphs that carry only a Material attribute like { .x }."""
    attr_only = re.compile(r"^\{\s*\.[\w-]+[^}]*\}\s*$")
    out: list[Token] = []
    for idx, token in enumerate(tokens):
        if (
            token.type == "inline"
            and attr_only.match(token.content.strip())
            and out
            and out[-1].type == "paragraph_open"
            and idx + 1 < len(tokens)
            and tokens[idx + 1].type == "paragraph_close"
        ):
            out.pop()
            tokens[idx + 1].hidden = True
            continue
        out.append(token)
    return out


def apply_inline_attrs(tokens: list[Token]) -> list[Token]:
    """Turn trailing { .bridge-lead } markers into classes on the paragraph."""
    attr_re = re.compile(r"\{\s*\.([\w-]+)[^}]*\}")
    for idx, token in enumerate(tokens):
        if token.type != "inline" or not token.children:
            continue
        for child in token.children:
            m = attr_re.search(child.content) if child.type == "text" else None
            if not m:
                continue
            name = m.group(1)
            if name not in PARAGRAPH_CLASSES:
                continue
            child.content = attr_re.sub("", child.content).rstrip()
            if idx and tokens[idx - 1].type == "paragraph_open":
                tokens[idx - 1].attrJoin("class", PARAGRAPH_CLASSES[name])
    return tokens


def transform_badges(tokens: list[Token]) -> list[Token]:
    """Shields image badges in a standalone paragraph → linked text chips."""
    shields_re = re.compile(r"https://img\.shields\.io/badge/([^)/\s?]+)-([^)/\s?]+)-[^)?/]*")

    def is_shields(child: Token) -> bool:
        src = child.attrGet("src")
        return isinstance(src, str) and bool(shields_re.search(src))

    out: list[Token] = []
    skip = 0
    for idx, token in enumerate(tokens):
        if skip:
            skip -= 1
            continue
        if (
            token.type == "paragraph_open"
            and idx + 2 < len(tokens)
            and tokens[idx + 1].type == "inline"
            and tokens[idx + 2].type == "paragraph_close"
        ):
            inline = tokens[idx + 1]
            children = inline.children or []
            only_badges = children and all(
                child.type in ("link_open", "link_close", "image", "text", "softbreak", "hardbreak")
                and (child.type != "image" or is_shields(child))
                and (
                    child.type not in ("text", "softbreak", "hardbreak")
                    or not child.content.strip()
                    or re.fullmatch(r"\{\s*\.[\w-]+[^}]*\}\s*", child.content)
                )
                for child in children
            )
            has_image = any(child.type == "image" for child in children)
            if only_badges and has_image:
                chips: list[str] = []
                href: str | None = None
                for child in children:
                    if child.type == "link_open":
                        target = child.attrGet("href")
                        href = target if isinstance(target, str) else None
                    elif child.type == "image":
                        badge_src = child.attrGet("src")
                        m = shields_re.search(badge_src) if isinstance(badge_src, str) else None
                        if m:
                            label, value = m.group(1), m.group(2)
                            chip = (
                                '<span class="badge-local"><span class="badge-local-dot" aria-hidden="true"></span>'
                                f"{html_escape(label)} {html_escape(value)}</span>"
                            )
                            if href:
                                chips.append(f'<a href="{html_escape(href)}">{chip}</a>')
                            else:
                                chips.append(chip)
                            href = None
                out.append(
                    Token(
                        "html_block",
                        "",
                        0,
                        content=f'<p class="home-badges">{"".join(chips)}</p>',
                        level=token.level,
                    )
                )
                skip = 2
                continue
        out.append(token)
    return out


def transform_buttons(tokens: list[Token]) -> list[Token]:
    """{ .md-button } markers on links → CTA classes on the anchor."""
    attr_re = re.compile(r"\{\s*\.md-button(\-\-primary)?[^}]*\}")
    for token in tokens:
        if token.type != "inline" or not token.children:
            continue
        pending_link: Token | None = None
        for child in token.children:
            if child.type == "link_open":
                pending_link = child
            elif child.type == "text" and attr_re.search(child.content):
                primary = ".md-button--primary" in child.content
                child.content = attr_re.sub("", child.content).rstrip()
                if pending_link is not None:
                    pending_link.attrSet("class", "cta" if primary else "cta cta--quiet")
    return tokens


def assign_heading_ids(tokens: list[Token]) -> list[dict[str, Any]]:
    """Give H2/H3 real anchor ids; return the TOC rows."""
    used: set[str] = set()
    toc: list[dict[str, Any]] = []
    for idx, token in enumerate(tokens):
        if token.type != "heading_open" or int(token.tag[1:]) > 3:
            continue
        inline = tokens[idx + 1] if idx + 1 < len(tokens) else None
        if inline is None or inline.type != "inline":
            continue
        title = flatten_text(inline)
        stem = slug_heading(title)
        id_, suffix = stem, 2
        while id_ in used:
            id_ = f"{stem}-{suffix}"
            suffix += 1
        used.add(id_)
        token.attrSet("id", id_)
        toc.append({"id": id_, "title": title, "level": int(token.tag[1:])})
    return toc


# -------------------------------------------------------------- search/menu


def search_index_for(entry: dict[str, Any], body_html: str) -> list[dict[str, Any]]:
    """Section-grained search rows built from the rendered body."""
    entries: list[dict[str, Any]] = []
    heading_id = ""
    heading = ""
    chunks: list[str] = []

    def flush() -> None:
        nonlocal chunks
        text = unescape(re.sub(r"<[^>]+>", " ", " ".join(chunks))).strip()
        chunks = []
        if not text:
            return
        url = f"{entry['slug']}/" if entry["slug"] else ""
        if heading_id:
            url = f"{url}#{heading_id}"
        entries.append(
            {
                "title": entry["title"],
                "heading": heading,
                "url": url,
                "text": " ".join(text.split()),
            }
        )

    for part in re.split(r"(<h[23][^>]*>.*?</h[23]>)", body_html):
        if not part:
            continue
        m = re.match(r"<h([23])[^>]*?id=\"([^\"]+)\"[^>]*>(.*?)</h\1>", part)
        if m:
            flush()
            heading_id = m.group(2)
            heading = unescape(re.sub(r"<[^>]+>", "", m.group(3)))
        else:
            chunks.append(part)
    flush()
    return entries


def build_menu(pages: list[dict[str, Any]], base_url: str) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for entry in pages:
        groups.setdefault(entry["group"], []).append(entry)
    return [
        {
            "title": group,
            "items": [
                {
                    "title": item["title"],
                    "slug": item["slug"],
                }
                for item in items
            ],
        }
        for group, items in groups.items()
    ]


# ------------------------------------------------------------------- output


def write_page_yaml(docs_root: Path, entry: dict[str, Any], body_html: str, toc: list[dict[str, Any]], heading_id: str) -> None:
    page_id = entry["slug"].replace("/", "_") or "index"
    page_yaml = {
        "title": entry["title"],
        "description": f"{entry['title']} — Bitwig Grid Bridge documentation",
        "template": "page.html",
        "slug": entry["slug"],
        "data": {
            "menu_group": entry["group"],
            "body_html": body_html,
            "toc": toc,
            "heading_id": heading_id,
        },
    }
    path = docs_root / "content/en/pages" / f"{page_id}.yaml"
    path.write_text(json.dumps(page_yaml, indent=2) + "\n", encoding="utf-8")


def drop_attr_list_items(tokens: list[Token]) -> list[Token]:
    """Strip a trailing decoration attribute (e.g. `{ .bridge-paths }`) that a
    list item's paragraph absorbed; drop the paragraph if only it remains."""
    attr_line = re.compile(r"^\s*\{\s*\.(bridge-paths|bridge-badges)\s*\}\s*$")
    for idx, token in enumerate(tokens):
        if token.type != "inline" or not token.children:
            continue
        children = token.children
        if not children or not attr_line.match(children[-1].content or ""):
            continue
        children[-1].content = ""
        if len(children) > 1 and children[-2].type == "softbreak":
            children[-2].content = ""
        if all(not child.content.strip() for child in children if child.type == "text"):
            tokens[idx - 1].hidden = True
            token.hidden = True
            if idx + 1 < len(tokens) and tokens[idx + 1].type == "paragraph_close":
                tokens[idx + 1].hidden = True
    return tokens


def main() -> None:
    args = parse_args()
    output = Path(args.output).resolve()
    if output.exists():
        raise SystemExit(f"refusing existing output directory: {output}")
    if not args.regen.exists():
        raise SystemExit(f"regen binary not found at {args.regen}")

    base_url = args.base_url.rstrip("/")
    pages = json.loads((SITE_DIR / "pages.json").read_text(encoding="utf-8"))
    sources = [entry["source"] for entry in pages]
    if len(set(sources)) != len(sources):
        raise SystemExit("duplicate source in site/pages.json")
    for entry in pages:
        entry["url"] = f"{base_url}/{entry['slug']}/" if entry["slug"] else f"{base_url}/"

    routes: dict[str, str] = {}
    for entry in pages:
        for key in (entry["source"], entry["source"].removeprefix("docs/")):
            routes[key] = entry["slug"]
    assets: dict[str, str] = {}

    md = build_md()
    with tempfile.TemporaryDirectory(prefix="bridge-docs-") as tmp:
        docs_root = Path(tmp).resolve() / "site-input"
        (docs_root / "content/en/pages").mkdir(parents=True)
        (docs_root / "public/brand").mkdir(parents=True)
        shutil.copytree(SITE_DIR / "templates", docs_root / "templates")
        shutil.copytree(SITE_DIR / "assets", docs_root / "assets")
        for asset in BRAND_ASSETS:
            shutil.copy2(SITE_DIR / "assets" / asset, docs_root / "public/brand" / asset)
        for root_file in ("robots.txt", "CNAME"):
            if (SITE_DIR / "public" / root_file).exists():
                shutil.copy2(SITE_DIR / "public" / root_file, docs_root / "public" / root_file)

        search_entries: list[dict[str, Any]] = []
        for entry in pages:
            source = Path(entry["source"]).read_text(encoding="utf-8")
            tokens = md.parse(source)
            rewrite_internal_links(tokens, routes, assets, entry['source'], entry["slug"])
            tokens = drop_attr_paragraphs(tokens)
            tokens = drop_attr_list_items(tokens)
            tokens = apply_inline_attrs(tokens)
            tokens = transform_badges(tokens)
            tokens = transform_buttons(tokens)
            tokens = space_em_dashes(tokens)
            # The page header h1 comes from page.title in base.html; the
            # source's own leading H1 would duplicate id and text.
            if len(tokens) >= 2 and tokens[0].type == "heading_open" and tokens[0].tag == "h1":
                title_text = flatten_text(tokens[1])
                tokens = tokens[2:]
                heading_id = slug_heading(title_text)
            else:
                heading_id = slug_heading(entry["title"])
            toc = assign_heading_ids(tokens)
            if entry["slug"] == "agent/tools":
                toc = [heading for heading in toc if heading["level"] == 2]
            body_html = md.renderer.render(tokens, md.options, {})
            write_page_yaml(docs_root, entry, body_html, toc, heading_id)
            search_entries.extend(search_index_for(entry, body_html))

        site_yaml = {
            "menu": build_menu(pages, base_url),
            "search_index": search_entries,
            "repository_url": REPOSITORY_URL,
            "version": VERSION,
        }
        (docs_root / "content/en/site.yaml").write_text(json.dumps(site_yaml, indent=2) + "\n", encoding="utf-8")

        (docs_root / "regen.toml").write_text(
            "[site]\n"
            'title = "Bitwig Grid Bridge"\n'
            f'base_url = "{base_url}/"\n'
            'default_language = "en"\n'
            "\n"
            "[[languages]]\n"
            'code = "en"\n'
            'name = "English"\n'
        )

        subprocess.run([str(args.regen), "build", "--site", str(docs_root)], check=True)
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(docs_root / "dist", output)

    print(f"Built {len(pages)} documentation pages into {output}")


if __name__ == "__main__":
    main()
