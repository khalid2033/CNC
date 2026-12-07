<#
.SYNOPSIS
    Daily multi-machine Git + Git LFS sync helper.
.PARAMETER Action
    status (default), pull (rebase + lfs pull), or push (stage + size-guard + commit + push).
.PARAMETER Message
    Commit message for push action (prompted if omitted).
.PARAMETER SkipSizeCheck
    Bypass the 25 MB non-LFS staged file size guard during push.
#>
[CmdletBinding()]
param(
    [ValidateSet("pull", "push", "status")]
    [string]$Action = "status",
    [string]$Message = "",
    [switch]$SkipSizeCheck
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $RepoRoot

try {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        throw "git is not installed or not in PATH."
    }

    $HasLfs = $null -ne (Get-Command git-lfs -ErrorAction SilentlyContinue)

    switch ($Action) {
        "status" {
            Write-Host "=== Git Status ===" -ForegroundColor Cyan
            git status -sb
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
            if ($HasLfs) {
                Write-Host "=== Git LFS Status ===" -ForegroundColor Cyan
                git lfs status
            }
        }

        "pull" {
            $Dirty = git status --porcelain
            if ($Dirty) {
                Write-Warning "Working tree has uncommitted local changes. Commit, stash, or push them before pulling if rebase conflicts occur."
            }

            Write-Host "=== Pulling latest changes (rebase) ===" -ForegroundColor Cyan
            git pull --rebase
            if ($LASTEXITCODE -ne 0) {
                throw "git pull --rebase failed (exit code $LASTEXITCODE)."
            }

            if ($HasLfs) {
                Write-Host "=== Hydrating Git LFS files ===" -ForegroundColor Cyan
                git lfs pull
                if ($LASTEXITCODE -ne 0) {
                    throw "git lfs pull failed (exit code $LASTEXITCODE)."
                }
            }
            Write-Host "Sync pull complete." -ForegroundColor Green
        }

        "push" {
            if ([string]::IsNullOrWhiteSpace($Message)) {
                $Message = Read-Host "Enter commit message"
            }
            if ([string]::IsNullOrWhiteSpace($Message)) {
                throw "Commit message cannot be empty."
            }

            Write-Host "=== Staging changes ===" -ForegroundColor Cyan
            git add -A
            if ($LASTEXITCODE -ne 0) {
                throw "git add -A failed."
            }

            $StagedAll = git diff --cached --name-only --diff-filter=ACMR
            if (-not $StagedAll) {
                Write-Host "Nothing new to commit. Checking if unpushed commits exist..." -ForegroundColor Yellow
                git push
                if ($LASTEXITCODE -ne 0) {
                    throw "git push failed (exit code $LASTEXITCODE)."
                }
                Write-Host "Already up to date / pushed." -ForegroundColor Green
                return
            }

            if (-not $SkipSizeCheck) {
                $LimitBytes = 25 * 1024 * 1024
                $LfsTracked = @{}
                if ($HasLfs) {
                    $LfsOut = git lfs status --porcelain 2>$null
                    foreach ($Line in $LfsOut) {
                        if ($Line -match '^\S+\s+(.+)$') {
                            $Norm = ($Matches[1].Trim().Trim('"') -replace '\\', '/')
                            $LfsTracked[$Norm] = $true
                        }
                    }
                    $LfsLs = git lfs ls-files --name-only 2>$null
                    foreach ($Item in $LfsLs) {
                        $Norm = ($Item.Trim() -replace '\\', '/')
                        if ($Norm) { $LfsTracked[$Norm] = $true }
                    }
                }

                $Oversized = @()
                foreach ($RelPath in $StagedAll) {
                    $NormPath = ($RelPath.Trim().Trim('"') -replace '\\', '/')
                    if (-not $NormPath) { continue }
                    $FullPath = Join-Path $RepoRoot ($NormPath -replace '/', '\')
                    if (Test-Path $FullPath -PathType Leaf) {
                        $IsLfs = $LfsTracked.ContainsKey($NormPath)
                        if (-not $IsLfs) {
                            $AttrOut = git check-attr filter -- $NormPath 2>$null
                            if ($AttrOut -match 'filter:\s+lfs') {
                                $IsLfs = $true
                            }
                        }
                        if (-not $IsLfs) {
                            $Size = (Get-Item $FullPath).Length
                            if ($Size -gt $LimitBytes) {
                                $Oversized += ("{0} ({1:N2} MB)" -f $NormPath, ($Size / 1MB))
                            }
                        }
                    }
                }

                if ($Oversized.Count -gt 0) {
                    Write-Warning "Found non-LFS staged file(s) larger than 25 MB:"
                    foreach ($O in $Oversized) {
                        Write-Warning "  - $O"
                    }
                    throw "Aborting push to protect repository size. Ignore large files, track with Git LFS, or pass -SkipSizeCheck."
                }
            }

            Write-Host "=== Committing ===" -ForegroundColor Cyan
            git commit -m $Message
            if ($LASTEXITCODE -ne 0) {
                throw "git commit failed (exit code $LASTEXITCODE)."
            }

            Write-Host "=== Pushing to origin ===" -ForegroundColor Cyan
            git push
            if ($LASTEXITCODE -ne 0) {
                throw "git push failed (exit code $LASTEXITCODE)."
            }
            Write-Host "Sync push complete." -ForegroundColor Green
        }
    }
} finally {
    Pop-Location
}
