<#
.SYNOPSIS
    Shared helper functions for multi-machine change tracking, README auto-updating, and session handoff.
    Windows PowerShell 5.1 compatible. Uses UTF-8 (no BOM) and opaque hashed machine IDs safe for public repos.
#>

$Script:HandoffUtf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Read-Utf8Text {
    param([Parameter(Mandatory = $true)][string]$Path)
    return [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
}

function Write-Utf8NoBomText {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Content
    )
    $Parent = Split-Path -Parent $Path
    if ($Parent -and (-not (Test-Path $Parent))) {
        New-Item -ItemType Directory -Path $Parent -Force | Out-Null
    }
    [System.IO.File]::WriteAllText($Path, $Content, $Script:HandoffUtf8NoBom)
}

function Invoke-GitCapture {
    param([Parameter(Mandatory = $true)][string[]]$GitArgs)
    $PrevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $Output = & git @GitArgs 2>&1
        $Code = $LASTEXITCODE
        return [ordered]@{
            exit_code = $Code
            lines     = @($Output | ForEach-Object { [string]$_ })
        }
    } finally {
        $ErrorActionPreference = $PrevEap
    }
}

function Get-LocalMachineFingerprint {
    $CompName = [string]$env:COMPUTERNAME
    if ([string]::IsNullOrWhiteSpace($CompName)) {
        $CompName = [System.Environment]::MachineName
    }

    $MachineGuid = ""
    try {
        $Reg = Get-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Cryptography" -Name "MachineGuid" -ErrorAction SilentlyContinue
        if ($Reg -and $Reg.MachineGuid) {
            $MachineGuid = [string]$Reg.MachineGuid
        }
    } catch {
        $MachineGuid = ""
    }

    $Seed = ($CompName.Trim().ToUpperInvariant() + "|" + $MachineGuid.Trim().ToLowerInvariant())
    $Sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $Bytes = [System.Text.Encoding]::UTF8.GetBytes($Seed)
        $Hash = $Sha.ComputeHash($Bytes)
        $Hex = ([System.BitConverter]::ToString($Hash) -replace '-', '').ToLowerInvariant()
        return ("pc-" + $Hex.Substring(0, 8))
    } finally {
        $Sha.Dispose()
    }
}

function Get-DefaultMachineLabel {
    param([Parameter(Mandatory = $true)][string]$MachineId)
    $Suffix = $MachineId
    if ($MachineId.Length -ge 7 -and $MachineId.StartsWith("pc-")) {
        $Suffix = $MachineId.Substring(3, 4).ToUpperInvariant()
    } else {
        $Suffix = $MachineId.ToUpperInvariant()
    }
    return ("PC-" + $Suffix)
}

function Get-LocalMachineState {
    param([Parameter(Mandatory = $true)][string]$RepoRoot)
    $LocalPath = Join-Path $RepoRoot "config\.machine_local.json"
    if (-not (Test-Path $LocalPath)) {
        return $null
    }
    try {
        $Raw = Read-Utf8Text -Path $LocalPath
        if ([string]::IsNullOrWhiteSpace($Raw)) {
            return $null
        }
        return ($Raw | ConvertFrom-Json)
    } catch {
        return $null
    }
}

function Save-LocalMachineState {
    param(
        [Parameter(Mandatory = $true)][string]$RepoRoot,
        [Parameter(Mandatory = $true)][string]$MachineId,
        [string]$MachineLabel = "",
        [ValidateSet("full", "minimal", "uninitialized")]
        [string]$SetupMode = "uninitialized",
        [string]$LastSeenCommit = ""
    )

    if ([string]::IsNullOrWhiteSpace($MachineLabel)) {
        $MachineLabel = Get-DefaultMachineLabel -MachineId $MachineId
    }

    $Obj = [ordered]@{
        machine_id       = $MachineId
        machine_label    = $MachineLabel
        setup_mode       = $SetupMode
        last_seen_commit = $LastSeenCommit
        last_ack_utc     = ([System.DateTime]::UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ"))
    }

    $LocalPath = Join-Path $RepoRoot "config\.machine_local.json"
    $Json = $Obj | ConvertTo-Json -Depth 5
    Write-Utf8NoBomText -Path $LocalPath -Content ($Json + "`n")
    return $Obj
}

function Infer-SetupModeFromDisk {
    param([Parameter(Mandatory = $true)][string]$RepoRoot)
    $HasEnv = Test-Path (Join-Path $RepoRoot "config\environment.json")
    $HasVenv = Test-Path (Join-Path $RepoRoot ".venv\Scripts\python.exe")
    if ($HasEnv -and $HasVenv) {
        return "full"
    }
    if ($HasEnv) {
        return "minimal"
    }
    return "uninitialized"
}

function Get-GitNameStatusEntries {
    param([string[]]$Lines)
    $Entries = New-Object System.Collections.ArrayList
    foreach ($Line in $Lines) {
        if ([string]::IsNullOrWhiteSpace($Line)) { continue }
        $Trimmed = $Line.Trim()
        $Parts = $Trimmed -split "`t"
        if ($Parts.Count -lt 2) { continue }

        $Code = $Parts[0].Trim()
        $StatusWord = "M"
        $PathVal = ""
        if ($Code.StartsWith("R") -and $Parts.Count -ge 3) {
            $StatusWord = "R"
            $PathVal = $Parts[2].Trim()
        } elseif ($Code.StartsWith("C") -and $Parts.Count -ge 3) {
            $StatusWord = "A"
            $PathVal = $Parts[2].Trim()
        } else {
            $StatusWord = $Code.Substring(0, 1).ToUpperInvariant()
            $PathVal = $Parts[1].Trim()
        }

        $PathVal = ($PathVal.Trim('"') -replace '\\', '/')
        if ([string]::IsNullOrWhiteSpace($PathVal)) { continue }

        [void]$Entries.Add([ordered]@{
            status = $StatusWord
            path   = $PathVal
        })
    }
    return ,$Entries.ToArray()
}

function Get-ChangeAnalysis {
    param([array]$ChangedEntries)

    $CategoryOrder = @(
        "dependencies",
        "tools",
        "environment_schema",
        "machine_materials_config",
        "cad_scripts",
        "blender_render_assets",
        "dxf_exports",
        "preview_renders",
        "agent_skills_rules",
        "scripts_automation",
        "docs_specs"
    )

    $CategoryFiles = [ordered]@{}
    foreach ($Cat in $CategoryOrder) {
        $CategoryFiles[$Cat] = New-Object System.Collections.ArrayList
    }

    $FilteredChanges = New-Object System.Collections.ArrayList
    $SeenPaths = @{}

    foreach ($Item in $ChangedEntries) {
        if ($null -eq $Item) { continue }
        $P = ([string]$Item.path -replace '\\', '/').Trim()
        if ([string]::IsNullOrWhiteSpace($P)) { continue }

        # Exclude auto-generated handoff files from triggering rebuild warnings
        if ($P -eq "config/sync_state.json" -or $P -eq "SYNC_STATUS.md") {
            continue
        }

        $StatusVal = [string]$Item.status
        if (-not $SeenPaths.ContainsKey($P)) {
            $SeenPaths[$P] = $true
            [void]$FilteredChanges.Add([ordered]@{
                status = $StatusVal
                path   = $P
            })
        }

        $CatName = "docs_specs"
        if ($P -eq "requirements.txt" -or $P -eq "requirements-lock.txt") {
            $CatName = "dependencies"
        } elseif ($P -eq "tools/manifest.json") {
            $CatName = "tools"
        } elseif ($P -eq "config/environment.example.json") {
            $CatName = "environment_schema"
        } elseif ($P -eq "config/machine.json" -or $P -eq "config/materials.json") {
            $CatName = "machine_materials_config"
        } elseif ($P -like "exports/dxf/*") {
            $CatName = "dxf_exports"
        } elseif ($P -like "exports/previews/*") {
            $CatName = "preview_renders"
        } elseif ($P -like ".agents/*" -or $P -eq "AGENTS.md") {
            $CatName = "agent_skills_rules"
        } elseif ($P -eq "scripts/fetch_assets.ps1" -or $P -eq "scripts/blender_preview.py" -or ($P -match '^designs/[^/]+/.*blend.*\.py$') -or ($P -match '^designs/[^/]+/render_.*\.py$') -or ($P -match '^designs/[^/]+/textures/')) {
            $CatName = "blender_render_assets"
        } elseif (($P -match '^designs/[^/]+/.*cad.*\.py$') -or ($P -match '^designs/[^/]+/interlocking_.*\.py$') -or ($P -match '^designs/[^/]+/.*\.json$') -or ($P -match '^designs/[^/]+/.*\.py$')) {
            $CatName = "cad_scripts"
        } elseif ($P -match '^scripts/.*\.(ps1|py)$') {
            $CatName = "scripts_automation"
        } else {
            $CatName = "docs_specs"
        }

        if (-not $CategoryFiles[$CatName].Contains($P)) {
            [void]$CategoryFiles[$CatName].Add($P)
        }
    }

    $ActiveCategories = New-Object System.Collections.ArrayList
    $CleanCategoryFiles = [ordered]@{}
    foreach ($Cat in $CategoryOrder) {
        if ($CategoryFiles[$Cat].Count -gt 0) {
            [void]$ActiveCategories.Add($Cat)
            $CleanCategoryFiles[$Cat] = @($CategoryFiles[$Cat].ToArray())
        }
    }

    $Actions = New-Object System.Collections.ArrayList
    $AddedActionIds = @{}

    function Add-HandoffAction {
        param([string]$Id, [string]$Scope, [string]$Reason, [string]$Command)
        if (-not $AddedActionIds.ContainsKey($Id)) {
            $AddedActionIds[$Id] = $true
            [void]$Actions.Add([ordered]@{
                id      = $Id
                scope   = $Scope
                reason  = $Reason
                command = $Command
            })
        }
    }

    Add-HandoffAction -Id "sync_pull" -Scope "all" -Reason "Pull latest commits and Git LFS previews" -Command ".\scripts\sync.ps1 pull"

    if ($CleanCategoryFiles.Contains("dependencies")) {
        Add-HandoffAction -Id "update_python_deps" -Scope "full" -Reason "Python dependencies changed — update .venv packages" -Command "uv pip install --python .venv\Scripts\python.exe -r requirements-lock.txt"
    }
    if ($CleanCategoryFiles.Contains("tools")) {
        Add-HandoffAction -Id "sync_tools" -Scope "full" -Reason "Tools manifest changed — clone/sync updated tools and MCP servers" -Command ".\scripts\setup_machine.ps1 -SkipAssets"
    }
    if ($CleanCategoryFiles.Contains("environment_schema")) {
        Add-HandoffAction -Id "refresh_env_json" -Scope "all" -Reason "Environment schema template changed — refresh local config/environment.json" -Command ".\scripts\setup_machine.ps1 -SkipTools -SkipAssets"
    }
    if ($CleanCategoryFiles.Contains("blender_render_assets")) {
        Add-HandoffAction -Id "fetch_textures" -Scope "full" -Reason "Textures or Blender render scripts updated" -Command ".\scripts\fetch_assets.ps1"
        Add-HandoffAction -Id "regenerate_blend" -Scope "optional" -Reason "Regenerate local .blend scenes if working in Blender" -Command ".\scripts\fetch_assets.ps1 -RegenerateBlend"
    }
    if ($CleanCategoryFiles.Contains("cad_scripts") -or $CleanCategoryFiles.Contains("machine_materials_config")) {
        Add-HandoffAction -Id "regenerate_cad" -Scope "optional" -Reason "CAD scripts or kerf/material specs updated — regenerate local STLs and raw DXFs if needed" -Command ".\scripts\fetch_assets.ps1 -RegenerateCad"
    }
    if ($CleanCategoryFiles.Contains("dxf_exports")) {
        Add-HandoffAction -Id "cut_ready_dxf" -Scope "all" -Reason "New/updated production DXF files ready for RDWorks (no rebuild needed on Workshop PC)" -Command "dir exports\dxf\*.dxf"
    }
    if ($CleanCategoryFiles.Contains("agent_skills_rules")) {
        Add-HandoffAction -Id "skills_rules_updated" -Scope "all" -Reason "Agent skills or AGENTS.md rules updated" -Command "# Active automatically in Antigravity on next session"
    }

    return [ordered]@{
        categories       = @($ActiveCategories.ToArray())
        category_files   = $CleanCategoryFiles
        required_actions = @($Actions.ToArray())
        changed_files    = @($FilteredChanges.ToArray())
    }
}

function Get-CategoryDisplayTitle {
    param([Parameter(Mandatory = $true)][string]$Category)
    switch ($Category) {
        "dependencies"             { return "Python Dependencies" }
        "tools"                    { return "Tools Manifest (tools/manifest.json)" }
        "environment_schema"       { return "Environment Schema" }
        "machine_materials_config" { return "Machine / Material & Kerf Config" }
        "cad_scripts"              { return "CAD Source Scripts & Design Specs" }
        "blender_render_assets"    { return "Blender Scenes, Render Scripts & Textures" }
        "dxf_exports"              { return "Production DXF Cut Files (RDWorks Ready)" }
        "preview_renders"          { return "2D / 3D Preview Renders (Git LFS)" }
        "agent_skills_rules"       { return "Antigravity Skills & Project Rules" }
        "scripts_automation"       { return "Workspace Automation Scripts" }
        "docs_specs"               { return "Documentation & Repo Metadata" }
        default                    { return $Category }
    }
}
