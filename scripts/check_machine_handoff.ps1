<#
.SYNOPSIS
    Check whether this machine is up to date with the latest repo state or needs multi-machine handoff steps.
.PARAMETER AutoPull
    Automatically pull new commits from origin/main (and Git LFS) when the working tree is clean.
.PARAMETER Ack
    Mark the current HEAD commit as acknowledged on this machine (writes gitignored config/.machine_local.json).
.PARAMETER SkipFetch
    Skip git fetch against origin (use local repo state only).
.PARAMETER SetLabel
    Persist a friendly label for this machine in config/.machine_local.json.
.PARAMETER Json
    Emit machine-readable JSON output instead of human-readable text.
.PARAMETER SimulateNewMachine
    Dry-run simulation of a brand-new machine without touching config/.machine_local.json or running git pull.
#>
[CmdletBinding()]
param(
    [switch]$AutoPull,
    [switch]$Ack,
    [switch]$SkipFetch,
    [string]$SetLabel = "",
    [switch]$Json,
    [switch]$SimulateNewMachine
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:GIT_TERMINAL_PROMPT = "0"

$RepoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "handoff_lib.ps1")

Push-Location $RepoRoot
try {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        throw "git is not installed or not in PATH."
    }

    $HeadFullRes = Invoke-GitCapture -GitArgs @("rev-parse", "HEAD")
    if ($HeadFullRes.exit_code -ne 0 -or $HeadFullRes.lines.Count -eq 0) {
        throw "Unable to resolve git HEAD in $RepoRoot."
    }
    $HeadSha = $HeadFullRes.lines[0].Trim()

    $HeadShortRes = Invoke-GitCapture -GitArgs @("rev-parse", "--short", "HEAD")
    $HeadShort = $HeadSha.Substring(0, [Math]::Min(7, $HeadSha.Length))
    if ($HeadShortRes.exit_code -eq 0 -and $HeadShortRes.lines.Count -gt 0) {
        $HeadShort = $HeadShortRes.lines[0].Trim()
    }

    if ($SimulateNewMachine) {
        $LocalId = "pc-sim00001"
        $LocalState = $null
        $SetupMode = "uninitialized"
        $MachineLabel = Get-DefaultMachineLabel -MachineId $LocalId
    } else {
        $LocalId = Get-LocalMachineFingerprint
        $LocalState = Get-LocalMachineState -RepoRoot $RepoRoot

        $DiskMode = Infer-SetupModeFromDisk -RepoRoot $RepoRoot
        $SetupMode = $DiskMode
        if ($LocalState -and $LocalState.setup_mode) {
            $SavedMode = [string]$LocalState.setup_mode
            if ($SavedMode -eq "minimal") {
                $SetupMode = "minimal"
            } elseif ($SavedMode -eq "full") {
                if ($DiskMode -eq "full") {
                    $SetupMode = "full"
                } else {
                    $SetupMode = "uninitialized"
                }
            }
        }

        $MachineLabel = ""
        if (-not [string]::IsNullOrWhiteSpace($SetLabel)) {
            $MachineLabel = $SetLabel.Trim()
        } elseif ($LocalState -and $LocalState.machine_label) {
            $MachineLabel = [string]$LocalState.machine_label
        } else {
            $MachineLabel = Get-DefaultMachineLabel -MachineId $LocalId
        }

        if (-not [string]::IsNullOrWhiteSpace($SetLabel)) {
            $PrevCommit = ""
            if ($LocalState -and $LocalState.last_seen_commit) {
                $PrevCommit = [string]$LocalState.last_seen_commit
            }
            $LocalState = Save-LocalMachineState -RepoRoot $RepoRoot -MachineId $LocalId -MachineLabel $MachineLabel -SetupMode $SetupMode -LastSeenCommit $PrevCommit
        }

        if ($Ack) {
            [void](Save-LocalMachineState -RepoRoot $RepoRoot -MachineId $LocalId -MachineLabel $MachineLabel -SetupMode $SetupMode -LastSeenCommit $HeadSha)
            if ($Json) {
                $AckOut = [ordered]@{
                    status        = "ACK_OK"
                    machine_id    = $LocalId
                    machine_label = $MachineLabel
                    setup_mode    = $SetupMode
                    head          = $HeadShort
                    head_full     = $HeadSha
                }
                Write-Output ($AckOut | ConvertTo-Json -Depth 5)
            } else {
                Write-Output ("STATUS=ACK_OK | machine={0} ({1}) | head={2} | mode={3}" -f $MachineLabel, $LocalId, $HeadShort, $SetupMode)
            }
            exit 0
        }
    }

    # Check remote tracking & auto-pull if requested
    $BehindCount = 0
    $AheadCount = 0
    $DidAutoPull = $false
    $PullBlocked = $false
    $FetchNote = ""

    $BranchRes = Invoke-GitCapture -GitArgs @("rev-parse", "--abbrev-ref", "HEAD")
    $CurrentBranch = "main"
    if ($BranchRes.exit_code -eq 0 -and $BranchRes.lines.Count -gt 0) {
        $B = $BranchRes.lines[0].Trim()
        if ($B -and $B -ne "HEAD") { $CurrentBranch = $B }
    }
    $RemoteRef = "origin/" + $CurrentBranch

    if ((-not $SkipFetch) -and (-not $SimulateNewMachine)) {
        $RemotesRes = Invoke-GitCapture -GitArgs @("remote")
        $HasOrigin = ($RemotesRes.exit_code -eq 0) -and ($RemotesRes.lines -contains "origin")
        if ($HasOrigin) {
            $FetchRes = Invoke-GitCapture -GitArgs @("fetch", "origin", "--quiet")
            if ($FetchRes.exit_code -ne 0) {
                $FetchNote = "offline_or_fetch_failed"
            } else {
                $VerifyRemote = Invoke-GitCapture -GitArgs @("rev-parse", "--verify", $RemoteRef)
                if ($VerifyRemote.exit_code -ne 0) {
                    $VerifyMain = Invoke-GitCapture -GitArgs @("rev-parse", "--verify", "origin/main")
                    if ($VerifyMain.exit_code -eq 0) {
                        $RemoteRef = "origin/main"
                    } else {
                        $RemoteRef = ""
                    }
                }

                if ($RemoteRef) {
                    $BehindRes = Invoke-GitCapture -GitArgs @("rev-list", "--count", ("HEAD.." + $RemoteRef))
                    if ($BehindRes.exit_code -eq 0 -and $BehindRes.lines.Count -gt 0) {
                        $BehindCount = [int]($BehindRes.lines[0].Trim())
                    }
                    $AheadRes = Invoke-GitCapture -GitArgs @("rev-list", "--count", ($RemoteRef + "..HEAD"))
                    if ($AheadRes.exit_code -eq 0 -and $AheadRes.lines.Count -gt 0) {
                        $AheadCount = [int]($AheadRes.lines[0].Trim())
                    }
                }
            }
        }
    }

    if ($AutoPull -and ($BehindCount -gt 0) -and (-not $SimulateNewMachine)) {
        $DirtyRes = Invoke-GitCapture -GitArgs @("status", "--porcelain")
        $DirtyLines = @($DirtyRes.lines | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
        if ($DirtyLines.Count -gt 0) {
            $PullBlocked = $true
        } else {
            $PullRes = Invoke-GitCapture -GitArgs @("pull", "--rebase", "origin", $CurrentBranch)
            if ($PullRes.exit_code -eq 0) {
                $HasLfs = $null -ne (Get-Command git-lfs -ErrorAction SilentlyContinue)
                if ($HasLfs) {
                    [void](Invoke-GitCapture -GitArgs @("lfs", "pull"))
                }
                $NewHeadRes = Invoke-GitCapture -GitArgs @("rev-parse", "HEAD")
                if ($NewHeadRes.exit_code -eq 0 -and $NewHeadRes.lines.Count -gt 0) {
                    $HeadSha = $NewHeadRes.lines[0].Trim()
                    $HeadShort = $HeadSha.Substring(0, [Math]::Min(7, $HeadSha.Length))
                }
                $DidAutoPull = $true
                $BehindCount = 0
            } else {
                [void](Invoke-GitCapture -GitArgs @("rebase", "--abort"))
                $PullBlocked = $true
            }
        }
    }

    $SyncStatePath = Join-Path $RepoRoot "config\sync_state.json"
    $SyncState = $null
    if (Test-Path $SyncStatePath) {
        try {
            $RawSync = Read-Utf8Text -Path $SyncStatePath
            if (-not [string]::IsNullOrWhiteSpace($RawSync)) {
                $SyncState = $RawSync | ConvertFrom-Json
            }
        } catch {
            $SyncState = $null
        }
    }

    $LastSeen = ""
    if ($LocalState -and $LocalState.last_seen_commit) {
        $LastSeen = [string]$LocalState.last_seen_commit
    }

    # Same machine & fully up to date?
    if ((-not $SimulateNewMachine) -and ($null -ne $LocalState) -and ($SetupMode -ne "uninitialized") -and ($LastSeen -eq $HeadSha) -and ($BehindCount -eq 0) -and (-not $PullBlocked)) {
        if ($Json) {
            $SameOut = [ordered]@{
                status        = "SAME_MACHINE_OK"
                machine_id    = $LocalId
                machine_label = $MachineLabel
                setup_mode    = $SetupMode
                head          = $HeadShort
                ahead_count   = $AheadCount
                fetch_note    = $FetchNote
            }
            Write-Output ($SameOut | ConvertTo-Json -Depth 5)
        } else {
            Write-Output ("STATUS=SAME_MACHINE_OK | machine={0} ({1}) | head={2} | mode={3}" -f $MachineLabel, $LocalId, $HeadShort, $SetupMode)
        }
        exit 0
    }

    # Determine handoff status code
    $StatusCode = "HANDOFF_REQUIRED"
    if ($PullBlocked) {
        $StatusCode = "PULL_BLOCKED_BY_LOCAL_CHANGES"
    } elseif ($SimulateNewMachine -or ($SetupMode -eq "uninitialized") -or ($null -eq $LocalState)) {
        $StatusCode = "NEW_MACHINE_BOOTSTRAP_REQUIRED"
    }

    # Gather missed/recent commits and combined file entries
    $CommitLines = @()
    $ChangedEntries = @()

    if ($PullBlocked -and $RemoteRef) {
        $LogRes = Invoke-GitCapture -GitArgs @("log", "--oneline", ("HEAD.." + $RemoteRef))
        $CommitLines = @($LogRes.lines | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
        $DiffRes = Invoke-GitCapture -GitArgs @("-c", "core.quotepath=false", "diff", "--name-status", ("HEAD.." + $RemoteRef))
        $ChangedEntries = Get-GitNameStatusEntries -Lines $DiffRes.lines
    } elseif ((-not [string]::IsNullOrWhiteSpace($LastSeen)) -and ($LastSeen -ne $HeadSha)) {
        $CatRes = Invoke-GitCapture -GitArgs @("cat-file", "-e", ($LastSeen + "^{commit}"))
        if ($CatRes.exit_code -eq 0) {
            $LogRes = Invoke-GitCapture -GitArgs @("log", "--oneline", ($LastSeen + ".." + $HeadSha))
            $CommitLines = @($LogRes.lines | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
            $DiffRes = Invoke-GitCapture -GitArgs @("-c", "core.quotepath=false", "diff", "--name-status", ($LastSeen + ".." + $HeadSha))
            $ChangedEntries = Get-GitNameStatusEntries -Lines $DiffRes.lines
        }
    }

    if ($ChangedEntries.Count -eq 0) {
        $LogRes = Invoke-GitCapture -GitArgs @("log", "-n", "5", "--oneline")
        $CommitLines = @($LogRes.lines | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
        if ($SyncState -and $SyncState.changed_files -and $SyncState.changed_files.Count -gt 0) {
            $ChangedEntries = @($SyncState.changed_files)
        } else {
            $HasParent = Invoke-GitCapture -GitArgs @("rev-parse", "--verify", "HEAD~1")
            if ($HasParent.exit_code -eq 0) {
                $DiffRes = Invoke-GitCapture -GitArgs @("-c", "core.quotepath=false", "diff-tree", "--no-commit-id", "--name-status", "-r", "HEAD")
                $ChangedEntries = Get-GitNameStatusEntries -Lines $DiffRes.lines
            } else {
                $LsRes = Invoke-GitCapture -GitArgs @("-c", "core.quotepath=false", "ls-tree", "-r", "--name-only", "HEAD")
                $PseudoLines = @($LsRes.lines | Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | ForEach-Object { "A`t$_" })
                $ChangedEntries = Get-GitNameStatusEntries -Lines $PseudoLines
            }
        }
    }

    $Analysis = Get-ChangeAnalysis -ChangedEntries $ChangedEntries

    # Assemble machine-specific commands
    $FinalSteps = New-Object System.Collections.ArrayList
    $StepIds = @{}

    function Add-FinalStep {
        param([string]$Id, [string]$Scope, [string]$Reason, [string]$Command)
        if (-not $StepIds.ContainsKey($Id)) {
            $StepIds[$Id] = $true
            [void]$FinalSteps.Add([ordered]@{
                id      = $Id
                scope   = $Scope
                reason  = $Reason
                command = $Command
            })
        }
    }

    if ($PullBlocked) {
        Add-FinalStep -Id "stash_local" -Scope "all" -Reason "Save uncommitted local edits before pulling remote changes" -Command "git stash -u"
        Add-FinalStep -Id "sync_pull" -Scope "all" -Reason "Pull latest commits and Git LFS previews" -Command ".\scripts\sync.ps1 pull"
        Add-FinalStep -Id "stash_pop" -Scope "all" -Reason "Re-apply your local edits after pulling" -Command "git stash pop"
    }

    if ($StatusCode -eq "NEW_MACHINE_BOOTSTRAP_REQUIRED") {
        Add-FinalStep -Id "bootstrap_full" -Scope "full" -Reason "First-time setup on a full CAD + Blender workstation (.venv, tools, textures, environment.json, Atelier MCP)" -Command ".\scripts\setup_machine.ps1 -ConfigureMcp"
        Add-FinalStep -Id "bootstrap_minimal" -Scope "minimal" -Reason "OR first-time setup on a Workshop Laser PC (RDWorks / exports/dxf only, skips Python & Blender)" -Command ".\scripts\setup_machine.ps1 -Minimal"
    }

    foreach ($Act in $Analysis.required_actions) {
        if ($Act.id -eq "sync_pull" -and ($DidAutoPull -or $PullBlocked)) {
            continue
        }
        if ($StatusCode -eq "NEW_MACHINE_BOOTSTRAP_REQUIRED" -and ($Act.id -eq "update_python_deps" -or $Act.id -eq "sync_tools" -or $Act.id -eq "refresh_env_json" -or $Act.id -eq "fetch_textures")) {
            # Covered automatically by setup_machine.ps1
            continue
        }
        if ($SetupMode -eq "minimal" -and $Act.scope -eq "full") {
            continue
        }
        Add-FinalStep -Id $Act.id -Scope $Act.scope -Reason $Act.reason -Command $Act.command
    }

    $LastUpdatedBy = "unknown"
    $LastUpdatedUtc = ""
    $LastSummary = ""
    if ($SyncState) {
        $LastUpdatedBy = ("{0} ({1})" -f $SyncState.last_machine_label, $SyncState.last_machine_id)
        $LastUpdatedUtc = [string]$SyncState.last_updated_utc
        $LastSummary = [string]$SyncState.commit_message
    }

    if ($Json) {
        $OutObj = [ordered]@{
            status               = $StatusCode
            this_machine         = [ordered]@{ id = $LocalId; label = $MachineLabel; setup_mode = $SetupMode }
            last_updated_by      = $LastUpdatedBy
            last_updated_utc     = $LastUpdatedUtc
            last_summary         = $LastSummary
            head                 = $HeadShort
            auto_pulled          = $DidAutoPull
            behind_count         = $BehindCount
            fetch_note           = $FetchNote
            commits              = @($CommitLines)
            categories           = @($Analysis.categories)
            changed_files        = @($Analysis.changed_files)
            required_commands    = @($FinalSteps.ToArray())
            ack_command          = ".\scripts\check_machine_handoff.ps1 -Ack"
        }
        Write-Output ($OutObj | ConvertTo-Json -Depth 10)
        exit 0
    }

    Write-Output ("STATUS={0}" -f $StatusCode)
    Write-Output ("THIS_MACHINE={0} ({1}) | SETUP_MODE={2} | HEAD={3} | AUTO_PULLED={4}" -f $MachineLabel, $LocalId, $SetupMode, $HeadShort, $DidAutoPull)
    if ($SyncState) {
        Write-Output ("LAST_UPDATED_BY={0} at {1}" -f $LastUpdatedBy, $LastUpdatedUtc)
        if ($LastSummary) {
            Write-Output ("LAST_SUMMARY={0}" -f $LastSummary)
        }
    }
    if ($FetchNote) {
        Write-Output ("FETCH_NOTE={0}" -f $FetchNote)
    }

    Write-Output ""
    Write-Output "MISSED_OR_RECENT_COMMITS:"
    if ($CommitLines.Count -eq 0) {
        Write-Output "  (none)"
    } else {
        foreach ($Cl in $CommitLines) {
            Write-Output ("  - {0}" -f $Cl)
        }
    }

    Write-Output ""
    $CatDisplay = "(none)"
    if ($Analysis.categories.Count -gt 0) {
        $CatDisplay = ($Analysis.categories -join ", ")
    }
    Write-Output ("CHANGED_CATEGORIES: {0}" -f $CatDisplay)
    Write-Output ("CHANGED_FILES ({0}):" -f $Analysis.changed_files.Count)
    $MaxFilesShow = 30
    $Idx = 0
    foreach ($Cf in $Analysis.changed_files) {
        if ($Idx -ge $MaxFilesShow) {
            Write-Output ("  ... and {0} more file(s). See SYNC_STATUS.md for full list." -f ($Analysis.changed_files.Count - $MaxFilesShow))
            break
        }
        Write-Output ("  [{0}] {1}" -f $Cf.status, $Cf.path)
        $Idx++
    }

    Write-Output ""
    Write-Output "REQUIRED_COMMANDS:"
    $StepNum = 1
    foreach ($St in $FinalSteps) {
        Write-Output ("  {0}. [{1}] {2}" -f $StepNum, $St.scope, $St.reason)
        Write-Output ("     {0}" -f $St.command)
        $StepNum++
    }

    Write-Output ""
    Write-Output "After reviewing/applying steps, acknowledge with: .\scripts\check_machine_handoff.ps1 -Ack"
} finally {
    Pop-Location
}
