---
name: atelier-interior-design
description: End-to-end interior design workflow powered by Atelier (`tools\atelier-mcp`): 39-chapter cited handbook (codes, lighting, acoustics, spatial clearances, materials, 19 styles, 8 space types including small-office and coworking-office), 6 workflow skills, 2 specialist agent personas, 9-dimension render quality audit, and Blender 5.x MCP server integration. Use for designing rooms, home offices, workspaces, studios, lighting recipes, moodboards, material/finish palettes, and contractor BoMs.
---

> **Local Project Integration:** Cloned at `tools\atelier-mcp` with a pre-synced isolated `uv` environment (`Python 3.12`). Run the standalone CLI anytime via `uv run --no-sync --project tools\atelier-mcp atelier <command>`, or wire `tools\atelier-mcp\addon.py` into Blender 5.2 (`C:\Program Files\Blender Foundation\Blender 5.2\blender.exe`) when using MCP mode.

# Atelier Interior Design Workflow

Atelier provides a structured, citation-backed interior design system built around four layers inside `tools\atelier-mcp`:

## 1. CLI Commands (Works Offline Without MCP)

```powershell
uv run --no-sync --project tools\atelier-mcp atelier --help
uv run --no-sync --project tools\atelier-mcp atelier styles
uv run --no-sync --project tools\atelier-mcp atelier handbook lighting
uv run --no-sync --project tools\atelier-mcp atelier discover --depth deep
```

- **MCP Server Entrypoint:** `uv run --no-sync --project tools\atelier-mcp atelier-mcp`
- **Blender Addon:** `tools\atelier-mcp\addon.py` (supports Blender 4.x / 5.x; also shares socket protocol with `tools\blender-mcp\addon.py`, only connect one MCP server at a time).

## 2. Included Workflow Skills (`tools\atelier-mcp\skills\`)

Read the relevant workflow skill file as needed during a project:
- `tools\atelier-mcp\skills\interior-discovery-intake.md` — 25-question client discovery & taste profile
- `tools\atelier-mcp\skills\interior-style-locking.md` — moodboard generation & palette/material locking
- `tools\atelier-mcp\skills\interior-plain-language-edit.md` — iterative L1–L4 scene edits with snapshots
- `tools\atelier-mcp\skills\interior-render-direction.md` — camera framing, Kelvin lighting, and 9-dimension quality gates
- `tools\atelier-mcp\skills\interior-construction-handoff.md` — SKU tracking, finish schedules, and contractor BoM
- `tools\atelier-mcp\skills\interior-video-research.md` — reference video / visual analysis workflow

## 3. Specialist Agent Personas (`tools\atelier-mcp\agents\`)

- `tools\atelier-mcp\agents\interior-designer.md` — primary interior designer persona enforcing handbook citations
- `tools\atelier-mcp\agents\style-historian.md` — style matching, historical references, and palette discipline

## 4. Design Handbook (`tools\atelier-mcp\docs\handbook\`)

Every numeric rule, clearance, Kelvin temperature, and reflectance target must be cited from the handbook before applying:
- **Core engineering & spatial chapters:** `codes.md`, `spatial.md`, `lighting.md`, `acoustics.md`, `materials.md`, `furniture.md`, `camera.md`, `styling.md`, `render-output.md`
- **Workspace & room-type guides (`space-types/`):** `small-office.md`, `bedroom.md`, `living-room.md`, `cafe-lounge.md`, `kitchen-dining.md`, `bathroom.md`, `restaurant.md`, `retail-boutique.md`
- **19 Style chapters (`styles/`):** e.g. `coworking-office.md`, `modern-minimal.md`, `muji-minimal.md`, `industrial-loft.md`, `scandinavian.md`, `mid-century-modern.md`, `japanese-wabi-sabi.md`, `quiet-luxury.md`
