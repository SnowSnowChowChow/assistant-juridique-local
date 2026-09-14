[CmdletBinding()]
param(
    [int]$Port = 8081,
    [int]$ContextSize = 32768
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$server = Join-Path $projectRoot 'tools\llama\llama-server.exe'
$model = Join-Path $projectRoot 'models\qwen3.5-9b-q6_k.gguf'
if (-not (Test-Path -LiteralPath $server)) { throw "llama-server absent : $server" }
if (-not (Test-Path -LiteralPath $model)) { throw "Modèle absent : $model" }

$freeMiB = 0
$query = & nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits 2>$null
if ($LASTEXITCODE -eq 0 -and $query) { $freeMiB = [int]($query | Select-Object -First 1) }
if ($freeMiB -gt 0 -and $freeMiB -lt 11000) {
    throw "VRAM libre insuffisante (${freeMiB} Mio). Fermez les autres charges GPU avant de lancer Qwen."
}
if ($freeMiB -gt 0 -and $freeMiB -lt 14500) {
    Write-Warning "VRAM libre ${freeMiB} Mio : contexte réduit à 16384."
    $ContextSize = [Math]::Min($ContextSize, 16384)
}

& $server `
    --model $model `
    --alias 'Qwen3.5-9B' `
    --host 127.0.0.1 `
    --port $Port `
    --ctx-size $ContextSize `
    --n-gpu-layers 999 `
    --parallel 1 `
    --flash-attn on `
    --cache-type-k q8_0 `
    --cache-type-v q8_0 `
    --jinja `
    --chat-template-kwargs '{"enable_thinking":false}'
