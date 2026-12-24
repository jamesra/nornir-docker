<#
.SYNOPSIS
  Run the cursor-dev Compose service (run phase counterpart to docker-build.ps1).

.DESCRIPTION
  Resolves the monorepo root, sets location there, and runs:
    docker compose -f nornir-docker/compose.cursor-dev.yaml run --rm [--gpus all] cursor-dev [@args]

  Use -Clone to run service cursor-dev-clone (named Docker volume at /workspace with fresh clone / branch sync).

  Requires `nornir-docker/.env` (for ${NORNIR_TESTDATA_HOST} substitution) or NORNIR_TESTDATA_HOST already set
  in the environment. Copy from `nornir-docker/dev/example.cursor-dev.run.env` if missing.
  Optional: set `NORNIR_REPRO_DATA_HOST` in `.env` to mount your repro corpus at `/data` (compose sets `INPUT_NORNIR_DATA=/data`).

.PARAMETER Gpu
  Adds `--gpus all` to the compose run (for CuPy/GPU in the container).

.PARAMETER Clone
  Run the cursor-dev-clone service (isolated clone in named volume) instead of cursor-dev (bind-mounted repo root).

.PARAMETER Command
  Shell text to run non-interactively after the entry script (installs, mounts) has run, in /workspace. No TTY is
  allocated, and the script exits with the command's exit code. For tests in CI-like use and for agents.

.PARAMETER RemainingArgs
  Passed to the container after the service name (e.g. an alternate command). Not combined with -Command.

.EXAMPLE
  .\nornir-docker\run-cursor-dev.ps1 -Command 'pytest nornir-shared/tests -q'
#>
param(
    [switch]$Gpu,

    [switch]$Clone,

    [string]$Command,

    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$RemainingArgs
)

$ErrorActionPreference = 'Stop'

$DockerDir = $PSScriptRoot
$RepoRoot = Split-Path -Parent $DockerDir
$envFile = Join-Path $DockerDir '.env'
$exampleRel = 'nornir-docker/dev/example.cursor-dev.run.env'

if (-not (Test-Path -LiteralPath $envFile) -and [string]::IsNullOrWhiteSpace($env:NORNIR_TESTDATA_HOST)) {
    Write-Error @"
Missing host test data configuration. Do one of:
  Copy nornir-docker/dev/example.cursor-dev.run.env to nornir-docker/.env and set NORNIR_TESTDATA_HOST, or
  set environment variable NORNIR_TESTDATA_HOST to your WSL2 path to nornir-testdata.
See $exampleRel and nornir-docker/README.md
"@
}

if (Test-Path -LiteralPath $envFile) {
    $raw = Get-Content -LiteralPath $envFile -Raw -ErrorAction SilentlyContinue
    # (?m)^ anchors on each line, so commented example lines (# NORNIR_TESTDATA_HOST=...) don't count.
    if ($raw -match '(?m)^[ \t]*NORNIR_TESTDATA_HOST\s*=\s*/home/youruser/nornir-testdata') {
        Write-Warning "NORNIR_TESTDATA_HOST in nornir-docker/.env still looks like the placeholder. Update it to your real WSL2 path."
    }
}

Set-Location -LiteralPath $RepoRoot

$composeFile = Join-Path $DockerDir 'compose.cursor-dev.yaml'
$composeFiles = @('-f', $composeFile)

$userRoot = $env:NORNIR_DOCKER_USER_ROOT
if (-not [string]::IsNullOrWhiteSpace($userRoot)) {
    foreach ($rel in @(
            'Run\nornir-net-mounts\compose.net-mounts.override.yaml',
            'Run\nornir-dev\compose.net-mounts.override.yaml'
        )) {
        $netMountsOverride = Join-Path $userRoot $rel
        if (Test-Path -LiteralPath $netMountsOverride) {
            $composeFiles += @('-f', $netMountsOverride)
            Write-Host "Using net-mounts override: $netMountsOverride"
            break
        }
    }
}

if ($Command -and $RemainingArgs) {
    Write-Error "-Command can't be combined with extra arguments; put the whole command in -Command."
}

$runArgs = @(
    'compose'
) + $composeFiles + @(
    'run', '--rm'
)
if ($Command) {
    # No TTY: the run is non-interactive and its output is captured.
    $runArgs += '-T'
}
if ($Gpu) {
    $runArgs += @('--gpus', 'all')
}
$serviceName = if ($Clone) { 'cursor-dev-clone' } else { 'cursor-dev' }
$runArgs += $serviceName
if ($Command) {
    # Replacing the compose `command:` drops the entry script, so name it again and hand it the command.
    $runArgs += @('/bin/bash', '/usr/local/bin/cursor-dev-entry.sh', 'bash', '-c', $Command)
}
foreach ($a in $RemainingArgs) {
    $runArgs += $a
}

Write-Host "docker $($runArgs -join ' ')"
& docker @runArgs
exit $LASTEXITCODE
