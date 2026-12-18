# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Static site built by the ReGen static site generator (github.com/CritX-ai/ReGen): a
Python preparation script converts the repository's Markdown documentation into a
temporary ReGen site (localized YAML + Tera templates), which `regen::build` renders
and minifies. Hosted on GitHub Pages. This stack was specified by the user's request
("Use ReGen to build the documentation").

## Users

Primary users are electronic-music producers using Bitwig Studio 6.1.1, 6.1.4 or 6.2 Beta 1/3 with the
Bitwig Grid Bridge — a local MCP server/extension whose current source registers
80 tools for inspecting and shaping Bitwig Grids, guarded public host controls,
and bounded offline artifacts. They are hobbyists and semi-professionals
building techno and electronic music with AI orchestration (Codex/CritX). They read
documentation mid-session, often on a second screen while their DAW is open, looking
for a specific tool contract, argument range, or safety rule. Secondary audience:
experienced integrators wiring the bridge into larger automation stacks, who need
exact schemas, precedence, and stop conditions.

## Product Purpose

Document the bridge's current tool contracts and workflows so a producer can
observe, preview, authorize, apply, and read back a native change, or export a
bounded offline artifact without confusing it with a saved Bitwig project:
observe → preview → review → apply → verify, with explicit stop conditions.

## Positioning

The inspectable, gate-guarded Bitwig automation toolkit: every graph mutation is
revision-guarded and every public host mutation is token-guarded, with read-back
and stop conditions taught as part of the product contract.

## Operating Context

A local, privacy-first setup: Bitwig Studio on the producer's machine, the bridge
extension and MCP client in the same session, everything offline-capable. Reference
material: `docs/` (12 Markdown pages), `docs/agent/` (integration reference),
`docs/grid-device-inventory.md` (device catalog), release notes in `release-0.2.0.md`.

## Capabilities and Constraints

- Deployment is GitHub Pages at `https://bgb.jeti.cc/`, built by
  `.github/workflows/docs.yml` (uv-managed Python; this workflow must be updated
  to build with ReGen).
- Pages carry fenced code blocks, ASCII/mermaid diagrams, and exact tool tables;
  the reader's job is scanning exact contracts.
- The production tool must stay offline-capable; the docs site ships no tracking
  and no remote font CDNs (self-hosted assets only).
- Docs may not fabricate capabilities: the site communicates exact tool schemas,
  revision guards, and stop conditions as the product's voice of authority.

## Brand Commitments

- Public-facing docs are written for producers first: plain technical language with
  occasional dry wit, pleasant to read, restrained neon visuals, dark mode priority.
- The CritX connection is real and worth naming (critx.net); the visual world should
  sit comfortably beside CritX's other products (ReGen's dark signal-board family).
- A retro-futurist, minimalist patch-cable identity was the 2026-09-16 direction;
  a full redesign may replace the old mark, but the bridge concept (modules joined
  by signal paths) remains the product's ownable story.

## Evidence on Hand

- 12 authored documentation pages plus 5 agent-reference pages under `docs/` — the
  content is real and complete; no testimonials or benchmarks exist and none may be
  invented.
- Live comparison site: ReGen's own documentation (regen.critx.ai) built by the same
  generator; its animated logo pattern (SVG with static projection) is the pattern
  the user explicitly referenced.
- The repository README and 329 passing tests pin the product's actual behavior.

## Product Principles

1. **Exactness is the design.** Contracts, ranges, and guards are the content; the
   layout must make exact values scannable, never decorative.
2. **Preview before commit.** The docs demonstrate the bridge's own discipline:
   nothing mutates the reader's trust without showing its evidence.
3. **Dark, restrained, alive.** Priority to dark mode; neon used like a signal, not
   a floodlight; motion subtle and purposeful (the logo animates, the page reads).
4. **Producer first, integrator served.** First audible result reachable fast;
   exact references one click away for experts.

## Accessibility & Inclusion

No specific standard was mandated. Follow WCAG AA on the dark surface (contrast on
near-black canvas), full keyboard focus visibility, reduced-motion honoring, and
scroll-capture-safe layouts at 390px mobile width (established by the prior docs
assessments at 1440×1000 and 390×844).
