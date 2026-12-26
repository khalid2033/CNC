<#
.SYNOPSIS
    Bootstrap a Windows workstation (or minimal workshop laser PC) for the CNC Wood Assemblies workspace.
.PARAMETER Minimal
    Workshop PC mode: skip Python .venv, tools/, and Blender assets; only hydrate LFS and generate config/environment.json.
.PARAMETER SkipTools
    Skip cloning/syncing third-party repositories and binaries from tools/manifest.json.
.PARAMETER SkipAssets
    Skip downloading ambientCG PBR texture packs via scripts/fetch_assets.ps1.
.PARAMETER SkipBlender
    Colab T4 mode: skip Blender-only tools (blender-mcp, blender-woodworking-addon) and local ambientCG PBR textures.
.PARAMETER ConfigureMcp
    Register or update the workspace-scoped "atelier" MCP plugin in .agents\plugins\cnc-atelier\.
.PARAMETER MachineLabel
    Optional custom friendly label for this machine in config/.machine_local.json.
#>
[CmdletBinding()]
param(
    [switch]$Minimal,
    [switch]$SkipTools,
    [switch]$SkipAssets,
    [switch]$SkipBlender,
    [switch]$ConfigureMcp,
    [string]$MachineLabel = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
. (Join-Path $PSScriptRoot "handoff_lib.ps1")

function Get-CommandVersionLine {
    param(
        [string]$ExeName,
        [string[]]$ArgList
    )
    $Cmd = Get-Command $ExeName -ErrorAction SilentlyContinue
    if (-not $Cmd) { return $null }
    try {
        $Out = & $Cmd.Source @ArgList 2>&1 | Select-Object -First 1
        return [ordered]@{
            path    = $Cmd.Source
            version = ([string]$Out).Trim()
        }
    } catch {
        return [ordered]@{
            path    = $Cmd.Source
            version = $null
        }
    }
}

function Get-BlenderInfo {
    $Exe = $null
    $Found = Get-ChildItem -Path "C:\Program Files\Blender Foundation\Blender *\blender.exe" -ErrorAction SilentlyContinue |
        Sort-Object {
            if ($_.Directory.Name -match '(\d+(?:\.\d+)*)') {
                try { [version]$Matches[1] } catch { [version]"0.0" }
            } else {
                [version]"0.0"
            }
        } -Descending
    if ($Found -and $Found.Count -gt 0) {
        $Exe = $Found[0].FullName
    } else {
        $Cmd = Get-Command blender -ErrorAction SilentlyContinue
        if ($Cmd) { $Exe = $Cmd.Source }
    }

    $Ver = $null
    if ($Exe -and (Test-Path $Exe)) {
        try {
            $RawVer = (& $Exe --version 2>$null | Select-Object -First 1)
            if ($RawVer -match 'Blender\s+(.+)$') {
                $Ver = $Matches[1].Trim()
            } else {
                $Ver = ([string]$RawVer).Trim()
            }
        } catch {
            $Ver = $null
        }
    }

    $GpuName = $null
    $Backend = "CPU"
    $NvidiaSmi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
    if ($NvidiaSmi) {
        try {
            $GpuLine = (& $NvidiaSmi.Source --query-gpu=name --format=csv,noheader 2>$null | Select-Object -First 1)
            if (-not [string]::IsNullOrWhiteSpace($GpuLine)) {
                $GpuName = $GpuLine.Trim()
                if ($GpuName -match 'RTX') {
                    $Backend = "OPTIX"
                } else {
                    $Backend = "CUDA"
                }
            }
        } catch {
            $GpuName = $null
            $Backend = "CPU"
        }
    }

    return [ordered]@{
        executable = $Exe
        version    = $Ver
        gpu        = [ordered]@{
            name           = $GpuName
            cycles_backend = $Backend
            verified       = $false
        }
    }
}

function Write-EnvironmentJson {
    param(
        [string]$RootPath,
        [string]$VenvPythonPath
    )

    $VenvPyVer = $null
    $PkgMap = [ordered]@{}
    if ($VenvPythonPath -and (Test-Path $VenvPythonPath)) {
        try {
            $VerOut = (& $VenvPythonPath --version 2>&1 | Select-Object -First 1)
            if ($VerOut -match 'Python\s+(.+)$') { $VenvPyVer = $Matches[1].Trim() }
        } catch { }

        $TrackedPkgs = @(
            "build123d", "ezdxf", "vpype", "vpype-dxf", "deduplicate", "shapely",
            "trimesh", "matplotlib", "svgwrite", "svgpathtools", "numpy", "pillow",
            "rectpack", "boxes", "scipy", "networkx", "rtree", "py3dbp", "pymoo", "bd-warehouse"
        )
        $UvCmd = Get-Command uv -ErrorAction SilentlyContinue
        $FreezeLines = @()
        if ($UvCmd) {
            try { $FreezeLines = uv pip list --python $VenvPythonPath --format=freeze 2>$null } catch { }
        } else {
            try { $FreezeLines = & $VenvPythonPath -m pip list --format=freeze 2>$null } catch { }
        }
        $Installed = @{}
        foreach ($Line in $FreezeLines) {
            if ($Line -match '^([^=]+)==(.+)$') {
                $Installed[$Matches[1].Trim().ToLowerInvariant()] = $Matches[2].Trim()
            }
        }
        foreach ($Pkg in $TrackedPkgs) {
            $Key = $Pkg.ToLowerInvariant()
            if ($Installed.ContainsKey($Key)) {
                $PkgMap[$Pkg] = $Installed[$Key]
            }
        }
    }

    $NodeInfo = Get-CommandVersionLine -ExeName "node" -ArgList @("--version")
    $NpmInfo = Get-CommandVersionLine -ExeName "npm" -ArgList @("--version")
    $GitInfo = Get-CommandVersionLine -ExeName "git" -ArgList @("--version")
    if ($GitInfo -and $GitInfo.version -match 'git version\s+(.+)$') {
        $GitInfo.version = $Matches[1].Trim()
    }
    $UvInfo = Get-CommandVersionLine -ExeName "uv" -ArgList @("--version")
    if ($UvInfo -and $UvInfo.version -match '^uv\s+(\S+)') {
        $UvInfo.version = $Matches[1].Trim()
    }
    $PyInfo = Get-CommandVersionLine -ExeName "python" -ArgList @("--version")
    if ($PyInfo -and $PyInfo.version -match 'Python\s+(.+)$') {
        $PyInfo.version = $Matches[1].Trim()
    }

    $BlenderInfo = Get-BlenderInfo

    $EnvObj = [ordered]@{
        os           = "Windows"
        project_root = $RootPath
        system_tools = [ordered]@{
            python_system = $PyInfo
            uv            = $UvInfo
            git           = $GitInfo
            node          = $NodeInfo
            npm           = $NpmInfo
            cargo         = (Get-CommandVersionLine -ExeName "cargo" -ArgList @("--version"))
            openscad      = (Get-CommandVersionLine -ExeName "openscad" -ArgList @("--version"))
        }
        venv         = [ordered]@{
            python_path    = $VenvPythonPath
            python_version = $VenvPyVer
            packages       = $PkgMap
        }
        blender      = $BlenderInfo
        tools        = [ordered]@{
            boxes                        = [ordered]@{ repo_path = "tools\boxes"; cli_path = ".venv\Scripts\boxes.exe" }
            slotify                      = [ordered]@{ repo_path = "tools\slotify"; usage = "PYTHONPATH=tools\slotify .venv\Scripts\python.exe -c `"import step2kit`"" }
            lamina                       = [ordered]@{ repo_path = "tools\lamina"; usage = "uv run --project tools\lamina lamina3d" }
            nestbolt                     = [ordered]@{ dir = "tools\nestbolt"; cli_path = "tools\nestbolt\nestbolt.exe"; mcp_path = "tools\nestbolt\nestbolt-mcp.exe" }
            deepnest                     = [ordered]@{ repo_path = "tools\deepnest"; role = "reference_and_optional_gui" }
            laser_joints                 = [ordered]@{ repo_path = "tools\laser-joints"; role = "js_reference" }
            blender_mcp                  = [ordered]@{ repo_path = "tools\blender-mcp"; category = "interior_3d_mcp"; usage = "uv run --no-sync --project tools\blender-mcp mcp-for-blender" }
            atelier_mcp                  = [ordered]@{
                repo_path             = "tools\atelier-mcp"
                category              = "interior_3d_mcp"
                executable            = "tools\atelier-mcp\.venv\Scripts\atelier-mcp.exe"
                mcp_server_name       = "atelier"
                mcp_config_path       = ".agents\plugins\cnc-atelier\mcp_config.json"
                port                  = 9876
                launcher_script       = "scripts\launch_blender_mcp.ps1"
            }
            colab_mcp                    = [ordered]@{
                repo_path       = "tools\colab-mcp"
                category        = "cloud_gpu_mcp"
                executable      = "tools\colab-mcp\.venv\Scripts\colab-mcp.exe"
                mcp_server_name = "colab"
                scripts         = @("scripts\colab_hunyuan3d_t4.py", "scripts\colab_blender_t4.py")
            }
            architectural_concept_design = [ordered]@{ repo_path = "tools\architectural-concept-design"; category = "interior_3d_mcp" }
            roomsmith                    = [ordered]@{ repo_path = "tools\roomsmith"; category = "interior_3d_mcp" }
            furniture_kit                = [ordered]@{ repo_path = "tools\furniture-kit"; category = "cnc_parametric_furniture" }
            room_layout_optimizer        = [ordered]@{ repo_path = "tools\room-layout-optimizer"; category = "space_optimization" }
            layoutvlm                    = [ordered]@{ repo_path = "tools\layoutvlm"; category = "space_optimization" }
            opendesk                     = [ordered]@{ repo_path = "tools\opendesk"; category = "cnc_parametric_furniture" }
            standesk                     = [ordered]@{ repo_path = "tools\standesk"; category = "cnc_parametric_furniture" }
            quackworks                   = [ordered]@{ repo_path = "tools\quackworks"; category = "cnc_parametric_furniture" }
            awesome_open_hardware_furniture = [ordered]@{ repo_path = "tools\awesome-open-hardware-furniture"; category = "cnc_parametric_furniture" }
            blender_woodworking_addon    = [ordered]@{ repo_path = "tools\blender-woodworking-addon"; category = "cnc_parametric_furniture" }
        }
    }

    $EnvOutPath = Join-Path $RootPath "config\environment.json"
    $JsonText = $EnvObj | ConvertTo-Json -Depth 10
    [System.IO.File]::WriteAllText($EnvOutPath, $JsonText, $Utf8NoBom)
    Write-Host "[OK] Generated machine manifest: $EnvOutPath" -ForegroundColor Green
}

Push-Location $RepoRoot
try {
    # Always hydrate Git LFS previews when git + git-lfs + remote exist
    $HasGit = $null -ne (Get-Command git -ErrorAction SilentlyContinue)
    $HasLfs = $null -ne (Get-Command git-lfs -ErrorAction SilentlyContinue)
    if ($HasGit -and $HasLfs -and (Test-Path (Join-Path $RepoRoot ".git"))) {
        $Remotes = git remote 2>$null
        if ($Remotes) {
            Write-Host "=== Pulling Git LFS assets ===" -ForegroundColor Cyan
            git lfs pull
        }
    }

    $VenvDir = Join-Path $RepoRoot ".venv"
    $VenvPython = Join-Path $VenvDir "Scripts\python.exe"

    if ($Minimal) {
        Write-Host "=== Minimal Workshop Setup ===" -ForegroundColor Cyan
        $ExistingVenvPy = $null
        if (Test-Path $VenvPython) { $ExistingVenvPy = $VenvPython }
        Write-EnvironmentJson -RootPath $RepoRoot -VenvPythonPath $ExistingVenvPy
        $HeadSha = ""
        if ($HasGit -and (Test-Path (Join-Path $RepoRoot ".git"))) {
            $HeadRes = Invoke-GitCapture -GitArgs @("rev-parse", "HEAD")
            if ($HeadRes.exit_code -eq 0 -and $HeadRes.lines.Count -gt 0) {
                $HeadSha = $HeadRes.lines[0].Trim()
            }
        }
        $MId = Get-LocalMachineFingerprint
        $PrevLocal = Get-LocalMachineState -RepoRoot $RepoRoot
        $UseLabel = $MachineLabel
        if ([string]::IsNullOrWhiteSpace($UseLabel) -and $PrevLocal -and $PrevLocal.machine_label) {
            $UseLabel = [string]$PrevLocal.machine_label
        }
        [void](Save-LocalMachineState -RepoRoot $RepoRoot -MachineId $MId -MachineLabel $UseLabel -SetupMode "minimal" -LastSeenCommit $HeadSha)
        Write-Host "Workshop setup complete. Ready-to-cut DXF files are in: $RepoRoot\exports\dxf" -ForegroundColor Green
        return
    }

    # 1. Verify git and uv
    if (-not $HasGit) {
        throw "git is required. Install Git for Windows first."
    }
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        Write-Host "uv is not installed. Install uv with:" -ForegroundColor Red
        Write-Host '  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"' -ForegroundColor Yellow
        exit 1
    }

    # 2. Create .venv & install Python dependencies
    if (-not (Test-Path $VenvPython)) {
        Write-Host "=== Creating Python 3.12 .venv ===" -ForegroundColor Cyan
        uv venv --python 3.12 $VenvDir
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to create Python 3.12 .venv with uv."
        }
    } else {
        Write-Host "[OK] .venv already exists." -ForegroundColor Green
    }

    $LockFile = Join-Path $RepoRoot "requirements-lock.txt"
    $ReqFile = Join-Path $RepoRoot "requirements.txt"
    Write-Host "=== Installing Python dependencies into .venv ===" -ForegroundColor Cyan
    $InstalledOk = $false
    if (Test-Path $LockFile) {
        uv pip install --python $VenvPython -r $LockFile
        if ($LASTEXITCODE -eq 0) {
            $InstalledOk = $true
        } else {
            Write-Warning "requirements-lock.txt install returned $LASTEXITCODE; falling back to requirements.txt..."
        }
    }
    if (-not $InstalledOk) {
        if (-not (Test-Path $ReqFile)) {
            throw "Neither requirements-lock.txt nor requirements.txt succeeded."
        }
        uv pip install --python $VenvPython -r $ReqFile
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to install dependencies from requirements.txt."
        }
    }

    # 3. Restore tools from tools/manifest.json
    if (-not $SkipTools) {
        $ManifestPath = Join-Path $RepoRoot "tools\manifest.json"
        if (-not (Test-Path $ManifestPath)) {
            throw "tools/manifest.json not found at $ManifestPath"
        }
        $Manifest = Get-Content -Path $ManifestPath -Raw | ConvertFrom-Json
        $ToolsDir = Join-Path $RepoRoot "tools"
        $BlenderOnlyTools = @("blender-mcp", "blender-woodworking-addon")

        Write-Host "=== Restoring tools from tools/manifest.json ===" -ForegroundColor Cyan
        foreach ($Repo in $Manifest.git_repos) {
            if ($SkipBlender -and ($BlenderOnlyTools -contains $Repo.name)) {
                Write-Host "[SKIP] tools\$($Repo.name) (-SkipBlender)" -ForegroundColor DarkGray
                continue
            }
            $Dest = Join-Path $ToolsDir $Repo.name
            if (-not (Test-Path $Dest)) {
                Write-Host "[Cloning] $($Repo.name) ($($Repo.branch))..." -ForegroundColor Yellow
                $CloneRes = Invoke-GitCapture -GitArgs @("clone", "--depth", "1", "--branch", $Repo.branch, $Repo.url, $Dest)
                if ($CloneRes.exit_code -ne 0) {
                    Write-Host ($CloneRes.lines -join "`n") -ForegroundColor Red
                    throw "Failed to clone $($Repo.url)"
                }
                if ($Repo.commit) {
                    $RevRes = Invoke-GitCapture -GitArgs @("-C", $Dest, "rev-parse", "HEAD")
                    $CurrentSha = if ($RevRes.lines.Count -gt 0) { $RevRes.lines[0].Trim() } else { "" }
                    if ($CurrentSha -ne $Repo.commit) {
                        $FetchRes = Invoke-GitCapture -GitArgs @("-C", $Dest, "fetch", "--depth", "1", "origin", $Repo.commit)
                        if ($FetchRes.exit_code -ne 0) {
                            [void](Invoke-GitCapture -GitArgs @("-C", $Dest, "fetch", "origin"))
                        }
                        $CoRes = Invoke-GitCapture -GitArgs @("-C", $Dest, "checkout", $Repo.commit)
                        if ($CoRes.exit_code -ne 0) {
                            Write-Host ($CoRes.lines -join "`n") -ForegroundColor Red
                            throw "Failed to checkout pinned commit $($Repo.commit) for $($Repo.name)"
                        }
                    }
                }
            } else {
                Write-Host "[OK] tools\$($Repo.name) already present." -ForegroundColor Green
            }

            if ($Repo.PSObject.Properties["editable_pip"] -and $Repo.editable_pip) {
                Write-Host "[Installing editable] tools\$($Repo.name)..." -ForegroundColor Cyan
                uv pip install --python $VenvPython --no-deps -e $Dest
                if ($LASTEXITCODE -ne 0) {
                    throw "Failed editable install for $($Repo.name)"
                }
            }

            if ($Repo.PSObject.Properties["uv_sync"] -and $Repo.uv_sync) {
                Write-Host "[Syncing uv env] tools\$($Repo.name)..." -ForegroundColor Cyan
                uv sync --project $Dest
                if ($LASTEXITCODE -ne 0) {
                    throw "uv sync failed for $($Repo.name)"
                }
            }
        }

        # Download binary releases (e.g. Nestbolt)
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        foreach ($Bin in $Manifest.binary_releases) {
            $BinDir = Join-Path $ToolsDir $Bin.name
            $ExpectedExe = Join-Path $BinDir $Bin.expected_exe
            if (Test-Path $ExpectedExe) {
                Write-Host "[OK] tools\$($Bin.name)\$($Bin.expected_exe) already present." -ForegroundColor Green
                continue
            }

            if (-not (Test-Path $BinDir)) {
                New-Item -ItemType Directory -Path $BinDir -Force | Out-Null
            }

            $ApiUrl = "https://api.github.com/repos/$($Bin.github_repo)/releases/tags/$($Bin.tag)"
            Write-Host "[Downloading] $($Bin.name) $($Bin.tag) from GitHub Releases..." -ForegroundColor Yellow
            $Release = Invoke-RestMethod -Uri $ApiUrl -UseBasicParsing -Headers @{ "User-Agent" = "CNC-Workspace-Setup/1.0" }
            $Asset = $Release.assets | Where-Object { $_.name -match $Bin.asset_regex } | Select-Object -First 1
            if (-not $Asset) {
                throw "No release asset matching '$($Bin.asset_regex)' found in $ApiUrl"
            }

            $TempZip = Join-Path ([System.IO.Path]::GetTempPath()) ("cnc_" + $Bin.name + "_" + [guid]::NewGuid().ToString("N") + ".zip")
            try {
                Invoke-WebRequest -Uri $Asset.browser_download_url -OutFile $TempZip -UseBasicParsing -Headers @{ "User-Agent" = "CNC-Workspace-Setup/1.0" }
                Expand-Archive -Path $TempZip -DestinationPath $BinDir -Force
                if (-not (Test-Path $ExpectedExe)) {
                    $FoundExe = Get-ChildItem -Path $BinDir -Filter $Bin.expected_exe -Recurse -File | Select-Object -First 1
                    if ($FoundExe -and ($FoundExe.DirectoryName -ne $BinDir)) {
                        Get-ChildItem -Path $FoundExe.DirectoryName -Force | Move-Item -Destination $BinDir -Force
                    }
                }
                if (-not (Test-Path $ExpectedExe)) {
                    throw "Expected binary '$ExpectedExe' missing after extracting $($Asset.name)"
                }
                Write-Host "[OK] Installed $($Bin.name) -> $BinDir" -ForegroundColor Green
            } finally {
                if (Test-Path $TempZip) {
                    Remove-Item -Path $TempZip -Force -ErrorAction SilentlyContinue
                }
            }
        }
    }

    # 4. Fetch ambientCG PBR textures
    if ((-not $SkipAssets) -and (-not $SkipBlender)) {
        & (Join-Path $PSScriptRoot "fetch_assets.ps1")
    } elseif ($SkipBlender) {
        Write-Host "[SKIP] Local ambientCG PBR textures (-SkipBlender; fetched directly inside Colab T4)." -ForegroundColor DarkGray
    }

    # 5. Generate local config/environment.json
    Write-EnvironmentJson -RootPath $RepoRoot -VenvPythonPath $VenvPython

    # 6. Configure workspace-scoped Atelier MCP plugin if requested
    if ($ConfigureMcp) {
        $PluginDir = Join-Path $RepoRoot ".agents\plugins\cnc-atelier"
        $PluginManifestPath = Join-Path $PluginDir "plugin.json"
        $McpPath = Join-Path $PluginDir "mcp_config.json"
        if (-not (Test-Path $PluginDir)) {
            New-Item -ItemType Directory -Path $PluginDir -Force | Out-Null
        }

        if (-not (Test-Path $PluginManifestPath)) {
            $ManifestObj = [ordered]@{
                name        = "cnc-atelier"
                displayName = "CNC Atelier MCP"
                version     = "1.0.0"
                description = "Project-scoped Atelier Blender 5.2 and interior design MCP server for the CNC workspace."
            }
            [System.IO.File]::WriteAllText($PluginManifestPath, ($ManifestObj | ConvertTo-Json -Depth 5), $Utf8NoBom)
        }

        $Cfg = $null
        if (Test-Path $McpPath) {
            $RawMcp = Get-Content -Path $McpPath -Raw
            if (-not [string]::IsNullOrWhiteSpace($RawMcp)) {
                $Cfg = $RawMcp | ConvertFrom-Json
            }
        }
        if (-not $Cfg) {
            $Cfg = [pscustomobject]@{ mcpServers = [pscustomobject]@{} }
        }
        if (-not $Cfg.PSObject.Properties["mcpServers"]) {
            $Cfg | Add-Member -MemberType NoteProperty -Name "mcpServers" -Value ([pscustomobject]@{})
        }

        $AtelierPython = Join-Path $RepoRoot "tools\atelier-mcp\.venv\Scripts\python.exe"
        $AtelierExe = Join-Path $RepoRoot "tools\atelier-mcp\.venv\Scripts\atelier-mcp.exe"
        if (Test-Path $AtelierPython) {
            $AtelierCmd = $AtelierPython
            $AtelierArgs = @("-m", "atelier.server")
        } else {
            $AtelierCmd = $AtelierExe
            $AtelierArgs = @()
        }
        $AtelierEntry = [pscustomobject]@{
            command  = $AtelierCmd
            args     = $AtelierArgs
            disabled = $false
            env      = [pscustomobject]@{
                DISABLE_TELEMETRY = "true"
                PYTHONUTF8        = "1"
            }
        }
        $Cfg.mcpServers | Add-Member -MemberType NoteProperty -Name "atelier" -Value $AtelierEntry -Force
        $McpJson = $Cfg | ConvertTo-Json -Depth 10
        [System.IO.File]::WriteAllText($McpPath, $McpJson, $Utf8NoBom)
        Write-Host "[OK] Updated workspace-scoped 'atelier' MCP plugin in $McpPath -> $AtelierCmd" -ForegroundColor Green

        # Register colab-mcp (update existing global plugin if present to avoid duplicate collision, else create workspace-scoped plugin)
        $ColabExe = Join-Path $RepoRoot "tools\colab-mcp\.venv\Scripts\colab-mcp.exe"
        $GlobalColabDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\colab-mcp"
        $GlobalColabManifest = Join-Path $GlobalColabDir "plugin.json"
        $WorkspaceColabDir = Join-Path $RepoRoot ".agents\plugins\colab-mcp"

        if (Test-Path $GlobalColabManifest) {
            $ColabTargetDir = $GlobalColabDir
            $ColabScopeLabel = "global"
        } else {
            $ColabTargetDir = $WorkspaceColabDir
            $ColabScopeLabel = "workspace-scoped"
        }

        if (-not (Test-Path $ColabTargetDir)) {
            New-Item -ItemType Directory -Path $ColabTargetDir -Force | Out-Null
        }

        $ColabManifestPath = Join-Path $ColabTargetDir "plugin.json"
        $ColabMcpPath = Join-Path $ColabTargetDir "mcp_config.json"
        if (-not (Test-Path $ColabManifestPath)) {
            $ColabManifestObj = [ordered]@{
                name        = "colab-mcp"
                displayName = "Google Colab MCP"
                version     = "1.0.1"
                description = "Google Colab T4 GPU MCP bridge for free AI Image-to-3D and remote Blender rendering."
            }
            [System.IO.File]::WriteAllText($ColabManifestPath, ($ColabManifestObj | ConvertTo-Json -Depth 5), $Utf8NoBom)
        }

        $ColabCfg = $null
        if (Test-Path $ColabMcpPath) {
            $RawColabMcp = Get-Content -Path $ColabMcpPath -Raw
            if (-not [string]::IsNullOrWhiteSpace($RawColabMcp)) {
                $ColabCfg = $RawColabMcp | ConvertFrom-Json
            }
        }
        if (-not $ColabCfg) {
            $ColabCfg = [pscustomobject]@{ mcpServers = [pscustomobject]@{} }
        }
        if (-not $ColabCfg.PSObject.Properties["mcpServers"]) {
            $ColabCfg | Add-Member -MemberType NoteProperty -Name "mcpServers" -Value ([pscustomobject]@{})
        }

        $ColabEntry = [pscustomobject]@{
            command = $ColabExe
            args    = @()
            env     = [pscustomobject]@{
                PYTHONUTF8 = "1"
            }
        }
        $ColabCfg.mcpServers | Add-Member -MemberType NoteProperty -Name "colab" -Value $ColabEntry -Force
        [System.IO.File]::WriteAllText($ColabMcpPath, ($ColabCfg | ConvertTo-Json -Depth 10), $Utf8NoBom)
        Write-Host "[OK] Updated $ColabScopeLabel 'colab-mcp' plugin in $ColabMcpPath -> $ColabExe" -ForegroundColor Green
    }

    $HeadSha = ""
    if ($HasGit -and (Test-Path (Join-Path $RepoRoot ".git"))) {
        $HeadRes = Invoke-GitCapture -GitArgs @("rev-parse", "HEAD")
        if ($HeadRes.exit_code -eq 0 -and $HeadRes.lines.Count -gt 0) {
            $HeadSha = $HeadRes.lines[0].Trim()
        }
    }
    $MId = Get-LocalMachineFingerprint
    $PrevLocal = Get-LocalMachineState -RepoRoot $RepoRoot
    $UseLabel = $MachineLabel
    if ([string]::IsNullOrWhiteSpace($UseLabel) -and $PrevLocal -and $PrevLocal.machine_label) {
        $UseLabel = [string]$PrevLocal.machine_label
    }
    [void](Save-LocalMachineState -RepoRoot $RepoRoot -MachineId $MId -MachineLabel $UseLabel -SetupMode "full" -LastSeenCommit $HeadSha)

    Write-Host "Machine setup complete!" -ForegroundColor Green
} finally {
    Pop-Location
}
