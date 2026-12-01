# Developer stacks (not backend distribution), read by connectomes-deploy's stack.ps1 through
# STACK_EXTRA_REGISTRIES (default entry: NORNIR_REPO_ROOT_HOST:nornir-docker/dev-stacks.psd1).
# Same schema as connectomes-deploy/stacks.psd1; paths are relative to the nornir monorepo root.
@{
    Stacks = @{
        'nornir-dev' = @{
            Engine         = 'script'
            Description    = 'Programmer shell (cursor-dev compose service, bind-mounted monorepo)'
            Script         = 'nornir-docker/run-cursor-dev.ps1'
            ComposeProject = 'nornir-docker'
            ComposeFiles   = @('nornir-docker/compose.cursor-dev.yaml')
            DefaultService = 'cursor-dev'
            ActionArgs     = @{
                shell = @()
                up    = @()
            }
            Example        = $null
            Required       = @()
            Secrets        = @()
            Images         = @('nornir:dev-cursor-base')
            Ports          = @()
            Os             = @('windows', 'linux')
        }
        'review-kit' = @{
            Engine         = 'compose'
            Description    = 'Review service: agents post questions, James answers (internal only: LAN address, no proxy route)'
            ComposeFiles   = @('nornir-docker/compose.review-kit.yaml')
            DefaultService = 'review-kit'
            Example        = 'nornir-docker/review-kit/example.review-kit.run.env'
            Required       = @('REVIEW_KIT_BIND_HOST', 'REVIEW_KIT_RELAY_OUT_SHARE')
            Secrets        = @()
            DataDirs       = @('blobs', 'archive', 'sets', 'answers')
            HealthUrl      = 'http://{REVIEW_KIT_BIND_HOST}:{REVIEW_KIT_HOST_PORT}/api/types'
            Images         = @('nornir-review-kit:latest')
            Ports          = @(8097)
            Os             = @('windows', 'linux')
        }
        'nornir-cursor-worker' = @{
            Engine      = 'script'
            Description = 'Cursor self-hosted agent worker'
            Script      = 'nornir-docker/windows-docker-layout/start-nornir-cursor-worker.ps1'
            ActionArgs  = @{
                up    = @()
                shell = @()
            }
            Example     = 'nornir-docker/example.nornir-cursor-worker.run.env'
            Required    = @('CURSOR_API_KEY')
            Secrets     = @()
            Images      = @('nornir:cursor-worker')
            Ports       = @()
            Os          = @('windows', 'linux')
        }
    }
}
