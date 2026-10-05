[CmdletBinding()]
param(
    [ValidateSet('Check', 'Build', 'Start', 'Stop', 'Logs', 'Test', 'GpuCheck')]
    [string]$Action = 'Check',
    [switch]$Gpu
)

$ErrorActionPreference = 'Stop'
$taskProjectRoot = Split-Path -Parent $PSScriptRoot
$taskDocker = Get-Command docker.exe -ErrorAction SilentlyContinue
if ($taskDocker) {
    $taskDockerPath = $taskDocker.Source
} else {
    $taskDockerPath = Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop\resources\bin\docker.exe'
    if (-not (Test-Path -LiteralPath $taskDockerPath)) {
        $taskDockerPath = Join-Path $env:ProgramFiles 'Docker\Docker\resources\bin\docker.exe'
    }
}
if (-not (Test-Path -LiteralPath $taskDockerPath)) {
    throw 'Docker Desktop est introuvable. Installez-le et activez le moteur WSL 2.'
}

function Invoke-TaskDocker {
    param([string[]]$Arguments)
    & $taskDockerPath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "La commande Docker a échoué (code $LASTEXITCODE)."
    }
}

Push-Location -LiteralPath $taskProjectRoot
try {
    $taskDockerEnv = Join-Path $taskProjectRoot '.docker.env'
    if (-not (Test-Path -LiteralPath $taskDockerEnv)) {
        Copy-Item -LiteralPath (Join-Path $taskProjectRoot 'docker.env.example') -Destination $taskDockerEnv
        Write-Host 'Configuration Docker locale créée depuis docker.env.example.'
    }
    $taskCompose = @('compose', '--env-file', '.docker.env', '-f', 'compose.yaml')
    $taskExistingModels = Select-String -LiteralPath $taskDockerEnv -Pattern '^\s*OLLAMA_EXISTING_MODELS\s*=\s*\S' -Quiet
    if ($taskExistingModels) {
        $taskCompose += @('-f', 'compose.models-readonly.yaml')
    }
    $taskPortSetting = Select-String -LiteralPath $taskDockerEnv -Pattern '^\s*APP_PORT\s*=\s*(\d+)\s*$' | Select-Object -First 1
    $taskAppPort = if ($taskPortSetting) { $taskPortSetting.Matches[0].Groups[1].Value } else { '8000' }
    if ($Gpu -or $Action -eq 'GpuCheck') { $taskCompose += @('--profile', 'gpu') }
    switch ($Action) {
        'Check' {
            Invoke-TaskDocker @('version')
            Invoke-TaskDocker @('compose', 'version')
            Invoke-TaskDocker ($taskCompose + @('config', '--quiet'))
        }
        'Build' { Invoke-TaskDocker ($taskCompose + @('build', 'app')) }
        'Start' {
            # Garder l'image validée, notamment celle conservée pour le retour arrière.
            # Une modification du code nécessite d'abord l'action Build explicite.
            Invoke-TaskDocker ($taskCompose + @('up', '--detach', '--no-build'))
            Write-Host "Application locale : http://127.0.0.1:$taskAppPort"
            Write-Host 'Les modèles et les sources ne sont pas téléchargés automatiquement par ce script.'
        }
        'Stop' {
            # Never pass --volumes: stored data and encryption keys must survive a stop.
            Invoke-TaskDocker ($taskCompose + @('down'))
        }
        'Logs' { Invoke-TaskDocker ($taskCompose + @('logs', '--tail', '100', 'app')) }
        'Test' {
            Invoke-TaskDocker @('build', '--target', 'test', '--tag', 'rag-juridique-tests:local', '.')
            Invoke-TaskDocker @(
                'run', '--rm', '--network', 'none', '--read-only',
                '--tmpfs', '/tmp:rw,size=512m',
                '--env', 'PYTHONDONTWRITEBYTECODE=1',
                '--env', 'PYTEST_ADDOPTS=-p no:cacheprovider',
                'rag-juridique-tests:local'
            )
        }
        'GpuCheck' {
            Invoke-TaskDocker ($taskCompose + @(
                'run', '--rm', '--no-deps', '--entrypoint', 'nvidia-smi', 'ollama'
            ))
        }
    }
} finally {
    Pop-Location
}
