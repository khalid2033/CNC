# CNC Interlocking Wood Assemblies

Parametric CO2 Laser CNC wood engineering workspace targeting **Ruida / RDWorks** (`1400.0 mm × 1400.0 mm` bed, `R2000` DXF), **build123d** CAD geometry, **Blender Cycles** photorealistic inspection, **Atelier MCP**, and **Antigravity** agent skills.

## Repository Layout

- `config/` — Machine constraints (`machine.json`), calibrated material & fastener tables (`materials.json`), and portable machine manifest template (`environment.example.json`). Local `config/environment.json` is auto-generated per workstation and ignored by Git.
- `designs/` — Parametric CAD source scripts, design specs, BOMs, assembly guides, and custom screen UI textures (`screen_*.png`).
- `exports/dxf/` — Final RDWorks-ready DXF cut sheets (tracked directly in Git so workshop laser PCs can pull & cut without Python or Blender).
- `exports/previews/` — 2D layer validation PNGs and 3D Blender assembly renders (tracked via **Git LFS**).
- `scripts/` — CAD/CAM pipeline helpers (`rdworks_export.py`, `kerf_comb.py`, `blender_preview.py`, `nest_fallback.py`, `vector_font.py`, `launch_blender_mcp.ps1`) plus multi-machine tooling (`setup_machine.ps1`, `fetch_assets.ps1`, `sync.ps1`).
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
  *(Includes a 25 MB size guard on non-LFS files before committing.)*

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
