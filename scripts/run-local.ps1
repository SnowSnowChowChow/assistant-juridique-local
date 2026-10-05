[CmdletBinding()]
param(
    [switch]$Mock,
    [switch]$Ollama,
    [string]$OllamaModel = 'hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_S',
    [string]$OllamaFlashModel = 'qwen3.5:9b',
    [switch]$CheckOnly,
    [switch]$WithoutHttps
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new()
$OutputEncoding = [Console]::OutputEncoding
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
$env:Path += ';' + [Environment]::GetEnvironmentVariable('Path', 'User') + ';' +
    [Environment]::GetEnvironmentVariable('Path', 'Machine')

function Resolve-CommandPath {
    param([string]$Name, [string[]]$Candidates = @())

    $command = Get-Command $Name -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    foreach ($candidate in $Candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate)) { return $candidate }
    }
    return $null
}

if ($Mock -and $Ollama) { throw 'Choisissez soit -Mock, soit -Ollama.' }
$pythonCommand = Join-Path $projectRoot 'backend\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonCommand)) {
    throw "L'environnement Python est absent. Executez d'abord scripts\setup.ps1."
}
$npmCommand = Resolve-CommandPath 'npm.cmd' @((Join-Path $env:ProgramFiles 'nodejs\npm.cmd'))
if (-not $npmCommand) {
    throw "npm est absent. Executez d'abord scripts\setup.ps1."
}
$envFile = Join-Path $projectRoot '.env'
if (-not (Test-Path -LiteralPath $envFile)) {
    Copy-Item -LiteralPath (Join-Path $projectRoot '.env.example') -Destination $envFile
    Write-Host 'Configuration .env créée depuis .env.example.' -ForegroundColor Cyan
}
if (-not (Test-Path -LiteralPath (Join-Path $projectRoot 'data\secrets\piste.dpapi'))) {
    Write-Warning 'Cles PISTE absentes. Executez scripts\set-piste-secret.ps1 une seule fois.'
}
$caddyCandidates = @(
    (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links\caddy.exe'),
    (Join-Path $env:LOCALAPPDATA `
        'Microsoft\WinGet\Packages\CaddyServer.Caddy_Microsoft.Winget.Source_8wekyb3d8bbwe\caddy.exe')
)
$wingetCaddy = Get-ChildItem -LiteralPath (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages') `
    -Directory -Filter 'CaddyServer.Caddy_*' -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($wingetCaddy) { $caddyCandidates += (Join-Path $wingetCaddy.FullName 'caddy.exe') }
$caddyCommand = Resolve-CommandPath 'caddy.exe' $caddyCandidates
if (-not $WithoutHttps -and -not $caddyCommand) {
    throw 'Caddy est requis pour HTTPS. Utilisez -WithoutHttps uniquement en developpement.'
}

$children = @()
try {
    if ($Ollama) {
        $ollamaEndpoint = 'http://127.0.0.1:11434/v1'
        try {
            $availableModels = Invoke-RestMethod -Uri "$ollamaEndpoint/models" -TimeoutSec 3
        } catch {
            $ollamaCommand = Resolve-CommandPath 'ollama.exe' @(
                (Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe')
            )
            if (-not $ollamaCommand) {
                throw 'Ollama est absent ou son API locale ne répond pas.'
            }
            $ollamaServer = Start-Process $ollamaCommand -WindowStyle Hidden -PassThru `
                -ArgumentList @('serve')
            $children += $ollamaServer
            for ($attempt = 0; $attempt -lt 20; $attempt++) {
                Start-Sleep -Milliseconds 500
                try {
                    $availableModels = Invoke-RestMethod -Uri "$ollamaEndpoint/models" -TimeoutSec 2
                    break
                } catch { }
            }
        }
        if (-not $availableModels) { throw "L'API locale Ollama n'a pas démarré." }
        $installedModels = @($availableModels.data.id)
        if ($OllamaModel -notin $installedModels) {
            throw "Le modèle Ollama demandé n'est pas installé : $OllamaModel"
        }
        if ($OllamaFlashModel -notin $installedModels) {
            throw "Le modèle Flash Ollama demandé n'est pas installé : $OllamaFlashModel"
        }
        $env:LEGAL_LLM_BASE_URL = $ollamaEndpoint
        $env:LEGAL_LLM_MODEL = $OllamaModel
        # Ne pas laisser une variable héritée sélectionner le 27B en mode Flash.
        $env:LEGAL_LLM_FLASH_MODEL = $OllamaFlashModel
        $env:LEGAL_LLM_REASONING_EFFORT = 'none'
        Write-Host "LLM Ollama principal : $OllamaModel" -ForegroundColor Green
        Write-Host "LLM Ollama Flash : $OllamaFlashModel" -ForegroundColor Green
    } elseif (-not $Mock) {
        $llm = Start-Process powershell.exe -WindowStyle Hidden -PassThru -ArgumentList @(
            '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
            (Join-Path $PSScriptRoot 'start-llm.ps1')
        )
        $children += $llm
        $env:LEGAL_LLM_BASE_URL = 'http://127.0.0.1:8081/v1'
    } else {
        $env:LEGAL_LLM_BASE_URL = 'mock://legal-assistant'
    }

    if ($CheckOnly) {
        Write-Host 'Preflight du lanceur reussi.' -ForegroundColor Green
        return
    }

    & $npmCommand --prefix (Join-Path $projectRoot 'frontend') run build
    if ($LASTEXITCODE -ne 0) { throw 'La construction du frontend a échoué.' }
    & $pythonCommand -m alembic -c (Join-Path $projectRoot 'backend\alembic.ini') upgrade head
    if ($LASTEXITCODE -ne 0) { throw 'La migration de la base a échoué.' }

    if (-not $WithoutHttps) {
        $caddy = Start-Process $caddyCommand -WindowStyle Hidden -PassThru -ArgumentList @(
            'run', '--config', (Join-Path $projectRoot 'Caddyfile')
        )
        $children += $caddy
        $env:LEGAL_COOKIE_SECURE = 'true'
        Write-Host 'Application : https://localhost' -ForegroundColor Green
    } else {
        $env:LEGAL_COOKIE_SECURE = 'false'
        Write-Host 'Développement sans HTTPS : http://127.0.0.1:8000' -ForegroundColor Yellow
    }
    & $pythonCommand -m uvicorn app.main:app --app-dir (Join-Path $projectRoot 'backend') `
        --host 127.0.0.1 --port 8000 --timeout-graceful-shutdown 5
} finally {
    foreach ($child in $children) {
        Stop-Process -Id $child.Id -ErrorAction SilentlyContinue
    }
}
