[CmdletBinding()]
param(
    [switch]$WithRagModels
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot

function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'User') + ';' +
        [Environment]::GetEnvironmentVariable('Path', 'Machine')
}

Refresh-Path
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    winget install --id Python.Python.3.12 --exact --silent --accept-package-agreements --accept-source-agreements
    Refresh-Path
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    winget install --id astral-sh.uv --exact --silent --accept-package-agreements --accept-source-agreements
    Refresh-Path
}
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    winget install --id OpenJS.NodeJS.LTS --exact --silent --accept-package-agreements --accept-source-agreements
    Refresh-Path
}
if (-not (Get-Command caddy -ErrorAction SilentlyContinue)) {
    Write-Warning 'Caddy absent. Installez-le avant le lancement HTTPS (winget search caddy).'
}

$extras = @('--extra', 'documents', '--extra', 'windows', '--extra', 'dev')
if ($WithRagModels) {
    $extras += @('--extra', 'rag')
}
& uv sync --project (Join-Path $projectRoot 'backend') @extras
& npm --prefix (Join-Path $projectRoot 'frontend') install

$envFile = Join-Path $projectRoot '.env'
if (-not (Test-Path -LiteralPath $envFile)) {
    Copy-Item -LiteralPath (Join-Path $projectRoot '.env.example') -Destination $envFile
}
& uv run --project (Join-Path $projectRoot 'backend') alembic `
    -c (Join-Path $projectRoot 'backend\alembic.ini') upgrade head
if ($LASTEXITCODE -ne 0) { throw 'La migration de la base a échoué.' }

Write-Host ''
Write-Host 'Installation terminée.' -ForegroundColor Green
Write-Host '1. Exécutez scripts/set-piste-secret.ps1.'
Write-Host '2. Exécutez scripts/install-model.ps1 pour Qwen.'
Write-Host '3. Exécutez scripts/run-local.ps1 -Mock pour une première vérification.'
