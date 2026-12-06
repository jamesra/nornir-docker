<#
.SYNOPSIS
  Remove disposable Nornir cursor-worker workspace clones on the host when safe.

.DESCRIPTION
  Scans configurable parent directories for folders matching start-cursor-worker.ps1 naming:
  - WorkspaceRunParent: nornir-cursor-worker-*
  - AgentCloneParent: nornir-agent-*

  Deletes a folder only when:
  - No Docker container (running or stopped) has a bind mount Source equal to that path; and
  - Get-CursorWorkerRemoveCloneAfterDisposition returns 'remove' (clean git porcelain, or no .git).

  Use -WhatIf to list actions without deleting. Use -Confirm:$false to skip confirmation prompts.

  With neither parent given, also scans the pre-Work folder <NORNIR_DOCKER_USER_ROOT>/mounted-configs/nornir-cursor-worker
  when a host still has it (it says so).

.PARAMETER WorkspaceRunParent
  Parent of per-run unique folders. Default matches start-cursor-worker.ps1: <DOCKER_WORK_DIR>/nornir-cursor-worker,
  where DOCKER_WORK_DIR defaults to <NORNIR_DOCKER_USER_ROOT>/Work (D:\Docker\Work on Windows, /srv/docker/Work on Linux).

.PARAMETER AgentCloneParent
  Parent of isolated host clones (default: same as WorkspaceRunParent, matching start-cursor-worker.ps1).

.EXAMPLE
  .\Cleanup-CursorWorkerClones.ps1 -WhatIf

.EXAMPLE
  .\Cleanup-CursorWorkerClones.ps1 -Confirm:$false
#>
[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'High')]
param(
    [string]$WorkspaceRunParent = "",
    # start-cursor-worker.ps1 creates nornir-agent-* clones next to the per-run folders.
    [string]$AgentCloneParent = ""
)

$ErrorActionPreference = "Continue"

. (Join-Path $PSScriptRoot "CursorWorkerWorkspaceGit.ps1")
. (Join-Path $PSScriptRoot "NornirDevRunMounts.ps1")

$workDirs = Get-NornirCursorWorkerWorkDirs
$scanLegacy = (-not $WorkspaceRunParent) -and (-not $AgentCloneParent) -and $workDirs.Legacy
if (-not $WorkspaceRunParent) { $WorkspaceRunParent = $workDirs.Path }
if (-not $AgentCloneParent) { $AgentCloneParent = $workDirs.Path }
Write-Host "Scanning: $WorkspaceRunParent$(if ($AgentCloneParent -ne $WorkspaceRunParent) { ", $AgentCloneParent" })"
if ($scanLegacy) {
    Write-Host "Also scanning the pre-Work folder (start-cursor-worker.ps1 no longer uses it): $($workDirs.Legacy)"
}

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Error "Cleanup-CursorWorkerClones: 'docker' is not on PATH. Bind mounts cannot be verified; exiting without removing any folders."
    exit 2
}
$null = docker version 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Error "Cleanup-CursorWorkerClones: 'docker' CLI is not usable. Exiting without removing any folders."
    exit 2
}

function Normalize-NornirHostPath {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) {
        return ''
    }
    try {
        return [System.IO.Path]::GetFullPath($Path.Trim())
    }
    catch {
        return $Path.Trim()
    }
}

function Get-DockerBindMountSourceIndex {
    <#
    Returns a hashtable: normalized bind Source path -> array of short container IDs.
    #>
    $idx = @{}
    $out = docker ps -aq 2>&1
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Cleanup-CursorWorkerClones: docker ps -aq failed (exit $LASTEXITCODE). Exiting without removing any folders."
        exit 3
    }
    $lines = @($out | ForEach-Object { $_.ToString() })
    foreach ($line in $lines) {
        $id = $line.Trim()
        if (-not $id) { continue }
        $json = docker inspect $id --format '{{json .Mounts}}' 2>&1
        if ($LASTEXITCODE -ne 0) { continue }
        try {
            $mounts = $json | ConvertFrom-Json
        }
        catch {
            continue
        }
        if (-not $mounts) { continue }
        foreach ($m in @($mounts)) {
            if ($null -eq $m -or $m.Type -ne 'bind') { continue }
            $src = $m.Source
            if ([string]::IsNullOrWhiteSpace($src)) { continue }
            $norm = Normalize-NornirHostPath -Path $src
            if (-not $idx.ContainsKey($norm)) {
                $idx[$norm] = [System.Collections.ArrayList]::new()
            }
            $short = if ($id.Length -ge 12) { $id.Substring(0, 12) } else { $id }
            if ($idx[$norm] -notcontains $short) {
                [void]$idx[$norm].Add($short)
            }
        }
    }
    return $idx
}

function Get-NornirCursorWorkerCleanupCandidates {
    param(
        [string]$Parent,
        [string]$NameRegex
    )
    if (-not (Test-Path -LiteralPath $Parent)) {
        Write-Verbose "Parent does not exist (skip): $Parent"
        return @()
    }
    return @(Get-ChildItem -LiteralPath $Parent -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match $NameRegex })
}

$bindIndex = Get-DockerBindMountSourceIndex

$workspaceCandidates = Get-NornirCursorWorkerCleanupCandidates -Parent $WorkspaceRunParent -NameRegex '^nornir-cursor-worker-'
$agentCandidates = Get-NornirCursorWorkerCleanupCandidates -Parent $AgentCloneParent -NameRegex '^nornir-agent-'

$all = @($workspaceCandidates) + @($agentCandidates)
if ($scanLegacy) {
    $all += @(Get-NornirCursorWorkerCleanupCandidates -Parent $workDirs.Legacy -NameRegex '^nornir-(cursor-worker|agent)-')
}
if ($all.Count -eq 0) {
    Write-Host "No candidate folders found under WorkspaceRunParent or AgentCloneParent."
    exit 0
}

$removed = 0
$skipped = 0

foreach ($dir in $all) {
    $full = $dir.FullName
    $norm = Normalize-NornirHostPath -Path $full

    if ($bindIndex.ContainsKey($norm)) {
        $ids = ($bindIndex[$norm] | ForEach-Object { $_ }) -join ', '
        Write-Host "[skip docker] $full (bind-mounted by container(s): $ids)"
        $skipped++
        continue
    }

    $disp = Get-CursorWorkerRemoveCloneAfterDisposition -Path $full
    if ($disp -ne 'remove') {
        Write-Host "[skip git:$disp] $full"
        $skipped++
        continue
    }

    if ($PSCmdlet.ShouldProcess($full, "Remove directory (clean git, not bind-mounted)")) {
        Remove-Item -LiteralPath $full -Recurse -Force -ErrorAction Stop
        Write-Host "[removed] $full"
        $removed++
    }
}

Write-Host ""
Write-Host "Done. Removed: $removed  Skipped: $skipped"
