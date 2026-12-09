# Shared docker run argument helpers for nornir-docker PowerShell scripts.
# Dot-source:  . (Join-Path $PSScriptRoot 'NornirDockerRun.ps1')

function Add-NornirDockerInteractiveTtyArgs {
    param([System.Collections.IList]$RunArgs)
    if ([Environment]::UserInteractive -and -not [Console]::IsInputRedirected) {
        [void]$RunArgs.Add('-t')
    }
}

function Add-NornirDockerGpuArgs {
    param(
        [System.Collections.IList]$RunArgs,
        [bool]$Gpu = $false,
        [switch]$ForceGpuFlagOnly
    )
    # When -ForceGpuFlagOnly, honor only the explicit $Gpu switch (callers that already resolved GPU).
    if ($ForceGpuFlagOnly) {
        if ($Gpu) {
            [void]$RunArgs.Add('--gpus')
            [void]$RunArgs.Add('all')
        }
        return
    }
    if ($Gpu -or $env:NORNIR_DOCKER_GPU -eq '1') {
        [void]$RunArgs.Add('--gpus')
        [void]$RunArgs.Add('all')
    }
}

function Add-NornirDockerUlimitArgs {
    param([System.Collections.IList]$RunArgs)
    $soft = if ($env:NORNIR_DOCKER_NOFILE_SOFT) { $env:NORNIR_DOCKER_NOFILE_SOFT } else { '65536' }
    $hard = if ($env:NORNIR_DOCKER_NOFILE_HARD) { $env:NORNIR_DOCKER_NOFILE_HARD } else { '65536' }
    [void]$RunArgs.Add('--ulimit')
    [void]$RunArgs.Add("nofile=${soft}:${hard}")
}

function Add-NornirDockerExtraRunArgs {
    param([System.Collections.IList]$RunArgs)
    if ($env:NORNIR_DOCKER_EXTRA_ARGS) {
        $extra = $env:NORNIR_DOCKER_EXTRA_ARGS.Trim() -split '\s+'
        foreach ($x in $extra) {
            if ($x) { [void]$RunArgs.Add($x) }
        }
    }
}

function Get-NornirDockerExtraArgsNetworks {
    <#
    .SYNOPSIS
      Network names that NORNIR_DOCKER_EXTRA_ARGS passes with --network / --net (either form, with or without '=').
    #>
    $tokens = @("$env:NORNIR_DOCKER_EXTRA_ARGS".Trim() -split '\s+' | Where-Object { $_ })
    $names = [System.Collections.Generic.List[string]]::new()
    for ($i = 0; $i -lt $tokens.Count; $i++) {
        $t = $tokens[$i]
        if ($t -match '^--net(work)?=(.+)$') {
            $names.Add($Matches[2])
        }
        elseif ($t -in @('--net', '--network') -and ($i + 1) -lt $tokens.Count) {
            $i++
            $names.Add($tokens[$i])
        }
    }
    # Unrolled on purpose: callers wrap the call in @(); ", array" would give them one element when it is empty.
    return $names.ToArray()
}

function Confirm-NornirDockerNetwork {
    <#
    .SYNOPSIS
      Create a Docker bridge network when it is missing.

    .DESCRIPTION
      Lets the build container start before the nornir-dashboard stack. Compose (checked with 5.8.1) attaches the
      stack to a same-named network it did not create (it only warns "exists but was not created by compose"), and
      its `down` leaves such a network, or one that still has containers, in place.
    #>
    param([Parameter(Mandatory)][string]$Name)
    & docker network inspect $Name 1>$null 2>$null
    if ($LASTEXITCODE -eq 0) { return }
    Write-Host "  MQTT: creating Docker network $Name (the nornir-dashboard stack joins it when it starts)"
    & docker network create $Name 1>$null
    if ($LASTEXITCODE -ne 0) {
        # Another launcher may have created it in the meantime.
        & docker network inspect $Name 1>$null 2>$null
        if ($LASTEXITCODE -ne 0) {
            throw "Could not create Docker network $Name"
        }
    }
}

function Add-NornirDockerMqttRunArgs {
    <#
    .SYNOPSIS
      Pass the dashboard broker's address to the container and join the broker's Docker network.

    .DESCRIPTION
      Does nothing when NORNIR_MQTT_HOST is unset (start-nornir-build.ps1 defaults it to mosquitto first).
      The container joins NORNIR_MQTT_NETWORK (default nornir-dashboard_default, the network of the
      nornir-dashboard compose project) when NORNIR_MQTT_NETWORK is set or NORNIR_MQTT_HOST is mosquitto, the
      broker's compose service name, which resolves only on that network. The network is created when missing, so
      the dashboard may start before or after the container. A --network in NORNIR_DOCKER_EXTRA_ARGS wins: no second
      --network is added (docker run refuses the same network twice), but the MQTT network is still created when
      the extra arguments name it.
    #>
    param([System.Collections.IList]$RunArgs)
    if (-not $env:NORNIR_MQTT_HOST) { return }
    $mqttPort = if ($env:NORNIR_MQTT_PORT) { $env:NORNIR_MQTT_PORT } else { '1883' }
    $mqttNetwork = if ($env:NORNIR_MQTT_NETWORK) { $env:NORNIR_MQTT_NETWORK } else { 'nornir-dashboard_default' }
    [void]$RunArgs.Add('-e')
    [void]$RunArgs.Add("NORNIR_MQTT_HOST=$($env:NORNIR_MQTT_HOST)")
    [void]$RunArgs.Add('-e')
    [void]$RunArgs.Add("NORNIR_MQTT_PORT=$mqttPort")

    $join = (-not [string]::IsNullOrWhiteSpace($env:NORNIR_MQTT_NETWORK)) -or ($env:NORNIR_MQTT_HOST -eq 'mosquitto')
    $extraNetworks = @(Get-NornirDockerExtraArgsNetworks)
    if ($extraNetworks.Count -gt 0) {
        if ($extraNetworks -contains $mqttNetwork) {
            Confirm-NornirDockerNetwork -Name $mqttNetwork
        }
        elseif ($join) {
            Write-Host "  MQTT: NORNIR_DOCKER_EXTRA_ARGS sets the network ($($extraNetworks -join ', ')); not joining $mqttNetwork"
        }
        return
    }
    if (-not $join) { return }
    Confirm-NornirDockerNetwork -Name $mqttNetwork
    [void]$RunArgs.Add('--network')
    [void]$RunArgs.Add($mqttNetwork)
}

function Add-NornirDockerPublishArgs {
    param(
        [System.Collections.IList]$RunArgs,
        [string]$Map
    )
    if ([string]::IsNullOrWhiteSpace($Map)) { return }
    foreach ($seg in $Map -split ';') {
        $t = $seg.Trim()
        if (-not $t) { continue }
        [void]$RunArgs.Add('-p')
        [void]$RunArgs.Add($t)
    }
}
