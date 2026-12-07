<#
.SYNOPSIS
  Tag and push Nornir, dashboard, gallery, and SAM2 trainer images to GHCR.

.DESCRIPTION
  Pushes every catalogue image that exists locally and whose GHCR tag does not
  already point at that image. A tag is unchanged when the local image's
  RepoDigests contain the digest returned by `docker buildx imagetools inspect`
  for that remote tag. Unchanged tags are skipped. A missing local image is
  skipped with a warning when you push the default set, and is an error when
  you named that image.

  Versioned tags (<variant>-<VERSION>, <VERSION>, and the Viking revision tags)
  are immutable. A versioned tag is pushed only when GHCR does not have it yet;
  if GHCR already has it on the same digest it is skipped. If any selected
  versioned tag exists on GHCR with a different digest, or its check fails,
  nothing is pushed: the error names the tag, the GHCR digest and the local
  one. Bump VERSION (nornir-bump-version) and rebuild. -Force does not change
  this. Floating tags (cupy, prod, latest, dev, ...) still move to the new image.

  The nornir:* images (dev, dev-cursor-base, cursor-worker, prod, cupy) are
  checked before anything is pushed. Their org.opencontainers.image.version and
  .revision labels must equal this checkout's VERSION and git HEAD, as
  docker-build.ps1 stamps them. If any selected one fails, nothing is tagged or
  pushed:
    - revision label 'unknown' or empty, or version label not VERSION (e.g. an
      image built by compose, labelled 0.0.0-dev / unknown, or a leftover from
      an older release): always refused, -Force does not override it;
    - revision label a different commit (a failed or partial build left an
      older image): refused unless -Force.
  The error names each image and its docker-build.ps1 command. After each push
  the GHCR tag's digest is read back and must match the local image, or the
  script fails.

  Requires docker login to ghcr.io first (PAT with write:packages).

  Catalogue (short name accepted by -Images):
    dev, dev-cursor-base, cursor-worker, prod, cupy
    dashboard, gallery, sam2-trainer
    Viking (opt-in only: never part of the default set):
      identity, annotation, corrections, certs, segmentation
  Groups: viking (the five Viking images), backend (every image a
  connectomes-deploy host runs: prod, cupy, dashboard, gallery and the Viking images).

  Viking images are built by connectomes-deploy's `stack.ps1 <stack> build`, which
  stamps org.opencontainers.image.revision with the Viking commit. They push as
  ghcr.io/<Owner>/<name>:latest and :<first 8 characters of that revision>. An
  image with no revision label, or one built from a dirty checkout, is refused
  unless -Force (then the revision tag falls back to the Viking checkout's short
  SHA, read from VIKING_REPO_ROOT_HOST or a Viking checkout next to the monorepo;
  for viking-segmentation-server, whose source is now Sam2Trainer's
  SegmentationServer, from SAM2TRAINER_REPO_ROOT_HOST or a Sam2Trainer checkout
  next to the monorepo).

  Not in this catalogue: eclipse-mosquitto:2 and nginx (public upstream images).

.PARAMETER Owner
  GHCR namespace. Default: jamesra (or $env:NORNIR_GHCR_OWNER).

.PARAMETER Images
  Catalogue names, groups, or local tags to push. Default: the whole catalogue
  except the Viking images. Examples: cupy, nornir:dev, dashboard, gallery,
  sam2-trainer, segmentation, viking, backend.

.PARAMETER Tags
  Same as -Images. Kept so existing ` -Tags prod,cupy ` commands still select
  only those images.

.PARAMETER IncludeDashboard
  With -Images or -Tags, also include dashboard, gallery, and sam2-trainer.
  With no image list, those three are already in the default set.

.PARAMETER List
  Print each catalogue image as clean, dirty, missing, or unknown. Do not tag
  or push.

.PARAMETER Help
  Show this help and exit. `-?` does the same.

.PARAMETER Force
  Push floating tags even when the remote digest already matches, and push
  nornir:* images whose revision label is another commit (with a warning).
  Never pushes an image whose revision label is 'unknown' or whose version
  label is not VERSION, and never re-pushes a versioned tag that GHCR already
  has.

.PARAMETER DryRun
  Print docker tag/push commands without running them. Still skips unchanged
  images unless -Force, and still refuses versioned tags GHCR already has.

.PARAMETER MaxAgeHours
  Warn (do not fail) if a local image that will be pushed was created more than
  this many hours ago. Default: 24. Set to 0 to disable.

.EXAMPLE
  .\nornir-docker\docker-push.ps1 -Help

.EXAMPLE
  .\nornir-docker\docker-push.ps1 -List

.EXAMPLE
  .\nornir-docker\docker-push.ps1 -Images cupy,gallery

.EXAMPLE
  .\nornir-docker\docker-push.ps1 -Images segmentation

.EXAMPLE
  .\nornir-docker\docker-push.ps1 -Images viking -List
#>
param(
    [string]$Owner = '',
    [string[]]$Images,
    [string[]]$Tags,
    [switch]$IncludeDashboard,
    [switch]$List,
    [switch]$Help,
    [switch]$Force,
    [switch]$DryRun,
    [double]$MaxAgeHours = 24
)

$ErrorActionPreference = 'Stop'

if ($Help) {
    Get-Help -Name $PSCommandPath -Full
    return
}

$DockerDir = $PSScriptRoot
$RepoRoot = Split-Path -Parent $DockerDir
$versionPath = Join-Path $RepoRoot 'VERSION'
if (-not (Test-Path -LiteralPath $versionPath)) {
    Write-Error "Missing VERSION at $versionPath"
}
$ver = (Get-Content -LiteralPath $versionPath -Raw).Trim()
if ([string]::IsNullOrWhiteSpace($ver)) {
    Write-Error 'VERSION file is empty'
}

if ([string]::IsNullOrWhiteSpace($Owner)) {
    if ($env:NORNIR_GHCR_OWNER -and $env:NORNIR_GHCR_OWNER.Trim()) {
        $Owner = $env:NORNIR_GHCR_OWNER.Trim()
    }
    else {
        $Owner = 'jamesra'
    }
}

function Invoke-NornirDockerCli {
    param([Parameter(Mandatory)][string[]]$DockerCliArgs)
    Write-Host ("docker " + ($DockerCliArgs -join ' '))
    if (-not $DryRun) {
        & docker @DockerCliArgs
        if ($LASTEXITCODE -ne 0) {
            Write-Error "docker failed: $($DockerCliArgs -join ' ')"
        }
    }
}

function Get-GhcrTagDigest {
    param([Parameter(Mandatory)][string]$Reference)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $output = & docker buildx imagetools inspect $Reference 2>&1 | Out-String
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previous
    }
    if ($code -ne 0) {
        if ($output -match 'not found|manifest unknown|no such manifest|NAME_UNKNOWN') {
            return @{ Status = 'absent'; Digest = '' }
        }
        $detail = ($output -replace '\s+', ' ').Trim()
        if ($detail.Length -gt 180) {
            $detail = $detail.Substring(0, 180)
        }
        return @{ Status = 'error'; Digest = ''; Detail = $detail }
    }
    $match = [regex]::Match($output, 'Digest:\s+(sha256:[0-9a-f]{64})')
    if (-not $match.Success) {
        return @{ Status = 'error'; Digest = ''; Detail = 'imagetools inspect returned no digest' }
    }
    return @{ Status = 'ok'; Digest = $match.Groups[1].Value; Detail = '' }
}

function Get-LocalRepoDigests {
    param([Parameter(Mandatory)][string]$LocalTag)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $json = & docker image inspect $LocalTag --format '{{json .RepoDigests}}' 2>$null
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previous
    }
    if ($code -ne 0 -or [string]::IsNullOrWhiteSpace($json)) {
        return $null
    }
    $parsed = $json | ConvertFrom-Json
    # Leading comma: a bare `return @()` unrolls to $null, and a built image never pushed (RepoDigests [])
    # would then count as not built.
    if ($null -eq $parsed) {
        return , @()
    }
    return , @($parsed)
}

function Test-RemoteDigestMatchesLocal {
    param(
        [Parameter(Mandatory)][string]$RemoteRepo,
        [string[]]$RepoDigests,
        $Remote
    )
    if ($Remote.Status -ne 'ok') {
        return $false
    }
    $needle = "${RemoteRepo}@$($Remote.Digest)"
    return $RepoDigests -contains $needle
}

function Get-VersionTagPushDecision {
    <#
    .SYNOPSIS
      Decide whether a versioned tag may be pushed. Versioned tags are immutable.
    .DESCRIPTION
      2026-12-06: re-pushing a changed image under an existing versioned tag moved nornir:cupy-1.7.6,
      prod-1.7.6, nornir-dashboard:1.7.6 and nornir-annotation-gallery:1.7.6 to new digests, so a
      versioned tag no longer named one build. A versioned tag is pushed only when it is absent on
      GHCR. No network access: $Remote is a Get-GhcrTagDigest result, $RepoDigests the local image's
      RepoDigests. Returns @{ Decision = 'push' | 'skip' | 'refuse'; Reason = '...' }.
    #>
    param(
        [Parameter(Mandatory)][string]$RemoteRepo,
        [Parameter(Mandatory)][string]$Tag,
        [AllowEmptyCollection()][string[]]$RepoDigests = @(),
        [Parameter(Mandatory)]$Remote,
        [string]$LocalLabel = '',
        [string]$BumpHint = 'bump VERSION'
    )
    $reference = "${RemoteRepo}:$Tag"
    if ($Remote.Status -eq 'absent') {
        return @{ Decision = 'push'; Reason = '' }
    }
    if ($Remote.Status -ne 'ok') {
        return @{
            Decision = 'refuse'
            Reason = "could not read $reference from GHCR ($($Remote.Detail)), so cannot confirm the versioned tag is new; fix the registry check and rerun"
        }
    }
    if (Test-RemoteDigestMatchesLocal -RemoteRepo $RemoteRepo -RepoDigests $RepoDigests -Remote $Remote) {
        return @{ Decision = 'skip'; Reason = '' }
    }
    $prefix = "${RemoteRepo}@"
    $localDigests = @($RepoDigests | Where-Object { $_ -and $_.StartsWith($prefix) } | ForEach-Object { $_.Substring($prefix.Length) })
    $localText = if ($localDigests.Count) { $localDigests -join ', ' } else { "not yet pushed to $RemoteRepo" }
    return @{
        Decision = 'refuse'
        Reason = "$reference already exists on GHCR with digest $($Remote.Digest); local $LocalLabel is $localText. Versioned tags are immutable: $BumpHint and rebuild"
    }
}

function Get-ImageFreshnessProblem {
    <#
    .SYNOPSIS
      Check a nornir:* image's version and revision labels against this checkout before it is pushed.
    .DESCRIPTION
      2026-12-01: a failed build left the 1.7.18 images in place and the push tagged them as 1.7.19.
      2026-12-06: compose builds nornir:dev-cursor-base labelled version 0.0.0-dev, revision unknown, and a
      bare push would have published it as dev-cursor-base-<VERSION>. An image must carry this checkout's
      VERSION and HEAD, as docker-build.ps1 stamps them. No docker access: pass the label values.
      Returns @{ Problem = '' or text; Overridable = $true when -Force may push it anyway }. An unknown
      revision or a wrong version is never overridable: it would put a wrong immutable versioned tag on GHCR.
    #>
    param(
        [AllowEmptyString()][string]$ImageVersion = '',
        [AllowEmptyString()][string]$Revision = '',
        [Parameter(Mandatory)][string]$Version,
        [AllowEmptyString()][string]$RepoHead = ''
    )
    if ([string]::IsNullOrWhiteSpace($Revision) -or $Revision -eq 'unknown') {
        return @{ Problem = "revision label is '$Revision' (not built by docker-build.ps1 from a git checkout; compose builds are labelled unknown)"; Overridable = $false }
    }
    if ($ImageVersion -ne $Version) {
        return @{ Problem = "version label is '$ImageVersion' but VERSION is '$Version'"; Overridable = $false }
    }
    if ($Revision -ne $RepoHead) {
        return @{ Problem = "revision label is '$Revision' but this checkout is at '$RepoHead'"; Overridable = $true }
    }
    return @{ Problem = ''; Overridable = $true }
}

function Get-CheckoutShortSha {
    <#
      Short HEAD SHA of a sibling checkout: the path in env var $EnvName, else ../$SiblingName next to
      the monorepo. $Marker is a path that must exist in it. '' when not found.
    #>
    param(
        [Parameter(Mandatory)][string]$EnvName,
        [Parameter(Mandatory)][string]$SiblingName,
        [Parameter(Mandatory)][string]$Marker
    )
    $candidates = @([Environment]::GetEnvironmentVariable($EnvName), (Join-Path (Split-Path -Parent $RepoRoot) $SiblingName)) |
        Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
    foreach ($root in $candidates) {
        if (-not (Test-Path -LiteralPath (Join-Path $root $Marker))) {
            continue
        }
        $sha = & git -C $root rev-parse --short HEAD 2>$null
        if ($LASTEXITCODE -eq 0 -and $sha) {
            return $sha.Trim()
        }
    }
    return ''
}

function New-VikingCatalogueItem {
    <# A Viking image: opt-in, version tag from its revision label, built by connectomes-deploy's stack.ps1. #>
    param(
        [Parameter(Mandatory)][string]$Key,
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][string]$Stack,
        [Parameter(Mandatory)][string]$OwnerName,
        # Empty when no Viking checkout is beside this repo (e.g. a clean release clone); the tag
        # then comes from the image's revision label, and nornir-only pushes must still work.
        [Parameter(Mandatory)][AllowEmptyString()][string]$FallbackVersion,
        [string[]]$Aliases = @()
    )
    return @{
        Key = $Key; Local = "${Name}:latest"; RemoteRepo = "ghcr.io/$OwnerName/$Name"; Floating = 'latest'; VersionTag = $FallbackVersion
        Aliases = @($Key, $Name, "${Name}:latest") + $Aliases
        Rebuild = "connectomes-deploy/stack.ps1 $Stack build"
        OptIn = $true
        VersionFrom = 'revision'
        Groups = @('viking', 'backend')
    }
}

function Get-PushCatalogue {
    param(
        [Parameter(Mandatory)][string]$OwnerName,
        [Parameter(Mandatory)][string]$Version
    )
    $nornir = "ghcr.io/$OwnerName/nornir"
    $vikingSha = Get-CheckoutShortSha -EnvName 'VIKING_REPO_ROOT_HOST' -SiblingName 'Viking' -Marker 'deploy/stacks.psd1'
    # The segmentation server moved from Viking to Sam2Trainer (jamesra/Sam2SegmentationTrainer) on 2026-11-20.
    $segmentationSha = Get-CheckoutShortSha -EnvName 'SAM2TRAINER_REPO_ROOT_HOST' -SiblingName 'Sam2Trainer' -Marker 'SegmentationServer/segmentation_server'
    return @(
        @{
            Key = 'dev'; Local = 'nornir:dev'; RemoteRepo = $nornir; Floating = 'dev'; VersionTag = "dev-$Version"
            Aliases = @('dev', 'nornir:dev')
            Rebuild = 'docker-build.ps1 -Images dev'
            CheckFresh = $true
        },
        @{
            Key = 'dev-cursor-base'; Local = 'nornir:dev-cursor-base'; RemoteRepo = $nornir; Floating = 'dev-cursor-base'; VersionTag = "dev-cursor-base-$Version"
            Aliases = @('dev-cursor-base', 'nornir:dev-cursor-base')
            Rebuild = 'docker-build.ps1 -Images dev-cursor-base'
            CheckFresh = $true
        },
        @{
            Key = 'cursor-worker'; Local = 'nornir:cursor-worker'; RemoteRepo = $nornir; Floating = 'cursor-worker'; VersionTag = "cursor-worker-$Version"
            Aliases = @('cursor-worker', 'nornir:cursor-worker')
            Rebuild = 'docker-build.ps1 -Images cursor-worker'
            CheckFresh = $true
        },
        @{
            Key = 'prod'; Local = 'nornir:prod'; RemoteRepo = $nornir; Floating = 'prod'; VersionTag = "prod-$Version"
            Aliases = @('prod', 'nornir:prod')
            Rebuild = 'docker-build.ps1 -Images prod'
            Groups = @('backend')
            CheckFresh = $true
        },
        @{
            Key = 'cupy'; Local = 'nornir:cupy'; RemoteRepo = $nornir; Floating = 'cupy'; VersionTag = "cupy-$Version"
            Aliases = @('cupy', 'nornir:cupy')
            Rebuild = 'docker-build.ps1 -Images cupy'
            Groups = @('backend')
            CheckFresh = $true
        },
        @{
            Key = 'dashboard'; Local = 'nornir-dashboard:latest'; RemoteRepo = "ghcr.io/$OwnerName/nornir-dashboard"; Floating = 'latest'; VersionTag = $Version
            Aliases = @('dashboard', 'nornir-dashboard', 'nornir-dashboard:latest')
            Rebuild = 'nornir-docker/start-dashboard.ps1 -Rebuild'
            Groups = @('backend')
        },
        @{
            Key = 'gallery'; Local = 'nornir-annotation-gallery:latest'; RemoteRepo = "ghcr.io/$OwnerName/nornir-annotation-gallery"; Floating = 'latest'; VersionTag = $Version
            Aliases = @('gallery', 'annotation-gallery', 'nornir-annotation-gallery', 'nornir-annotation-gallery:latest')
            Rebuild = 'Sam2SegmentationTrainer: docker compose -f docker/compose.cursor-dev.yaml build annotation-gallery'
            Groups = @('backend')
        },
        @{
            Key = 'sam2-trainer'; Local = 'sam2-trainer:dev'; RemoteRepo = "ghcr.io/$OwnerName/sam2-trainer"; Floating = 'dev'; VersionTag = "dev-$Version"
            Aliases = @('sam2', 'sam2-trainer', 'trainer', 'sam2-trainer:dev')
            Rebuild = 'D:\Docker\Builds\sam2-trainer\build.ps1'
        },
        (New-VikingCatalogueItem -Key 'identity' -Name 'viking-identity' -Stack 'viking-identity' -OwnerName $OwnerName -FallbackVersion $vikingSha),
        (New-VikingCatalogueItem -Key 'annotation' -Name 'viking-annotation' -Stack 'viking-annotation' -OwnerName $OwnerName -FallbackVersion $vikingSha),
        (New-VikingCatalogueItem -Key 'corrections' -Name 'viking-corrections' -Stack 'viking-corrections' -OwnerName $OwnerName -FallbackVersion $vikingSha),
        (New-VikingCatalogueItem -Key 'certs' -Name 'viking-certs' -Stack 'viking-certs' -OwnerName $OwnerName -FallbackVersion $vikingSha),
        (New-VikingCatalogueItem -Key 'segmentation' -Name 'viking-segmentation-server' -Stack 'viking-segmentation' -OwnerName $OwnerName -FallbackVersion $segmentationSha -Aliases @('seg', 'viking-segmentation'))
    )
}

function Resolve-PushSelection {
    param(
        $Catalogue,
        [string[]]$Requested,
        [switch]$AddCompanions
    )
    if (-not $Requested -or $Requested.Count -eq 0) {
        return @($Catalogue | Where-Object { -not $_.OptIn })
    }
    $selected = [ordered]@{}
    # `pwsh -File docker-push.ps1 -Images a,b` passes one string, so split on commas here too.
    foreach ($name in ($Requested -split ',')) {
        $token = $name.Trim()
        if ([string]::IsNullOrWhiteSpace($token)) {
            continue
        }
        $group = @($Catalogue | Where-Object { $_.Groups -contains $token })
        if ($group.Count) {
            foreach ($item in $group) { $selected[$item.Key] = $item }
            continue
        }
        $hit = $null
        foreach ($item in $Catalogue) {
            if ($item.Aliases -contains $token -or $item.Key -eq $token -or $item.Local -eq $token) {
                $hit = $item
                break
            }
        }
        if ($null -eq $hit) {
            Write-Error "Unknown image '$token'. Run .\nornir-docker\docker-push.ps1 -List"
        }
        $selected[$hit.Key] = $hit
    }
    if ($AddCompanions) {
        foreach ($item in $Catalogue) {
            if ($item.Key -in @('dashboard', 'gallery', 'sam2-trainer')) {
                $selected[$item.Key] = $item
            }
        }
    }
    return @($selected.Values)
}

function Get-ImagePushPlan {
    param($Item)
    $plan = [ordered]@{
        Key = $Item.Key
        Local = $Item.Local
        RemoteRepo = $Item.RemoteRepo
        Floating = $Item.Floating
        VersionTag = $Item.VersionTag
        Rebuild = $Item.Rebuild
        LocalId = ''
        Created = ''
        Revision = ''
        Built = ''
        FloatingState = 'unknown'
        VersionState = 'unknown'
        PushFloating = $false
        PushVersion = $false
        Action = 'skip'
        RevisionProblem = ''
        StaleProblem = ''
        LabelProblem = ''
        VersionProblem = ''
        RepoDigests = @()
    }
    $repoDigests = Get-LocalRepoDigests -LocalTag $Item.Local
    if ($null -eq $repoDigests) {
        $plan.FloatingState = 'missing'
        $plan.VersionState = 'missing'
        $plan.Action = 'skip (not built)'
        return $plan
    }

    $id = (& docker image inspect $Item.Local --format '{{.Id}}').Trim()
    $plan.LocalId = $id
    $plan.Created = (& docker image inspect $Item.Local --format '{{.Created}}').Trim()
    # JSON labels: embedded double quotes in a --format template are stripped by PowerShell native-arg passing.
    $labelsJson = [string](& docker image inspect $Item.Local --format '{{json .Config.Labels}}')
    $getLabel = { param($n) if ($labelsJson -match ('"' + [regex]::Escape($n) + '":"([^"]*)"')) { $Matches[1] } else { '' } }
    $plan.Revision = & $getLabel 'org.opencontainers.image.revision'
    $plan.Built = & $getLabel 'org.opencontainers.image.created'
    $plan.RepoDigests = @($repoDigests)
    if ($Item.CheckFresh) {
        $fresh = Get-ImageFreshnessProblem -ImageVersion (& $getLabel 'org.opencontainers.image.version') `
            -Revision $plan.Revision -Version $ver -RepoHead $RepoHead
        if ($fresh.Problem -and $fresh.Overridable) {
            $plan.StaleProblem = $fresh.Problem
        }
        elseif ($fresh.Problem) {
            $plan.LabelProblem = $fresh.Problem
        }
    }
    if ($Item.VersionFrom -eq 'revision') {
        if ([string]::IsNullOrWhiteSpace($plan.Revision)) {
            $plan.RevisionProblem = 'no org.opencontainers.image.revision label'
        }
        elseif ($plan.Revision -match '-dirty$') {
            $plan.RevisionProblem = "built from a dirty checkout ($($plan.Revision))"
        }
        else {
            $plan.VersionTag = $plan.Revision.Substring(0, [Math]::Min(8, $plan.Revision.Length))
        }
        $Item = @{} + $Item
        $Item.VersionTag = $plan.VersionTag
    }

    $floatingRef = "$($Item.RemoteRepo):$($Item.Floating)"
    $versionRef = "$($Item.RemoteRepo):$($Item.VersionTag)"
    $floatingRemote = Get-GhcrTagDigest -Reference $floatingRef
    $versionRemote = if ($Item.VersionTag) { Get-GhcrTagDigest -Reference $versionRef } else { @{ Status = 'absent'; Digest = '' } }

    $plan.FloatingState = $floatingRemote.Status
    $plan.VersionState = $versionRemote.Status
    if ($floatingRemote.Status -eq 'error') {
        $plan.FloatingState = 'unknown'
    }
    if ($versionRemote.Status -eq 'error') {
        $plan.VersionState = 'unknown'
    }
    if ($floatingRemote.Status -eq 'absent') {
        $plan.FloatingState = 'dirty'
    }
    if ($versionRemote.Status -eq 'absent') {
        $plan.VersionState = 'dirty'
    }
    if ((Test-RemoteDigestMatchesLocal -RemoteRepo $Item.RemoteRepo -RepoDigests $repoDigests -Remote $floatingRemote)) {
        $plan.FloatingState = 'clean'
    }
    elseif ($floatingRemote.Status -eq 'ok') {
        $plan.FloatingState = 'dirty'
    }
    if ((Test-RemoteDigestMatchesLocal -RemoteRepo $Item.RemoteRepo -RepoDigests $repoDigests -Remote $versionRemote)) {
        $plan.VersionState = 'clean'
    }
    elseif ($versionRemote.Status -eq 'ok') {
        $plan.VersionState = 'dirty'
    }

    $hasVersion = -not [string]::IsNullOrWhiteSpace($Item.VersionTag)
    if (-not $hasVersion) {
        $plan.VersionState = 'n/a'
    }

    $versionDecision = $null
    if ($hasVersion) {
        $bumpHint = if ($Item.VersionFrom -eq 'revision') { 'commit to Viking' } else { 'bump VERSION' }
        $versionDecision = Get-VersionTagPushDecision -RemoteRepo $Item.RemoteRepo -Tag $Item.VersionTag `
            -RepoDigests $repoDigests -Remote $versionRemote -LocalLabel "$($Item.Local) ($id)" -BumpHint $bumpHint
    }

    $plan.PushFloating = $Force -or ($plan.FloatingState -ne 'clean')
    # Never -Force: a versioned tag is pushed only when GHCR does not have it yet.
    $plan.PushVersion = $hasVersion -and ($versionDecision.Decision -eq 'push')
    if ($plan.LabelProblem) {
        $plan.PushFloating = $false
        $plan.PushVersion = $false
        $plan.Action = "refuse ($($plan.LabelProblem); build with $($plan.Rebuild))"
        return $plan
    }
    if ($plan.RevisionProblem -and -not $Force) {
        $plan.PushFloating = $false
        $plan.PushVersion = $false
        $plan.Action = "refuse ($($plan.RevisionProblem); rebuild from a clean checkout or -Force)"
        return $plan
    }
    if ($plan.StaleProblem -and -not $Force) {
        $plan.PushFloating = $false
        $plan.PushVersion = $false
        $plan.Action = "refuse (stale: $($plan.StaleProblem); rebuild with $($plan.Rebuild))"
        return $plan
    }
    if ($versionDecision -and $versionDecision.Decision -eq 'refuse') {
        $plan.VersionProblem = $versionDecision.Reason
        $plan.PushFloating = $false
        $plan.Action = "refuse (versioned tag :$($Item.VersionTag) exists with another digest; $bumpHint)"
        return $plan
    }
    if ($plan.PushFloating -and $plan.PushVersion) {
        $plan.Action = 'push'
    }
    elseif ($plan.PushFloating) {
        $plan.Action = "push :$($Item.Floating) only"
    }
    elseif ($plan.PushVersion) {
        $plan.Action = "push :$($Item.VersionTag) only"
    }
    else {
        $plan.Action = 'skip (unchanged)'
    }
    return $plan
}

function Write-ImageAgeWarning {
    param(
        $Plan,
        [double]$MaxAgeHours
    )
    if ($MaxAgeHours -le 0 -or [string]::IsNullOrWhiteSpace($Plan.Created)) {
        return
    }
    try {
        $createdDt = [datetime]::Parse($Plan.Created, $null, [System.Globalization.DateTimeStyles]::RoundtripKind)
        $ageHours = ([datetime]::UtcNow - $createdDt.ToUniversalTime()).TotalHours
        if ($ageHours -gt $MaxAgeHours) {
            Write-Warning ("    Image is {0:N1} hours old (MaxAgeHours={1}). Rebuild with {2}" -f $ageHours, $MaxAgeHours, $Plan.Rebuild)
        }
    }
    catch {
        Write-Warning "    Could not parse Created timestamp for age check"
    }
}

function Assert-PushedTagMatchesLocal {
    <# After a push, fail unless the GHCR tag's digest is one of the local image's RepoDigests. #>
    param(
        [Parameter(Mandatory)]$Plan,
        [Parameter(Mandatory)][string]$Tag
    )
    if ($DryRun) {
        return
    }
    $reference = "$($Plan.RemoteRepo):$Tag"
    $remote = Get-GhcrTagDigest -Reference $reference
    $localDigests = Get-LocalRepoDigests -LocalTag $Plan.Local
    if (-not (Test-RemoteDigestMatchesLocal -RemoteRepo $Plan.RemoteRepo -RepoDigests $localDigests -Remote $remote)) {
        Write-Error ("Pushed $reference but GHCR reports '$($remote.Digest)' ($($remote.Status)), which is not " +
            "the local image $($Plan.Local) ($($Plan.LocalId)). Local digests: $($localDigests -join ', ')")
    }
    Write-Host "  Verified $reference = $($remote.Digest)"
}

$headOut = & git -C $RepoRoot rev-parse HEAD 2>$null
$RepoHead = if ($LASTEXITCODE -eq 0 -and $headOut) { ([string]$headOut).Trim() } else { 'unknown' }

$catalogue = Get-PushCatalogue -OwnerName $Owner -Version $ver
$requested = @()
if ($Images) { $requested += $Images }
if ($Tags) { $requested += $Tags }
$explicit = @($requested | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }).Count -gt 0
$selection = Resolve-PushSelection -Catalogue $catalogue -Requested $requested -AddCompanions:($IncludeDashboard -and $explicit)

$plans = @()
foreach ($item in $selection) {
    $plans += Get-ImagePushPlan -Item $item
}

if ($List) {
    Write-Host ("{0,-36} {1,-10} {2,-28} {3}" -f 'Local', 'Floating', 'Versioned', 'Action')
    foreach ($plan in $plans) {
        $versionLabel = "$($plan.VersionState) :$($plan.VersionTag)"
        Write-Host ("{0,-36} {1,-10} {2,-28} {3}" -f $plan.Local, $plan.FloatingState, $versionLabel, $plan.Action)
    }
    Write-Host ''
    Write-Host 'clean = GHCR tag digest is already on this local image. dirty = tag missing or different. missing = not built locally. unknown = registry check failed (a floating tag is pushed anyway; a versioned tag is refused). A versioned tag that is dirty on GHCR is never re-pushed: bump VERSION.'
    if (-not $explicit) {
        Write-Host 'Opt-in (pass -Images, or the group viking / backend): identity, annotation, corrections, certs, segmentation.'
    }
    Write-Host 'Not listed: eclipse-mosquitto:2 and nginx (public upstream images).'
    return
}

# An image labelled with another version or an unknown revision (e.g. built by compose) must never get this
# VERSION's immutable tag: no override.
$mislabelled = @($plans | Where-Object { $_.LabelProblem })
if ($mislabelled.Count) {
    $lines = $mislabelled | ForEach-Object { "  $($_.Local): $($_.LabelProblem). Build it with .\nornir-docker\$($_.Rebuild) from this checkout." }
    Write-Error ("Not pushing anything: these images are not labelled with this checkout's VERSION ($ver) and a known revision`n" +
        ($lines -join "`n"))
}

# A partial build (one image built, another failed) must not publish half a release: check every selected
# image before tagging any of them.
$stale = @($plans | Where-Object { $_.StaleProblem })
if ($stale.Count) {
    $lines = $stale | ForEach-Object { "  $($_.Local): $($_.StaleProblem) (rebuild with $($_.Rebuild))" }
    if (-not $Force) {
        Write-Error ("Not pushing anything: these images were not built from this checkout (failed or partial build?)`n" +
            ($lines -join "`n"))
    }
    Write-Warning ("-Force: pushing images not built from this checkout`n" + ($lines -join "`n"))
}

# Versioned tags are immutable (no override): if any selected versioned tag already exists on GHCR with a
# different digest, or could not be checked, push nothing, so the run does not half-publish.
$taken = @($plans | Where-Object { $_.VersionProblem })
if ($taken.Count) {
    $lines = $taken | ForEach-Object { "  $($_.Local): $($_.VersionProblem)" }
    Write-Error ("Not pushing anything: versioned tags are immutable`n" + ($lines -join "`n"))
}

$pushed = 0
$skipped = 0
foreach ($plan in $plans) {
    Write-Host "=== $($plan.Local) ==="
    if ($plan.FloatingState -eq 'missing') {
        $message = "Local image not found: $($plan.Local) (build it first: $($plan.Rebuild))"
        if ($explicit) {
            Write-Error $message
        }
        Write-Warning $message
        $skipped++
        Write-Host ''
        continue
    }
    if ($plan.RevisionProblem -and -not $Force) {
        Write-Warning "  Not pushing $($plan.Local): $($plan.RevisionProblem). Rebuild from a clean checkout ($($plan.Rebuild)) or pass -Force."
        $skipped++
        Write-Host ''
        continue
    }
    if (-not $plan.PushFloating -and -not $plan.PushVersion) {
        Write-Host "  Unchanged. Skipping $($plan.RemoteRepo):$($plan.Floating) and :$($plan.VersionTag)"
        $skipped++
        Write-Host ''
        continue
    }
    Write-Host "  Id:      $($plan.LocalId)"
    Write-Host "  Created: $($plan.Created)"
    Write-Host "  Labels:  revision=$($plan.Revision) created=$($plan.Built)"
    Write-ImageAgeWarning -Plan $plan -MaxAgeHours $MaxAgeHours
    if ($plan.PushFloating) {
        $remote = "$($plan.RemoteRepo):$($plan.Floating)"
        Invoke-NornirDockerCli -DockerCliArgs @('tag', $plan.Local, $remote)
        Invoke-NornirDockerCli -DockerCliArgs @('push', $remote)
        Assert-PushedTagMatchesLocal -Plan $plan -Tag $plan.Floating
        $pushed++
    }
    else {
        Write-Host "  Unchanged. Skipping $($plan.RemoteRepo):$($plan.Floating)"
    }
    if ($plan.PushVersion) {
        $remote = "$($plan.RemoteRepo):$($plan.VersionTag)"
        Invoke-NornirDockerCli -DockerCliArgs @('tag', $plan.Local, $remote)
        Invoke-NornirDockerCli -DockerCliArgs @('push', $remote)
        Assert-PushedTagMatchesLocal -Plan $plan -Tag $plan.VersionTag
        $pushed++
    }
    elseif ([string]::IsNullOrWhiteSpace($plan.VersionTag)) {
        Write-Warning "  No versioned tag for $($plan.Local) (source checkout not found; set VIKING_REPO_ROOT_HOST, or SAM2TRAINER_REPO_ROOT_HOST for segmentation)."
    }
    else {
        Write-Host "  Unchanged. Skipping $($plan.RemoteRepo):$($plan.VersionTag)"
    }
    Write-Host ''
}

Write-Host "Done. Pushed and verified $pushed tag(s), skipped $skipped image(s). ghcr.io/$Owner VERSION=$ver."
if ($pushed -gt 0) {
    Write-Host "On the appliance, confirm a NEW digest:"
    Write-Host "  docker pull ghcr.io/$Owner/nornir:cupy"
    Write-Host "  docker buildx imagetools inspect ghcr.io/$Owner/nornir:cupy"
}
