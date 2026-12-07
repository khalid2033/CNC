<#
.SYNOPSIS
    Analyze staged (or HEAD) changes, write config/sync_state.json & SYNC_STATUS.md,
    and update the auto-managed sync status block inside README.md.
.PARAMETER Message
    Commit message describing this update.
.PARAMETER MachineLabel
    Optional custom machine label override (saved to gitignored config/.machine_local.json).
.PARAMETER FromHead
    Analyze the latest committed HEAD diff instead of the currently staged index.
#>
[CmdletBinding()]
param(
    [string]$Message = "",
    [string]$MachineLabel = "",
    [switch]$FromHead
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$RepoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "handoff_lib.ps1")

Push-Location $RepoRoot
try {
    $MachineId = Get-LocalMachineFingerprint
    $LocalState = Get-LocalMachineState -RepoRoot $RepoRoot

    $ResolvedLabel = $MachineLabel
    if ([string]::IsNullOrWhiteSpace($ResolvedLabel) -and $LocalState -and $LocalState.machine_label) {
        $ResolvedLabel = [string]$LocalState.machine_label
    }
    if ([string]::IsNullOrWhiteSpace($ResolvedLabel)) {
        $ResolvedLabel = Get-DefaultMachineLabel -MachineId $MachineId
    }

    $SetupMode = Infer-SetupModeFromDisk -RepoRoot $RepoRoot
    if ($LocalState -and $LocalState.setup_mode) {
        $SavedMode = [string]$LocalState.setup_mode
        if ($SavedMode -eq "minimal" -or ($SavedMode -eq "full" -and $SetupMode -eq "full")) {
            $SetupMode = $SavedMode
        }
    }

    # Resolve current HEAD short sha (before commit, or HEAD if FromHead)
    $HeadRes = Invoke-GitCapture -GitArgs @("rev-parse", "--short", "HEAD")
    $BaseCommit = "root"
    if ($HeadRes.exit_code -eq 0 -and $HeadRes.lines.Count -gt 0) {
        $BaseCommit = $HeadRes.lines[0].Trim()
    }

    if ([string]::IsNullOrWhiteSpace($Message) -and $FromHead) {
        $MsgRes = Invoke-GitCapture -GitArgs @("log", "-1", "--pretty=%s", "HEAD")
        if ($MsgRes.exit_code -eq 0 -and $MsgRes.lines.Count -gt 0) {
            $Message = ($MsgRes.lines -join " ").Trim()
        }
    }
    if ([string]::IsNullOrWhiteSpace($Message)) {
        $Message = "Workspace update"
    }

    # Gather name-status entries
    $DiffLines = @()
    if ($FromHead) {
        $HasParent = Invoke-GitCapture -GitArgs @("rev-parse", "--verify", "HEAD~1")
        if ($HasParent.exit_code -eq 0) {
            $Res = Invoke-GitCapture -GitArgs @("-c", "core.quotepath=false", "diff-tree", "--no-commit-id", "--name-status", "-r", "HEAD")
            $DiffLines = $Res.lines
        } else {
            $Res = Invoke-GitCapture -GitArgs @("-c", "core.quotepath=false", "ls-tree", "-r", "--name-only", "HEAD")
            $DiffLines = @($Res.lines | Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | ForEach-Object { "A`t$_" })
        }
    } else {
        $Res = Invoke-GitCapture -GitArgs @("-c", "core.quotepath=false", "diff", "--cached", "--name-status")
        $DiffLines = $Res.lines
    }

    $RawEntries = Get-GitNameStatusEntries -Lines $DiffLines
    $Analysis = Get-ChangeAnalysis -ChangedEntries $RawEntries

    $NowUtc = [System.DateTime]::UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ")
    $AllChanged = @($Analysis.changed_files)
    $TotalChangedCount = $AllChanged.Count
    $CappedChanged = $AllChanged
    if ($TotalChangedCount -gt 100) {
        $CappedChanged = @($AllChanged | Select-Object -First 100)
    }

    $SyncStatePath = Join-Path $RepoRoot "config\sync_state.json"
    $HistoryList = New-Object System.Collections.ArrayList
    if (Test-Path $SyncStatePath) {
        try {
            $ExistingJson = Read-Utf8Text -Path $SyncStatePath
            if (-not [string]::IsNullOrWhiteSpace($ExistingJson)) {
                $ExistingObj = $ExistingJson | ConvertFrom-Json
                if ($ExistingObj -and $ExistingObj.recent_history) {
                    foreach ($H in $ExistingObj.recent_history) {
                        [void]$HistoryList.Add([ordered]@{
                            timestamp_utc = [string]$H.timestamp_utc
                            machine_id    = [string]$H.machine_id
                            machine_label = [string]$H.machine_label
                            base_commit   = [string]$H.base_commit
                            message       = [string]$H.message
                            categories    = @($H.categories)
                            file_count    = [int]$H.file_count
                        })
                    }
                }
            }
        } catch {
            # Start fresh history if previous sync_state.json could not be parsed
        }
    }

    $NewHistoryItem = [ordered]@{
        timestamp_utc = $NowUtc
        machine_id    = $MachineId
        machine_label = $ResolvedLabel
        base_commit   = $BaseCommit
        message       = $Message
        categories    = @($Analysis.categories)
        file_count    = $TotalChangedCount
    }

    $FinalHistory = New-Object System.Collections.ArrayList
    [void]$FinalHistory.Add($NewHistoryItem)
    foreach ($OldH in $HistoryList) {
        if ($FinalHistory.Count -ge 15) { break }
        [void]$FinalHistory.Add($OldH)
    }

    $SyncStateObj = [ordered]@{
        schema_version      = 1
        last_updated_utc    = $NowUtc
        last_machine_id     = $MachineId
        last_machine_label  = $ResolvedLabel
        base_commit         = $BaseCommit
        commit_message      = $Message
        categories          = @($Analysis.categories)
        total_changed_count = $TotalChangedCount
        changed_files       = @($CappedChanged)
        required_actions    = @($Analysis.required_actions)
        recent_history      = @($FinalHistory.ToArray())
    }

    $SyncStateJson = $SyncStateObj | ConvertTo-Json -Depth 10
    Write-Utf8NoBomText -Path $SyncStatePath -Content ($SyncStateJson + "`n")

    # Build SYNC_STATUS.md
    $Sb = New-Object System.Text.StringBuilder
    [void]$Sb.AppendLine("# Multi-Machine Sync Status & Handoff Guide")
    [void]$Sb.AppendLine("")
    [void]$Sb.AppendLine("> Auto-generated by ``scripts/update_handoff.ps1`` during ``.\scripts\sync.ps1 push``. Do not edit manually.")
    [void]$Sb.AppendLine("")
    [void]$Sb.AppendLine("- **Last Updated (UTC):** ``$NowUtc``")
    [void]$Sb.AppendLine("- **Updated By:** ``$ResolvedLabel`` (``$MachineId``)")
    [void]$Sb.AppendLine("- **Base Commit:** ``$BaseCommit``")
    [void]$Sb.AppendLine("- **Summary:** $Message")
    [void]$Sb.AppendLine("- **Changed Files Count:** $TotalChangedCount")
    [void]$Sb.AppendLine("")
    [void]$Sb.AppendLine("## What Changed")
    [void]$Sb.AppendLine("")

    if ($Analysis.categories.Count -eq 0) {
        [void]$Sb.AppendLine("- No workspace file differences captured (metadata-only sync).")
        [void]$Sb.AppendLine("")
    } else {
        $StatusMap = @{}
        foreach ($Cf in $AllChanged) {
            $StatusMap[$Cf.path] = $Cf.status
        }
        foreach ($Cat in $Analysis.categories) {
            $CatTitle = Get-CategoryDisplayTitle -Category $Cat
            $CatPaths = @($Analysis.category_files[$Cat])
            [void]$Sb.AppendLine("### $CatTitle ($($CatPaths.Count))")
            $Shown = 0
            foreach ($Cp in $CatPaths) {
                if ($Shown -ge 25) {
                    $Rem = $CatPaths.Count - 25
                    [void]$Sb.AppendLine("- ... and $Rem more file(s) in this category.")
                    break
                }
                $St = "M"
                if ($StatusMap.ContainsKey($Cp)) { $St = $StatusMap[$Cp] }
                [void]$Sb.AppendLine("- [``$St``] ``$Cp``")
                $Shown++
            }
            [void]$Sb.AppendLine("")
        }
    }

    [void]$Sb.AppendLine("## Exact Commands for Another Machine")
    [void]$Sb.AppendLine("")
    [void]$Sb.AppendLine("### 1. Existing Other Dev Workstation")
    [void]$Sb.AppendLine('```powershell')
    foreach ($Act in $Analysis.required_actions) {
        if ($Act.scope -eq "all" -or $Act.scope -eq "full") {
            if (-not $Act.command.StartsWith("#")) {
                [void]$Sb.AppendLine("# $($Act.reason)")
                [void]$Sb.AppendLine($Act.command)
            } else {
                [void]$Sb.AppendLine("# $($Act.reason) ($($Act.command))")
            }
        }
    }
    foreach ($Act in $Analysis.required_actions) {
        if ($Act.scope -eq "optional") {
            [void]$Sb.AppendLine("# [Optional] $($Act.reason)")
            [void]$Sb.AppendLine("# $($Act.command)")
        }
    }
    [void]$Sb.AppendLine("# Mark this machine synced after reviewing/applying:")
    [void]$Sb.AppendLine(".\scripts\check_machine_handoff.ps1 -Ack")
    [void]$Sb.AppendLine('```')
    [void]$Sb.AppendLine("")

    [void]$Sb.AppendLine("### 2. Brand-New Machine (First Clone)")
    [void]$Sb.AppendLine('```powershell')
    [void]$Sb.AppendLine("git clone https://github.com/khalid2033/CNC.git")
    [void]$Sb.AppendLine("cd CNC")
    [void]$Sb.AppendLine(".\scripts\setup_machine.ps1 -ConfigureMcp")
    [void]$Sb.AppendLine(".\scripts\check_machine_handoff.ps1 -Ack")
    [void]$Sb.AppendLine('```')
    [void]$Sb.AppendLine("")

    [void]$Sb.AppendLine("### 3. Workshop Laser PC (``-Minimal`` / RDWorks Only)")
    [void]$Sb.AppendLine('```powershell')
    [void]$Sb.AppendLine(".\scripts\sync.ps1 pull")
    [void]$Sb.AppendLine("# Or on first setup: .\scripts\setup_machine.ps1 -Minimal")
    if ($Analysis.category_files.Contains("dxf_exports")) {
        [void]$Sb.AppendLine("# Updated DXFs ready in exports\dxf\:")
        foreach ($DxfPath in $Analysis.category_files["dxf_exports"]) {
            [void]$Sb.AppendLine("#   - $DxfPath")
        }
    }
    [void]$Sb.AppendLine(".\scripts\check_machine_handoff.ps1 -Ack")
    [void]$Sb.AppendLine('```')
    [void]$Sb.AppendLine("")

    [void]$Sb.AppendLine("## Recent Updates History")
    [void]$Sb.AppendLine("")
    [void]$Sb.AppendLine("| Time (UTC) | Machine | Base | Files | Categories | Summary |")
    [void]$Sb.AppendLine("| :--- | :--- | :--- | :---: | :--- | :--- |")
    $HistCount = 0
    foreach ($H in $FinalHistory) {
        if ($HistCount -ge 10) { break }
        $CatStr = "-"
        if ($H.categories -and $H.categories.Count -gt 0) {
            $CatStr = ($H.categories -join ", ")
        }
        $SafeMsg = ([string]$H.message -replace '\|', '\|' -replace "`r?`n", " ")
        [void]$Sb.AppendLine("| ``$($H.timestamp_utc)`` | ``$($H.machine_label)`` (``$($H.machine_id)``) | ``$($H.base_commit)`` | $($H.file_count) | ``$CatStr`` | $SafeMsg |")
        $HistCount++
    }

    $SyncStatusPath = Join-Path $RepoRoot "SYNC_STATUS.md"
    Write-Utf8NoBomText -Path $SyncStatusPath -Content ($Sb.ToString())

    # Build README auto-updated block
    $Rb = New-Object System.Text.StringBuilder
    [void]$Rb.AppendLine("<!-- SYNC_STATUS_START -->")
    [void]$Rb.AppendLine("> **Auto-updated on push** — See [SYNC_STATUS.md](SYNC_STATUS.md) for full details and per-machine instructions.")
    [void]$Rb.AppendLine("")
    [void]$Rb.AppendLine("- **Last Update (UTC):** ``$NowUtc`` by ``$ResolvedLabel`` (``$MachineId``)")
    [void]$Rb.AppendLine("- **Latest Summary:** $Message")
    $CatDisplayList = New-Object System.Collections.ArrayList
    foreach ($Cat in $Analysis.categories) {
        [void]$CatDisplayList.Add((Get-CategoryDisplayTitle -Category $Cat))
    }
    $CatsSummary = "Metadata sync"
    if ($CatDisplayList.Count -gt 0) {
        $CatsSummary = ($CatDisplayList.ToArray() -join ", ")
    }
    [void]$Rb.AppendLine("- **Changed Areas ($TotalChangedCount files):** $CatsSummary")
    [void]$Rb.AppendLine("")
    [void]$Rb.AppendLine("**Quick Catch-Up on Another Machine:**")
    [void]$Rb.AppendLine('```powershell')
    [void]$Rb.AppendLine("# Run on start of session (auto-pulls and shows exact catch-up steps if this is another PC):")
    [void]$Rb.AppendLine(".\scripts\check_machine_handoff.ps1 -AutoPull")
    foreach ($Act in $Analysis.required_actions) {
        if ($Act.id -ne "sync_pull" -and ($Act.scope -eq "all" -or $Act.scope -eq "full") -and (-not $Act.command.StartsWith("#"))) {
            [void]$Rb.AppendLine($Act.command)
        }
    }
    [void]$Rb.AppendLine('```')
    [void]$Rb.Append("<!-- SYNC_STATUS_END -->")

    $ReadmePath = Join-Path $RepoRoot "README.md"
    $StartMarker = "<!-- SYNC_STATUS_START -->"
    $EndMarker = "<!-- SYNC_STATUS_END -->"
    if (Test-Path $ReadmePath) {
        $ReadmeText = Read-Utf8Text -Path $ReadmePath
        $StartIdx = $ReadmeText.IndexOf($StartMarker)
        $EndIdx = $ReadmeText.IndexOf($EndMarker)
        if ($StartIdx -ge 0 -and $EndIdx -gt $StartIdx) {
            $Before = $ReadmeText.Substring(0, $StartIdx)
            $After = $ReadmeText.Substring($EndIdx + $EndMarker.Length)
            $NewReadme = $Before + $Rb.ToString() + $After
        } else {
            $TrimmedReadme = $ReadmeText.TrimEnd("`r", "`n")
            $NewReadme = $TrimmedReadme + "`n`n## Latest Update & Multi-Machine Handoff`n`n" + $Rb.ToString() + "`n"
        }
        Write-Utf8NoBomText -Path $ReadmePath -Content $NewReadme
    }

    # Ensure local machine state reflects label (keep previous last_seen_commit until push ack)
    $PrevSeen = ""
    if ($LocalState -and $LocalState.last_seen_commit) {
        $PrevSeen = [string]$LocalState.last_seen_commit
    }
    [void](Save-LocalMachineState -RepoRoot $RepoRoot -MachineId $MachineId -MachineLabel $ResolvedLabel -SetupMode $SetupMode -LastSeenCommit $PrevSeen)

    Write-Host "[Handoff] Updated config/sync_state.json, SYNC_STATUS.md, and README.md ($TotalChangedCount changed file(s))." -ForegroundColor Green
} finally {
    Pop-Location
}
