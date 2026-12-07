<#
.SYNOPSIS
  Pester tests for docker-push.ps1's freshness check (no registry access, nothing is pushed).

.DESCRIPTION
  2026-12-06: docker-push.ps1 checked version and revision labels only on prod and cupy, so a bare
  run would have published the compose-built nornir:dev-cursor-base (labelled 0.0.0-dev, revision
  unknown) as dev-cursor-base-<VERSION>. These tests check that every nornir:* image is checked and
  that a mislabelled image stops the run before any docker tag or push.

  `docker` is replaced by a stub function: image inspect returns the labels below, imagetools inspect
  reports every GHCR tag as absent, and tag/push calls are only recorded.

  Run (Pester 3.4 or later):
    Invoke-Pester .\nornir-docker\docker-push.Tests.ps1
#>

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$pushScript = Join-Path $here 'docker-push.ps1'
$repoRoot = Split-Path -Parent $here
$version = (Get-Content -LiteralPath (Join-Path $repoRoot 'VERSION') -Raw).Trim()
$repoHead = ([string](& git -C $repoRoot rev-parse HEAD)).Trim()

# Load only the pure function from the script; running the script would start a push.
$ast = [System.Management.Automation.Language.Parser]::ParseFile($pushScript, [ref]$null, [ref]$null)
$functionAst = $ast.Find({ param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Get-ImageFreshnessProblem'
    }, $true)
. ([scriptblock]::Create($functionAst.Extent.Text))

function global:docker {
    $a = @($args | ForEach-Object { [string]$_ })
    $global:DockerStubCalls += , ($a -join ' ')
    $global:LASTEXITCODE = 0
    if ($a[0] -eq 'image' -and $a[1] -eq 'inspect') {
        $labels = $global:DockerStubLabels[$a[2]]
        if ($null -eq $labels) {
            $global:LASTEXITCODE = 1
            return
        }
        $format = $a[$a.IndexOf('--format') + 1]
        if ($format -like '*RepoDigests*') { return '[]' }
        if ($format -eq '{{.Id}}') { return 'sha256:' + ('a' * 64) }
        if ($format -eq '{{.Created}}') { return [datetime]::UtcNow.ToString('o') }
        if ($format -like '*Labels*') { return ($labels | ConvertTo-Json -Compress) }
    }
    if ($a[0] -eq 'buildx') {
        $global:LASTEXITCODE = 1
        return 'ERROR: ghcr.io/x: not found'
    }
}

function Get-PushCalls {
    return @($global:DockerStubCalls | Where-Object { $_ -match '^(tag|push) ' })
}

function New-Labels {
    param([string]$ImageVersion, [string]$Revision)
    return @{ 'org.opencontainers.image.version' = $ImageVersion; 'org.opencontainers.image.revision' = $Revision }
}

Describe 'Get-ImageFreshnessProblem' {
    It 'refuses a compose build (0.0.0-dev, unknown) with no override' {
        $r = Get-ImageFreshnessProblem -ImageVersion '0.0.0-dev' -Revision 'unknown' -Version '1.7.35' -RepoHead 'abc'
        $r.Problem | Should Match "revision label is 'unknown'"
        $r.Overridable | Should Be $false
    }
    It 'refuses an image with no revision label with no override' {
        $r = Get-ImageFreshnessProblem -ImageVersion '1.7.35' -Revision '' -Version '1.7.35' -RepoHead 'abc'
        $r.Problem | Should Not BeNullOrEmpty
        $r.Overridable | Should Be $false
    }
    It 'refuses another version with no override' {
        $r = Get-ImageFreshnessProblem -ImageVersion '1.7.6' -Revision 'abc' -Version '1.7.35' -RepoHead 'abc'
        $r.Problem | Should Match "version label is '1.7.6' but VERSION is '1.7.35'"
        $r.Overridable | Should Be $false
    }
    It 'flags another commit as overridable with -Force' {
        $r = Get-ImageFreshnessProblem -ImageVersion '1.7.35' -Revision 'def' -Version '1.7.35' -RepoHead 'abc'
        $r.Problem | Should Match "revision label is 'def'"
        $r.Overridable | Should Be $true
    }
    It 'passes an image built from this checkout' {
        $r = Get-ImageFreshnessProblem -ImageVersion '1.7.35' -Revision 'abc' -Version '1.7.35' -RepoHead 'abc'
        $r.Problem | Should BeNullOrEmpty
    }
}

Describe 'docker-push.ps1 with a stubbed docker' {
    BeforeEach {
        $global:DockerStubCalls = @()
        $global:DockerStubLabels = @{}
    }

    It 'refuses a compose-built dev-cursor-base before tagging or pushing anything, naming the build command' {
        $global:DockerStubLabels['nornir:dev-cursor-base'] = New-Labels '0.0.0-dev' 'unknown'
        $global:DockerStubLabels['nornir:prod'] = New-Labels $version $repoHead
        { & $pushScript -Images 'dev-cursor-base,prod' -MaxAgeHours 0 6>$null } |
            Should Throw 'nornir:dev-cursor-base: revision label is'
        (Get-PushCalls).Count | Should Be 0
        $err = $null
        try { & $pushScript -Images 'dev-cursor-base,prod' -MaxAgeHours 0 6>$null } catch { $err = $_.Exception.Message }
        $err | Should Match 'docker-build\.ps1 -Images dev-cursor-base'
        $err | Should Not Match 'nornir:prod:'
    }

    It 'checks dev, dev-cursor-base and cursor-worker on a bare run (the default set)' {
        foreach ($t in 'nornir:dev', 'nornir:dev-cursor-base', 'nornir:cursor-worker') {
            $global:DockerStubLabels[$t] = New-Labels '1.7.6' 'c66f803997241073a9a2ae91c6760a0ae0eed66a'
        }
        $err = $null
        try { & $pushScript -MaxAgeHours 0 6>$null 3>$null } catch { $err = $_.Exception.Message }
        $err | Should Match 'nornir:dev: version label'
        $err | Should Match 'nornir:dev-cursor-base: version label'
        $err | Should Match 'nornir:cursor-worker: version label'
        (Get-PushCalls).Count | Should Be 0
    }

    It '-Force does not push a mislabelled image' {
        $global:DockerStubLabels['nornir:dev-cursor-base'] = New-Labels '0.0.0-dev' 'unknown'
        { & $pushScript -Images 'dev-cursor-base' -Force -MaxAgeHours 0 6>$null } | Should Throw 'Not pushing anything'
        (Get-PushCalls).Count | Should Be 0
    }

    It 'still refuses an image from another commit unless -Force' {
        $global:DockerStubLabels['nornir:cupy'] = New-Labels $version '0000000000000000000000000000000000000000'
        { & $pushScript -Images 'cupy' -MaxAgeHours 0 6>$null } | Should Throw 'not built from this checkout'
        (Get-PushCalls).Count | Should Be 0
    }

    It 'plans the push of a dev-cursor-base built from this checkout (dry run)' {
        $global:DockerStubLabels['nornir:dev-cursor-base'] = New-Labels $version $repoHead
        $out = (& $pushScript -Images 'dev-cursor-base' -DryRun -MaxAgeHours 0 6>&1 | Out-String)
        $out | Should Match ([regex]::Escape("docker push ghcr.io/jamesra/nornir:dev-cursor-base-$version"))
        (Get-PushCalls).Count | Should Be 0
    }
}

Remove-Item -LiteralPath Function:\docker -ErrorAction SilentlyContinue
Remove-Variable -Name DockerStubCalls, DockerStubLabels -Scope Global -ErrorAction SilentlyContinue
