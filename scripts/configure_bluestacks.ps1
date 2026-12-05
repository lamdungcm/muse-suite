[CmdletBinding()]
param(
    [string]$InstallDir = "",
    [string]$PayloadArchive = "",
    [switch]$ForceReinstall,
    [switch]$VerifyOnly,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($InstallDir)) {
    $InstallDir = Split-Path -Parent $PSScriptRoot
}
$InstallDir = [System.IO.Path]::GetFullPath($InstallDir.TrimEnd('\', '/'))

if ([string]::IsNullOrWhiteSpace($PayloadArchive)) {
    $PayloadArchive = Join-Path $InstallDir "_setup_cache\bluestacks_payload.7z"
}

$LogDir = Join-Path $InstallDir "data"
if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
}
$LogFile = Join-Path $LogDir "install_bluestacks.log"

function Write-Log {
    param([string]$Message, [string]$Level = "INFO")
    $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $line = "[$ts] [$Level] $Message"
    Add-Content -Path $LogFile -Value $line -Encoding UTF8 -ErrorAction SilentlyContinue
    Write-Host $line
}

function Invoke-Native {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments = @()
    )
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = (& $FilePath @Arguments 2>&1 | Out-String)
        $code = $LASTEXITCODE
        return [pscustomobject]@{
            ExitCode = $code
            Output   = if ($null -eq $output) { "" } else { [string]$output }
        }
    } finally {
        $ErrorActionPreference = $prevEap
    }
}

function Test-IsAdmin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Invoke-Verify {
    $pfDir = "C:\Program Files\BlueStacks_nxt"
    $pdLink = "C:\ProgramData\BlueStacks_nxt"
    $bsData = Join-Path $InstallDir "BlueStacks_nxt"

    $checks = [ordered]@{
        "ProgramFiles_HD_Player" = (Test-Path (Join-Path $pfDir "HD-Player.exe"))
        "ProgramFiles_BstkVMMgr" = (Test-Path (Join-Path $pfDir "BstkVMMgr.exe"))
        "ProgramFiles_DriverSys" = (Test-Path (Join-Path $pfDir "BstkDrv_nxt.sys"))
        "ProgramData_Exists"     = (Test-Path $pdLink)
        "Registry_BlueStacks"    = (Test-Path "HKLM:\SOFTWARE\BlueStacks_nxt")
        "Data_Conf"              = (Test-Path (Join-Path $bsData "bluestacks.conf"))
        "Data_Rvc64_Bstk"        = (Test-Path (Join-Path $bsData "Engine\Rvc64\Rvc64.bstk"))
        "Data_Rvc64_Root"        = (Test-Path (Join-Path $bsData "Engine\Rvc64\Root.vhd"))
        "Data_Rvc64_Data"        = (Test-Path (Join-Path $bsData "Engine\Rvc64\Data.vhdx"))
        "Data_Rvc64_DataOrig"    = (Test-Path (Join-Path $bsData "Engine\Rvc64\Data_orig.vhdx"))
    }

    if (Test-Path "HKLM:\SOFTWARE\BlueStacks_nxt") {
        $reg = Get-ItemProperty "HKLM:\SOFTWARE\BlueStacks_nxt" -ErrorAction SilentlyContinue
        Write-Log "Registry Version=$($reg.Version) InstallDir=$($reg.InstallDir) UserDefinedDir=$($reg.UserDefinedDir)"
    }

    $confPath = Join-Path $bsData "bluestacks.conf"
    if (Test-Path $confPath) {
        $confText = Get-Content $confPath -Raw -Encoding UTF8
        $checks["Conf_ADB_Enabled"] = ($confText -match '(?m)^bst\.enable_adb_access="1"')
    } else {
        $checks["Conf_ADB_Enabled"] = $false
    }

    $scRes = Invoke-Native -FilePath "sc.exe" -Arguments @("query", "BlueStacksDrv_nxt")
    $checks["Driver_Service"] = ($scRes.ExitCode -eq 0)
    $checks["Driver_Running"] = ($scRes.Output -match "RUNNING")

    $cs = Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue
    $hyperV = [bool]($cs -and $cs.HypervisorPresent)
    Write-Log "Host HypervisorPresent=$hyperV"

    foreach ($k in $checks.Keys) {
        $status = if ($checks[$k]) { "PASS" } else { "FAIL" }
        Write-Log ("VERIFY {0,-24} : {1}" -f $k, $status)
    }

    $allOk = ($checks.Values -notcontains $false)
    return $allOk
}

Write-Log "=== Muse Suite BlueStacks Configurator ==="
Write-Log "InstallDir=$InstallDir | PayloadArchive=$PayloadArchive | ForceReinstall=$ForceReinstall | VerifyOnly=$VerifyOnly | DryRun=$DryRun"

if ($VerifyOnly) {
    $ok = Invoke-Verify
    if ($ok) { exit 0 } else { exit 1 }
}

if (-not $DryRun -and -not (Test-IsAdmin)) {
    Write-Log "Can quyen Administrator de cai dat driver & registry BlueStacks." "ERROR"
    exit 5
}

$PfDir = "C:\Program Files\BlueStacks_nxt"
$PdLink = "C:\ProgramData\BlueStacks_nxt"
$LocalBsData = Join-Path $InstallDir "BlueStacks_nxt"
$SevenZip = Join-Path $InstallDir "scripts\7zr.exe"
if (-not (Test-Path $SevenZip)) {
    $SevenZip = Join-Path $PfDir "7zr.exe"
}

if ($DryRun) {
    Write-Log "[DryRun] Would check running BlueStacks processes (HD-Player, HD-MultiInstanceManager, BstkSVC)."
    Write-Log "[DryRun] Would use extractor: $SevenZip (exists=$(Test-Path $SevenZip))."
    Write-Log "[DryRun] Would extract PF -> $PfDir and PD -> $LocalBsData if needed."
    Write-Log "[DryRun] Would create pre_bluestacks_config backup in $InstallDir\backups if target files exist."
    Write-Log "[DryRun] Would ensure Junction $PdLink -> $LocalBsData."
    Write-Log "[DryRun] Would update bluestacks.conf (UTF-8 no BOM), Registry, Firewall, BlueStacksDrv_nxt, COM, Data.vhdx UUIDs, permissions, and register Rvc64 VM."
    exit 0
}

try {
    # 0. Backup existing BlueStacks & root data files before modifying anything
    $bsPreBackupDir = Join-Path $InstallDir ("backups\" + (Get-Date -Format "yyyyMMdd-HHmmss") + "_pre_bluestacks_config")
    $preBackupTargets = @(
        @{ Src = (Join-Path $LocalBsData "bluestacks.conf"); Dst = "bluestacks\bluestacks.conf" },
        @{ Src = (Join-Path $LocalBsData "Engine\UserData\MimMetaData.json"); Dst = "bluestacks\MimMetaData.json" },
        @{ Src = (Join-Path $LocalBsData "Engine\Manager\BstkGlobal.xml"); Dst = "bluestacks\BstkGlobal.xml" },
        @{ Src = (Join-Path $InstallDir "tk.txt"); Dst = "root\tk.txt" },
        @{ Src = (Join-Path $InstallDir "tempmail_created.txt"); Dst = "root\tempmail_created.txt" },
        @{ Src = (Join-Path $InstallDir "ref.txt"); Dst = "root\ref.txt" },
        @{ Src = (Join-Path $InstallDir "ket_qua.txt"); Dst = "root\ket_qua.txt" }
    )
    $backedUpCount = 0
    foreach ($item in $preBackupTargets) {
        if (Test-Path $item.Src) {
            $dstPath = Join-Path $bsPreBackupDir $item.Dst
            $dstParent = Split-Path -Parent $dstPath
            if (-not (Test-Path $dstParent)) { New-Item -ItemType Directory -Force -Path $dstParent | Out-Null }
            Copy-Item -Path $item.Src -Destination $dstPath -Force -ErrorAction SilentlyContinue
            $backedUpCount++
        }
    }
    if ($backedUpCount -gt 0) {
        Write-Log "Da sao luu $backedUpCount file cau hinh/du lieu truoc khi cau hinh BlueStacks -> $bsPreBackupDir"
    }

    # 1. Check running BlueStacks processes
    $runningProcs = Get-Process -Name "HD-Player", "HD-MultiInstanceManager", "BstkSVC" -ErrorAction SilentlyContinue
    if ($runningProcs) {
        $names = ($runningProcs | Select-Object -ExpandProperty ProcessName -Unique) -join ", "
        if ($ForceReinstall) {
            Write-Log "Dang dung cac tien trinh BlueStacks ($names) do -ForceReinstall..." "WARN"
            $runningProcs | Stop-Process -Force -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 2
            $runningProcs = $null
        } else {
            Write-Log "Phat hien BlueStacks dang chay ($names). Khong ghi de file dang chay." "WARN"
        }
    }

    # 2. Check existing BlueStacks version & files
    $existingVer = ""
    if (Test-Path "HKLM:\SOFTWARE\BlueStacks_nxt") {
        $existingVer = (Get-ItemProperty "HKLM:\SOFTWARE\BlueStacks_nxt" -ErrorAction SilentlyContinue).Version
    }

    $needExtractPf = $ForceReinstall -or ($existingVer -ne "5.22.166.1003") -or (-not (Test-Path (Join-Path $PfDir "HD-Player.exe")))
    $needExtractPd = $ForceReinstall -or (-not (Test-Path (Join-Path $LocalBsData "Engine\Rvc64\Root.vhd"))) -or (-not (Test-Path (Join-Path $LocalBsData "bluestacks.conf")))

    if ($needExtractPf -or $needExtractPd) {
        if (-not (Test-Path $PayloadArchive)) {
            Write-Log "Khong tim thay goi BlueStacks offline: $PayloadArchive" "ERROR"
            exit 2
        }
        if (-not (Test-Path $SevenZip)) {
            Write-Log "Khong tim thay trinh giai nen 7zr.exe." "ERROR"
            exit 3
        }
    }

    if ($needExtractPf) {
        if (-not $runningProcs) {
            Write-Log "Dang giai nen BlueStacks Engine -> $PfDir ..."
            New-Item -ItemType Directory -Force -Path $PfDir | Out-Null
            $tempPf = Join-Path $InstallDir "_setup_cache\pf_extract"
            if (Test-Path $tempPf) { Remove-Item $tempPf -Recurse -Force }
            New-Item -ItemType Directory -Force -Path $tempPf | Out-Null
            $extPf = Invoke-Native -FilePath $SevenZip -Arguments @("x", $PayloadArchive, "-o$tempPf", "PF\*", "-y")
            if ($extPf.ExitCode -ne 0) {
                Write-Log "Giai nen PF that bai (ma $($extPf.ExitCode)): $($extPf.Output)" "ERROR"
                exit $extPf.ExitCode
            }
            $srcPf = Join-Path $tempPf "PF"
            $roboPf = Invoke-Native -FilePath "robocopy.exe" -Arguments @($srcPf, $PfDir, "/E", "/R:2", "/W:1", "/NFL", "/NDL", "/NJH", "/NJS", "/NP")
            if ($roboPf.ExitCode -ge 8) {
                Write-Log "Copy PF vao $PfDir that bai (robocopy $($roboPf.ExitCode)): $($roboPf.Output)" "ERROR"
                exit $roboPf.ExitCode
            }
            Remove-Item $tempPf -Recurse -Force -ErrorAction SilentlyContinue
            Write-Log "Da cai dat BlueStacks Program Files thanh cong."
        } else {
            Write-Log "Bo qua cap nhat PF vi BlueStacks dang chay." "WARN"
        }
    } else {
        Write-Log "BlueStacks 5.22.166.1003 da co san tai $PfDir."
    }

    if ($needExtractPd) {
        Write-Log "Dang giai nen du lieu Android 11 (Rvc64) -> $LocalBsData ..."
        New-Item -ItemType Directory -Force -Path $LocalBsData | Out-Null
        $tempPd = Join-Path $InstallDir "_setup_cache\pd_extract"
        if (Test-Path $tempPd) { Remove-Item $tempPd -Recurse -Force }
        New-Item -ItemType Directory -Force -Path $tempPd | Out-Null
        $extPd = Invoke-Native -FilePath $SevenZip -Arguments @("x", $PayloadArchive, "-o$tempPd", "PD\*", "-y")
        if ($extPd.ExitCode -ne 0) {
            Write-Log "Giai nen PD that bai (ma $($extPd.ExitCode)): $($extPd.Output)" "ERROR"
            exit $extPd.ExitCode
        }
        $srcPd = Join-Path $tempPd "PD"
        $roboPd = Invoke-Native -FilePath "robocopy.exe" -Arguments @($srcPd, $LocalBsData, "/E", "/R:2", "/W:1", "/NFL", "/NDL", "/NJH", "/NJS", "/NP")
        if ($roboPd.ExitCode -ge 8) {
            Write-Log "Copy PD vao $LocalBsData that bai (robocopy $($roboPd.ExitCode)): $($roboPd.Output)" "ERROR"
            exit $roboPd.ExitCode
        }
        Remove-Item $tempPd -Recurse -Force -ErrorAction SilentlyContinue
        Write-Log "Da giai nen du lieu BlueStacks_nxt thanh cong."
    } else {
        Write-Log "Du lieu Rvc64 da ton tai tai $LocalBsData."
    }

    # 3. Ensure C:\ProgramData\BlueStacks_nxt junction -> $LocalBsData
    $needJunction = $true
    if (Test-Path $PdLink) {
        $item = Get-Item $PdLink -Force
        if ($item.LinkType -eq "Junction" -and ($item.Target -contains $LocalBsData)) {
            $needJunction = $false
            Write-Log "Junction $PdLink -> $LocalBsData da dung."
        } else {
            if ($runningProcs) {
                Write-Log "Khong the thay doi $PdLink khi BlueStacks dang chay." "WARN"
                $needJunction = $false
            } else {
                $backup = "$PdLink.backup-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
                Write-Log "Sao luu thu muc cu $PdLink -> $backup"
                if ($item.LinkType -eq "Junction") {
                    $null = Invoke-Native -FilePath "cmd.exe" -Arguments @("/c", "rmdir", $PdLink)
                } else {
                    Move-Item -Path $PdLink -Destination $backup -Force
                }
            }
        }
    }
    if ($needJunction) {
        $mkRes = Invoke-Native -FilePath "cmd.exe" -Arguments @("/c", "mklink", "/J", $PdLink, $LocalBsData)
        if ($mkRes.ExitCode -ne 0) {
            Write-Log "Khong tao duoc Junction $PdLink -> $LocalBsData : $($mkRes.Output)" "ERROR"
            exit 4
        }
        Write-Log "Da tao Junction $PdLink -> $LocalBsData"
    }

    # 4. Populate fresh machine-unique IDs & enforce required settings in bluestacks.conf (UTF-8 without BOM)
    $confFile = Join-Path $LocalBsData "bluestacks.conf"
    $userGuid = [guid]::NewGuid().ToString()
    if (Test-Path $confFile) {
        $lines = Get-Content $confFile -Encoding UTF8
        $map = [ordered]@{}
        foreach ($line in $lines) {
            if ($line -match '^([^=]+)="(.*)"$') {
                $map[$matches[1]] = $matches[2]
            }
        }
        if ([string]::IsNullOrWhiteSpace($map["bst.guid"])) { $map["bst.guid"] = $userGuid } else { $userGuid = $map["bst.guid"] }
        if ([string]::IsNullOrWhiteSpace($map["bst.machine_id"])) { $map["bst.machine_id"] = $userGuid }
        if ([string]::IsNullOrWhiteSpace($map["bst.version_machine_id"])) { $map["bst.version_machine_id"] = [guid]::NewGuid().ToString() }
        if ([string]::IsNullOrWhiteSpace($map["bst.install_id"])) { $map["bst.install_id"] = [guid]::NewGuid().ToString() }
        if ([string]::IsNullOrWhiteSpace($map["bst.launcher_guid"])) { $map["bst.launcher_guid"] = [guid]::NewGuid().ToString() }
        if ([string]::IsNullOrWhiteSpace($map["bst.install_date"])) { $map["bst.install_date"] = (Get-Date -Format "dd/MM/yyyy") }
        if ([string]::IsNullOrWhiteSpace($map["bst.instance.Rvc64.android_id"])) {
            $map["bst.instance.Rvc64.android_id"] = ([guid]::NewGuid().ToString("N").Substring(0, 16))
        }
        if ([string]::IsNullOrWhiteSpace($map["bst.instance.Rvc64.android_google_ad_id"])) {
            $map["bst.instance.Rvc64.android_google_ad_id"] = [guid]::NewGuid().ToString()
        }

        # Required automation settings
        $map["bst.enable_adb_access"] = "1"
        $map["bst.enable_adb_remote_access"] = "0"
        $map["bst.instance.Rvc64.adb_port"] = "5555"
        $map["bst.instance.Rvc64.status.adb_port"] = "5555"
        $map["bst.dns_server"] = "8.8.8.8"
        $map["bst.locale"] = "en-US"
        $map["bst.create_desktop_shortcuts"] = "0"
        $map["bst.feature.programmatic_ads"] = "0"
        $map["bst.feature.skipNowggLogin"] = "1"
        if ([string]::IsNullOrWhiteSpace($map["bst.next_vm_id"])) { $map["bst.next_vm_id"] = "1" }

        [string[]]$outLines = foreach ($k in $map.Keys) { "$k=""$($map[$k])""" }
        $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllLines($confFile, $outLines, $utf8NoBom)
        Write-Log "Da cap nhat bluestacks.conf (UTF-8 no BOM, ADB=1, port=5555, locale=en-US)."
    }

    # 5. Registry HKLM\SOFTWARE\BlueStacks_nxt & Uninstall entry
    New-Item -Path "HKLM:\SOFTWARE\BlueStacks_nxt" -Force | Out-Null
    New-ItemProperty -Path "HKLM:\SOFTWARE\BlueStacks_nxt" -Name "InstallDir" -Value "$PfDir\" -PropertyType String -Force | Out-Null
    New-ItemProperty -Path "HKLM:\SOFTWARE\BlueStacks_nxt" -Name "UserDefinedDir" -Value $PdLink -PropertyType String -Force | Out-Null
    New-ItemProperty -Path "HKLM:\SOFTWARE\BlueStacks_nxt" -Name "DataDir" -Value "$PdLink\Engine\" -PropertyType String -Force | Out-Null
    New-ItemProperty -Path "HKLM:\SOFTWARE\BlueStacks_nxt" -Name "LogDir" -Value "$PdLink\Logs\" -PropertyType String -Force | Out-Null
    New-ItemProperty -Path "HKLM:\SOFTWARE\BlueStacks_nxt" -Name "Version" -Value "5.22.166.1003" -PropertyType String -Force | Out-Null
    New-ItemProperty -Path "HKLM:\SOFTWARE\BlueStacks_nxt" -Name "USER_GUID" -Value $userGuid -PropertyType String -Force | Out-Null
    New-ItemProperty -Path "HKLM:\SOFTWARE\BlueStacks_nxt" -Name "IsUpgrade" -Value 0 -PropertyType DWord -Force | Out-Null
    Write-Log "Da ghi Registry HKLM:\SOFTWARE\BlueStacks_nxt."

    $bsUninstKey = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\BlueStacks_nxt"
    if (-not (Test-Path $bsUninstKey)) {
        New-Item -Path $bsUninstKey -Force | Out-Null
        New-ItemProperty -Path $bsUninstKey -Name "DisplayName" -Value "BlueStacks" -PropertyType String -Force | Out-Null
        New-ItemProperty -Path $bsUninstKey -Name "DisplayVersion" -Value "5.22.166.1003" -PropertyType String -Force | Out-Null
        New-ItemProperty -Path $bsUninstKey -Name "Publisher" -Value "now.gg, Inc." -PropertyType String -Force | Out-Null
        New-ItemProperty -Path $bsUninstKey -Name "UninstallString" -Value "`"$PfDir\BlueStacksUninstaller.exe`" -tmp" -PropertyType String -Force | Out-Null
    }

    # 6. Firewall rules
    $null = Invoke-Native -FilePath "netsh.exe" -Arguments @("advfirewall", "firewall", "delete", "rule", "name=BlueStacks Service")
    $null = Invoke-Native -FilePath "netsh.exe" -Arguments @("advfirewall", "firewall", "add", "rule", "name=BlueStacks Service", "dir=in", "action=allow", "program=$PfDir\HD-Player.exe", "enable=yes")
    $null = Invoke-Native -FilePath "netsh.exe" -Arguments @("advfirewall", "firewall", "delete", "rule", "name=BlueStacksAppplayerWeb")
    $null = Invoke-Native -FilePath "netsh.exe" -Arguments @("advfirewall", "firewall", "add", "rule", "name=BlueStacksAppplayerWeb", "dir=in", "action=allow", "program=$PfDir\BlueStacksAppplayerWeb.exe", "enable=yes")
    Write-Log "Da cap nhat Windows Firewall cho BlueStacks."

    # 7. Hyper-V check + BlueStacksDrv_nxt kernel driver (Win32 path without \??\)
    $cs = Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue
    if ($cs -and $cs.HypervisorPresent) {
        Write-Log "Luu y: May dang bat Hyper-V/Hypervisor. Neu BlueStacks bao loi, hay tat Memory Integrity hoac chay HD-EnableHyperV.exe." "WARN"
    }

    $drvSys = Join-Path $PfDir "BstkDrv_nxt.sys"
    if (Test-Path $drvSys) {
        $qDrv = Invoke-Native -FilePath "sc.exe" -Arguments @("query", "BlueStacksDrv_nxt")
        if ($qDrv.ExitCode -ne 0) {
            $cDrv = Invoke-Native -FilePath "sc.exe" -Arguments @("create", "BlueStacksDrv_nxt", "type=", "kernel", "start=", "auto", "error=", "normal", "binPath=", $drvSys, "DisplayName=", "BlueStacks Hypervisor_nxt")
            Write-Log "Da tao service driver BlueStacksDrv_nxt (rc=$($cDrv.ExitCode))."
        }
        $null = Invoke-Native -FilePath "sc.exe" -Arguments @("sdset", "BlueStacksDrv_nxt", "D:(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;IU)(A;;CCLCSWLOCRRC;;;SU)(A;;CCLCSWRPWPDTLOCRRC;;;SY)(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)")
        $startDrv = Invoke-Native -FilePath "sc.exe" -Arguments @("start", "BlueStacksDrv_nxt")
        if ($startDrv.ExitCode -eq 0 -or $startDrv.Output -match "1056|already running") {
            Write-Log "Driver BlueStacksDrv_nxt dang hoat dong."
        } else {
            Write-Log "Khong khoi dong duoc BlueStacksDrv_nxt (co the may dang bat Hyper-V): $($startDrv.Output.Trim())" "WARN"
        }
    }

    # 8. Grant standard Users (S-1-5-32-545) Modify permissions on install/data paths
    $null = Invoke-Native -FilePath "icacls.exe" -Arguments @($InstallDir, "/grant", "*S-1-5-32-545:(M)", "/Q")
    foreach ($permRel in @("BlueStacks_nxt", "data", "logs", "backups")) {
        $permPath = Join-Path $InstallDir $permRel
        if (Test-Path $permPath) {
            $null = Invoke-Native -FilePath "icacls.exe" -Arguments @($permPath, "/grant", "*S-1-5-32-545:(OI)(CI)M", "/T", "/C", "/Q")
        }
    }
    foreach ($rootTxt in @("tk.txt", "tempmail_created.txt", "ref.txt", "ket_qua.txt")) {
        $txtPath = Join-Path $InstallDir $rootTxt
        if (Test-Path $txtPath) {
            $null = Invoke-Native -FilePath "icacls.exe" -Arguments @($txtPath, "/grant", "*S-1-5-32-545:(M)", "/Q")
        }
    }
    Write-Log "Da cap quyen ghi Users (S-1-5-32-545) cho thu muc du lieu va BlueStacks_nxt."

    # 9. Register COM components (before BstkVMMgr VM/disk operations)
    $comReg = Join-Path $PfDir "HD-ComRegistrar.exe"
    if ((Test-Path $comReg) -and (-not $runningProcs)) {
        $null = Invoke-Native -FilePath $comReg -Arguments @("-unreg")
        $regRes = Invoke-Native -FilePath $comReg -Arguments @("-reg")
        Write-Log "Da dang ky BlueStacks COM components (rc=$($regRes.ExitCode))."
        Start-Sleep -Seconds 2
    }

    # 10. Initialize clean Rvc64 Data.vhdx + UUIDs and register Rvc64 VM (with retry)
    $rvcDir = Join-Path $LocalBsData "Engine\Rvc64"
    $dataVhdx = Join-Path $rvcDir "Data.vhdx"
    $dataOrig = Join-Path $rvcDir "Data_orig.vhdx"
    $bstkPath = Join-Path $rvcDir "Rvc64.bstk"
    $vmMgr = Join-Path $PfDir "BstkVMMgr.exe"

    if ((-not (Test-Path $dataVhdx) -or $ForceReinstall) -and (Test-Path $dataOrig)) {
        Write-Log "Khoi tao o dia sach Data.vhdx tu Data_orig.vhdx ..."
        Copy-Item -Path $dataOrig -Destination $dataVhdx -Force
        if ((Test-Path $bstkPath) -and (Test-Path $vmMgr)) {
            [xml]$bstkXml = Get-Content $bstkPath -Encoding UTF8
            $dataDisk = $bstkXml.VirtualBox.Machine.MediaRegistry.HardDisks.HardDisk | Where-Object { $_.location -eq "Data.vhdx" } | Select-Object -First 1
            if ($dataDisk -and $dataDisk.uuid) {
                $diskUuid = $dataDisk.uuid.Trim('{', '}')
                for ($attempt = 1; $attempt -le 3; $attempt++) {
                    $setRes = Invoke-Native -FilePath $vmMgr -Arguments @("internalcommands", "sethduuid", (Join-Path $PdLink "Engine\Rvc64\Data.vhdx"), $diskUuid)
                    if ($setRes.ExitCode -eq 0) {
                        Write-Log "Da dong bo UUID Data.vhdx = $diskUuid"
                        break
                    }
                    Write-Log "Thu dong bo UUID Data.vhdx lan $attempt chua thanh cong (rc=$($setRes.ExitCode)): $($setRes.Output.Trim())" "WARN"
                    Start-Sleep -Seconds 2
                }
            }
            $null = Invoke-Native -FilePath $vmMgr -Arguments @("internalcommands", "sethduuid", (Join-Path $PdLink "Engine\Rvc64\Data_orig.vhdx"))
        }
    }

    if (Test-Path $vmMgr) {
        for ($attempt = 1; $attempt -le 3; $attempt++) {
            $vmsRes = Invoke-Native -FilePath $vmMgr -Arguments @("list", "vms")
            if ($vmsRes.Output -match '"Rvc64"') {
                Write-Log "VM Rvc64 da duoc dang ky san."
                break
            }
            $regVm = Invoke-Native -FilePath $vmMgr -Arguments @("registervm", (Join-Path $PdLink "Engine\Rvc64\Rvc64.bstk"))
            if ($regVm.ExitCode -eq 0) {
                Write-Log "Da dang ky VM Rvc64 voi BstkVMMgr."
                break
            }
            Write-Log "Thu dang ky VM Rvc64 lan $attempt chua thanh cong (rc=$($regVm.ExitCode)): $($regVm.Output.Trim())" "WARN"
            Start-Sleep -Seconds 2
        }
    }

    # 11. Verify before deleting temporary archive
    $verifyOk = Invoke-Verify
    if ($verifyOk -and (Test-Path $PayloadArchive)) {
        Remove-Item $PayloadArchive -Force -ErrorAction SilentlyContinue
        Write-Log "Da don dep goi tam $PayloadArchive."
    } elseif (-not $verifyOk) {
        Write-Log "Giu lai $PayloadArchive vi kiem tra sau cai dat chua dat." "WARN"
    }

    Write-Log "=== Hoan tat cau hinh BlueStacks (Verify=$verifyOk) ==="
    if (-not $verifyOk) { exit 1 }
    exit 0
} catch {
    Write-Log "LOI NGHIEM TRONG trong configure_bluestacks.ps1: $($_.Exception.Message)" "ERROR"
    exit 1
}
