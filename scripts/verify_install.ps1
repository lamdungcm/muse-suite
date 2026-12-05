[CmdletBinding()]
param(
    [string]$InstallDir = ""
)

$ErrorActionPreference = "Stop"
if ([string]::IsNullOrWhiteSpace($InstallDir)) {
    $InstallDir = Split-Path -Parent $PSScriptRoot
}
$InstallDir = [System.IO.Path]::GetFullPath($InstallDir.TrimEnd('\', '/'))

Write-Host "=== Muse Suite Installation Verification ==="
Write-Host "InstallDir: $InstallDir"

$checks = [ordered]@{
    "MuseSuite.exe"        = (Test-Path (Join-Path $InstallDir "MuseSuite.exe"))
    "MuseStudio.exe"       = (Test-Path (Join-Path $InstallDir "apps\muse-studio\MuseStudio.exe"))
    "MuseTool.exe"         = (Test-Path (Join-Path $InstallDir "apps\muse-studio\MuseTool.exe"))
    "InboxViewer.exe"      = (Test-Path (Join-Path $InstallDir "apps\inbox-viewer\InboxViewer.exe"))
    "MuseRegisterHTTP.exe" = (Test-Path (Join-Path $InstallDir "apps\muse-http\MuseRegisterHTTP.exe"))
    "Mihomo.exe"           = (Test-Path (Join-Path $InstallDir "data\muse-http\bin\mihomo.exe"))
    "Suite_Config"         = (Test-Path (Join-Path $InstallDir "suite_config.json"))
    "Template_tk.txt"      = (Test-Path (Join-Path $InstallDir "tk.txt"))
}

$apkDir = Join-Path $InstallDir "apk"
$apks = if (Test-Path $apkDir) { Get-ChildItem $apkDir -File | Select-Object -ExpandProperty Name } else { @() }
$checks["Muse_APK"] = ($apks | Where-Object { $_ -match "muse" -and $_ -match "\.apk$" }).Count -gt 0
$checks["UrbanVPN_APK"] = ($apks | Where-Object { $_ -match "urban" -and $_ -match "\.(apk|xapk)$" }).Count -gt 0

foreach ($k in $checks.Keys) {
    $label = if ($checks[$k]) { "PASS" } else { "FAIL" }
    Write-Host ("{0,-24} : {1}" -f $k, $label)
}

& (Join-Path $PSScriptRoot "configure_bluestacks.ps1") -InstallDir $InstallDir -VerifyOnly
$bsExit = $LASTEXITCODE

$allOk = ($checks.Values -notcontains $false) -and ($bsExit -eq 0)
if ($allOk) {
    Write-Host "ALL VERIFICATION CHECKS PASSED."
    exit 0
} else {
    Write-Host "SOME CHECKS FAILED."
    exit 1
}
