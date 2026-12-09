<#
.SYNOPSIS
  Start, restart, or rebuild the co-located Mosquitto + nornir-dashboard stack.

.DESCRIPTION
  Runs docker compose -f compose.dashboard.yaml for the fixed project name
  ``nornir-dashboard`` (stable volumes/networks across cwd). Loads
  nornir-dashboard.run.env from Run\nornir-dashboard
  when present and passes it to compose. NORNIR_DASHBOARD_BIND_HOST and
  NORNIR_DASHBOARD_HOST_PORT (defaults 127.0.0.1 and 80) set the published
  address; the health probe and printed URL use the same values.

  Use -Rebuild when deploying local nornir-builddashboard code changes during
  testing: rebuilds the nornir-dashboard image and recreates only that
  container (Mosquitto is left running so retained run meta stays available).
  Hard-refresh the browser after -Rebuild; the UI also reloads /api/runs when
  the WebSocket reconnects.

.PARAMETER DockerUserRoot
  Machine-local Docker root. Default: NORNIR_DOCKER_USER_ROOT or C:\Docker.

.PARAMETER RepoRoot
  Monorepo root (parent of nornir-docker). Default: parent of this script's directory.

.PARAMETER Down
  Run compose down instead of up -d.

.PARAMETER Rebuild
  Rebuild the nornir-dashboard image and force-recreate the dashboard container
  without restarting Mosquitto (retained MQTT meta for live runs is preserved).

.PARAMETER NoCache
  With -Rebuild, pass ``--no-cache`` to ``docker compose build`` before up so
  every layer is rebuilt (slower; use when layer cache hides code changes).
#>
param(
    [string]$DockerUserRoot = '',
    [string]$RepoRoot = '',
    [switch]$Down,
    [switch]$Rebuild,
    [switch]$NoCache
)

$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'NornirDevRunMounts.ps1')
. (Join-Path $PSScriptRoot 'NornirDotEnv.ps1')
. (Join-Path $PSScriptRoot 'NornirBuildDashboard.ps1')

if ($NoCache -and -not $Rebuild) {
    Write-Error '-NoCache requires -Rebuild.'
}
if ($Down -and $Rebuild) {
    Write-Error 'Use either -Down or -Rebuild, not both.'
}

$DockerUserRoot = Get-NornirDockerUserRoot -DockerUserRoot $DockerUserRoot
if ([string]::IsNullOrWhiteSpace($RepoRoot)) {
    $RepoRoot = Split-Path -Parent $PSScriptRoot
}
$RepoRoot = (Resolve-Path -LiteralPath $RepoRoot).ProviderPath
$composeFile = Join-Path $PSScriptRoot 'compose.dashboard.yaml'
if (-not (Test-Path -LiteralPath $composeFile)) {
    Write-Error "Missing $composeFile"
}

if (-not $Down) {
    $needsSources = $Rebuild -or -not (Test-NornirDashboardImagePresent)
    if ($needsSources) {
        $buildDashboardDir = Set-NornirBuildDashboardComposeContext -RepoRoot $RepoRoot
        Write-Host "Dashboard build context: $buildDashboardDir"
    }
}

# Keep volumes/networks stable regardless of invocation directory.
$ComposeProject = 'nornir-dashboard'

$runDir = Join-Path (Join-Path $DockerUserRoot 'Run') 'nornir-dashboard'
$runEnv = Join-Path $runDir 'nornir-dashboard.run.env'
if (Test-Path -LiteralPath $runEnv) {
    Import-NornirDotEnvFile -Path $runEnv
    Write-Host "Loaded env: $runEnv"
}
else {
    Write-Host "No nornir-dashboard.run.env at $runEnv (using compose defaults / process env)"
}

$envFiles = @()
if (Test-Path -LiteralPath $runEnv) {
    $envFiles += '--env-file'
    $envFiles += $runEnv
}

# Published dashboard address, from the same variables (and defaults) as the
# ports: entry in compose.dashboard.yaml. A wildcard bind is probed on loopback.
$dashboardBindHost = if ($env:NORNIR_DASHBOARD_BIND_HOST) { $env:NORNIR_DASHBOARD_BIND_HOST } else { '127.0.0.1' }
$dashboardHostPort = if ($env:NORNIR_DASHBOARD_HOST_PORT) { $env:NORNIR_DASHBOARD_HOST_PORT } else { '80' }
$dashboardProbeHost = if ($dashboardBindHost -in @('0.0.0.0', '::', '[::]')) { '127.0.0.1' } else { $dashboardBindHost }
$dashboardUrl = if ($dashboardHostPort -eq '80') { "http://$dashboardProbeHost/" } else { "http://${dashboardProbeHost}:$dashboardHostPort/" }

function Invoke-DashboardCompose {
    param(
        [Parameter(Mandatory = $true)]
        [string[]]$ComposeArgs
    )
    # Do not pipe `docker compose` through Out-Host/Out-Null: on Windows that
    # redirects stdout and Compose often fails with
    # "failed to get console: The handle is invalid".
    # Do not let Compose stdout enter the PowerShell success stream either:
    # `$code = Invoke-DashboardCompose ...` would then capture log lines and
    # break `($code -ne 0)` checks. Start-Process keeps the console and
    # returns only the process exit code.
    if ([string]::IsNullOrWhiteSpace($env:COMPOSE_PROGRESS)) {
        $env:COMPOSE_PROGRESS = 'plain'
    }
    if ([string]::IsNullOrWhiteSpace($env:COMPOSE_ANSI)) {
        $env:COMPOSE_ANSI = 'never'
    }

    $dockerCmd = Get-Command docker -ErrorAction Stop
    $argList = [System.Collections.Generic.List[string]]::new()
    [void]$argList.Add('compose')
    [void]$argList.Add('-p')
    [void]$argList.Add($ComposeProject)
    [void]$argList.Add('-f')
    [void]$argList.Add($composeFile)
    foreach ($item in $envFiles) {
        [void]$argList.Add([string]$item)
    }
    foreach ($item in $ComposeArgs) {
        [void]$argList.Add([string]$item)
    }

    $proc = Start-Process -FilePath $dockerCmd.Source `
        -ArgumentList $argList.ToArray() `
        -NoNewWindow -Wait -PassThru
    if ($null -eq $proc) {
        return 1
    }
    return [int]$proc.ExitCode
}

function Test-DashboardServiceRunning {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ServiceName
    )

    $services = & docker compose -p $ComposeProject -f $composeFile @envFiles ps --status running --services $ServiceName
    if ($LASTEXITCODE -ne 0) {
        return $false
    }

    $matches = @($services | Where-Object { $_.Trim() -eq $ServiceName })
    return ($matches.Count -gt 0)
}

function Test-DashboardHttp {
    try {
        $probe = Invoke-WebRequest -Uri $dashboardUrl -UseBasicParsing -TimeoutSec 3
        return ($probe.StatusCode -ge 200 -and $probe.StatusCode -lt 500)
    }
    catch {
        return $false
    }
}

function Repair-DashboardDataVolumeOwnership {
    # Compose names the volume ``<project>_dashboard-data``. Older images (or a
    # root one-shot) may leave SQLite owned by root; USER 10001 then crashes with
    # "attempt to write a readonly database".
    $volumeName = "${ComposeProject}_dashboard-data"
    & docker volume inspect $volumeName 1>$null 2>$null
    if ($LASTEXITCODE -ne 0) {
        return
    }

    Write-Host "Ensuring $volumeName is owned by uid 10001 (dashboard)..."
    $dockerCmd = Get-Command docker -ErrorAction Stop
    $proc = Start-Process -FilePath $dockerCmd.Source -ArgumentList @(
        'run', '--rm',
        '-u', '0',
        '-v', "${volumeName}:/data",
        'alpine',
        'chown', '-R', '10001:10001', '/data'
    ) -NoNewWindow -Wait -PassThru
    if ($null -eq $proc -or $proc.ExitCode -ne 0) {
        $code = if ($null -eq $proc) { 'null' } else { $proc.ExitCode }
        Write-Warning "Could not chown $volumeName (exit $code)"
    }
}

Push-Location $PSScriptRoot
try {
    if ($Down) {
        $code = Invoke-DashboardCompose -ComposeArgs @('down')
        if ($code -ne 0) {
            Write-Error "docker compose failed (exit $code)"
        }
    }
    else {
        if ($Rebuild) {
            # --pull: rebuild on the current python:3.14-slim-bookworm (Debian and Python patches), not a cached copy.
            $buildArgs = @('build', '--pull', 'nornir-dashboard')
            if ($NoCache) {
                $buildArgs = @('build', '--pull', '--no-cache', 'nornir-dashboard')
                Write-Host 'Rebuilding nornir-dashboard image (no cache)...'
            }
            else {
                Write-Host 'Rebuilding nornir-dashboard image...'
            }
            # The image's org.opencontainers.image.revision label (compose.dashboard.yaml build.args).
            $dashboardContext = if ($env:NORNIR_BUILDDASHBOARD_CONTEXT) { $env:NORNIR_BUILDDASHBOARD_CONTEXT } else { Join-Path $PSScriptRoot '..\nornir-builddashboard' }
            $revision = (& git -C $dashboardContext rev-parse HEAD 2>$null)
            if ($LASTEXITCODE -eq 0 -and $revision) {
                if (& git -C $dashboardContext status --porcelain --untracked-files=no 2>$null) { $revision = "$revision-dirty" }
                $env:NORNIR_DASHBOARD_REVISION = $revision
            }
            $code = Invoke-DashboardCompose -ComposeArgs $buildArgs
            if ($code -ne 0) {
                Write-Error "docker compose build failed (exit $code)"
            }

            # Ensure broker is up without recreating it (keeps retained run meta).
            if (Test-DashboardServiceRunning -ServiceName 'mosquitto') {
                Write-Host 'Mosquitto is already running; leaving it unchanged.'
            }
            else {
                Write-Host 'Ensuring Mosquitto is up...'
                $code = Invoke-DashboardCompose -ComposeArgs @('up', '-d', 'mosquitto')
                if ($code -ne 0) {
                    if (Test-DashboardServiceRunning -ServiceName 'mosquitto') {
                        Write-Warning "mosquitto up returned exit $code, but service is already running - continuing"
                    }
                    else {
                        Write-Warning "Could not start mosquitto (exit $code). If host port :1883 is already occupied by another stack, adjust NORNIR_MQTT_BIND_HOST."
                    }
                }
            }

            # Recreate only the dashboard so it loads the new image and re-subscribes.
            Write-Host 'Removing existing nornir-dashboard container...'
            $code = Invoke-DashboardCompose -ComposeArgs @('rm', '-s', '-f', 'nornir-dashboard')
            if ($code -ne 0) {
                Write-Warning "docker compose rm returned exit $code for nornir-dashboard; continuing with recreate"
            }

            Repair-DashboardDataVolumeOwnership

            Write-Host 'Recreating nornir-dashboard container (Mosquitto left running)...'
            $code = Invoke-DashboardCompose -ComposeArgs @(
                'up', '-d', '--no-deps', 'nornir-dashboard'
            )
            if ($code -ne 0) {
                if (Test-DashboardHttp) {
                    Write-Warning "compose recreate failed (exit $code), but dashboard already responds at $dashboardUrl - continuing"
                }
                else {
                    Write-Error "docker compose failed (exit $code)"
                }
            }
        }
        else {
            Repair-DashboardDataVolumeOwnership
            $code = Invoke-DashboardCompose -ComposeArgs @('up', '-d')
            if ($code -ne 0) {
                # Host mosquitto (or another stack) may already own :1883; dashboard UI alone is enough.
                if (Test-DashboardHttp) {
                    Write-Warning "compose up failed (exit $code), but dashboard already responds at $dashboardUrl - continuing"
                }
                else {
                    Write-Error "docker compose failed (exit $code)"
                }
            }
        }
    }
}
finally {
    Pop-Location
}

if (-not $Down) {
    Write-Host "Dashboard: $dashboardUrl"
    Write-Host 'MQTT (host bind): see NORNIR_MQTT_BIND_HOST (default 127.0.0.1; widen only with a firewall rule)'
    if ($Rebuild) {
        Write-Host 'Hard-refresh the browser after -Rebuild. Live progress during the brief downtime is not replayed; retained run meta + SQLite history should reappear.'
    }
}
