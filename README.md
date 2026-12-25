# CNC Interlocking Wood Assemblies

Parametric CO2 Laser CNC wood engineering workspace targeting **Ruida / RDWorks** (`1400.0 mm × 1400.0 mm` bed, `R2000` DXF), **build123d** CAD geometry, **Blender Cycles** photorealistic inspection, **Atelier MCP**, and **Antigravity** agent skills.

## Repository Layout

- `config/` — Machine constraints (`machine.json`), calibrated material & fastener tables (`materials.json`), portable machine manifest template (`environment.example.json`), and auto-updated multi-machine handoff state (`sync_state.json`). Local `config/environment.json` and `config/.machine_local.json` are generated per machine and ignored by Git.
- `designs/` — Parametric CAD source scripts, design specs, BOMs, assembly guides, and custom screen UI textures (`screen_*.png`).
- `exports/dxf/` — Final RDWorks-ready DXF cut sheets (tracked directly in Git so workshop laser PCs can pull & cut without Python or Blender).
- `exports/previews/` — 2D layer validation PNGs, 3D Blender assembly renders, and 3D `.glb` previews (tracked via **Git LFS**).
- `scripts/` — CAD/CAM pipeline helpers (`rdworks_export.py`, `kerf_comb.py`, `blender_preview.py`, `nest_fallback.py`, `vector_font.py`, `launch_blender_mcp.ps1`), Colab T4 helpers (`colab_hunyuan3d_t4.py`, `colab_blender_t4.py`), and multi-machine tooling (`setup_machine.ps1`, `fetch_assets.ps1`, `sync.ps1`, `check_machine_handoff.ps1`, `update_handoff.ps1`, `handoff_lib.ps1`).
- `tools/manifest.json` — Pinned upstream repositories and release binaries (`nestbolt`, `boxes`, `atelier-mcp`, `blender-mcp`, `slotify`, `lamina`, etc.) restored locally on setup.
- `.agents/skills/` — Project-specific CAD, RDWorks, interior design, architecture, and ergonomic workspace skills.

## New Machine Quickstart (Windows)

Prerequisites: **Git for Windows** (with **Git LFS**), **Python 3.12+**, and **[uv](https://docs.astral.sh/uv/)**.

1. **Clone the repository (with LFS previews):**
   ```powershell
   git clone https://github.com/<your-username>/CNC.git
   cd CNC
   ```

2. **Bootstrap the machine:**
   - **Full CAD + Blender + MCP workstation:**
     ```powershell
     .\scripts\setup_machine.ps1 -ConfigureMcp
     ```
     This creates `.venv` from `requirements-lock.txt`, clones & syncs all tools in `tools/manifest.json`, downloads `nestbolt`, fetches ambientCG 2K PBR textures (`Carpet016`, `Fabric061`, `Wood049`, `Wood051`), generates local `config/environment.json`, and registers the `atelier` MCP server in `%USERPROFILE%\.gemini\config\mcp_config.json`.
   - **Workshop laser PC only (RDWorks / DXF cutting):**
     ```powershell
     .\scripts\setup_machine.ps1 -Minimal
     ```
     Skips Python/tools/textures and leaves `exports/dxf/` ready for RDWorks.

## Daily Multi-Machine Sync

Use `scripts/sync.ps1` to stay synchronized across machines without conflicts or accidental giant commits:

- **Before starting work:**
  ```powershell
  .\scripts\sync.ps1 pull
  ```
- **Check local changes & LFS status:**
  ```powershell
  .\scripts\sync.ps1 status
  ```
- **After finishing work:**
  ```powershell
  .\scripts\sync.ps1 push -Message "Describe your CAD or config update"
  ```
  *(Includes a 25 MB size guard on non-LFS files, auto-updates `config/sync_state.json`, `SYNC_STATUS.md`, and `README.md`, and marks this machine acknowledged.)*
- **Check machine handoff status / set friendly PC label:**
  ```powershell
  .\scripts\check_machine_handoff.ps1 -AutoPull
  .\scripts\check_machine_handoff.ps1 -SetLabel "Workshop-PC"
  .\scripts\check_machine_handoff.ps1 -Ack
  ```

## Latest Update & Multi-Machine Handoff

<!-- SYNC_STATUS_START -->
> **Auto-updated on push** — See [SYNC_STATUS.md](SYNC_STATUS.md) for full details and per-machine instructions.

- **Last Update (UTC):** `2026-12-25T05:48:21Z` by `PC-639F` (`pc-639f76a5`)
- **Latest Summary:** Add Hexogrove companions CAD/DXF/renders, 3D GLB desk exporter, and Colab T4 MCP pipelines
- **Changed Areas (29 files):** Tools Manifest (tools/manifest.json), Environment Schema, CAD Source Scripts & Design Specs, Blender Scenes, Render Scripts & Textures, Production DXF Cut Files (RDWorks Ready), 2D / 3D Preview Renders (Git LFS), Antigravity Skills & Project Rules, Workspace Automation Scripts, Documentation & Repo Metadata

**Quick Catch-Up on Another Machine:**
```powershell
# Run on start of session (auto-pulls and shows exact catch-up steps if this is another PC):
.\scripts\check_machine_handoff.ps1 -AutoPull
.\scripts\setup_machine.ps1 -SkipAssets
.\scripts\setup_machine.ps1 -SkipTools -SkipAssets
.\scripts\fetch_assets.ps1
dir exports\dxf\*.dxf
```
<!-- SYNC_STATUS_END -->

## Regenerating PBR Textures, STLs & `.blend` Files

Heavy regenerable files (`*.blend`, `designs/*/stl/`, `designs/*/dxf_raw/`, `designs/*/dxf_nested/`, and ambientCG 2K texture packs) are excluded from Git to keep the repository fast and lightweight:

- **Download PBR texture packs only:**
  ```powershell
  .\scripts\fetch_assets.ps1
  ```
- **Rebuild CAD STLs & raw DXFs (`.venv` Python):**
  ```powershell
  .\scripts\fetch_assets.ps1 -RegenerateCad
  ```
- **Rebuild STLs (if missing) and regenerate `.blend` scenes (requires Blender 5.x):**
  ```powershell
  .\scripts\fetch_assets.ps1 -RegenerateBlend
  ```

## Free Cloud GPU Offload (Google Colab T4 via `colab-mcp`)

When working from a lightweight laptop, rendering multi-frame animations in the background, or generating free 3D meshes from reference photos (15 GB Tesla T4 VRAM), connect Antigravity to Colab using [`googlecolab/colab-mcp`](https://github.com/googlecolab/colab-mcp) (installed automatically by `.\scripts\setup_machine.ps1 -ConfigureMcp`):

- **Use Local GPU (`RTX 3060 Ti`)** for fast interactive CAD inspection and daily single-frame Blender Cycles OPTIX renders.
- **Use Colab Tesla T4** for:
  - **Free AI Image-to-3D (`scripts/colab_hunyuan3d_t4.py`):** Streams `Hunyuan3D-2mini-Turbo` in FP16 (~6.4 GB CPU RAM / ~4.35 GB VRAM) to convert reference images into watertight `.glb` / `.stl` meshes for Blender scenes or CNC laser slicing (`tools/lamina`).
  - **Remote Blender 5.2.3 OPTIX Rendering (`scripts/colab_blender_t4.py`):** Installs Blender 5.2.3 Linux headless, pulls the repo without LFS, fetches 2K textures, and renders Cycles OPTIX on T4 with lightweight `< 80 KB` JPEG previews.
