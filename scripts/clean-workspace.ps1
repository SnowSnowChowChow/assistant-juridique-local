[CmdletBinding(SupportsShouldProcess)]
param()

$ErrorActionPreference = 'Stop'
$taskProjectRoot = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
$taskCandidates = @('.ruff_cache', '.pytest_cache', 'backend\.ruff_cache', 'backend\.pytest_cache', '.tmp-template-courrier-avocat', '.tmp-courrier-avocat-render')
$taskTestDirectories = Get-ChildItem -LiteralPath (Join-Path $taskProjectRoot 'data') -Directory -Filter 'pytest-*' -ErrorAction SilentlyContinue
$taskCandidates += @($taskTestDirectories | ForEach-Object { "data\$($_.Name)" })

foreach ($taskRelative in $taskCandidates) {
    $taskPath = [IO.Path]::GetFullPath((Join-Path $taskProjectRoot $taskRelative))
    if (-not $taskPath.StartsWith($taskProjectRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Refus de nettoyer un chemin hors du projet.'
    }
    if (-not (Test-Path -LiteralPath $taskPath -PathType Container)) { continue }
    try {
        $taskItem = Get-Item -LiteralPath $taskPath -Force
        if ($taskItem.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            Write-Warning "Lien ignoré : $taskRelative"
            continue
        }
        $taskDescendants = @(Get-ChildItem -LiteralPath $taskPath -Recurse -Force -ErrorAction Stop)
        if (@($taskDescendants | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint }).Count) {
            Write-Warning "Répertoire contenant un lien ignoré : $taskRelative"
            continue
        }
        if ($PSCmdlet.ShouldProcess($taskPath, 'Supprimer les résidus de tests et caches reconstruisibles')) {
            Remove-Item -LiteralPath $taskPath -Recurse -Force -ErrorAction Stop
            Write-Output "Nettoyé : $taskRelative"
        }
    } catch {
        # Ne change ni les permissions Windows ni les autres données du projet.
        Write-Warning "Résidu conservé faute d’accès : $taskRelative"
    }
}
