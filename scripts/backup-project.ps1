[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$taskProjectRoot = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
$taskStamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$taskBackupRoot = Join-Path $taskProjectRoot "data\backups\$taskStamp"
New-Item -ItemType Directory -Path $taskBackupRoot | Out-Null
# Le nouveau répertoire contiendra des secrets : restreindre son accès avant la copie.
if ($env:OS -eq 'Windows_NT') {
    $taskBackupIdentity = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $taskBackupAcl = [Security.AccessControl.DirectorySecurity]::new()
    $taskBackupAcl.SetAccessRuleProtection($true, $false)
    $taskBackupAcl.SetOwner($taskBackupIdentity)
    $taskBackupInheritance = [Security.AccessControl.InheritanceFlags]::ContainerInherit -bor [Security.AccessControl.InheritanceFlags]::ObjectInherit
    foreach ($taskBackupSid in @($taskBackupIdentity, [Security.Principal.SecurityIdentifier]::new('S-1-5-18'), [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))) {
        $taskBackupAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $taskBackupSid, [Security.AccessControl.FileSystemRights]::FullControl,
            $taskBackupInheritance, [Security.AccessControl.PropagationFlags]::None,
            [Security.AccessControl.AccessControlType]::Allow
        ))
    }
    Set-Acl -LiteralPath $taskBackupRoot -AclObject $taskBackupAcl
}
$taskSourceRoot = Join-Path $taskBackupRoot 'source'
New-Item -ItemType Directory -Path $taskSourceRoot | Out-Null

Push-Location $taskProjectRoot
try {
    # Les fichiers de travail sont conservés, y compris les modifications non commitées.
    $taskSourceFiles = @(git ls-files --cached --others --exclude-standard)
    if ($LASTEXITCODE -ne 0) { throw 'Impossible de lister les fichiers Git.' }
    foreach ($taskRelative in $taskSourceFiles) {
        $taskSourcePath = [IO.Path]::GetFullPath((Join-Path $taskProjectRoot $taskRelative))
        if (-not $taskSourcePath.StartsWith($taskProjectRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
            throw 'Chemin de sauvegarde hors projet.'
        }
        if (-not (Test-Path -LiteralPath $taskSourcePath -PathType Leaf)) { continue }
        $taskTargetPath = Join-Path $taskSourceRoot $taskRelative
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $taskTargetPath) | Out-Null
        Copy-Item -LiteralPath $taskSourcePath -Destination $taskTargetPath
    }
    git bundle create (Join-Path $taskBackupRoot 'history.bundle') --all
    if ($LASTEXITCODE -ne 0) { throw "La sauvegarde de l'historique Git a échoué." }
    $taskDatabase = Join-Path $taskProjectRoot 'data\legal_assistant.db'
    if (Test-Path -LiteralPath $taskDatabase) {
        & node (Join-Path $PSScriptRoot 'backup-sqlite.mjs') $taskDatabase (Join-Path $taskBackupRoot 'legal_assistant.db')
        if ($LASTEXITCODE -ne 0) { throw 'La sauvegarde SQLite a échoué.' }
    }
    $taskPrivateFiles = @('.env', '.env.docker', '.docker.env', 'courrier-avocat-canevas.docx', 'scripts\build-courrier-avocat-template.py')
    $taskPrivateFiles += @(Get-ChildItem -LiteralPath $taskProjectRoot -File -Force -Filter '.docker.*.env' | Select-Object -ExpandProperty Name)
    foreach ($taskRelative in @($taskPrivateFiles | Sort-Object -Unique)) {
        $taskSourcePath = Join-Path $taskProjectRoot $taskRelative
        if (Test-Path -LiteralPath $taskSourcePath -PathType Leaf) {
            $taskTargetPath = Join-Path $taskBackupRoot $taskRelative
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $taskTargetPath) | Out-Null
            Copy-Item -LiteralPath $taskSourcePath -Destination $taskTargetPath
        }
    }
    foreach ($taskDataName in @('attachments', 'extracted', 'generated', 'templates', 'secrets')) {
        $taskSourcePath = Join-Path $taskProjectRoot "data\$taskDataName"
        if (Test-Path -LiteralPath $taskSourcePath -PathType Container) {
            Copy-Item -LiteralPath $taskSourcePath -Destination (Join-Path $taskBackupRoot $taskDataName) -Recurse
        }
    }
    $taskDockerSecrets = Join-Path $taskProjectRoot 'docker\secrets'
    if (Test-Path -LiteralPath $taskDockerSecrets -PathType Container) {
        $taskDockerBackupRoot = Join-Path $taskBackupRoot 'docker'
        New-Item -ItemType Directory -Force -Path $taskDockerBackupRoot | Out-Null
        Copy-Item -LiteralPath $taskDockerSecrets -Destination (Join-Path $taskDockerBackupRoot 'secrets') -Recurse
    }
    $taskPrivateSecrets = Join-Path $taskProjectRoot '.secrets'
    if (Test-Path -LiteralPath $taskPrivateSecrets -PathType Container) {
        Copy-Item -LiteralPath $taskPrivateSecrets -Destination (Join-Path $taskBackupRoot '.secrets') -Recurse
    }
    @(
        "Sauvegarde locale : $taskStamp",
        'Historique Git, fichiers de travail, base SQLite cohérente, pièces, canevas et clés préservés.',
        'Cette sauvegarde contient des secrets : elle reste locale et exclue de Git et de Docker.',
        'La configuration Docker locale et docker/secrets sont conservés ; les volumes Docker nécessitent une sauvegarde distincte.',
        "L'index Qdrant et les modèles ne sont pas dupliqués : ils restent dans le projet et sont reconstructibles.",
        'Les clés Windows DPAPI doivent être restaurées sous le même compte Windows.'
    ) | Set-Content -LiteralPath (Join-Path $taskBackupRoot 'RESTORATION.txt') -Encoding utf8
} finally {
    Pop-Location
}
Write-Output "Sauvegarde créée : $taskBackupRoot"
