param(
    [string[]]$Models = @(
        'qwen3.5:9b',
        'hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_S'
    ),
    [string]$Prompt = 'Explique clairement les autorisations spéciales d''absence dans la fonction publique française, leurs principales catégories et leurs limites.',
    [ValidateRange(1, 10)]
    [int]$Runs = 2,
    [ValidateRange(32, 4096)]
    [int]$MaxTokens = 512,
    [ValidateRange(2048, 32768)]
    [int]$ContextSize = 8192,
    [switch]$Thinking
)

$ErrorActionPreference = 'Stop'
$apiUrl = 'http://127.0.0.1:11434/api/chat'
$generateUrl = 'http://127.0.0.1:11434/api/generate'
$results = [System.Collections.Generic.List[object]]::new()

function Invoke-OllamaChat {
    param(
        [string]$Model,
        [string]$Text,
        [int]$Tokens,
        [bool]$EnableThinking
    )

    $body = @{
        model = $Model
        messages = @(@{ role = 'user'; content = $Text })
        stream = $false
        think = $EnableThinking
        keep_alive = '5m'
        options = @{
            temperature = 0
            seed = 42
            num_ctx = $ContextSize
            num_predict = $Tokens
        }
    } | ConvertTo-Json -Depth 8

    Invoke-RestMethod -Uri $apiUrl -Method Post -ContentType 'application/json' -Body $body
}

foreach ($model in $Models) {
    Write-Host "`nChargement et préchauffage : $model" -ForegroundColor Cyan
    $null = Invoke-OllamaChat -Model $model -Text 'Réponds uniquement : prêt.' -Tokens 16 -EnableThinking $false

    for ($run = 1; $run -le $Runs; $run++) {
        Write-Host "Test $run/$Runs..." -ForegroundColor DarkGray
        $response = Invoke-OllamaChat -Model $model -Text $Prompt -Tokens $MaxTokens -EnableThinking ([bool]$Thinking)
        $promptSeconds = [double]$response.prompt_eval_duration / 1e9
        $generationSeconds = [double]$response.eval_duration / 1e9
        $totalSeconds = [double]$response.total_duration / 1e9
        $promptSpeed = if ($promptSeconds -gt 0) { [double]$response.prompt_eval_count / $promptSeconds } else { 0 }
        $generationSpeed = if ($generationSeconds -gt 0) { [double]$response.eval_count / $generationSeconds } else { 0 }

        $results.Add([pscustomobject]@{
            Model = $model
            Run = $run
            PromptTokens = [int]$response.prompt_eval_count
            PromptTokensPerSecond = [math]::Round($promptSpeed, 2)
            GeneratedTokens = [int]$response.eval_count
            GeneratedTokensPerSecond = [math]::Round($generationSpeed, 2)
            TotalSeconds = [math]::Round($totalSeconds, 2)
            StopReason = [string]$response.done_reason
            Answer = [string]$response.message.content
        })
    }

    # Libère la VRAM afin que les modèles soient comparés l'un après l'autre.
    $unloadBody = @{ model = $model; keep_alive = 0 } | ConvertTo-Json
    $null = Invoke-RestMethod -Uri $generateUrl -Method Post -ContentType 'application/json' -Body $unloadBody
}

$summary = $results |
    Group-Object Model |
    ForEach-Object {
        [pscustomobject]@{
            Model = $_.Name
            AveragePromptTokensPerSecond = [math]::Round(($_.Group | Measure-Object PromptTokensPerSecond -Average).Average, 2)
            AverageGeneratedTokensPerSecond = [math]::Round(($_.Group | Measure-Object GeneratedTokensPerSecond -Average).Average, 2)
            AverageTotalSeconds = [math]::Round(($_.Group | Measure-Object TotalSeconds -Average).Average, 2)
        }
    }

Write-Host "`nRésultats moyens (modèles préchauffés)" -ForegroundColor Green
$summary | Format-Table -AutoSize

$outputDirectory = Join-Path $PSScriptRoot '..\data\benchmarks'
New-Item -ItemType Directory -Force -Path $outputDirectory | Out-Null
$timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$outputPath = Join-Path $outputDirectory "ollama-benchmark-$timestamp.json"
@{
    settings = @{
        prompt = $Prompt
        runs = $Runs
        max_tokens = $MaxTokens
        context_size = $ContextSize
        thinking = [bool]$Thinking
    }
    summary = @($summary)
    results = @($results)
} | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $outputPath -Encoding utf8

Write-Host "Réponses complètes et mesures : $outputPath" -ForegroundColor Green
