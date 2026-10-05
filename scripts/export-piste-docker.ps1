[CmdletBinding()]
param([switch]$SetKeyId)

$ErrorActionPreference = 'Stop'
$taskProjectRoot = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
$taskProtectedPath = Join-Path $taskProjectRoot 'data\secrets\piste.dpapi'
$taskSecretParent = Join-Path $taskProjectRoot '.secrets'
$taskSecretDirectory = Join-Path $taskSecretParent 'docker'
$taskDestination = Join-Path $taskSecretDirectory 'piste.json'
$taskClearBytes = $null
$taskKeySecure = $null
$taskKeyPointer = [IntPtr]::Zero
$taskSecretStage = 'DPAPI'

function Set-TaskSecretAcl {
    param([string]$Path, [switch]$Directory)
    $taskAcl = if ($Directory) { [Security.AccessControl.DirectorySecurity]::new() } else { [Security.AccessControl.FileSecurity]::new() }
    $taskAcl.SetAccessRuleProtection($true, $false)
    $taskSids = @([Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-18', 'S-1-5-32-544')
    foreach ($taskSid in $taskSids) {
        $taskIdentity = [Security.Principal.SecurityIdentifier]::new($taskSid)
        $taskRule = if ($Directory) {
            [Security.AccessControl.FileSystemAccessRule]::new($taskIdentity, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
        } else {
            [Security.AccessControl.FileSystemAccessRule]::new($taskIdentity, 'FullControl', 'Allow')
        }
        $taskAcl.AddAccessRule($taskRule)
    }
    Set-Acl -LiteralPath $Path -AclObject $taskAcl
}

try {
    Add-Type -AssemblyName System.Security.Cryptography.ProtectedData
    $taskClearBytes = [Security.Cryptography.ProtectedData]::Unprotect(
        [IO.File]::ReadAllBytes($taskProtectedPath), $null,
        [Security.Cryptography.DataProtectionScope]::CurrentUser
    )
    $taskCredentials = [Text.Encoding]::UTF8.GetString($taskClearBytes) | ConvertFrom-Json
    if ([string]::IsNullOrWhiteSpace($taskCredentials.client_id) -or [string]::IsNullOrWhiteSpace($taskCredentials.client_secret)) {
        throw 'Identifiants OAuth PISTE incomplets.'
    }
    $taskKeyId = [string]$taskCredentials.key_id
    if ($SetKeyId) {
        $taskKeySecure = Read-Host 'KeyId Judilibre (saisie masquée)' -AsSecureString
        $taskKeyPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($taskKeySecure)
        $taskKeyId = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($taskKeyPointer)
        if ([string]::IsNullOrWhiteSpace($taskKeyId)) { throw 'KeyId vide : fichier inchangé.' }
    } elseif (Test-Path -LiteralPath $taskDestination) {
        # Preserve a KeyId previously entered locally; never print any credential.
        $taskExisting = Get-Content -LiteralPath $taskDestination -Raw -Encoding utf8 | ConvertFrom-Json
        if (-not [string]::IsNullOrWhiteSpace($taskExisting.key_id)) { $taskKeyId = [string]$taskExisting.key_id }
    }
    $taskSecretStage = 'permissions-directory'
    New-Item -ItemType Directory -Path $taskSecretParent -Force | Out-Null
    Set-TaskSecretAcl -Path $taskSecretParent -Directory
    New-Item -ItemType Directory -Path $taskSecretDirectory -Force | Out-Null
    Set-TaskSecretAcl -Path $taskSecretDirectory -Directory
    $taskSecretStage = 'write'
    $taskJson = @{ client_id = [string]$taskCredentials.client_id; client_secret = [string]$taskCredentials.client_secret; key_id = $taskKeyId } | ConvertTo-Json
    [IO.File]::WriteAllText($taskDestination, $taskJson, [Text.UTF8Encoding]::new($false))
    $taskSecretStage = 'permissions-file'
    Set-TaskSecretAcl -Path $taskDestination
    Write-Output 'Secret PISTE exporté pour Docker, avec accès Windows restreint. Aucune valeur affichée.'
} catch {
    throw "Export PISTE impossible à l'étape $taskSecretStage ($($_.Exception.GetType().Name), code $($_.Exception.HResult)). Aucun identifiant affiché."
} finally {
    if ($taskClearBytes) { [Array]::Clear($taskClearBytes, 0, $taskClearBytes.Length) }
    if ($taskKeyPointer -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($taskKeyPointer) }
    if ($taskKeySecure) { $taskKeySecure.Dispose() }
    $taskCredentials = $null; $taskExisting = $null; $taskJson = $null; $taskKeyId = $null
}
