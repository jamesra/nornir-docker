<#
.SYNOPSIS
  Everyday launcher for the remote Nornir build appliance (interactive shell + path-B CIFS).

.DESCRIPTION
  Creates a unique workspace under <ROOT>/Work/nornir-build-<version>-<stamp>, enables
  in-container CIFS/NFS from shared Run\nornir-net-mounts (CAP_SYS_ADMIN), adds CAP_SYS_PTRACE so
  py-spy can profile running builds, picks nornir:cupy vs nornir:prod (by -Gpu/-NoGpu, then
  NORNIR_DOCKER_GPU, then a GPU probe) when -Image is omitted, and starts an interactive container.
  This is not the programmer Dev Container (run-cursor-dev) or the AI worker (start-cursor-worker).

.PARAMETER Image
  Docker image. Default: GPU probe -> nornir:cupy or nornir:prod. Use nornir:dev-cursor-base with -Clone for live packages.

.PARAMETER Version
  Version label in the workspace folder name (sanitized). Default: the image's org.opencontainers.image.version
  label (the installed release), else monorepo VERSION, else 'local'. With -Clone: -CloneBranch, else VERSION.

.PARAMETER Clone
  Host-side git clone into the unique workspace (for -Image nornir:dev-cursor-base). Default image baked packages leave an empty /workspace.

.PARAMETER CloneUrl
  Git clone URL when -Clone is set. Default: origin of RepoRoot.

.PARAMETER CloneBranch
  Branch for -Clone (-b). Also used to derive -Version when -Version is omitted.

.PARAMETER RepoRoot
  Monorepo root for scripts and default clone URL. Default: parent of nornir-docker.

.PARAMETER DockerUserRoot
  Machine-local Docker root. Default: NORNIR_DOCKER_USER_ROOT, else D:\Docker (Windows) or /srv/docker (Linux).

.PARAMETER Gpu
  Force --gpus all. Without -Gpu or -NoGpu, NORNIR_DOCKER_GPU=1 or 0 (process env, e.g. from
  nornir-build.run.env through stack.ps1) decides; the GPU probe runs only when it is unset.

.PARAMETER NoGpu
  Never pass --gpus all (even if probe succeeds or NORNIR_DOCKER_GPU=1).

.PARAMETER SkipNetMounts
  Do not enable path-B CIFS (not recommended for production appliance).

.PARAMETER RequireNetMounts
  Fail if Run\nornir-net-mounts layout is missing (default: true when layout root exists).

.PARAMETER WorkspaceParent
  Parent for unique session folders. Default: <ROOT>/Work (`stack.ps1 prune` removes old ones).

.PARAMETER Detach
  docker run -d instead of interactive.

.PARAMETER KeepContainer
  Do not pass --rm.

.PARAMETER ContainerName
  Optional container name.
#>
param(
    [string]$Image = '',
    [string]$Version = '',
    [switch]$Clone,
    [string]$CloneUrl = '',
    [string]$CloneBranch = '',
    [string]$RepoRoot = '',
    [string]$DockerUserRoot = '',
    [switch]$Gpu,
    [switch]$NoGpu,
    [switch]$SkipNetMounts,
    [switch]$RequireNetMounts,
    [string]$WorkspaceParent = '',
    [switch]$Detach,
    [switch]$KeepContainer,
    [string]$ContainerName = ''
)

$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'NornirDockerRun.ps1')
. (Join-Path $PSScriptRoot 'NornirDevRunMounts.ps1')
. (Join-Path $PSScriptRoot 'NornirDotEnv.ps1')

$DockerUserRoot = Get-NornirDockerUserRoot -DockerUserRoot $DockerUserRoot
if ([string]::IsNullOrWhiteSpace($RepoRoot)) {
    $RepoRoot = Split-Path -Parent $PSScriptRoot
}
$RepoRoot = (Resolve-Path -LiteralPath $RepoRoot).ProviderPath

try {
    $Host.UI.RawUI.WindowTitle = 'nornir-build'
}
catch {
}

function Sanitize-NornirVersionLabel {
    param([string]$Raw)
    if ([string]::IsNullOrWhiteSpace($Raw)) { return 'local' }
    $s = $Raw.Trim() -replace '[\\/:*?"<>|]', '-' -replace '\s+', '-'
    $s = $s.Trim('-')
    if ([string]::IsNullOrWhiteSpace($s)) { return 'local' }
    return $s
}

# Image selection. -NoGpu / -Gpu win; then an explicit NORNIR_DOCKER_GPU (1 or 0, e.g. from
# <stack>.run.env through stack.ps1); the GPU probe runs only when the variable is unset.
$useGpu = $false
$gpuSetting = "$env:NORNIR_DOCKER_GPU".Trim()
if ($NoGpu) {
    $useGpu = $false
    Remove-Item Env:NORNIR_DOCKER_GPU -ErrorAction SilentlyContinue
}
elseif ($Gpu) {
    $useGpu = $true
    $env:NORNIR_DOCKER_GPU = '1'
}
elseif ($gpuSetting -eq '1') {
    $useGpu = $true
    Write-Host 'GPU: NORNIR_DOCKER_GPU=1 (probe skipped)'
}
elseif ($gpuSetting -eq '0') {
    $useGpu = $false
    Write-Host 'GPU: NORNIR_DOCKER_GPU=0 (probe skipped)'
}
elseif ($gpuSetting) {
    Write-Error "NORNIR_DOCKER_GPU must be 1 (GPU), 0 (CPU) or unset (probe); got '$gpuSetting'."
}
else {
    & (Join-Path $PSScriptRoot 'Test-NornirGpu.ps1') -Quiet | Out-Null
    $useGpu = ($env:NORNIR_DOCKER_GPU -eq '1')
}

if ([string]::IsNullOrWhiteSpace($Image)) {
    if ($Clone) {
        $Image = 'nornir:dev-cursor-base'
    }
    elseif ($useGpu) {
        $Image = 'nornir:cupy'
    }
    else {
        $Image = 'nornir:prod'
    }
}
Write-Host "Image: $Image (GPU=$useGpu)"

# Resolve version label
if ([string]::IsNullOrWhiteSpace($Version)) {
    if (-not [string]::IsNullOrWhiteSpace($CloneBranch)) {
        $Version = $CloneBranch
    }
    else {
        # Name the folder after the release baked into the image (its OCI version label), not the host
        # checkout's VERSION file, which lags the installed image.
        $versionPath = Join-Path $RepoRoot 'VERSION'
        $imageVersion = $null
        if (-not $Clone) {
            $imageVersion = (& docker image inspect $Image --format '{{index .Config.Labels "org.opencontainers.image.version"}}' 2>$null)
            if ($LASTEXITCODE -ne 0) { $imageVersion = $null }
        }
        if (-not [string]::IsNullOrWhiteSpace($imageVersion) -and $imageVersion -ne '<no value>') {
            $Version = $imageVersion.Trim()
        }
        elseif (Test-Path -LiteralPath $versionPath) {
            $Version = (Get-Content -LiteralPath $versionPath -Raw).Trim()
        }
        else {
            $Version = 'local'
        }
    }
}
$versionSafe = Sanitize-NornirVersionLabel -Raw $Version
$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMdd-HHmmss')
if ([string]::IsNullOrWhiteSpace($WorkspaceParent)) {
    $WorkspaceParent = Join-Path $DockerUserRoot 'Work'
}
$sessionName = "nornir-build-${versionSafe}-${stamp}"
$sessionDir = Join-Path $WorkspaceParent $sessionName
Write-Host "Workspace: $sessionDir"

# Optional host clone (live packages with nornir:dev-cursor-base)
if ($Clone) {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        Write-Error 'git is required for -Clone'
    }
    if ([string]::IsNullOrWhiteSpace($CloneUrl)) {
        $CloneUrl = (& git -C $RepoRoot remote get-url origin 2>$null)
        if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($CloneUrl)) {
            Write-Error 'Could not resolve -CloneUrl; pass -CloneUrl explicitly'
        }
    }
    $parent = Split-Path -Parent $sessionDir
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        $null = New-Item -ItemType Directory -Force -Path $parent
    }
    $cloneArgs = @('clone', '--recurse-submodules')
    if (-not [string]::IsNullOrWhiteSpace($CloneBranch)) {
        $cloneArgs += @('-b', $CloneBranch)
    }
    $cloneArgs += @($CloneUrl, $sessionDir)
    Write-Host ("git " + ($cloneArgs -join ' '))
    & git @cloneArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Error 'git clone failed'
    }
}
else {
    $null = New-Item -ItemType Directory -Force -Path $sessionDir
}

# Shared net-mounts env
$envPaths = Get-NornirDevRunEnvFilePaths -ScriptsRepoRoot $RepoRoot -DockerUserRoot $DockerUserRoot
foreach ($p in $envPaths) {
    if (Test-Path -LiteralPath $p) {
        Import-NornirDotEnvFile -Path $p
        Write-Host "Loaded env: $p"
        break
    }
}

$netMountsRoot = Get-NornirNetMountsRunRoot -DockerUserRoot $DockerUserRoot
$tsvPath = Join-Path (Join-Path $netMountsRoot 'net-mounts') 'nas-mounts.tsv'
$requireMounts = $RequireNetMounts -or (-not $SkipNetMounts)
if (-not $SkipNetMounts) {
    if (-not (Test-Path -LiteralPath $tsvPath)) {
        if ($requireMounts) {
            Write-Error @"
Missing shared CIFS layout: $tsvPath
Run connectomes-deploy's Initialize-DockerHost.ps1 -Role compute (not nornir-docker/deploy/), then list the
shares in nas-mounts.tsv and the logins in secrets/net-creds/*.cred:
https://connectomes.pitt.edu/how-to/run-the-build-appliance.html#appliance-nas-shares
Or pass -SkipNetMounts (not recommended for the production appliance).
"@
        }
    }
}

$runArgs = [System.Collections.ArrayList]::new()
[void]$runArgs.Add('run')
if (-not $KeepContainer) {
    [void]$runArgs.Add('--rm')
}
[void]$runArgs.Add('-i')
if (-not $Detach) {
    Add-NornirDockerInteractiveTtyArgs -RunArgs $runArgs
}
else {
    [void]$runArgs.Add('-d')
}
if (-not [string]::IsNullOrWhiteSpace($ContainerName)) {
    [void]$runArgs.Add('--name')
    [void]$runArgs.Add($ContainerName)
}

Add-NornirDockerGpuArgs -RunArgs $runArgs -Gpu:$useGpu -ForceGpuFlagOnly
Add-NornirDockerUlimitArgs -RunArgs $runArgs
# Let py-spy (and gdb) attach to running builds for live profiling.
[void]$runArgs.Add('--cap-add')
[void]$runArgs.Add('SYS_PTRACE')
# docker-init as PID 1: forwards SIGTERM (PID 1 'sleep infinity' ignored it, so every stop
# waited out the timeout) and reaps orphans of docker-exec'd jobs (srv zombies, 2026-11).
[void]$runArgs.Add('--init')
Add-NornirDockerExtraRunArgs -RunArgs $runArgs

# Shared memory: multiprocessing pools fail with Docker's 64 MB default.
$shmSize = if ($env:NORNIR_DOCKER_SHM_SIZE) { $env:NORNIR_DOCKER_SHM_SIZE } else { '64g' }
[void]$runArgs.Add("--shm-size=$shmSize")

# Remote debugging: publish debugpy on loopback only (reach it with `stack.ps1 tunnel`).
# Inside: python -m pip install debugpy; python -m debugpy --listen 0.0.0.0:5678 --wait-for-client -m <module> ...
if ($env:NORNIR_DEBUGPY -eq '1') {
    $dbgPort = if ($env:NORNIR_DEBUGPY_PORT) { $env:NORNIR_DEBUGPY_PORT } else { '5678' }
    [void]$runArgs.Add('-p')
    [void]$runArgs.Add("127.0.0.1:${dbgPort}:${dbgPort}")
    [void]$runArgs.Add('-e')
    [void]$runArgs.Add("NORNIR_DEBUGPY_PORT=$dbgPort")
    Write-Host "  debugpy: 127.0.0.1:$dbgPort published (start your command under python -m debugpy --listen 0.0.0.0:$dbgPort)"
}

# Persistent logs (unified logging convention: NORNIR_LOG_ROOT).
$logsDir = Join-Path (Join-Path $DockerUserRoot 'Logs') 'nornir-build'
$null = New-Item -ItemType Directory -Force -Path $logsDir
[void]$runArgs.Add('-v')
[void]$runArgs.Add("${logsDir}:/var/log/nornir")
[void]$runArgs.Add('-e')
[void]$runArgs.Add('NORNIR_LOG_ROOT=/var/log/nornir')

# Persistent projects: scripts, records and state that must outlive a container rebuild (each rebuild gets a new
# /workspace under Work, and `stack.ps1 prune` deletes old ones). One folder per topic: /projects/<topic>.
# NORNIR_DOCKER_PROJECTS_ROOT overrides the host path. Never under Work.
$projectsDir = if ($env:NORNIR_DOCKER_PROJECTS_ROOT) { $env:NORNIR_DOCKER_PROJECTS_ROOT } else { Join-Path $DockerUserRoot 'Projects' }
$null = New-Item -ItemType Directory -Force -Path $projectsDir
[void]$runArgs.Add('-v')
[void]$runArgs.Add("${projectsDir}:/projects")

# MQTT: by default publish to the co-located dashboard's broker as mosquitto on its compose network
# (NORNIR_MQTT_NETWORK, default nornir-dashboard_default). Add-NornirDockerMqttRunArgs creates that network when
# the dashboard has not started yet, so either can start first; the dashboard stack attaches to it, and the
# publisher reconnects once the broker is up. host.docker.internal is no fallback: on Linux the broker's host port
# binds 127.0.0.1, which host-gateway does not reach. A broker elsewhere: set NORNIR_MQTT_HOST (host.docker.internal
# still resolves, see --add-host below).
if (-not $env:NORNIR_MQTT_HOST) {
    $env:NORNIR_MQTT_HOST = 'mosquitto'
}
if (-not $env:NORNIR_MQTT_PORT) {
    $env:NORNIR_MQTT_PORT = '1883'
}
Add-NornirDockerMqttRunArgs -RunArgs $runArgs
if ($env:NORNIR_MQTT_ENABLE) {
    [void]$runArgs.Add('-e')
    [void]$runArgs.Add("NORNIR_MQTT_ENABLE=$($env:NORNIR_MQTT_ENABLE)")
}
[void]$runArgs.Add('--add-host')
[void]$runArgs.Add('host.docker.internal:host-gateway')

# Workspace bind
[void]$runArgs.Add('-v')
[void]$runArgs.Add("${sessionDir}:/workspace")
[void]$runArgs.Add('-w')
[void]$runArgs.Add('/workspace')

# Path-B net mounts (appliance: shared nornir-net-mounts only - not programmer testdata/volumes)
if (-not $SkipNetMounts) {
    $netEnvOnly = @(Join-Path $netMountsRoot 'nornir-net-mounts.run.env')
    $resolved = Get-NornirNetMountsHostPaths -EnvPaths $netEnvOnly -DockerUserRoot $DockerUserRoot
    if (-not $resolved) {
        Write-Error @"
Path-B CIFS required but host mount dirs were not resolved.
Expected under $netMountsRoot (net-mounts + secrets\net-creds), or set
NORNIR_NET_MOUNTS_DIR_HOST / NORNIR_NET_CREDS_DIR_HOST in nornir-net-mounts.run.env.
"@
    }
    $netMountsDir = $resolved.MountsDir
    $netCredsDir = $resolved.CredsDir
    Assert-NornirNetMountHostPathsReady -MountsDir $netMountsDir -CredsDir $netCredsDir
    [void]$runArgs.Add('-v')
    [void]$runArgs.Add("${netMountsDir}:/etc/nornir-net-mounts:ro")
    [void]$runArgs.Add('-v')
    [void]$runArgs.Add("${netCredsDir}:/run/secrets/net-creds:ro")
    [void]$runArgs.Add('-e')
    [void]$runArgs.Add('NORNIR_NET_MOUNTS=1')
    [void]$runArgs.Add('--cap-add')
    [void]$runArgs.Add('SYS_ADMIN')
    [void]$runArgs.Add('--cap-add')
    [void]$runArgs.Add('DAC_READ_SEARCH')
    [void]$runArgs.Add('--security-opt')
    [void]$runArgs.Add('apparmor=unconfined')
    Write-Host '  mount: in-container CIFS/NFS (path B) -> /etc/nornir-net-mounts'
}

[void]$runArgs.Add($Image)
if ($Detach) {
    [void]$runArgs.Add('sleep')
    [void]$runArgs.Add('infinity')
}
else {
    [void]$runArgs.Add('bash')
}

Write-Host ("docker " + ($runArgs -join ' '))
Write-Host 'Inside: findmnt -t cifs ; nornir-build ...'
& docker @runArgs
exit $LASTEXITCODE
