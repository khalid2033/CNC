<#
.SYNOPSIS
    Launch Blender 5.2 with the Atelier (BlenderMCP) socket server auto-started on localhost:9876.
.PARAMETER BlendFile
    Optional path to a .blend file to open on startup.
.PARAMETER Port
    TCP port for BlenderMCPServer (default: 9876).
#>
param(
    [string]$BlendFile = "",
    [int]$Port = 9876
)

$RepoRoot = Split-Path -Parent $PSScriptRoot
$EnvJsonPath = Join-Path $RepoRoot "config\environment.json"
$BlenderExe = $null

if (Test-Path $EnvJsonPath) {
    try {
        $EnvData = Get-Content -Path $EnvJsonPath -Raw | ConvertFrom-Json
        if ($EnvData.blender -and $EnvData.blender.executable) {
            $Candidate = [string]$EnvData.blender.executable
            if (-not [System.IO.Path]::IsPathRooted($Candidate)) {
                $Candidate = Join-Path $RepoRoot $Candidate
            }
            if (Test-Path $Candidate) {
                $BlenderExe = $Candidate
            }
        }
    } catch {
        $BlenderExe = $null
    }
}

if (-not $BlenderExe) {
    $FoundBlenders = Get-ChildItem -Path "C:\Program Files\Blender Foundation\Blender *\blender.exe" -ErrorAction SilentlyContinue |
        Sort-Object {
            if ($_.Directory.Name -match '(\d+(?:\.\d+)*)') {
                try { [version]$Matches[1] } catch { [version]"0.0" }
            } else {
                [version]"0.0"
            }
        } -Descending
    if ($FoundBlenders -and $FoundBlenders.Count -gt 0) {
        $BlenderExe = $FoundBlenders[0].FullName
    }
}

if (-not $BlenderExe) {
    $Cmd = Get-Command blender -ErrorAction SilentlyContinue
    if ($Cmd) {
        $BlenderExe = $Cmd.Source
    }
}

if (-not $BlenderExe -or -not (Test-Path $BlenderExe)) {
    Write-Error "Blender executable not found. Install Blender or set blender.executable in config/environment.json."
    exit 1
}

$PyExpr = @"
import bpy

def _start_atelier_mcp():
    scene = getattr(bpy.context, "scene", None)
    if scene is None:
        return 0.5
    if hasattr(bpy.ops, "blendermcp"):
        scene.blendermcp_port = $Port
        if not getattr(scene, "blendermcp_server_running", False):
            bpy.ops.blendermcp.start_server()
            print(f"[Atelier MCP] Listening on localhost:{$Port}")
        return None
    return 0.5

bpy.app.timers.register(_start_atelier_mcp, first_interval=1.0)
"@

$ArgList = @()
if ($BlendFile -and (Test-Path $BlendFile)) {
    $ArgList += (Resolve-Path $BlendFile).Path
}
$ArgList += @("--python-expr", $PyExpr)

Start-Process -FilePath $BlenderExe -ArgumentList $ArgList
Write-Host "Blender 5.2 launched with Atelier MCP auto-start on localhost:$Port"
