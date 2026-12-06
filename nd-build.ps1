<#
.SYNOPSIS
  Run nornir-build inside the Nornir Docker image (cwd mounted at /workspace).

.DESCRIPTION
  Host entry point is nd-build so it does not shadow a locally installed nornir-build.
  Default image: the build appliance's images (what `stack.ps1 nornir-build pull` / docker-pull.ps1 fetch):
  nornir:cupy with -Gpu or NORNIR_DOCKER_GPU=1, else nornir:prod. NORNIR_DOCKER_IMAGE overrides it
  (e.g. nornir:dev for a locally built development image).

.PARAMETER Gpu
  Passes --gpus all to docker run and defaults the image to nornir:cupy. The host needs an NVIDIA driver and
  Docker GPU passthrough (NVIDIA container toolkit on Linux).

.PARAMETER NornirBuildArgs
  All remaining arguments are forwarded to nornir-build inside the container.
#>
param(
    [switch]$Gpu,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$NornirBuildArgs
)

$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'NornirDockerRun.ps1')

$useGpu = $Gpu -or ($env:NORNIR_DOCKER_GPU -eq '1')
$image = if ($env:NORNIR_DOCKER_IMAGE) { $env:NORNIR_DOCKER_IMAGE } elseif ($useGpu) { 'nornir:cupy' } else { 'nornir:prod' }
$work = (Get-Location).ProviderPath

$runArgs = [System.Collections.ArrayList]@('run', '--rm', '-i')
Add-NornirDockerInteractiveTtyArgs -RunArgs $runArgs
Add-NornirDockerGpuArgs -RunArgs $runArgs -Gpu:$useGpu -ForceGpuFlagOnly
Add-NornirDockerUlimitArgs -RunArgs $runArgs
Add-NornirDockerExtraRunArgs -RunArgs $runArgs
Add-NornirDockerMqttRunArgs -RunArgs $runArgs
[void]$runArgs.Add('-v')
[void]$runArgs.Add("${work}:/workspace")
[void]$runArgs.Add('-w')
[void]$runArgs.Add('/workspace')
[void]$runArgs.Add($image)
[void]$runArgs.Add('nornir-build')
foreach ($a in $NornirBuildArgs) {
    [void]$runArgs.Add($a)
}

& docker @runArgs
exit $LASTEXITCODE
