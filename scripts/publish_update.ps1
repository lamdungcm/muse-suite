[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Version,
    [string]$Notes = "Cap nhat tinh nang va sua loi Muse Suite.",
    [string]$Repo = "lamdungcm/muse-suite",
    [switch]$SkipBuild,
    [switch]$SkipBlueStacksPayload,
    [switch]$UpdateOnly
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$DistDir = Join-Path $Root "dist"
$Tag = if ($Version.StartsWith("v")) { $Version } else { "v$Version" }
$CleanVer = $Version.TrimStart("v", "V")

if (-not (Get-Command gh -ErrorAction SilentlyContinue)) {
    throw "Khong tim thay GitHub CLI (gh)."
}

if (-not $SkipBuild) {
    $buildArgs = @(
        "-Version", $CleanVer,
        "-UpdateRepo", $Repo,
        "-ReleaseNotes", $Notes
    )
    if ($SkipBlueStacksPayload) { $buildArgs += "-SkipBlueStacksPayload" }
    if ($UpdateOnly) { $buildArgs += "-UpdateOnly" }
    & (Join-Path $PSScriptRoot "build_all.ps1") @buildArgs
    if ($LASTEXITCODE -ne 0) { throw "build_all.ps1 that bai ($LASTEXITCODE)" }
}

$updZip = Join-Path $DistDir "MuseSuite-Update-v$CleanVer.zip"
$updZipStable = Join-Path $DistDir "MuseSuite-Update.zip"
$updSha = Join-Path $DistDir "MuseSuite-Update-v$CleanVer.sha256"
$manifest = Join-Path $DistDir "manifest.json"

foreach ($reqFile in @($updZip, $updZipStable, $updSha, $manifest)) {
    if (-not (Test-Path $reqFile)) {
        throw "Thieu file release: $reqFile"
    }
}

Write-Host "=== Publishing GitHub Release $Tag to $Repo ==="
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& gh release view $Tag --repo $Repo *> $null
$exists = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = $prevEap

$assets = @($updZip, $updZipStable, $updSha, $manifest)
if ($exists) {
    Write-Host "Release $Tag da ton tai -> cap nhat assets & release notes..."
    & gh release upload $Tag @assets --repo $Repo --clobber
    if ($LASTEXITCODE -ne 0) { throw "gh release upload failed" }
    & gh release edit $Tag --repo $Repo --title "Muse Suite $Tag" --notes $Notes
    if ($LASTEXITCODE -ne 0) { throw "gh release edit failed" }
} else {
    & gh release create $Tag @assets --repo $Repo --title "Muse Suite $Tag" --notes $Notes
    if ($LASTEXITCODE -ne 0) { throw "gh release create failed" }
}

Write-Host "PUBLISHED $Tag -> https://github.com/$Repo/releases/tag/$Tag"
