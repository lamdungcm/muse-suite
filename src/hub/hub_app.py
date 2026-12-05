"""Muse Suite Control Hub — desktop launcher & environment health monitor."""

from __future__ import annotations

import argparse
import ctypes
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox
import urllib.error
import urllib.request
import webbrowser
import zipfile


def find_suite_root() -> Path:
    env_root = os.environ.get("MUSE_SUITE_ROOT", "").strip()
    if env_root:
        return Path(env_root).resolve()
    if getattr(sys, "frozen", False):
        cur = Path(sys.executable).resolve().parent
        for candidate in (cur, *cur.parents):
            if (candidate / "suite_config.json").is_file() or (candidate / "apps").is_dir():
                return candidate
        return cur
    return Path(__file__).resolve().parents[2]


SUITE_ROOT = find_suite_root()
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
DEFAULT_UPDATE_REPO = "lamdungcm/muse-suite"


def _enable_dpi_awareness():
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


def _is_port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def log_hub(message: str, level: str = "INFO", *, suite_root: Path | None = None):
    root = Path(suite_root) if suite_root else SUITE_ROOT
    try:
        log_dir = root / "logs" / "apps"
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with (log_dir / "hub.log").open("a", encoding="utf-8") as fh:
            fh.write(f"[{stamp}] [{level.upper()}] {message}\n")
    except OSError:
        pass


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _prune_backups(backups_root: Path, max_keep: int = 30):
    if max_keep <= 0 or not backups_root.is_dir():
        return
    dirs = [p for p in backups_root.iterdir() if p.is_dir()]
    if len(dirs) <= max_keep:
        return
    dirs.sort(key=lambda p: p.name, reverse=True)
    for old_dir in dirs[max_keep:]:
        try:
            shutil.rmtree(old_dir, ignore_errors=True)
        except OSError:
            pass


def create_hub_backup(
    reason: str = "manual_hub",
    *,
    suite_root: Path | None = None,
    max_keep: int = 30,
) -> dict:
    root = Path(suite_root) if suite_root else SUITE_ROOT
    backups_root = root / "backups"
    backups_root.mkdir(parents=True, exist_ok=True)

    safe_reason = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(reason or "manual_hub")).strip("_") or "manual_hub"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:18]
    snap_dir = backups_root / f"{stamp}_{safe_reason}"
    snap_dir.mkdir(parents=True, exist_ok=True)

    sources: list[tuple[str, Path]] = []
    for name in ("tk.txt", "tempmail_created.txt", "ref.txt", "ket_qua.txt", "suite_config.json"):
        sources.append((f"root/{name}", root / name))

    work_dir = root / "data" / "muse-studio" / "work"
    if work_dir.is_dir():
        for item in sorted(work_dir.glob("*.json")):
            if item.is_file():
                sources.append((f"work/{item.name}", item))

    for name in ("muse.sqlite3", "secret.key"):
        sources.append((f"muse-http/{name}", root / "data" / "muse-http" / name))

    bs = _read_bluestacks_registry()
    bs_dirs: list[Path] = []
    if bs.get("data_dir"):
        bs_dirs.append(Path(bs["data_dir"]))
    bs_dirs.append(root / "BlueStacks_nxt")
    seen_bs: set[str] = set()
    for bs_dir in bs_dirs:
        norm = str(bs_dir).casefold()
        if norm in seen_bs or not bs_dir.is_dir():
            continue
        seen_bs.add(norm)
        for sub_rel in (
            "bluestacks.conf",
            "Engine/UserData/MimMetaData.json",
            "Engine/Manager/BstkGlobal.xml",
        ):
            src = bs_dir / sub_rel
            if src.is_file():
                sources.append((f"bluestacks/{Path(sub_rel).name}", src))
        break

    entries = []
    seen_rels: set[str] = set()
    for rel, src in sources:
        if rel in seen_rels or not src.is_file():
            continue
        seen_rels.add(rel)
        dest = snap_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        entries.append({
            "rel": rel,
            "src": str(src),
            "size": dest.stat().st_size,
            "sha256": _sha256_file(dest),
        })

    manifest = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "reason": reason,
        "suite_root": str(root),
        "files_count": len(entries),
        "files": entries,
    }
    (snap_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    _prune_backups(backups_root, max_keep=max_keep)
    log_hub(f"Created backup {snap_dir.name} ({len(entries)} files)", suite_root=root)
    return {
        "backup_dir": str(snap_dir),
        "reason": reason,
        "files_count": len(entries),
        "files": entries,
    }


_FORBIDDEN_DIAG_NAMES = {"tk.txt", "secret.key"}


def export_diagnostic_zip(*, suite_root: Path | None = None, max_errors: int = 250) -> dict:
    root = Path(suite_root) if suite_root else SUITE_ROOT
    logs_root = root / "logs"
    logs_root.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    zip_path = logs_root / f"MuseSuite-Diag-{ts}.zip"

    files_written = 0
    seen_arc: set[str] = set()

    def _add_file(zf: zipfile.ZipFile, src: Path, arc_name: str):
        nonlocal files_written
        low = src.name.casefold()
        if low in _FORBIDDEN_DIAG_NAMES or low.endswith(".key") or arc_name in seen_arc:
            return
        if not src.is_file():
            return
        seen_arc.add(arc_name)
        zf.write(src, arcname=arc_name)
        files_written += 1

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for category in ("sessions", "tabs", "apps"):
            cat_dir = logs_root / category
            if cat_dir.is_dir():
                for item in sorted(cat_dir.iterdir()):
                    if item.is_file() and item.suffix.casefold() != ".zip":
                        _add_file(zf, item, f"logs/{category}/{item.name}")

        err_candidates = [
            root / "data" / "muse-studio" / "work" / "errors",
            root / "work" / "errors",
        ]
        err_files: list[Path] = []
        for err_dir in err_candidates:
            if err_dir.is_dir():
                err_files.extend([p for p in err_dir.iterdir() if p.is_file()])
        err_files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for item in err_files[:max_errors]:
            _add_file(zf, item, f"errors/{item.name}")

        for rel_src, arc in (
            (root / "data" / "install_bluestacks.log", "data/install_bluestacks.log"),
            (root / "ket_qua.txt", "root/ket_qua.txt"),
            (root / "suite_config.json", "root/suite_config.json"),
        ):
            _add_file(zf, rel_src, arc)

        health_json = json.dumps(collect_health(root), indent=2, ensure_ascii=False)
        zf.writestr("environment_health.json", health_json.encode("utf-8"))
        files_written += 1

    log_hub(f"Exported diagnostic zip {zip_path.name} ({files_written} entries)", suite_root=root)
    return {
        "zip_path": str(zip_path),
        "files_count": files_written,
        "size": zip_path.stat().st_size,
    }


def load_suite_config() -> dict:
    cfg_path = SUITE_ROOT / "suite_config.json"
    if cfg_path.is_file():
        try:
            return json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            pass
    return {
        "name": "Muse Suite",
        "version": "1.0.1",
        "update_repo": DEFAULT_UPDATE_REPO,
        "ports": {"muse_studio": 8770, "inbox_viewer": 8765, "muse_http": 8787},
    }


def parse_semver(version: str) -> tuple[int, ...]:
    nums = [int(part) for part in re.findall(r"\d+", str(version or ""))]
    return tuple(nums) if nums else (0,)


def _http_get_bytes(url: str, timeout: float = 12.0) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "MuseSuite-Updater/1.0",
            "Accept": "application/vnd.github+json, application/octet-stream, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _http_get_json(url: str, timeout: float = 10.0) -> dict:
    raw = _http_get_bytes(url, timeout=timeout)
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("Phản hồi cập nhật không đúng định dạng JSON.")
    return data


def check_for_update(
    current_version: str,
    repo: str = DEFAULT_UPDATE_REPO,
    timeout: float = 10.0,
) -> dict:
    """Query GitHub Releases latest endpoint and determine whether an update is available."""
    clean_repo = (repo or DEFAULT_UPDATE_REPO).strip()
    cur_ver = str(current_version or "0.0.0").strip().lstrip("vV")
    release_api = f"https://api.github.com/repos/{clean_repo}/releases/latest"
    rel = _http_get_json(release_api, timeout=timeout)

    tag = str(rel.get("tag_name") or "").strip()
    latest_ver = tag.lstrip("vV")
    assets = rel.get("assets") or []
    manifest_asset = next(
        (a for a in assets if str(a.get("name") or "").lower() == "manifest.json"),
        None,
    )

    download_url = ""
    sha256_expected = ""
    size_bytes = 0
    notes = str(rel.get("body") or "").strip()

    if manifest_asset and manifest_asset.get("browser_download_url"):
        try:
            manifest = _http_get_json(manifest_asset["browser_download_url"], timeout=timeout)
            latest_ver = str(manifest.get("version") or latest_ver).strip().lstrip("vV")
            download_url = str(manifest.get("download_url") or "").strip()
            sha256_expected = str(manifest.get("sha256") or "").strip().lower()
            size_bytes = int(manifest.get("size") or 0)
            if manifest.get("notes"):
                notes = str(manifest["notes"]).strip()
        except (OSError, ValueError, urllib.error.URLError):
            pass

    if not download_url:
        zip_asset = next(
            (
                a
                for a in assets
                if str(a.get("name") or "").lower().startswith("musesuite-update")
                and str(a.get("name") or "").lower().endswith(".zip")
            ),
            None,
        )
        if zip_asset:
            download_url = str(zip_asset.get("browser_download_url") or "").strip()
            size_bytes = int(zip_asset.get("size") or 0)
            sha_asset = next(
                (a for a in assets if str(a.get("name") or "").lower().endswith(".sha256")),
                None,
            )
            if sha_asset and sha_asset.get("browser_download_url") and not sha256_expected:
                try:
                    sha_text = _http_get_bytes(sha_asset["browser_download_url"], timeout=timeout).decode(
                        "utf-8", errors="replace"
                    )
                    tok = sha_text.strip().split()
                    if tok and re.fullmatch(r"[0-9a-fA-F]{64}", tok[0]):
                        sha256_expected = tok[0].lower()
                except (OSError, urllib.error.URLError):
                    pass

    available = bool(download_url) and (parse_semver(latest_ver) > parse_semver(cur_ver))
    return {
        "available": available,
        "repo": clean_repo,
        "current_version": cur_ver,
        "latest_version": latest_ver or cur_ver,
        "download_url": download_url,
        "sha256": sha256_expected,
        "size": size_bytes,
        "notes": notes,
        "release_url": str(rel.get("html_url") or ""),
    }


def _validate_update_zip(zip_path: Path):
    with zipfile.ZipFile(zip_path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise ValueError(f"Gói cập nhật bị lỗi tại file: {bad}")
        names = set()
        for info in zf.infolist():
            norm = info.filename.replace("\\", "/")
            if norm.startswith("/") or ".." in Path(norm).parts:
                raise ValueError(f"Đường dẫn trong gói cập nhật không an toàn: {info.filename}")
            names.add(norm)
        for required in ("MuseSuite.exe", "apps/muse-studio/MuseStudio.exe"):
            if required not in names:
                raise ValueError(f"Gói cập nhật thiếu thành phần bắt buộc: {required}")


def download_and_stage_update(
    update_info: dict,
    *,
    suite_root: Path | None = None,
    progress_cb=None,
) -> Path:
    """Download, verify SHA256 & zip integrity, and stage an offline PowerShell updater script."""
    root = Path(suite_root) if suite_root else SUITE_ROOT
    url = str(update_info.get("download_url") or "").strip()
    if not url:
        raise ValueError("Không tìm thấy đường dẫn tải gói cập nhật.")

    cache_dir = root / "_update_cache"
    if cache_dir.exists():
        shutil.rmtree(cache_dir, ignore_errors=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    zip_path = cache_dir / "update.zip"

    req = urllib.request.Request(url, headers={"User-Agent": "MuseSuite-Updater/1.0"})
    downloaded = 0
    total_hint = int(update_info.get("size") or 0)
    with urllib.request.urlopen(req, timeout=180) as resp:
        hdr_len = int(resp.headers.get("Content-Length") or "0")
        total = hdr_len or total_hint
        with zip_path.open("wb") as fh:
            while True:
                chunk = resp.read(131072)
                if not chunk:
                    break
                fh.write(chunk)
                downloaded += len(chunk)
                if progress_cb is not None:
                    progress_cb(downloaded, total)

    expected_sha = str(update_info.get("sha256") or "").strip().lower()
    if expected_sha:
        actual_sha = _sha256_file(zip_path).lower()
        if actual_sha != expected_sha:
            raise ValueError(f"SHA256 gói cập nhật không khớp ({actual_sha} != {expected_sha}).")

    _validate_update_zip(zip_path)

    new_version = str(update_info.get("latest_version") or "").strip().lstrip("vV")
    repo = str(update_info.get("repo") or DEFAULT_UPDATE_REPO).strip()
    apply_script = cache_dir / "apply_update.ps1"
    ps_body = f'''param(
    [string]$InstallDir = "{str(root)}",
    [string]$ZipPath = "{str(zip_path)}",
    [string]$NewVersion = "{new_version}",
    [string]$UpdateRepo = "{repo}"
)
$ErrorActionPreference = "Stop"
$InstallDir = [System.IO.Path]::GetFullPath($InstallDir.TrimEnd('\\', '/'))
$CacheDir = Split-Path -Parent $ZipPath
$ExtractDir = Join-Path $CacheDir "extracted"
$NormPrefix = ($InstallDir + "\\").ToLowerInvariant()

# Wait up to 15s for MuseSuite processes inside InstallDir to exit cleanly, then force stop leftovers
for ($i = 0; $i -lt 30; $i++) {{
    $alive = Get-Process -Name "MuseSuite","MuseStudio","MuseTool","InboxViewer","MuseRegisterHTTP","mihomo" -ErrorAction SilentlyContinue | Where-Object {{
        $_.Path -and $_.Path.ToLowerInvariant().StartsWith($NormPrefix)
    }}
    if (-not $alive) {{ break }}
    if ($i -eq 12) {{
        $alive | Stop-Process -Force -ErrorAction SilentlyContinue
    }}
    Start-Sleep -Milliseconds 500
}}

if (Test-Path $ExtractDir) {{ Remove-Item $ExtractDir -Recurse -Force }}
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::ExtractToDirectory($ZipPath, $ExtractDir)

# Copy updated binaries/scripts only (never overwrite user data/tk.txt/ref.txt/ket_qua.txt/BlueStacks_nxt/apk)
foreach ($relFile in @("MuseSuite.exe", "muse_suite.ico", "README_HUONG_DAN.txt")) {{
    $src = Join-Path $ExtractDir $relFile
    if (Test-Path $src) {{
        Copy-Item -LiteralPath $src -Destination (Join-Path $InstallDir $relFile) -Force
    }}
}}
foreach ($relDir in @("apps", "scripts")) {{
    $srcDir = Join-Path $ExtractDir $relDir
    if (Test-Path $srcDir) {{
        $dstDir = Join-Path $InstallDir $relDir
        New-Item -ItemType Directory -Force -Path $dstDir | Out-Null
        & robocopy.exe $srcDir $dstDir /E /R:3 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
        if ($LASTEXITCODE -ge 8) {{
            throw "Failed syncing $relDir (robocopy $LASTEXITCODE)"
        }}
    }}
}}

# Merge version + update_repo into existing suite_config.json without losing custom settings
$cfgPath = Join-Path $InstallDir "suite_config.json"
$srcCfgPath = Join-Path $ExtractDir "suite_config.json"
$cfgObj = $null
if (Test-Path $cfgPath) {{
    try {{ $cfgObj = Get-Content $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json }} catch {{ $cfgObj = $null }}
}}
if ($null -eq $cfgObj -and (Test-Path $srcCfgPath)) {{
    try {{ $cfgObj = Get-Content $srcCfgPath -Raw -Encoding UTF8 | ConvertFrom-Json }} catch {{ $cfgObj = $null }}
}}
if ($null -ne $cfgObj) {{
    if ($NewVersion) {{ $cfgObj | Add-Member -NotePropertyName "version" -NotePropertyValue $NewVersion -Force }}
    if ($UpdateRepo) {{ $cfgObj | Add-Member -NotePropertyName "update_repo" -NotePropertyValue $UpdateRepo -Force }}
    $jsonOut = $cfgObj | ConvertTo-Json -Depth 6
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($cfgPath, $jsonOut, $utf8NoBom)
}}

Remove-Item $CacheDir -Recurse -Force -ErrorAction SilentlyContinue
$hubExe = Join-Path $InstallDir "MuseSuite.exe"
if (Test-Path $hubExe) {{
    Start-Process -FilePath $hubExe -WorkingDirectory $InstallDir
}}
'''
    apply_script.write_text(ps_body, encoding="utf-8")
    return apply_script


def _read_bluestacks_registry() -> dict:
    info = {"installed": False, "version": "", "install_dir": "", "data_dir": ""}
    if os.name != "nt":
        return info
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\BlueStacks_nxt",
            0,
            winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
        ) as key:
            info["version"] = str(winreg.QueryValueEx(key, "Version")[0])
            info["install_dir"] = str(winreg.QueryValueEx(key, "InstallDir")[0])
            info["data_dir"] = str(winreg.QueryValueEx(key, "UserDefinedDir")[0])
            info["installed"] = True
    except OSError:
        pass
    return info


def _check_driver_status() -> tuple[bool, str]:
    if os.name != "nt":
        return False, "Not Windows"
    try:
        res = subprocess.run(
            ["sc.exe", "query", "BlueStacksDrv_nxt"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=NO_WINDOW,
        )
        out = res.stdout or ""
        if res.returncode != 0:
            return False, "Chưa cài driver"
        if "RUNNING" in out:
            return True, "Đang chạy (RUNNING)"
        if "STOPPED" in out:
            return True, "Đã cài (STOPPED)"
        return True, "Đã cài"
    except (OSError, subprocess.SubprocessError):
        return False, "Không kiểm tra được"


def collect_health(suite_root: Path = SUITE_ROOT) -> dict:
    bs = _read_bluestacks_registry()
    install_dir = Path(bs["install_dir"]) if bs["install_dir"] else Path(r"C:\Program Files\BlueStacks_nxt")
    data_dir = Path(bs["data_dir"]) if bs["data_dir"] else (suite_root / "BlueStacks_nxt")
    player_ok = (install_dir / "HD-Player.exe").is_file()
    conf_path = data_dir / "bluestacks.conf"
    rvc_ok = (data_dir / "Engine" / "Rvc64" / "Rvc64.bstk").is_file() and (
        data_dir / "Engine" / "Rvc64" / "Root.vhd"
    ).is_file()
    adb_ok = False
    if conf_path.is_file():
        try:
            text = conf_path.read_text(encoding="utf-8-sig", errors="replace")
            adb_ok = bool(re.search(r'^bst\.enable_adb_access="1"', text, re.MULTILINE))
        except OSError:
            pass

    drv_ok, drv_text = _check_driver_status()

    apk_dir = suite_root / "apk"
    apks = [p.name for p in apk_dir.iterdir()] if apk_dir.is_dir() else []
    muse_apk_ok = any("muse" in n.lower() and n.lower().endswith(".apk") for n in apks)
    urban_apk_ok = any("urban" in n.lower() and n.lower().endswith((".apk", ".xapk")) for n in apks)
    mihomo_ok = (suite_root / "data" / "muse-http" / "bin" / "mihomo.exe").is_file()

    apps = {
        "muse_studio": (suite_root / "apps" / "muse-studio" / "MuseStudio.exe").is_file(),
        "inbox_viewer": (suite_root / "apps" / "inbox-viewer" / "InboxViewer.exe").is_file(),
        "muse_http": (suite_root / "apps" / "muse-http" / "MuseRegisterHTTP.exe").is_file(),
    }

    return {
        "suite_root": str(suite_root),
        "bluestacks": {
            "registry_ok": bs["installed"],
            "version": bs["version"],
            "player_ok": player_ok,
            "data_dir": str(data_dir),
            "rvc64_ok": rvc_ok,
            "adb_enabled": adb_ok,
            "driver_ok": drv_ok,
            "driver_status": drv_text,
        },
        "assets": {
            "muse_apk_ok": muse_apk_ok,
            "urban_apk_ok": urban_apk_ok,
            "mihomo_ok": mihomo_ok,
        },
        "apps": apps,
    }


def _bind_hover(btn: tk.Button, normal_bg: str, hover_bg: str):
    btn._base_bg = normal_bg  # type: ignore[attr-defined]
    btn._hover_bg = hover_bg  # type: ignore[attr-defined]
    btn.bind("<Enter>", lambda _e, b=btn: b.config(bg=b._hover_bg))  # type: ignore[attr-defined]
    btn.bind("<Leave>", lambda _e, b=btn: b.config(bg=b._base_bg))  # type: ignore[attr-defined]


class MuseSuiteHubApp:
    BG = "#F1F5F9"
    CARD = "#FFFFFF"
    SUBTLE = "#F8FAFC"
    BORDER = "#E2E8F0"
    BORDER_STRONG = "#CBD5E1"
    FG = "#0F172A"
    MUTED = "#64748B"

    ACCENT = "#0066FF"
    ACCENT_HOVER = "#0052CC"
    ACCENT_SOFT = "#EFF6FF"

    GREEN = "#059669"
    GREEN_BG = "#ECFDF5"
    AMBER = "#D97706"
    AMBER_BG = "#FFFBEB"
    AMBER_HOVER = "#FEF3C7"
    RED = "#DC2626"
    RED_BG = "#FEF2F2"
    RED_HOVER = "#B91C1C"

    SLATE_BTN = "#E2E8F0"
    SLATE_BTN_HOVER = "#CBD5E1"

    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = load_suite_config()
        version = self.cfg.get("version", "1.0.0")
        self.root.title(f"Muse Suite v{version} — Trung tâm điều khiển")
        self.root.configure(bg=self.BG)
        self._center_window(920, 720)
        self.root.minsize(820, 650)

        ico = SUITE_ROOT / "muse_suite.ico"
        if ico.is_file():
            try:
                self.root.iconbitmap(str(ico))
            except tk.TclError:
                pass

        ports = self.cfg.get("ports", {})
        self.services = [
            {
                "id": "muse_studio",
                "title": "Muse Tool (BlueStacks Auto)",
                "desc": "Tự động tạo nick Muse trên BlueStacks + Urban VPN + Đọc OTP + Đổi MK",
                "exe": SUITE_ROOT / "apps" / "muse-studio" / "MuseStudio.exe",
                "port": int(ports.get("muse_studio", 8770)),
                "args": ["--no-browser"],
                "proc": None,
                "starting": False,
                "open_token": 0,
            },
            {
                "id": "inbox_viewer",
                "title": "Outlook Inbox Viewer",
                "desc": "Đọc hộp thư Hotmail/Outlook qua OAuth2 IMAP & trích xuất mã OTP từ tk.txt",
                "exe": SUITE_ROOT / "apps" / "inbox-viewer" / "InboxViewer.exe",
                "port": int(ports.get("inbox_viewer", 8765)),
                "args": ["--no-browser"],
                "proc": None,
                "starting": False,
                "open_token": 0,
            },
            {
                "id": "muse_http",
                "title": "Muse Registration Studio (HTTP)",
                "desc": "Đăng ký Muse thuần HTTP + Proxy chain Mihomo + vân tay Chrome 152",
                "exe": SUITE_ROOT / "apps" / "muse-http" / "MuseRegisterHTTP.exe",
                "port": int(ports.get("muse_http", 8787)),
                "args": ["--no-browser"],
                "proc": None,
                "starting": False,
                "open_token": 0,
            },
        ]
        self.service_widgets = {}
        self.health_labels = {}
        self.config_bs_btn: tk.Button | None = None
        self.check_update_btn: tk.Button | None = None
        self.update_banner: tk.Frame | None = None
        self.update_banner_label: tk.Label | None = None
        self.update_now_btn: tk.Button | None = None
        self._pending_update: dict | None = None
        self._updating_now = False

        self._build_ui()
        self.refresh_health()
        self._poll_loop()
        self.root.after(1500, self._start_background_update_check)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def _center_window(self, width: int, height: int):
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        w = min(width, max(640, sw - 60))
        h = min(height, max(540, sh - 80))
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2)
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _build_ui(self):
        # Top Header Bar
        header_wrap = tk.Frame(self.root, bg=self.CARD)
        header_wrap.pack(fill="x")
        header = tk.Frame(header_wrap, bg=self.CARD)
        header.pack(fill="x", padx=22, pady=12)

        brand = tk.Frame(header, bg=self.CARD)
        brand.pack(side="left")

        logo = tk.Label(
            brand,
            text="M",
            font=("Segoe UI", 14, "bold"),
            fg="#FFFFFF",
            bg=self.ACCENT,
            width=3,
            height=1,
            pady=4,
        )
        logo.pack(side="left", padx=(0, 12))

        title_col = tk.Frame(brand, bg=self.CARD)
        title_col.pack(side="left")
        tk.Label(
            title_col,
            text=f"Muse Suite v{self.cfg.get('version', '1.0.0')}",
            font=("Segoe UI", 15, "bold"),
            fg=self.FG,
            bg=self.CARD,
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            title_col,
            text=f"Thư mục: {SUITE_ROOT}",
            font=("Segoe UI", 9),
            fg=self.MUTED,
            bg=self.CARD,
            anchor="w",
        ).pack(anchor="w")

        header_actions = tk.Frame(header, bg=self.CARD)
        header_actions.pack(side="right")

        self.check_update_btn = tk.Button(
            header_actions,
            text="Cập nhật",
            command=self.check_update_manual,
            bg=self.ACCENT_SOFT,
            fg=self.ACCENT,
            activebackground=self.SLATE_BTN,
            activeforeground=self.ACCENT,
            font=("Segoe UI", 9, "bold"),
            highlightbackground=self.ACCENT,
            highlightthickness=1,
            relief="flat",
            padx=12,
            pady=6,
            cursor="hand2",
        )
        self.check_update_btn.pack(side="left", padx=(0, 8))
        _bind_hover(self.check_update_btn, self.ACCENT_SOFT, self.SLATE_BTN)

        open_dir_btn = tk.Button(
            header_actions,
            text="Mở thư mục",
            command=self.open_data_dir,
            bg=self.SUBTLE,
            fg=self.FG,
            activebackground=self.SLATE_BTN,
            activeforeground=self.FG,
            font=("Segoe UI", 9, "bold"),
            highlightbackground=self.BORDER,
            highlightthickness=1,
            relief="flat",
            padx=12,
            pady=6,
            cursor="hand2",
        )
        open_dir_btn.pack(side="left")
        _bind_hover(open_dir_btn, self.SUBTLE, self.SLATE_BTN)

        tk.Frame(header_wrap, bg=self.BORDER, height=1).pack(fill="x")

        body = tk.Frame(self.root, bg=self.BG)
        body.pack(fill="both", expand=True, padx=22, pady=14)

        # Collapsible Online Update Banner
        self.update_banner = tk.Frame(
            body,
            bg=self.ACCENT_SOFT,
            highlightbackground=self.ACCENT,
            highlightthickness=1,
        )
        self.update_banner_label = tk.Label(
            self.update_banner,
            text="",
            font=("Segoe UI", 9, "bold"),
            fg=self.FG,
            bg=self.ACCENT_SOFT,
            anchor="w",
        )
        self.update_banner_label.pack(side="left", fill="x", expand=True, padx=14, pady=9)
        self.update_now_btn = tk.Button(
            self.update_banner,
            text="Cập nhật ngay",
            command=self._on_click_update_now,
            bg=self.ACCENT,
            fg="#FFFFFF",
            activebackground=self.ACCENT_HOVER,
            activeforeground="#FFFFFF",
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            padx=12,
            pady=5,
            cursor="hand2",
        )
        self.update_now_btn.pack(side="right", padx=12, pady=7)
        _bind_hover(self.update_now_btn, self.ACCENT, self.ACCENT_HOVER)

        # Environment Health Card
        self.health_card = tk.Frame(
            body,
            bg=self.CARD,
            highlightbackground=self.BORDER,
            highlightthickness=1,
        )
        health_card = self.health_card
        health_card.pack(fill="x", pady=(0, 12))

        h_top = tk.Frame(health_card, bg=self.CARD)
        h_top.pack(fill="x", padx=16, pady=(12, 8))
        tk.Label(
            h_top,
            text="Trạng thái Môi trường & BlueStacks 5.22.166.1003",
            font=("Segoe UI", 11, "bold"),
            fg=self.FG,
            bg=self.CARD,
        ).pack(side="left")

        h_actions = tk.Frame(h_top, bg=self.CARD)
        h_actions.pack(side="right")

        self.config_bs_btn = tk.Button(
            h_actions,
            text="Cấu hình BlueStacks",
            command=self.run_configure_bluestacks,
            bg=self.SUBTLE,
            fg=self.FG,
            activebackground=self.SLATE_BTN,
            activeforeground=self.FG,
            font=("Segoe UI", 9, "bold"),
            highlightbackground=self.BORDER,
            highlightthickness=1,
            relief="flat",
            padx=11,
            pady=4,
            cursor="hand2",
        )
        self.config_bs_btn.pack(side="left", padx=(0, 8))
        _bind_hover(self.config_bs_btn, self.SUBTLE, self.SLATE_BTN)

        recheck_btn = tk.Button(
            h_actions,
            text="Kiểm tra lại",
            command=self.refresh_health,
            bg=self.SUBTLE,
            fg=self.FG,
            activebackground=self.SLATE_BTN,
            activeforeground=self.FG,
            font=("Segoe UI", 9),
            highlightbackground=self.BORDER,
            highlightthickness=1,
            relief="flat",
            padx=11,
            pady=4,
            cursor="hand2",
        )
        recheck_btn.pack(side="left")
        _bind_hover(recheck_btn, self.SUBTLE, self.SLATE_BTN)

        tk.Frame(health_card, bg=self.BORDER, height=1).pack(fill="x", padx=16)

        grid = tk.Frame(health_card, bg=self.CARD)
        grid.pack(fill="x", padx=16, pady=12)
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)
        checks = [
            ("bluestacks", "BlueStacks 5"),
            ("rvc64", "Android 11 (Rvc64)"),
            ("driver", "Driver Hypervisor"),
            ("adb", "Cấu hình ADB"),
            ("apks", "Muse & Urban APK"),
            ("mihomo", "Mihomo Proxy Kernel"),
        ]
        for idx, (key, title) in enumerate(checks):
            row, col = divmod(idx, 2)
            cell = tk.Frame(grid, bg=self.CARD)
            cell.grid(row=row, column=col, sticky="ew", padx=(0, 14 if col == 0 else 0), pady=4)
            tk.Label(
                cell,
                text=title,
                font=("Segoe UI", 9, "bold"),
                fg=self.MUTED,
                bg=self.CARD,
                width=19,
                anchor="w",
            ).pack(side="left")
            lbl = tk.Label(
                cell,
                text="...",
                font=("Segoe UI", 9, "bold"),
                fg=self.FG,
                bg=self.SUBTLE,
                padx=9,
                pady=3,
                anchor="w",
            )
            lbl.pack(side="left")
            self.health_labels[key] = lbl

        # Services Section
        svc_frame = tk.Frame(body, bg=self.BG)
        svc_frame.pack(fill="both", expand=True)
        for svc in self.services:
            card = tk.Frame(
                svc_frame,
                bg=self.CARD,
                highlightbackground=self.BORDER,
                highlightthickness=1,
            )
            card.pack(fill="x", pady=(0, 10))

            accent_bar = tk.Frame(card, bg=self.BORDER_STRONG, width=4)
            accent_bar.pack(side="left", fill="y")

            left = tk.Frame(card, bg=self.CARD)
            left.pack(side="left", fill="both", expand=True, padx=16, pady=12)
            tk.Label(
                left,
                text=svc["title"],
                font=("Segoe UI", 11, "bold"),
                fg=self.FG,
                bg=self.CARD,
                anchor="w",
            ).pack(fill="x")
            tk.Label(
                left,
                text=svc["desc"],
                font=("Segoe UI", 9),
                fg=self.MUTED,
                bg=self.CARD,
                anchor="w",
            ).pack(fill="x", pady=(2, 6))

            pill_row = tk.Frame(left, bg=self.CARD)
            pill_row.pack(fill="x")
            status_lbl = tk.Label(
                pill_row,
                text=f"● Đã dừng — http://127.0.0.1:{svc['port']}",
                font=("Segoe UI", 9, "bold"),
                fg=self.MUTED,
                bg=self.SUBTLE,
                padx=9,
                pady=3,
                anchor="w",
            )
            status_lbl.pack(side="left")

            right = tk.Frame(card, bg=self.CARD)
            right.pack(side="right", padx=16, pady=12)

            open_btn = tk.Button(
                right,
                text="Mở Web",
                width=11,
                command=lambda s=svc: self.open_service_web(s),
                bg=self.ACCENT,
                fg="#FFFFFF",
                activebackground=self.ACCENT_HOVER,
                activeforeground="#FFFFFF",
                font=("Segoe UI", 9, "bold"),
                relief="flat",
                pady=7,
                cursor="hand2",
            )
            open_btn.pack(side="left", padx=(0, 8))
            _bind_hover(open_btn, self.ACCENT, self.ACCENT_HOVER)

            toggle_btn = tk.Button(
                right,
                text="Khởi động",
                width=11,
                command=lambda s=svc: self.toggle_service(s),
                bg=self.SLATE_BTN,
                fg=self.FG,
                activebackground=self.SLATE_BTN_HOVER,
                activeforeground=self.FG,
                font=("Segoe UI", 9, "bold"),
                relief="flat",
                pady=7,
                cursor="hand2",
            )
            toggle_btn.pack(side="left")
            _bind_hover(toggle_btn, self.SLATE_BTN, self.SLATE_BTN_HOVER)

            self.service_widgets[svc["id"]] = {
                "accent": accent_bar,
                "status": status_lbl,
                "toggle": toggle_btn,
                "open": open_btn,
            }

        # Footer Utility Bar
        footer = tk.Frame(body, bg=self.BG)
        footer.pack(fill="x", pady=(4, 0))
        footer_btns = [
            ("BlueStacks MIM", self.open_bluestacks_mim, self.CARD, self.SLATE_BTN, self.FG),
            ("Sao lưu", self.run_backup_now, self.CARD, self.SLATE_BTN, self.GREEN),
            ("Xuất Log (.zip)", self.run_export_diag, self.CARD, self.SLATE_BTN, self.ACCENT),
            ("Thư mục Log", self.open_logs_dir, self.CARD, self.SLATE_BTN, self.FG),
            ("Backup", self.open_backups_dir, self.CARD, self.SLATE_BTN, self.FG),
            ("Hướng dẫn", self.open_readme, self.CARD, self.SLATE_BTN, self.FG),
        ]
        for label, cmd, bg_col, hover_col, fg_col in footer_btns:
            btn = tk.Button(
                footer,
                text=label,
                command=cmd,
                bg=bg_col,
                fg=fg_col,
                activebackground=hover_col,
                activeforeground=fg_col,
                font=("Segoe UI", 9, "bold"),
                highlightbackground=self.BORDER,
                highlightthickness=1,
                relief="flat",
                padx=12,
                pady=7,
                cursor="hand2",
            )
            btn.pack(side="left", padx=(0, 8))
            _bind_hover(btn, bg_col, hover_col)

    def refresh_health(self):
        h = collect_health()
        bs = h["bluestacks"]
        assets = h["assets"]

        def set_lbl(key, ok, text, warn=False):
            fg_col = self.GREEN if ok else (self.AMBER if warn else self.RED)
            bg_col = self.GREEN_BG if ok else (self.AMBER_BG if warn else self.RED_BG)
            prefix = "✓" if ok else ("!" if warn else "✗")
            self.health_labels[key].config(text=f"{prefix} {text}", fg=fg_col, bg=bg_col)

        bs_ok = bs["registry_ok"] and bs["player_ok"]
        set_lbl(
            "bluestacks",
            bs_ok,
            f"v{bs['version'] or 'N/A'}" if bs["player_ok"] else "Chưa cài đặt",
        )
        set_lbl("rvc64", bs["rvc64_ok"], "Sẵn sàng" if bs["rvc64_ok"] else "Thiếu Rvc64")
        set_lbl("driver", bs["driver_ok"], bs["driver_status"], warn=not bs["driver_ok"])
        set_lbl("adb", bs["adb_enabled"], "Đã bật (5555)" if bs["adb_enabled"] else "Chưa bật")
        apks_ok = assets["muse_apk_ok"] and assets["urban_apk_ok"]
        set_lbl(
            "apks",
            apks_ok,
            "Đủ Muse + Urban VPN" if apks_ok else "Thiếu file APK",
        )
        set_lbl(
            "mihomo",
            assets["mihomo_ok"],
            "Sẵn sàng" if assets["mihomo_ok"] else "Chưa có mihomo.exe",
            warn=not assets["mihomo_ok"],
        )

        if self.config_bs_btn is not None:
            needs_bs_fix = not (bs_ok and bs["rvc64_ok"] and bs["adb_enabled"])
            if needs_bs_fix:
                self.config_bs_btn.config(
                    bg=self.AMBER_BG,
                    fg=self.AMBER,
                    highlightbackground=self.AMBER,
                )
                self.config_bs_btn._base_bg = self.AMBER_BG  # type: ignore[attr-defined]
                self.config_bs_btn._hover_bg = self.AMBER_HOVER  # type: ignore[attr-defined]
            else:
                self.config_bs_btn.config(
                    bg=self.SUBTLE,
                    fg=self.FG,
                    highlightbackground=self.BORDER,
                )
                self.config_bs_btn._base_bg = self.SUBTLE  # type: ignore[attr-defined]
                self.config_bs_btn._hover_bg = self.SLATE_BTN  # type: ignore[attr-defined]

    def _is_running(self, svc) -> bool:
        proc = svc.get("proc")
        return proc is not None and proc.poll() is None

    def _read_service_log_tail(self, svc, max_lines: int = 20) -> str:
        log_path = SUITE_ROOT / "logs" / "apps" / f"{svc['id']}.log"
        if not log_path.is_file():
            return "(Chưa có file log)"
        try:
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            return "\n".join(lines[-max_lines:]) or "(Log trống)"
        except OSError:
            return "(Không đọc được log)"

    def toggle_service(self, svc):
        if self._is_running(svc):
            self._stop_service(svc)
        else:
            self._start_service(svc)
        self._update_service_ui(svc)

    def _start_service(self, svc):
        exe = svc["exe"]
        if not exe.is_file():
            messagebox.showerror("Thiếu file", f"Không tìm thấy:\n{exe}")
            return None
        env = os.environ.copy()
        env["MUSE_SUITE_ROOT"] = str(SUITE_ROOT)
        cmd = [str(exe), "--port", str(svc["port"]), *svc["args"]]
        log_fh = None
        try:
            logs_apps = SUITE_ROOT / "logs" / "apps"
            logs_apps.mkdir(parents=True, exist_ok=True)
            log_path = logs_apps / f"{svc['id']}.log"
            log_fh = log_path.open("a", encoding="utf-8", errors="replace")
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            log_fh.write(f"\n[{stamp}] === START {exe.name} (port {svc['port']}) ===\n")
            log_fh.flush()
            proc = subprocess.Popen(
                cmd,
                cwd=str(exe.parent),
                env=env,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                creationflags=NO_WINDOW,
            )
            svc["proc"] = proc
            svc["log_fh"] = log_fh
            svc["starting"] = not _is_port_open(svc["port"], timeout=0.1)
            log_hub(f"Started {svc['id']} on port {svc['port']} (pid={proc.pid})")
            return proc
        except OSError as err:
            if log_fh is not None:
                try:
                    log_fh.close()
                except OSError:
                    pass
            log_hub(f"Failed to start {svc['id']}: {err}", level="ERROR")
            messagebox.showerror("Lỗi khởi động", f"Không chạy được {exe.name}:\n{err}")
            return None

    def _close_service_log(self, svc):
        fh = svc.pop("log_fh", None)
        if fh is not None:
            try:
                fh.close()
            except OSError:
                pass

    def _stop_service(self, svc):
        svc["starting"] = False
        svc["open_token"] = svc.get("open_token", 0) + 1
        proc = svc.get("proc")
        if proc is None:
            self._close_service_log(svc)
            return
        try:
            proc.terminate()
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()
        except OSError:
            pass
        svc["proc"] = None
        self._close_service_log(svc)
        log_hub(f"Stopped {svc['id']}")

    def _wait_and_open_web(self, svc, token: int, attempts_left: int):
        if svc.get("open_token") != token:
            return
        port = svc["port"]
        if _is_port_open(port):
            svc["starting"] = False
            self._update_service_ui(svc)
            webbrowser.open(f"http://127.0.0.1:{port}/")
            return
        proc = svc.get("proc")
        if proc is None or proc.poll() is not None:
            rc = proc.poll() if proc is not None else -1
            svc["starting"] = False
            svc["proc"] = None
            self._close_service_log(svc)
            self._update_service_ui(svc)
            tail = self._read_service_log_tail(svc, max_lines=16)
            log_hub(f"{svc['id']} exited early (rc={rc}) before port {port} opened", level="ERROR")
            messagebox.showerror(
                "Không thể mở dịch vụ",
                f"{svc['title']} đã dừng đột ngột (mã {rc}) trước khi mở cổng {port}.\n\nChi tiết log:\n{tail}",
            )
            return
        if attempts_left <= 0:
            svc["starting"] = False
            self._update_service_ui(svc)
            log_hub(f"{svc['id']} startup timed out waiting for port {port}", level="WARN")
            messagebox.showwarning(
                "Khởi động quá lâu",
                f"{svc['title']} chưa mở cổng {port} sau 15 giây.\nHãy kiểm tra file logs\\apps\\{svc['id']}.log.",
            )
            return
        self.root.after(250, lambda s=svc, t=token, rem=attempts_left - 1: self._wait_and_open_web(s, t, rem))

    def open_service_web(self, svc):
        port = svc["port"]
        if _is_port_open(port):
            svc["starting"] = False
            self._update_service_ui(svc)
            webbrowser.open(f"http://127.0.0.1:{port}/")
            return
        if not self._is_running(svc):
            if self._start_service(svc) is None:
                return
        svc["starting"] = True
        svc["open_token"] = svc.get("open_token", 0) + 1
        token = svc["open_token"]
        self._update_service_ui(svc)
        self.root.after(250, lambda s=svc, t=token: self._wait_and_open_web(s, t, 60))

    def _update_service_ui(self, svc):
        w = self.service_widgets[svc["id"]]
        running = self._is_running(svc)
        port_ready = _is_port_open(svc["port"], timeout=0.05) if running else False
        if running and port_ready:
            svc["starting"] = False
            w["accent"].config(bg=self.GREEN)
            w["status"].config(
                text=f"● Đang chạy — http://127.0.0.1:{svc['port']}",
                fg=self.GREEN,
                bg=self.GREEN_BG,
            )
            w["toggle"].config(text="Dừng", bg=self.RED, fg="#FFFFFF", activebackground=self.RED_HOVER, activeforeground="#FFFFFF")
            w["toggle"]._base_bg = self.RED
            w["toggle"]._hover_bg = self.RED_HOVER
        elif running and svc.get("starting"):
            w["accent"].config(bg=self.AMBER)
            w["status"].config(
                text=f"● Đang khởi động — http://127.0.0.1:{svc['port']}",
                fg=self.AMBER,
                bg=self.AMBER_BG,
            )
            w["toggle"].config(text="Dừng", bg=self.RED, fg="#FFFFFF", activebackground=self.RED_HOVER, activeforeground="#FFFFFF")
            w["toggle"]._base_bg = self.RED
            w["toggle"]._hover_bg = self.RED_HOVER
        elif running:
            w["accent"].config(bg=self.GREEN)
            w["status"].config(
                text=f"● Đang chạy — http://127.0.0.1:{svc['port']}",
                fg=self.GREEN,
                bg=self.GREEN_BG,
            )
            w["toggle"].config(text="Dừng", bg=self.RED, fg="#FFFFFF", activebackground=self.RED_HOVER, activeforeground="#FFFFFF")
            w["toggle"]._base_bg = self.RED
            w["toggle"]._hover_bg = self.RED_HOVER
        else:
            svc["proc"] = None
            svc["starting"] = False
            self._close_service_log(svc)
            w["accent"].config(bg=self.BORDER_STRONG)
            w["status"].config(
                text=f"● Đã dừng — http://127.0.0.1:{svc['port']}",
                fg=self.MUTED,
                bg=self.SUBTLE,
            )
            w["toggle"].config(text="Khởi động", bg=self.SLATE_BTN, fg=self.FG, activebackground=self.SLATE_BTN_HOVER, activeforeground=self.FG)
            w["toggle"]._base_bg = self.SLATE_BTN
            w["toggle"]._hover_bg = self.SLATE_BTN_HOVER

    def _poll_loop(self):
        for svc in self.services:
            self._update_service_ui(svc)
        self.root.after(1500, self._poll_loop)

    def open_data_dir(self):
        os.startfile(str(SUITE_ROOT))

    def open_logs_dir(self):
        d = SUITE_ROOT / "logs"
        d.mkdir(parents=True, exist_ok=True)
        os.startfile(str(d))

    def open_backups_dir(self):
        d = SUITE_ROOT / "backups"
        d.mkdir(parents=True, exist_ok=True)
        os.startfile(str(d))

    def run_backup_now(self):
        try:
            info = create_hub_backup("manual_hub", suite_root=SUITE_ROOT)
            messagebox.showinfo(
                "Đã sao lưu",
                f"Đã tạo bản sao lưu:\n{info['backup_dir']}\n({info['files_count']} file)",
            )
        except OSError as err:
            messagebox.showerror("Lỗi sao lưu", f"Không thể sao lưu dữ liệu:\n{err}")

    def run_export_diag(self):
        try:
            info = export_diagnostic_zip(suite_root=SUITE_ROOT)
            messagebox.showinfo(
                "Đã xuất gói Log lỗi",
                f"Đã tạo file chẩn đoán (không chứa tk.txt / secret.key):\n{info['zip_path']}\n({info['files_count']} file)",
            )
            os.startfile(str(Path(info["zip_path"]).parent))
        except OSError as err:
            messagebox.showerror("Lỗi xuất Log", f"Không thể tạo file zip:\n{err}")

    def open_readme(self):
        readme = SUITE_ROOT / "README_HUONG_DAN.txt"
        if readme.is_file():
            os.startfile(str(readme))
        else:
            messagebox.showinfo("Thông báo", "Chưa có file README_HUONG_DAN.txt.")

    def open_bluestacks_mim(self):
        bs = _read_bluestacks_registry()
        install_dir = Path(bs["install_dir"]) if bs["install_dir"] else Path(r"C:\Program Files\BlueStacks_nxt")
        mim = install_dir / "HD-MultiInstanceManager.exe"
        if not mim.is_file():
            messagebox.showerror("Chưa cài BlueStacks", f"Không tìm thấy:\n{mim}")
            return
        subprocess.Popen([str(mim)], cwd=str(install_dir))

    def run_configure_bluestacks(self):
        script = SUITE_ROOT / "scripts" / "configure_bluestacks.ps1"
        if not script.is_file():
            messagebox.showerror("Thiếu script", f"Không tìm thấy:\n{script}")
            return
        params = f'-NoProfile -ExecutionPolicy Bypass -File "{script}" -InstallDir "{SUITE_ROOT}"'
        payload = SUITE_ROOT / "_setup_cache" / "bluestacks_payload.7z"
        if payload.is_file():
            params += f' -PayloadArchive "{payload}"'
        ctypes.windll.shell32.ShellExecuteW(None, "runas", "powershell.exe", params, str(SUITE_ROOT), 1)

    def _start_background_update_check(self):
        self._check_update_async(manual=False)

    def check_update_manual(self):
        if self._updating_now:
            return
        if self.check_update_btn is not None:
            self.check_update_btn.config(text="Đang kiểm tra...", state="disabled")
        self._check_update_async(manual=True)

    def _check_update_async(self, *, manual: bool):
        cur_ver = str(self.cfg.get("version", "1.0.1"))
        repo = str(self.cfg.get("update_repo") or DEFAULT_UPDATE_REPO)

        def worker():
            try:
                info = check_for_update(cur_ver, repo=repo)
                self.root.after(0, lambda i=info, m=manual: self._handle_update_check_result(i, m))
            except (OSError, ValueError, urllib.error.URLError) as err:
                self.root.after(0, lambda e=str(err), m=manual: self._handle_update_check_error(e, m))

        threading.Thread(target=worker, daemon=True).start()

    def _show_update_banner(self, info: dict):
        if self.update_banner is None or self.update_banner_label is None or self.update_now_btn is None:
            return
        note_line = (info.get("notes") or "").splitlines()[0].strip() if info.get("notes") else ""
        msg = f"Có bản cập nhật mới v{info['latest_version']} (hiện tại v{info['current_version']})"
        if note_line:
            msg += f" — {note_line[:75]}"
        self.update_banner_label.config(text=msg)
        self.update_now_btn.config(state="normal", text="Cập nhật ngay")
        if not self.update_banner.winfo_ismapped():
            self.update_banner.pack(fill="x", pady=(0, 10), before=self.health_card)

    def _handle_update_check_result(self, info: dict, manual: bool):
        if self.check_update_btn is not None:
            self.check_update_btn.config(text="Cập nhật", state="normal")
        if info.get("available"):
            self._pending_update = info
            self._show_update_banner(info)
            if manual:
                notes = info.get("notes") or "Không có ghi chú phát hành."
                ok = messagebox.askyesno(
                    "Có bản cập nhật mới",
                    f"Phiên bản mới: v{info['latest_version']} (đang dùng v{info['current_version']})\n\n"
                    f"Nội dung:\n{notes}\n\n"
                    "Bạn có muốn tải và cài đặt bản cập nhật ngay bây giờ?\n"
                    "(Dữ liệu tk.txt, ref.txt, ket_qua.txt và BlueStacks được giữ nguyên)",
                )
                if ok:
                    self._install_pending_update()
        elif manual:
            messagebox.showinfo(
                "Đã là bản mới nhất",
                f"Muse Suite đang ở phiên bản mới nhất (v{info['current_version']}).",
            )

    def _handle_update_check_error(self, err_msg: str, manual: bool):
        if self.check_update_btn is not None:
            self.check_update_btn.config(text="Cập nhật", state="normal")
        if manual:
            messagebox.showwarning(
                "Không kiểm tra được cập nhật",
                f"Không thể kết nối GitHub Releases:\n{err_msg}",
            )

    def _on_click_update_now(self):
        if self._pending_update is None or self._updating_now:
            return
        self._install_pending_update()

    def _install_pending_update(self):
        info = self._pending_update
        if not info or self._updating_now:
            return
        self._updating_now = True
        if self.update_now_btn is not None:
            self.update_now_btn.config(state="disabled", text="Đang tải...")
        if self.check_update_btn is not None:
            self.check_update_btn.config(state="disabled")
        if self.update_banner_label is not None:
            self.update_banner_label.config(text=f"Đang sao lưu & tải bản cập nhật v{info['latest_version']}...")

        try:
            create_hub_backup("pre_update", suite_root=SUITE_ROOT)
        except OSError:
            pass
        for svc in self.services:
            self._stop_service(svc)

        def on_progress(done: int, total: int):
            if total > 0:
                pct = min(100, int(done * 100 / total))
                mb_done = done / (1024 * 1024)
                mb_total = total / (1024 * 1024)
                txt = f"Đang tải cập nhật v{info['latest_version']}: {pct}% ({mb_done:.1f}/{mb_total:.1f} MB)"
            else:
                txt = f"Đang tải cập nhật v{info['latest_version']}: {done / (1024 * 1024):.1f} MB..."
            self.root.after(0, lambda t=txt: self.update_banner_label.config(text=t) if self.update_banner_label else None)

        def worker():
            try:
                apply_script = download_and_stage_update(info, suite_root=SUITE_ROOT, progress_cb=on_progress)
                self.root.after(0, lambda p=apply_script: self._launch_apply_script_and_exit(p))
            except (OSError, ValueError, zipfile.BadZipFile, urllib.error.URLError) as err:
                self.root.after(0, lambda e=str(err): self._on_update_install_error(e))

        threading.Thread(target=worker, daemon=True).start()

    def _on_update_install_error(self, err_msg: str):
        self._updating_now = False
        if self.update_now_btn is not None:
            self.update_now_btn.config(state="normal", text="Cập nhật ngay")
        if self.check_update_btn is not None:
            self.check_update_btn.config(state="normal")
        if self.update_banner_label is not None and self._pending_update:
            self._show_update_banner(self._pending_update)
        messagebox.showerror("Lỗi cập nhật", f"Không thể tải/cài đặt bản cập nhật:\n{err_msg}")

    def _launch_apply_script_and_exit(self, apply_script: Path):
        if self.update_banner_label is not None:
            self.update_banner_label.config(text="Đã tải xong! Đang khởi động trình cập nhật và mở lại...")
        ps_exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        if not os.path.isfile(ps_exe):
            ps_exe = "powershell.exe"
        flags = NO_WINDOW | getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen(
            [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(apply_script)],
            cwd=str(SUITE_ROOT),
            creationflags=flags,
        )
        self.on_close()

    def on_close(self):
        for svc in self.services:
            self._stop_service(svc)
        self.root.destroy()


def _emit_cli_json(payload: dict, output_path: str | None = None):
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    if output_path:
        out_p = Path(output_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(text, encoding="utf-8")
    if sys.stdout is not None:
        print(text)


def main():
    parser = argparse.ArgumentParser(description="Muse Suite Control Hub")
    parser.add_argument("--check-only", action="store_true", help="Print environment health JSON and exit")
    parser.add_argument("--check-update", action="store_true", help="Check GitHub Releases for updates and exit")
    parser.add_argument("--backup-now", action="store_true", help="Create immediate data backup snapshot and exit")
    parser.add_argument("--export-diag", action="store_true", help="Export diagnostic log zip (excluding secrets) and exit")
    parser.add_argument("--output", default="", help="Optional JSON output file path for CLI modes")
    args = parser.parse_args()

    if args.check_only:
        _emit_cli_json(collect_health(), args.output or None)
        return 0
    if args.check_update:
        cfg = load_suite_config()
        try:
            res = check_for_update(
                str(cfg.get("version", "1.0.1")),
                repo=str(cfg.get("update_repo") or DEFAULT_UPDATE_REPO),
            )
        except (OSError, ValueError, urllib.error.URLError) as err:
            res = {"available": False, "error": str(err), "current_version": str(cfg.get("version", "1.0.1"))}
        _emit_cli_json(res, args.output or None)
        return 0
    if args.backup_now:
        _emit_cli_json(create_hub_backup("cli_hub"), args.output or None)
        return 0
    if args.export_diag:
        _emit_cli_json(export_diagnostic_zip(), args.output or None)
        return 0

    _enable_dpi_awareness()
    log_hub("Hub GUI opened")
    root = tk.Tk()
    MuseSuiteHubApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
