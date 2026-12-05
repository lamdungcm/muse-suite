[CmdletBinding()]
param(
    [string]$Version = "1.0.1",
    [string]$UpdateRepo = "lamdungcm/muse-suite",
    [string]$ReleaseNotes = "",
    [switch]$SkipPyInstaller,
    [switch]$SkipBlueStacksPayload,
    [switch]$UpdateOnly
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$AppStage = Join-Path $Root "staging\app"
$WorkDir = Join-Path $Root "_pyi_work"
$Ico = Join-Path $Root "installer\muse_suite.ico"
$Iscc = Join-Path $Root "tools\InnoSetup6\ISCC.exe"

if (-not $UpdateOnly -and -not (Test-Path $Iscc)) {
    throw "Khong tim thay ISCC.exe tai $Iscc. Hay cai Inno Setup 6 vao tools\InnoSetup6."
}

Write-Host "=== Muse Suite Builder v$Version (Repo=$UpdateRepo) ==="

# 1. Update suite_config.json version + update_repo (UTF-8 without BOM)
$cfgPath = Join-Path $Root "installer\suite_config.json"
if (Test-Path $cfgPath) {
    $cfg = Get-Content $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $cfg | Add-Member -NotePropertyName "version" -NotePropertyValue $Version -Force
    if ([string]::IsNullOrWhiteSpace($cfg.update_repo) -or $PSBoundParameters.ContainsKey("UpdateRepo")) {
        $cfg | Add-Member -NotePropertyName "update_repo" -NotePropertyValue $UpdateRepo -Force
    } else {
        $UpdateRepo = [string]$cfg.update_repo
    }
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($cfgPath, ($cfg | ConvertTo-Json -Depth 6), $utf8NoBom)
}

if (-not $SkipPyInstaller) {
    Write-Host "[1/4] Building MuseStudio.exe + MuseTool.exe..."
    & py -3.11 -m PyInstaller --noconfirm --clean --workpath "$WorkDir\studio" --distpath "$AppStage\apps" "$Root\muse_studio.spec"
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller MuseStudio failed" }

    Write-Host "[2/4] Building InboxViewer.exe..."
    & py -3.11 -m PyInstaller --noconfirm --clean --onedir --console --name InboxViewer --icon "$Ico" `
        --workpath "$WorkDir\inbox" --distpath "$AppStage\apps" `
        --paths "$Root\src\inbox-viewer" `
        --add-data "$Root\src\inbox-viewer\web;web" `
        --hidden-import read_mail --hidden-import profile_oauth `
        "$Root\src\inbox-viewer\inbox_viewer.py"
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller InboxViewer failed" }
    if (Test-Path "$AppStage\apps\inbox-viewer") { Remove-Item "$AppStage\apps\inbox-viewer" -Recurse -Force }
    Rename-Item "$AppStage\apps\InboxViewer" "inbox-viewer"

    Write-Host "[3/4] Building MuseSuite.exe..."
    & py -3.11 -m PyInstaller --noconfirm --clean --onefile --windowed --name MuseSuite --icon "$Ico" `
        --workpath "$WorkDir\hub" --distpath "$AppStage" "$Root\src\hub\hub_app.py"
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller MuseSuite failed" }

    Write-Host "[4/4] Building MuseRegisterHTTP.exe..."
    $httpPy = Join-Path $Root ".venv-http\Scripts\python.exe"
    if (-not (Test-Path $httpPy)) { throw "Missing .venv-http at $httpPy" }
    & $httpPy -m PyInstaller --noconfirm --clean --onedir --console --name MuseRegisterHTTP --icon "$Ico" `
        --workpath "$WorkDir\http" --distpath "$AppStage\apps" `
        --paths "$Root\src\muse-http" `
        --paths "$Root\src\muse-http\vendor\muse-protocol" `
        --add-data "$Root\src\muse-http\static;static" `
        --add-data "$Root\src\muse-http\vendor\muse-protocol\musepy;vendor/muse-protocol/musepy" `
        --collect-all curl_cffi --collect-all certifi --collect-all cryptography `
        --collect-submodules uvicorn --collect-submodules fastapi --collect-submodules starlette `
        --collect-submodules pydantic --collect-submodules anyio --collect-submodules app `
        "$Root\src\muse-http\run.py"
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller MuseRegisterHTTP failed" }
    if (Test-Path "$AppStage\apps\muse-http") { Remove-Item "$AppStage\apps\muse-http" -Recurse -Force }
    Rename-Item "$AppStage\apps\MuseRegisterHTTP" "muse-http"
    Remove-Item (Join-Path (Split-Path -Parent $Root) "MuseRegisterHTTP.spec") -ErrorAction SilentlyContinue
}

# Sync latest configs & scripts into staging\app
Copy-Item "$Root\installer\suite_config.json","$Root\installer\README_HUONG_DAN.txt","$Root\installer\tk.txt","$Root\installer\ref.txt","$Root\installer\ket_qua.txt","$Root\installer\muse_suite.ico" "$AppStage\" -Force
Copy-Item "$Root\scripts\configure_bluestacks.ps1","$Root\scripts\verify_install.ps1" "$AppStage\scripts\" -Force

$distDir = Join-Path $Root "dist"
New-Item -ItemType Directory -Force -Path $distDir | Out-Null

# 2. Build online auto-update package (apps + MuseSuite.exe + scripts, never user data)
Write-Host "Packaging online update archive MuseSuite-Update-v$Version.zip..."
$updPkg = Join-Path $Root "_update_pkg"
if (Test-Path $updPkg) { Remove-Item $updPkg -Recurse -Force }
New-Item -ItemType Directory -Force -Path $updPkg | Out-Null
Copy-Item "$AppStage\MuseSuite.exe","$AppStage\muse_suite.ico","$AppStage\README_HUONG_DAN.txt","$AppStage\suite_config.json" "$updPkg\" -Force
Copy-Item "$AppStage\apps" "$updPkg\apps" -Recurse -Force
Copy-Item "$AppStage\scripts" "$updPkg\scripts" -Recurse -Force

$updZipName = "MuseSuite-Update-v$Version.zip"
$updZip = Join-Path $distDir $updZipName
$updZipStable = Join-Path $distDir "MuseSuite-Update.zip"
$updShaFile = Join-Path $distDir "MuseSuite-Update-v$Version.sha256"
$manifestPath = Join-Path $distDir "manifest.json"
if (Test-Path $updZip) { Remove-Item $updZip -Force }
if (Test-Path $updZipStable) { Remove-Item $updZipStable -Force }

Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($updPkg, $updZip, [System.IO.Compression.CompressionLevel]::Optimal, $false)
Copy-Item -LiteralPath $updZip -Destination $updZipStable -Force
Remove-Item $updPkg -Recurse -Force -ErrorAction SilentlyContinue

$updHash = (Get-FileHash -LiteralPath $updZip -Algorithm SHA256).Hash.ToLowerInvariant()
$updSize = (Get-Item -LiteralPath $updZip).Length
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($updShaFile, "$updHash  $updZipName`n", $utf8NoBom)

$manifestObj = [ordered]@{
    version      = $Version
    tag          = "v$Version"
    repo         = $UpdateRepo
    asset_name   = $updZipName
    download_url = "https://github.com/$UpdateRepo/releases/download/v$Version/$updZipName"
    sha256       = $updHash
    size         = $updSize
    published_at = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    notes        = $ReleaseNotes
}
[System.IO.File]::WriteAllText($manifestPath, ($manifestObj | ConvertTo-Json -Depth 5), $utf8NoBom)
Write-Host ("Online update zip: {0} ({1} MB, sha256={2})" -f $updZipName, [math]::Round($updSize/1MB, 2), $updHash)

if (-not $UpdateOnly) {
    $bsArchive = Join-Path $Root "staging\bluestacks_payload.7z"
    if (-not $SkipBlueStacksPayload -and (Test-Path "$Root\staging\bs_raw\PF")) {
        Write-Host "Compressing bs_raw -> bluestacks_payload.7z..."
        Push-Location "$Root\staging\bs_raw"
        try {
            if (Test-Path $bsArchive) { Remove-Item $bsArchive -Force }
            & "C:\Program Files\7-Zip\7z.exe" a -t7z -m0=lzma2 -mx=5 -mmt=on $bsArchive "PF" "PD"
            if ($LASTEXITCODE -ne 0) { throw "7z failed" }
        } finally {
            Pop-Location
        }
    }

    if (-not (Test-Path $bsArchive)) { throw "Missing $bsArchive" }

    $appBytes = (Get-ChildItem $AppStage -Recurse -File | Measure-Object Length -Sum).Sum
    $bsBytes = (Get-Item $bsArchive).Length
    $totalMb = [math]::Round(($appBytes + $bsBytes) / 1MB, 1)
    $spanning = if ($totalMb -ge 1900) { "yes" } else { "no" }
    Write-Host "Total staged size: $totalMb MB -> DiskSpanning=$spanning"

    Get-ChildItem $distDir -Filter "MuseSuite-FullOffline-Setup-v$Version*" -ErrorAction SilentlyContinue | Remove-Item -Force

    Write-Host "Compiling Inno Setup installer..."
    & $Iscc "/DAppVersion=$Version" "/DUseDiskSpanning=$spanning" "$Root\installer\MuseSuite.iss"
    if ($LASTEXITCODE -ne 0) { throw "ISCC failed: $LASTEXITCODE" }
}

Write-Host "Generating SHA256SUMS.txt..."
$sums = Get-ChildItem $distDir -File | Where-Object { $_.Name -ne "SHA256SUMS.txt" } | Sort-Object Name | ForEach-Object {
    $h = (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    "$h  $($_.Name)"
}
Set-Content (Join-Path $distDir "SHA256SUMS.txt") -Value $sums -Encoding ASCII
Get-ChildItem $distDir -File | Format-Table Name, @{N="SizeMB";E={[math]::Round($_.Length/1MB,2)}} -AutoSize | Out-String
Write-Host "BUILD COMPLETE!"
