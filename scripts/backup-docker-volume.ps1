[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('^[a-zA-Z0-9][a-zA-Z0-9_.-]+$')]
    [string]$VolumeName
)

$ErrorActionPreference = 'Stop'
$taskProjectRoot = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
$taskDocker = Get-Command docker.exe -ErrorAction SilentlyContinue
$taskDockerPath = if ($taskDocker) { $taskDocker.Source } else {
    Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop\resources\bin\docker.exe'
}
if (-not (Test-Path -LiteralPath $taskDockerPath)) {
    $taskDockerPath = Join-Path $env:ProgramFiles 'Docker\Docker\resources\bin\docker.exe'
}
if (-not (Test-Path -LiteralPath $taskDockerPath)) { throw 'Docker Desktop introuvable.' }
& $taskDockerPath volume inspect --format '{{.Name}}' $VolumeName | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Volume Docker absent.' }
$taskActive = @(& $taskDockerPath ps --filter "volume=$VolumeName" --format '{{.Names}}')
if ($LASTEXITCODE -ne 0) { throw 'Impossible de vérifier les utilisateurs du volume.' }
if ($taskActive.Count -gt 0) {
    throw 'Arrêter les conteneurs qui utilisent ce volume avant sa sauvegarde cohérente.'
}
$taskStamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$taskBackupRoot = Join-Path $taskProjectRoot "data\backups\docker-$taskStamp"
New-Item -ItemType Directory -Path $taskBackupRoot | Out-Null
if ($env:OS -eq 'Windows_NT') {
    $taskIdentity = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $taskAcl = [Security.AccessControl.DirectorySecurity]::new()
    $taskAcl.SetAccessRuleProtection($true, $false)
    $taskAcl.SetOwner($taskIdentity)
    $taskInheritance = [Security.AccessControl.InheritanceFlags]::ContainerInherit -bor [Security.AccessControl.InheritanceFlags]::ObjectInherit
    foreach ($taskSid in @($taskIdentity, [Security.Principal.SecurityIdentifier]::new('S-1-5-18'), [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))) {
        $taskAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $taskSid, [Security.AccessControl.FileSystemRights]::FullControl,
            $taskInheritance, [Security.AccessControl.PropagationFlags]::None,
            [Security.AccessControl.AccessControlType]::Allow
        ))
    }
    Set-Acl -LiteralPath $taskBackupRoot -AclObject $taskAcl
}
# Montage en lecture seule ; clé Linux conservée avec les fichiers chiffrés.
& $taskDockerPath run --rm --network none --user '0:0' `
    --mount "type=volume,source=$VolumeName,target=/source,readonly" `
    --mount "type=bind,source=$taskBackupRoot,target=/backup" `
    --entrypoint python rag-juridique:gpu-smoke -c `
    "import tarfile; t=tarfile.open('/backup/volume.tar.gz','w:gz'); t.add('/source',arcname='data'); t.close()"
if ($LASTEXITCODE -ne 0) { throw 'La sauvegarde du volume a échoué.' }
$taskArchive = Get-Item -LiteralPath (Join-Path $taskBackupRoot 'volume.tar.gz')
@{
    volume = $VolumeName
    created_at = (Get-Date).ToUniversalTime().ToString('o')
    archive = $taskArchive.Name
    archive_bytes = $taskArchive.Length
    sha256 = (Get-FileHash -LiteralPath $taskArchive.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    requires_stopped_volume = $true
    includes_linux_encryption_key = $true
} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $taskBackupRoot 'manifest.json') -Encoding utf8
Write-Output "Sauvegarde Docker locale créée : $taskBackupRoot"
