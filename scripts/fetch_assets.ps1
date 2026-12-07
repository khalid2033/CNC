<#
.SYNOPSIS
    Download ambientCG 2K PBR texture packs and optionally regenerate CAD STLs/DXFs and Blender .blend scenes.
.PARAMETER Force
    Re-download and re-extract ambientCG texture packs even if already present.
.PARAMETER RegenerateCad
    Run designs/smart_desk_v1/build_desk_cad.py using .venv Python to regenerate STLs and raw DXFs.
.PARAMETER RegenerateBlend
    Run Blender in background mode to regenerate HEXOGROVE_v25_CAD_Assembly.blend and HEXOGROVE_v25_Luxury_Room.blend.
    Automatically runs build_desk_cad.py first if STL directories are missing.
#>
[CmdletBinding()]
param(
    [switch]$Force,
    [switch]$RegenerateCad,
    [switch]$RegenerateBlend
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$TexRoot = Join-Path $RepoRoot "designs\smart_desk_v1\textures"

if (-not (Test-Path $TexRoot)) {
    New-Item -ItemType Directory -Path $TexRoot -Force | Out-Null
}

function Resolve-BlenderExecutable {
    param([string]$RootPath)

    $EnvJsonPath = Join-Path $RootPath "config\environment.json"
    if (Test-Path $EnvJsonPath) {
        try {
            $EnvData = Get-Content -Path $EnvJsonPath -Raw | ConvertFrom-Json
            if ($EnvData.blender -and $EnvData.blender.executable) {
                $Candidate = [string]$EnvData.blender.executable
                if (-not [System.IO.Path]::IsPathRooted($Candidate)) {
                    $Candidate = Join-Path $RootPath $Candidate
                }
                if (Test-Path $Candidate) {
                    return $Candidate
                }
            }
        } catch {
            # Ignore invalid local environment.json and fall back to scan
        }
    }

    $Found = Get-ChildItem -Path "C:\Program Files\Blender Foundation\Blender *\blender.exe" -ErrorAction SilentlyContinue |
        Sort-Object {
            if ($_.Directory.Name -match '(\d+(?:\.\d+)*)') {
                try { [version]$Matches[1] } catch { [version]"0.0" }
            } else {
                [version]"0.0"
            }
        } -Descending
    if ($Found -and $Found.Count -gt 0) {
        return $Found[0].FullName
    }

    $Cmd = Get-Command blender -ErrorAction SilentlyContinue
    if ($Cmd) {
        return $Cmd.Source
    }
    return $null
}

$Packs = @(
    @{ Id = "Carpet016"; CheckFile = "Carpet016_2K-JPG_Color.jpg" },
    @{ Id = "Fabric061"; CheckFile = "Fabric061_2K-JPG_Color.jpg" },
    @{ Id = "Wood049";   CheckFile = "Wood049_2K-JPG_Color.jpg" },
    @{ Id = "Wood051";   CheckFile = "Wood051_2K-JPG_Color.jpg" }
)

Write-Host "=== Checking ambientCG 2K PBR texture packs ===" -ForegroundColor Cyan
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

foreach ($Pack in $Packs) {
    $PackId = $Pack.Id
    $DestDir = Join-Path $TexRoot $PackId
    $MarkerFile = Join-Path $DestDir $Pack.CheckFile

    if ((Test-Path $MarkerFile) -and (-not $Force)) {
        Write-Host "[OK] $PackId already present." -ForegroundColor Green
        continue
    }

    if (-not (Test-Path $DestDir)) {
        New-Item -ItemType Directory -Path $DestDir -Force | Out-Null
    }

    $Url = "https://ambientcg.com/get?file=${PackId}_2K-JPG.zip"
    $TempZip = Join-Path ([System.IO.Path]::GetTempPath()) ("cnc_" + $PackId + "_2K-JPG_" + [guid]::NewGuid().ToString("N") + ".zip")

    Write-Host "[Downloading] $PackId from $Url ..." -ForegroundColor Yellow
    try {
        Invoke-WebRequest -Uri $Url -OutFile $TempZip -UseBasicParsing -Headers @{ "User-Agent" = "CNC-Workspace-AssetFetcher/1.0" }
        Expand-Archive -Path $TempZip -DestinationPath $DestDir -Force
        if (-not (Test-Path $MarkerFile)) {
            throw "Expected file '$($Pack.CheckFile)' was not found after extracting $PackId."
        }
        Write-Host "[OK] Extracted $PackId -> $DestDir" -ForegroundColor Green
    } finally {
        if (Test-Path $TempZip) {
            Remove-Item -Path $TempZip -Force -ErrorAction SilentlyContinue
        }
    }
}

$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$StlAsmDir = Join-Path $RepoRoot "designs\smart_desk_v1\stl\assembled"
$StlExpDir = Join-Path $RepoRoot "designs\smart_desk_v1\stl\exploded"

$NeedStl = $false
if ($RegenerateBlend) {
    $AsmCount = 0
    $ExpCount = 0
    if (Test-Path $StlAsmDir) {
        $AsmCount = (Get-ChildItem -Path $StlAsmDir -Filter "*.stl" -File -ErrorAction SilentlyContinue | Measure-Object).Count
    }
    if (Test-Path $StlExpDir) {
        $ExpCount = (Get-ChildItem -Path $StlExpDir -Filter "*.stl" -File -ErrorAction SilentlyContinue | Measure-Object).Count
    }
    if (($AsmCount -eq 0) -or ($ExpCount -eq 0)) {
        $NeedStl = $true
        Write-Host "[Info] STL meshes missing for build_cad_blend.py; scheduling CAD regeneration first." -ForegroundColor Yellow
    }
}

if ($RegenerateCad -or $NeedStl) {
    if (-not (Test-Path $VenvPython)) {
        throw "Virtual environment Python not found at '$VenvPython'. Run .\scripts\setup_machine.ps1 first."
    }
    $CadScript = Join-Path $RepoRoot "designs\smart_desk_v1\build_desk_cad.py"
    Write-Host "=== Regenerating parametric CAD STLs and raw DXFs ===" -ForegroundColor Cyan
    & $VenvPython $CadScript
    if ($LASTEXITCODE -ne 0) {
        throw "build_desk_cad.py exited with code $LASTEXITCODE"
    }
}

if ($RegenerateBlend) {
    $BlenderExe = Resolve-BlenderExecutable -RootPath $RepoRoot
    if (-not $BlenderExe) {
        throw "Blender executable not found. Install Blender 5.x or set blender.executable in config/environment.json."
    }

    $CadBlendScript = Join-Path $RepoRoot "designs\smart_desk_v1\build_cad_blend.py"
    $LuxuryScript = Join-Path $RepoRoot "designs\smart_desk_v1\render_luxury_v2.py"

    Write-Host "=== Regenerating CAD Assembly .blend using $BlenderExe ===" -ForegroundColor Cyan
    & $BlenderExe --background --factory-startup --python $CadBlendScript
    if ($LASTEXITCODE -ne 0) {
        throw "build_cad_blend.py exited with code $LASTEXITCODE"
    }

    Write-Host "=== Regenerating Luxury Room .blend using $BlenderExe ===" -ForegroundColor Cyan
    & $BlenderExe --background --factory-startup --python $LuxuryScript
    if ($LASTEXITCODE -ne 0) {
        throw "render_luxury_v2.py exited with code $LASTEXITCODE"
    }
}

Write-Host "Asset fetch / regeneration complete." -ForegroundColor Green
