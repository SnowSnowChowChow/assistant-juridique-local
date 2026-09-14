[CmdletBinding()]
param([switch]$VerifyDpapi)

$ErrorActionPreference = 'Stop'

function Protect-CurrentUserDpapi {
    param([byte[]]$Data)

    # PowerShell 7 charge cette assembly séparément ; Windows PowerShell 5 peut
    # l'exposer depuis le framework. En dernier recours, appeler DPAPI directement.
    $protectedDataType = 'System.Security.Cryptography.ProtectedData' -as [type]
    if (-not $protectedDataType) {
        try {
            Add-Type -AssemblyName 'System.Security.Cryptography.ProtectedData' -ErrorAction Stop
            $protectedDataType = 'System.Security.Cryptography.ProtectedData' -as [type]
        } catch {
            $protectedDataType = $null
        }
    }
    if ($protectedDataType) {
        $encrypted = [Security.Cryptography.ProtectedData]::Protect(
            $Data, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser
        )
        Write-Output -NoEnumerate $encrypted
        return
    }

    if (-not ('PisteDpapiNative' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;

public static class PisteDpapiNative
{
    [StructLayout(LayoutKind.Sequential)]
    private struct DataBlob
    {
        public int cbData;
        public IntPtr pbData;
    }

    [DllImport("crypt32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool CryptProtectData(
        ref DataBlob dataIn,
        string description,
        IntPtr optionalEntropy,
        IntPtr reserved,
        IntPtr promptStruct,
        int flags,
        ref DataBlob dataOut);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr LocalFree(IntPtr memory);

    public static byte[] ProtectCurrentUser(byte[] input)
    {
        if (input == null) throw new ArgumentNullException("input");
        IntPtr inputPointer = IntPtr.Zero;
        DataBlob inputBlob = new DataBlob();
        DataBlob outputBlob = new DataBlob();
        try
        {
            inputPointer = Marshal.AllocHGlobal(input.Length);
            Marshal.Copy(input, 0, inputPointer, input.Length);
            inputBlob.cbData = input.Length;
            inputBlob.pbData = inputPointer;
            if (!CryptProtectData(ref inputBlob, null, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, 0, ref outputBlob))
                throw new Win32Exception(Marshal.GetLastWin32Error());
            byte[] output = new byte[outputBlob.cbData];
            Marshal.Copy(outputBlob.pbData, output, 0, output.Length);
            return output;
        }
        finally
        {
            if (inputPointer != IntPtr.Zero) Marshal.FreeHGlobal(inputPointer);
            if (outputBlob.pbData != IntPtr.Zero) LocalFree(outputBlob.pbData);
        }
    }
}
'@
    }
    $encrypted = [PisteDpapiNative]::ProtectCurrentUser($Data)
    Write-Output -NoEnumerate $encrypted
}

if ($VerifyDpapi) {
    $probe = [Text.Encoding]::UTF8.GetBytes('piste-dpapi-probe')
    $probeProtected = Protect-CurrentUserDpapi -Data $probe
    if (-not $probeProtected -or $probeProtected.Length -lt 16) {
        throw 'La verification DPAPI a echoue.'
    }
    Write-Host 'Verification DPAPI reussie.' -ForegroundColor Green
    return
}

$projectRoot = Split-Path -Parent $PSScriptRoot
$secretDir = Join-Path $projectRoot 'data\secrets'
New-Item -ItemType Directory -Force -Path $secretDir | Out-Null

$clientId = Read-Host 'PISTE Client ID'
$clientSecretSecure = Read-Host 'PISTE Client Secret' -AsSecureString
$keyId = Read-Host 'Judilibre KeyId (laisser vide si non requis)'
$pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($clientSecretSecure)
try {
    $clientSecret = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
    $json = @{ client_id = $clientId; client_secret = $clientSecret; key_id = $keyId } |
        ConvertTo-Json -Compress
    $plain = [Text.Encoding]::UTF8.GetBytes($json)
    $protected = Protect-CurrentUserDpapi -Data $plain
    [IO.File]::WriteAllBytes((Join-Path $secretDir 'piste.dpapi'), $protected)
} finally {
    if ($pointer -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
    }
    $clientSecret = $null
    $json = $null
}
Write-Host 'Secrets PISTE chiffrés avec DPAPI pour le compte Windows courant.' -ForegroundColor Green
