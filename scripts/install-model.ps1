[CmdletBinding()]
param(
    [string]$LlamaRelease = 'b10926',
    [string]$QwenRevision = 'c202236235762e1c871ad0ccb60c8ee5ba337b9a',
    [switch]$KeepIntermediates
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$modelsDir = Join-Path $projectRoot 'models'
$toolsDir = Join-Path $projectRoot 'tools'
$llamaDir = Join-Path $toolsDir 'llama'
$sourceDir = Join-Path $toolsDir "llama.cpp-$LlamaRelease"
$hfDir = Join-Path $modelsDir 'qwen3.5-9b-hf'
$f16Path = Join-Path $modelsDir 'qwen3.5-9b-f16.gguf'
$q6Path = Join-Path $modelsDir 'qwen3.5-9b-q6_k.gguf'
$sourceManifest = Join-Path $modelsDir 'qwen3.5-9b-source-sha256.txt'
$q6Manifest = Join-Path $modelsDir 'qwen3.5-9b-q6_k.sha256'

New-Item -ItemType Directory -Force -Path $modelsDir, $toolsDir, $llamaDir | Out-Null

if (-not (Test-Path -LiteralPath (Join-Path $llamaDir 'llama-server.exe'))) {
    $release = Invoke-RestMethod "https://api.github.com/repos/ggml-org/llama.cpp/releases/tags/$LlamaRelease"
    $assets = $release.assets | Where-Object { $_.name -match 'win-cuda-12\.4-x64\.zip$' }
    if (-not $assets) { throw "Binaire CUDA 12.4 introuvable dans $LlamaRelease" }
    foreach ($asset in $assets) {
        $archive = Join-Path $env:TEMP $asset.name
        Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $archive
        if ($asset.digest -match '^sha256:(?<hash>[a-fA-F0-9]{64})$') {
            $actualAssetHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $archive).Hash
            if ($actualAssetHash -ne $Matches.hash.ToUpperInvariant()) {
                throw "Somme SHA-256 invalide pour $($asset.name)"
            }
        }
        Expand-Archive -LiteralPath $archive -DestinationPath $llamaDir -Force
        Remove-Item -LiteralPath $archive -Force
    }
}

if (-not (Test-Path -LiteralPath $q6Path)) {
    & uv sync --project (Join-Path $projectRoot 'backend') --extra model
    & uv run --project (Join-Path $projectRoot 'backend') hf download Qwen/Qwen3.5-9B `
        --revision $QwenRevision --local-dir $hfDir
    $sourceHashes = Get-ChildItem -LiteralPath $hfDir -File -Recurse | Sort-Object FullName |
        ForEach-Object {
            $relative = [IO.Path]::GetRelativePath($hfDir, $_.FullName).Replace('\', '/')
            $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $_.FullName).Hash
            "$hash  $relative"
        }
    if (-not $sourceHashes) { throw "Aucun poids Qwen n'a été téléchargé." }
    $sourceHashes | Set-Content -LiteralPath $sourceManifest -Encoding ascii

    $sourceArchive = Join-Path $env:TEMP "llama.cpp-$LlamaRelease.zip"
    Invoke-WebRequest -Uri "https://github.com/ggml-org/llama.cpp/archive/refs/tags/$LlamaRelease.zip" `
        -OutFile $sourceArchive
    Expand-Archive -LiteralPath $sourceArchive -DestinationPath $toolsDir -Force
    Remove-Item -LiteralPath $sourceArchive -Force
    & uv pip install --python (Join-Path $projectRoot 'backend\.venv\Scripts\python.exe') `
        -r (Join-Path $sourceDir 'requirements.txt')
    & uv run --project (Join-Path $projectRoot 'backend') `
        (Join-Path $sourceDir 'convert_hf_to_gguf.py') $hfDir --outfile $f16Path
    & (Join-Path $llamaDir 'llama-quantize.exe') $f16Path $q6Path Q6_K
}

$q6Hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $q6Path).Hash
if (Test-Path -LiteralPath $q6Manifest) {
    $expectedQ6Hash = ((Get-Content -LiteralPath $q6Manifest -Raw) -split '\s+')[0]
    if ($expectedQ6Hash -and $expectedQ6Hash -ne $q6Hash) {
        throw "Le GGUF Q6_K ne correspond plus à sa somme SHA-256 enregistrée."
    }
}
"$q6Hash  qwen3.5-9b-q6_k.gguf" | Set-Content -LiteralPath $q6Manifest -Encoding ascii
Get-FileHash -Algorithm SHA256 -LiteralPath $q6Path | Format-List
if (-not $KeepIntermediates) {
    foreach ($path in @($hfDir, $f16Path, $sourceDir)) {
        $resolvedParent = [IO.Path]::GetFullPath((Split-Path -Parent $path))
        if ($resolvedParent -ne [IO.Path]::GetFullPath($modelsDir) -and
            $resolvedParent -ne [IO.Path]::GetFullPath($toolsDir)) {
            throw "Refus de supprimer une cible hors des répertoires attendus : $path"
        }
        Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction SilentlyContinue
    }
}
Write-Host "Modèle prêt : $q6Path" -ForegroundColor Green
