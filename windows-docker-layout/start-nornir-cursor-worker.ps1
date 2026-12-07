<#
.SYNOPSIS
  Thin launcher for the Nornir Cursor worker: delegates to nornir-docker/start-cursor-worker.ps1.

.DESCRIPTION
  Intended to live at D:\Docker\Builds\nornir-cursor-worker\start-nornir-cursor-worker.ps1 (symlink to this file).
  Defaults: -LiveMount -UseUniqueWorkspaceFolder with -WorkspaceRunParent <DOCKER_WORK_DIR>/nornir-cursor-worker so each run gets its own
  empty host folder; NORNIR_WORKSPACE_STRATEGY=clone (container clones into /workspace).
  Run env default: D:\Docker\Run\nornir-cursor-worker\nornir-cursor-worker.run.env when present.

.PARAMETER RepoRoot
  Monorepo root (parent of nornir-docker). If omitted, uses NORNIR_REPO_ROOT_HOST from the environment, then from
  <NORNIR_DOCKER_USER_ROOT>\Run\_host\host.env, then the deprecated NORNIR_MONOREPO_ROOT (with a warning).

.PARAMETER EnvFilePath
  Path to worker run env. Default: $NORNIR_CURSOR_WORKER_ENV_FILE, then D:\Docker\Run\nornir-cursor-worker\nornir-cursor-worker.run.env, then legacy .env.cursor-worker next to this script.

.PARAMETER WorkspaceRunParent
  Parent for per-run unique folders (nornir-cursor-worker-<stamp>-<guid>). Default (resolved by start-cursor-worker.ps1):
  <DOCKER_WORK_DIR>/nornir-cursor-worker; DOCKER_WORK_DIR (set by stack.ps1) defaults to <NORNIR_DOCKER_USER_ROOT>/Work.

  All other switches/parameters are forwarded to start-cursor-worker.ps1 (e.g. -Rebuild, -Gpu, -RemoveCloneAfter, -DevParityMounts).
#>
[CmdletBinding()]
param(
    [string]$RepoRoot = "",
    [string]$EnvFilePath = "",
    [string]$WorkspaceRunParent = "",
    [Parameter(ValueFromRemainingArguments = $true)]
    [object[]]$ForwardArgs
)

$ErrorActionPreference = "Stop"

try {
    # Final title is set by start-cursor-worker.ps1 (per-run folder leaf name).
    $Host.UI.RawUI.WindowTitle = "..."
}
catch {
}

# Repo root: -RepoRoot, else NORNIR_REPO_ROOT_HOST from the process env, else from Run\_host\host.env, else the
# deprecated NORNIR_MONOREPO_ROOT (still read, with a warning).
if (-not $RepoRoot) {
    $RepoRoot = $env:NORNIR_REPO_ROOT_HOST
}
if (-not $RepoRoot) {
    $userRoot = if ($env:NORNIR_DOCKER_USER_ROOT) { $env:NORNIR_DOCKER_USER_ROOT } else { 'D:\Docker' }
    $hostEnv = Join-Path $userRoot 'Run\_host\host.env'
    if (Test-Path -LiteralPath $hostEnv) {
        $line = Select-String -LiteralPath $hostEnv -Pattern '^\s*NORNIR_REPO_ROOT_HOST\s*=\s*(.+?)\s*$' | Select-Object -First 1
        if ($line) {
            $RepoRoot = $line.Matches[0].Groups[1].Value.Trim('"', "'")
        }
    }
}
if (-not $RepoRoot -and $env:NORNIR_MONOREPO_ROOT) {
    Write-Warning "NORNIR_MONOREPO_ROOT is deprecated; set NORNIR_REPO_ROOT_HOST (e.g. in Run\_host\host.env) instead."
    $RepoRoot = $env:NORNIR_MONOREPO_ROOT
}
if (-not $RepoRoot) {
    Write-Error @"
RepoRoot not set. Pass -RepoRoot 'D:\src\git\nornir' or set NORNIR_REPO_ROOT_HOST to your monorepo root (parent of nornir-docker), in the environment or in <NORNIR_DOCKER_USER_ROOT>\Run\_host\host.env.
"@
    exit 1
}

$RepoRoot = (Resolve-Path -LiteralPath $RepoRoot).ProviderPath
$worker = Join-Path $RepoRoot "nornir-docker\start-cursor-worker.ps1"
if (-not (Test-Path -LiteralPath $worker)) {
    Write-Error "start-cursor-worker.ps1 not found at: $worker (check -RepoRoot)."
    exit 1
}

if (-not $EnvFilePath) {
    if ($env:NORNIR_CURSOR_WORKER_ENV_FILE -and (Test-Path -LiteralPath $env:NORNIR_CURSOR_WORKER_ENV_FILE)) {
        $EnvFilePath = $env:NORNIR_CURSOR_WORKER_ENV_FILE
    }
    else {
        $dockerRoot = $env:NORNIR_DOCKER_USER_ROOT
        if ([string]::IsNullOrWhiteSpace($dockerRoot)) { $dockerRoot = 'D:\Docker' }
        $canonical = Join-Path $dockerRoot "Run\nornir-cursor-worker\nornir-cursor-worker.run.env"
        if (Test-Path -LiteralPath $canonical) {
            $EnvFilePath = $canonical
        }
        else {
            $EnvFilePath = Join-Path $PSScriptRoot ".env.cursor-worker"
        }
    }
}

$forward = @{
    RepoRoot                 = $RepoRoot
    EnvFilePath              = $EnvFilePath
    LiveMount                = $true
    UseUniqueWorkspaceFolder = $true
    Gpu                      = $true
}
if ($WorkspaceRunParent) {
    $forward.WorkspaceRunParent = $WorkspaceRunParent
}

if ($null -eq $ForwardArgs -or $ForwardArgs.Count -eq 0) {
    & $worker @forward
}
else {
    & $worker @forward @ForwardArgs
}
