"""Full end-to-end BlueStacks Muse automation, OTP/referral/password-reset & cleanup."""

from __future__ import annotations

import argparse
from collections import Counter, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from datetime import datetime
import hashlib
import inspect
import json
import os
from pathlib import Path
import platform
import random
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import traceback
import unicodedata
import uuid
import xml.etree.ElementTree as ET
import zipfile

from mail_otp import (
    Account,
    MailError,
    has_password_reset_confirmation,
    read_accounts,
    snapshot_uids,
    wait_for_new_otp,
)


def _find_suite_root() -> Path:
    env_root = os.environ.get("MUSE_SUITE_ROOT", "").strip()
    if env_root:
        return Path(env_root).resolve()
    if getattr(sys, "frozen", False):
        cur = Path(sys.executable).resolve().parent
        for candidate in (cur, *cur.parents):
            if (candidate / "suite_config.json").is_file() or (candidate / "apk").is_dir() or (candidate / "BlueStacks_nxt").is_dir():
                return candidate
        return cur
    return Path(__file__).resolve().parent.parent


def _resolve_bluestacks_data_dir(project_root: Path) -> Path:
    local_data = project_root / "BlueStacks_nxt"
    if (local_data / "bluestacks.conf").is_file() and (local_data / "Engine" / "Rvc64").is_dir():
        return local_data
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\BlueStacks_nxt",
            0,
            winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
        ) as key:
            reg_data = Path(winreg.QueryValueEx(key, "UserDefinedDir")[0]).resolve()
            if (reg_data / "bluestacks.conf").is_file():
                return reg_data
    except OSError:
        pass
    return local_data


def _set_data_root(data_dir: Path):
    global DATA, CONFIG, ENGINE, TEMPLATE, META
    DATA = Path(data_dir)
    CONFIG = DATA / "bluestacks.conf"
    ENGINE = DATA / "Engine"
    TEMPLATE = ENGINE / "Rvc64"
    META = ENGINE / "UserData" / "MimMetaData.json"


PROJECT = _find_suite_root()
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
TOOL = (PROJECT / "data" / "muse-studio") if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
_set_data_root(_resolve_bluestacks_data_dir(PROJECT))
PACKAGES = (PROJECT / "apk") if getattr(sys, "frozen", False) else (TOOL / "packages")
APK_DIR = PROJECT / "apk"
LOGS_DIR = PROJECT / "logs"
BACKUPS_DIR = PROJECT / "backups"
MUSE_PKG = "com.facebook.aura"
URBAN_PKG = "com.urbanvpn.android"
CHROME_PKG = "com.android.chrome"
ADB_SERVER_PORT = 5048
DEFAULT_JOBS = 2
MAX_JOBS = 20
DEFAULT_PASSWORD = "LamDung134"
DEFAULT_MAX_RETRIES = 20
MAX_REF_USES = 25
NAMESPACE = "http://www.virtualbox.org/"
INSTANCE = re.compile(r"Rvc64_[1-9][0-9]*\Z")
NON_US_COUNTRIES = ["Canada", "United Kingdom", "Singapore", "Australia", "Japan"]
DEFAULT_US_TIMEZONE = "America/New_York"
US_DEVICE_COUNTRY_CODE = "840"
US_DEVICE_CARRIER_CODE = "se_310260"
US_TIMEZONE_CITY_MAP = {
    "America/New_York": "New York",
    "America/Chicago": "Chicago",
    "America/Denver": "Denver",
    "America/Phoenix": "Phoenix",
    "America/Los_Angeles": "Los Angeles",
    "America/Anchorage": "Anchorage",
    "Pacific/Honolulu": "Honolulu",
}
US_TIMEZONE_ALIASES = {
    "America/Detroit": "America/New_York",
    "America/Indianapolis": "America/New_York",
    "America/Indiana/Indianapolis": "America/New_York",
    "America/Indiana/Knox": "America/New_York",
    "America/Indiana/Marengo": "America/New_York",
    "America/Indiana/Petersburg": "America/New_York",
    "America/Indiana/Tell_City": "America/New_York",
    "America/Indiana/Vevay": "America/New_York",
    "America/Indiana/Vincennes": "America/New_York",
    "America/Indiana/Winamac": "America/New_York",
    "America/Kentucky/Louisville": "America/New_York",
    "America/Kentucky/Monticello": "America/New_York",
    "America/Louisville": "America/New_York",
    "US/Eastern": "America/New_York",
    "US/East-Indiana": "America/New_York",
    "US/Michigan": "America/New_York",
    "America/Menominee": "America/Chicago",
    "America/North_Dakota/Beulah": "America/Chicago",
    "America/North_Dakota/Center": "America/Chicago",
    "America/North_Dakota/New_Salem": "America/Chicago",
    "US/Central": "America/Chicago",
    "US/Indiana-Starke": "America/Chicago",
    "America/Boise": "America/Denver",
    "America/Shiprock": "America/Denver",
    "US/Mountain": "America/Denver",
    "US/Arizona": "America/Phoenix",
    "US/Pacific": "America/Los_Angeles",
    "America/Juneau": "America/Anchorage",
    "America/Metlakatla": "America/Anchorage",
    "America/Nome": "America/Anchorage",
    "America/Sitka": "America/Anchorage",
    "America/Yakutat": "America/Anchorage",
    "America/Adak": "America/Anchorage",
    "America/Atka": "America/Anchorage",
    "US/Alaska": "America/Anchorage",
    "US/Aleutian": "America/Anchorage",
    "US/Hawaii": "Pacific/Honolulu",
}
_US_TIMEZONE_LOOKUP = {
    **{k.casefold(): k for k in US_TIMEZONE_CITY_MAP},
    **{k.casefold(): v for k, v in US_TIMEZONE_ALIASES.items()},
}


def is_us_timezone(tz: str | None) -> bool:
    """Return True only if `tz` is a recognized United States IANA/legacy timezone."""
    clean = (tz or "").strip().casefold()
    return bool(clean and clean in _US_TIMEZONE_LOOKUP)


def normalize_us_timezone(tz: str | None) -> str:
    """Normalize any US timezone or alias to a canonical key in US_TIMEZONE_CITY_MAP."""
    clean = (tz or "").strip().casefold()
    return _US_TIMEZONE_LOOKUP.get(clean, DEFAULT_US_TIMEZONE)


def parse_geoip_info(raw: str) -> tuple[str, str, str]:
    """Extract (country_code, timezone, ip) from raw GeoIP HTTP response or JSON string."""
    text = (raw or "").strip()
    if not text:
        return "", "", ""
    if "\r\n\r\n" in text:
        text = text.split("\r\n\r\n", 1)[1].strip()
    elif "\n\n" in text:
        text = text.split("\n\n", 1)[1].strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return "", "", ""
    try:
        data = json.loads(text[start : end + 1])
    except (ValueError, TypeError):
        return "", "", ""
    if not isinstance(data, dict):
        return "", "", ""
    country = str(data.get("countryCode") or data.get("country_code") or "").strip().upper()
    tz = str(data.get("timezone") or "").strip()
    ip = str(data.get("query") or data.get("ip") or "").strip()
    return country, tz, ip


def parse_geoip_timezone(raw: str) -> tuple[str, str]:
    """Extract (country_code, timezone) from raw GeoIP HTTP response or JSON string."""
    country, tz, _ip = parse_geoip_info(raw)
    return country, tz


FIRST_NAMES = [
    "Liam", "Noah", "Ethan", "Mason", "Lucas", "Oliver", "Logan", "James",
    "Emma", "Olivia", "Sophia", "Ava", "Mia", "Amelia", "Harper", "Evelyn",
]
LAST_NAMES = [
    "Miller", "Davis", "Wilson", "Taylor", "Anderson", "Thomas", "Moore", "Martin",
    "Jackson", "Thompson", "White", "Harris", "Clark", "Lewis", "Walker", "Hall",
]
ET.register_namespace("", NAMESPACE)

STEP_ORDER = [
    ("STEP_01_INSTANCE_PREP", "Chuẩn bị giả lập"),
    ("STEP_02_BOOT_AND_APPS", "Khởi động Android & App"),
    ("STEP_03_URBAN_CONNECT_US", "Kết nối Urban VPN & Múi giờ US"),
    ("STEP_04_MUSE_EMAIL", "Điền email đăng ký Muse"),
    ("STEP_05_MUSE_SIGNUP_OTP", "Đợi & điền OTP đăng ký"),
    ("STEP_06_MUSE_PROFILE_DOB", "Điền tên & ngày sinh >19t"),
    ("STEP_07_MUSE_STATE_AND_RETRY", "Kiểm tra & vượt trạng thái Muse"),
    ("STEP_08_COPY_INVITE_CODE", "Check tạo video & lấy mã mời"),
    ("STEP_09_REDEEM_REFERRAL", "Nhập mã giới thiệu (Redeem)"),
    ("STEP_10_OPEN_META_FORGOT_PW", "Mở Meta Account / Quên MK"),
    ("STEP_11_CHROME_FIND_ACCOUNT", "Tìm tài khoản trên Chrome"),
    ("STEP_12_CHROME_RESET_PASSWORD", "Đọc OTP & đặt mật khẩu mới"),
    ("STEP_13_SHUTDOWN_AND_DELETE_VM", "Tắt & xóa giả lập"),
]
STEP_LABELS = {
    key: {"index": idx, "total": len(STEP_ORDER), "label": label}
    for idx, (key, label) in enumerate(STEP_ORDER, 1)
}


ALREADY_REDEEMED_SENTINEL = "ALREADY_REDEEMED"
POST_CREATE_STEPS = {
    "STEP_08_COPY_INVITE_CODE",
    "STEP_09_REDEEM_REFERRAL",
    "STEP_10_OPEN_META_FORGOT_PW",
    "STEP_11_CHROME_FIND_ACCOUNT",
    "STEP_12_CHROME_RESET_PASSWORD",
    "STEP_13_SHUTDOWN_AND_DELETE_VM",
}
POST_REF_STEPS = {
    "STEP_10_OPEN_META_FORGOT_PW",
    "STEP_11_CHROME_FIND_ACCOUNT",
    "STEP_12_CHROME_RESET_PASSWORD",
    "STEP_13_SHUTDOWN_AND_DELETE_VM",
}
PASSWORD_DEFERRED_MSG = "Chưa đổi MK (Meta báo Try again later) - để sau chạy lại"
TRY_AGAIN_LATER_TERMS = (
    "try again later",
    "please try again later",
    "try again in a few",
    "too many requests",
    "too many attempts",
    "you can't make this change",
    "temporarily blocked",
    "limit exceeded",
)
PASSWORD_RESET_SUCCESS_TERMS = (
    "your password is reset",
    "your password has been reset",
    "your password was reset",
    "password has been changed",
    "password was changed",
    "close this page and log in to muse",
)
REDEEM_SUCCESS_TERMS = (
    "congratulations",
    "redemption was successful",
    "your invite code was redeemed",
    "invite code was redeemed",
    "referral code was redeemed",
    "code was redeemed",
    "you're in",
)
REDEEM_EXHAUSTED_TERMS = (
    "no remaining uses",
    "remaining uses left",
    "no uses left",
    "usage limit",
)


class CancelledError(RuntimeError):
    """Raised when the user requests stopping the active batch run."""


class PasswordResetDeferred(RuntimeError):
    """Raised when Meta temporarily rate-limits password reset ('Try again later')."""


class ReferralCodeExhausted(RuntimeError):
    """Raised when Muse reports that a referral code has no remaining uses left."""


VIDEO_AGE_VERIFY_NOTE = "Lỗi nặng: Xác minh tuổi bằng video"
VIDEO_AGE_VERIFY_MSG = "Muse yêu cầu xác minh tuổi bằng video (lỗi nặng - cần tách riêng)."


class AccountVerificationRequired(RuntimeError):
    """Raised when Meta requires manual video/ID age verification that automation cannot bypass."""


class StepError(RuntimeError):
    """Error carrying the exact pipeline step name where failure occurred."""

    def __init__(self, step: str, message: str, *, deferred: bool = False, requires_verify: bool = False):
        super().__init__(f"[{step}] {message}")
        self.step = step
        self.message = message
        self.deferred = deferred
        self.requires_verify = requires_verify


def is_try_again_later_screen(text: str) -> bool:
    """Return True when Meta shows a temporary rate-limit / 'Try again later' prompt."""
    norm = str(text or "").replace("\u2019", "'").replace("\u2018", "'").casefold()
    return any(term in norm for term in TRY_AGAIN_LATER_TERMS)


def is_password_reset_success_screen(text: str) -> bool:
    """Return True when Chrome auth.meta.com confirms password reset completed."""
    norm = str(text or "").replace("\u2019", "'").replace("\u2018", "'").casefold()
    return any(term in norm for term in PASSWORD_RESET_SUCCESS_TERMS)


def is_redeem_success_screen(text: str) -> bool:
    """Return True if Muse screen text indicates referral code redemption succeeded."""
    norm = _normalize_ui_text(text)
    return any(term in norm for term in REDEEM_SUCCESS_TERMS)


def _extract_urban_xapk(xapk_path: Path) -> list[Path]:
    scratch = TOOL / "work" / "apk"
    scratch.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(xapk_path) as bundle:
        preferred = ["com.urbanvpn.android.apk", "config.arm64_v8a.apk", "config.xxhdpi.apk"]
        members = set(bundle.namelist())
        if all(name in members for name in preferred):
            names = preferred
        else:
            names = sorted(n for n in members if n.lower().endswith(".apk") and "/" not in n)
            if not names:
                names = sorted(n for n in members if n.lower().endswith(".apk"))
        if not names:
            raise RuntimeError(f"Gói XAPK không chứa file .apk hợp lệ: {xapk_path}")
        return [Path(bundle.extract(name, scratch)) for name in names]


def resolve_apk_packages(
    apk_dir: Path = APK_DIR,
    fallback_dir: Path = PACKAGES,
) -> tuple[list[Path], Path]:
    """Resolve Urban VPN (.apk/.xapk) and Muse (.apk), preferring newest files in H:\\muse\\apk."""
    search_dirs: list[Path] = []
    for folder in (apk_dir, fallback_dir):
        if folder and folder not in search_dirs:
            search_dirs.append(folder)

    def find_newest(keyword: str, suffix: str) -> Path | None:
        kw = keyword.casefold()
        sfx = suffix.casefold()
        for folder in search_dirs:
            if not folder.is_dir():
                continue
            matches = [
                p for p in folder.iterdir()
                if p.is_file() and p.suffix.casefold() == sfx and kw in p.name.casefold()
            ]
            if matches:
                matches.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
                return matches[0]
        return None

    muse_apk = find_newest("muse", ".apk")
    urban_pkg = find_newest("urban", ".apk") or find_newest("urban", ".xapk")
    searched = ", ".join(str(d) for d in search_dirs)
    if muse_apk is None or urban_pkg is None:
        raise RuntimeError(f"Thiếu file APK Muse hoặc Urban VPN trong các thư mục: {searched}")

    urban_apks = [urban_pkg] if urban_pkg.suffix.casefold() == ".apk" else _extract_urban_xapk(urban_pkg)
    return urban_apks, muse_apk


def config_values():
    return dict(
        re.findall(
            r'^([^=\r\n]+)="([^"\r\n]*)"\r?$',
            CONFIG.read_text(encoding="utf-8-sig"),
            re.MULTILINE,
        )
    )


def _is_clean_text_bytes(raw: bytes) -> bool:
    """Return True if raw file bytes are non-empty and free of NUL corruption."""
    return bool(raw) and b"\x00" not in raw


def _backup_paths_for(path: Path) -> list[Path]:
    """Return rolling backup paths (.bak + state_backups mirror for PROJECT files)."""
    target = Path(path)
    backups = [target.with_name(target.name + ".bak")]
    try:
        if target.resolve().parent == PROJECT.resolve():
            backups.append(TOOL / "work" / "state_backups" / f"{target.name}.bak")
    except OSError:
        pass
    return backups


def _write_fsync_file(target: Path, contents: str):
    """Write text atomically to `target` with flush + fsync so hard reboots don't zero-fill."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(temporary, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(contents)
            fh.flush()
            os.fsync(fh.fileno())
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def atomic_write(path: Path, contents: str, *, backup: bool = False):
    """Write `contents` to `path` with fsync, optionally updating rolling .bak mirrors."""
    target = Path(path)
    _write_fsync_file(target, contents)
    if backup and contents:
        for bak in _backup_paths_for(target):
            try:
                _write_fsync_file(bak, contents)
            except OSError:
                pass


def read_text_with_recovery(path: Path) -> str:
    """Read UTF-8 text file, automatically restoring from .bak if NUL-corrupted or missing."""
    target = Path(path)
    had_nul = False
    raw = b""
    if target.is_file():
        raw = target.read_bytes()
        if b"\x00" not in raw:
            return raw.decode("utf-8-sig")
        had_nul = True

    for bak in _backup_paths_for(target):
        if not bak.is_file():
            continue
        try:
            bak_raw = bak.read_bytes()
        except OSError:
            continue
        if _is_clean_text_bytes(bak_raw):
            text = bak_raw.decode("utf-8-sig")
            try:
                _write_fsync_file(target, text)
            except OSError:
                pass
            return text

    if had_nul:
        return raw.replace(b"\x00", b"").decode("utf-8-sig", errors="replace")
    return ""


def update_config(changes, remove_prefix=None):
    lines = CONFIG.read_text(encoding="utf-8-sig").splitlines()
    updated = []
    remaining = dict(changes)
    for line in lines:
        key = line.partition("=")[0]
        if remove_prefix and key.startswith(remove_prefix):
            continue
        if key in remaining:
            line = f'{key}="{remaining.pop(key)}"'
        updated.append(line)
    updated.extend(f'{key}="{value}"' for key, value in remaining.items())
    atomic_write(CONFIG, "\n".join(updated) + "\n")


def _no_window_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def command(*args, timeout=30, check=True):
    result = subprocess.run(
        [str(arg) for arg in args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=_no_window_flags(),
    )
    if check and result.returncode:
        activity = Path(args[0]).name
        detail = (result.stderr or result.stdout).strip() if activity.lower() == "bstkvmmgr.exe" else ""
        raise RuntimeError(f"{activity} {args[1]} trả mã {result.returncode}. {detail}".strip())
    return result.stdout


_SESSION_LOG_LOCK = threading.Lock()
_SENSITIVE_TRACE_KEYS = {"password", "new_password", "mail_password", "token", "refresh_token", "access_token"}


def _now_ts_ms() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _mask_trace_fields(fields: dict) -> dict:
    masked = {}
    for k, v in fields.items():
        if str(k).casefold() in _SENSITIVE_TRACE_KEYS and v not in (None, ""):
            masked[k] = "***"
        else:
            masked[k] = v
    return masked


def _prune_old_paths(paths: list[Path], max_keep: int, *, is_dir: bool = False):
    if max_keep <= 0 or len(paths) <= max_keep:
        return
    ordered = sorted(paths, key=lambda p: p.name)
    for victim in ordered[: len(ordered) - max_keep]:
        try:
            if is_dir:
                shutil.rmtree(victim, ignore_errors=True)
            else:
                victim.unlink(missing_ok=True)
        except OSError:
            pass


def append_session_log(level: str, message: str, *, log_dir: Path | None = None, max_keep: int = 30):
    """Append a timestamped session log line to logs/sessions/session-YYYYMMDD.log."""
    root = Path(log_dir) if log_dir is not None else (LOGS_DIR / "sessions")
    try:
        root.mkdir(parents=True, exist_ok=True)
        day_file = root / f"session-{time.strftime('%Y%m%d')}.log"
        line = f"[{_now_ts_ms()}] [{str(level or 'INFO').upper()}] {message}\n"
        with _SESSION_LOG_LOCK:
            with open(day_file, "a", encoding="utf-8", errors="replace") as fh:
                fh.write(line)
                fh.flush()
            _prune_old_paths(list(root.glob("session-*.log")), max_keep)
    except OSError:
        pass


class TabTraceLogger:
    """Per-tab, per-action file logger writing immediately flushed traces to logs/tabs/."""

    def __init__(
        self,
        instance: str,
        adb_port: int,
        email: str,
        *,
        action: str = "pipeline",
        log_dir: Path | None = None,
        max_keep: int = 200,
    ):
        self.instance = str(instance or "unknown")
        self.adb_port = int(adb_port or 0)
        self.email = str(email or "")
        self.action_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(action or "pipeline"))
        safe_email = re.sub(r"[^A-Za-z0-9_.-]+", "_", self.email)[:48] or "unknown"
        safe_inst = re.sub(r"[^A-Za-z0-9_.-]+", "_", self.instance) or "vm"
        tabs_dir = Path(log_dir) if log_dir is not None else (LOGS_DIR / "tabs")
        tabs_dir.mkdir(parents=True, exist_ok=True)
        _prune_old_paths(list(tabs_dir.glob("*.log")), max(1, max_keep - 1))
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.path = tabs_dir / f"{stamp}_{safe_inst}_{safe_email}_{self.action_name}.log"
        self._lock = threading.RLock()
        self._fh = open(self.path, "a", encoding="utf-8", errors="replace")
        self.info(f"TRACE_OPEN action={self.action_name} host={platform.platform()}")

    def _write(self, level: str, message: str):
        line = f"[{_now_ts_ms()}] [{level}] [{self.instance}|{self.adb_port}|{self.email}] {message}\n"
        with self._lock:
            if self._fh is None or self._fh.closed:
                return
            self._fh.write(line)
            self._fh.flush()

    def info(self, message: str):
        self._write("INFO", message)

    def warn(self, message: str):
        self._write("WARN", message)

    def error(self, message: str):
        self._write("ERROR", message)

    def action(self, name: str, **details):
        safe = _mask_trace_fields(details)
        detail_str = " ".join(f"{k}={v!r}" for k, v in safe.items() if v is not None)
        self.info(f"ACTION {name}" + (f" | {detail_str}" if detail_str else ""))

    def close(self):
        with self._lock:
            if self._fh is not None and not self._fh.closed:
                try:
                    self._fh.write(f"[{_now_ts_ms()}] [INFO] [{self.instance}|{self.adb_port}|{self.email}] TRACE_CLOSE\n")
                    self._fh.flush()
                except OSError:
                    pass
                try:
                    self._fh.close()
                except OSError:
                    pass


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def create_data_backup(
    reason: str = "manual",
    *,
    project_dir: Path | None = None,
    tool_dir: Path | None = None,
    bs_data_dir: Path | None = None,
    backups_dir: Path | None = None,
    max_keep: int = 30,
) -> dict:
    """Create a timestamped snapshot of accounts, refs, results, notes, and BlueStacks configs."""
    proj = Path(project_dir) if project_dir is not None else PROJECT
    tool = Path(tool_dir) if tool_dir is not None else TOOL
    bs = Path(bs_data_dir) if bs_data_dir is not None else DATA
    broot = Path(backups_dir) if backups_dir is not None else (proj / "backups")
    broot.mkdir(parents=True, exist_ok=True)

    safe_reason = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(reason or "manual")).strip("_") or "manual"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = broot / f"{stamp}_{safe_reason}"
    suffix = 1
    while dest.exists():
        suffix += 1
        dest = broot / f"{stamp}_{safe_reason}_{suffix}"
    dest.mkdir(parents=True, exist_ok=True)

    candidates = [
        (proj / "tk.txt", "tk.txt"),
        (proj / "tempmail_created.txt", "tempmail_created.txt"),
        (proj / "ref.txt", "ref.txt"),
        (proj / "ket_qua.txt", "ket_qua.txt"),
        (proj / "suite_config.json", "suite_config.json"),
        (tool / "work" / "account_notes.json", "work/account_notes.json"),
        (tool / "work" / "account_status.json", "work/account_status.json"),
        (tool / "work" / "vm_owners.json", "work/vm_owners.json"),
        (bs / "bluestacks.conf", "bluestacks/bluestacks.conf"),
        (bs / "Engine" / "UserData" / "MimMetaData.json", "bluestacks/MimMetaData.json"),
        (bs / "Engine" / "Manager" / "BstkGlobal.xml", "bluestacks/BstkGlobal.xml"),
        (proj / "data" / "muse-http" / "muse.sqlite3", "muse-http/muse.sqlite3"),
        (proj / "data" / "muse-http" / "secret.key", "muse-http/secret.key"),
    ]
    copied = []
    for src, rel in candidates:
        if not src.is_file():
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
        copied.append(
            {
                "path": rel,
                "size": target.stat().st_size,
                "sha256": _sha256_file(target),
            }
        )

    manifest = {
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "reason": reason,
        "project_dir": str(proj),
        "files_count": len(copied),
        "files": copied,
    }
    atomic_write(dest / "manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    _prune_old_paths([p for p in broot.iterdir() if p.is_dir()], max_keep, is_dir=True)
    return {
        "backup_dir": str(dest),
        "reason": reason,
        "files_count": len(copied),
        "files": copied,
    }


def note_store_path_for(result_path: Path) -> Path:
    """Return account_notes.json path paired with `result_path` (isolated in temp dirs for tests)."""
    res = Path(result_path).resolve()
    if res.parent == PROJECT.resolve():
        return TOOL / "work" / "account_notes.json"
    return res.with_name("account_notes.json")


class AccountNoteStore:
    """Thread-safe persistent per-account user notes stored with fsync & .bak."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()

    @staticmethod
    def _normalize_color(color: str | None) -> str:
        val = str(color or "").strip().lower()
        return "red" if val == "red" else ""

    def _read_unlocked(self) -> dict[str, dict]:
        content = read_text_with_recovery(self.path)
        if not content:
            return {}
        try:
            raw = json.loads(content)
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        out: dict[str, dict] = {}
        for k, v in raw.items():
            if not isinstance(k, str):
                continue
            if isinstance(v, str):
                note_txt = v.strip()[:240]
                color_val = ""
                updated_at = ""
            elif isinstance(v, dict):
                note_txt = str(v.get("note") or "").strip()[:240]
                color_val = self._normalize_color(v.get("color"))
                updated_at = str(v.get("updated_at") or "")
            else:
                continue
            if note_txt or color_val:
                entry = {"note": note_txt, "updated_at": updated_at}
                if color_val:
                    entry["color"] = color_val
                out[k.strip().casefold()] = entry
        return out

    def _write_unlocked(self, data: dict[str, dict]):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self.path, json.dumps(data, indent=2, ensure_ascii=False) + "\n", backup=True)

    def load_entries(self) -> dict[str, dict[str, str]]:
        with self._lock:
            return {
                k: {"note": v.get("note", ""), "color": self._normalize_color(v.get("color"))}
                for k, v in self._read_unlocked().items()
            }

    def load_map(self) -> dict[str, str]:
        with self._lock:
            return {k: v["note"] for k, v in self._read_unlocked().items() if v.get("note")}

    def set_many(self, emails: list[str], note: str, color: str | None = None):
        clean_note = re.sub(r"[\r\n\t]+", " ", str(note or "")).strip()[:240]
        color_set = color is not None
        norm_color = self._normalize_color(color) if color_set else ""
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            data = self._read_unlocked()
            for email in emails:
                key = (email or "").strip().casefold()
                if not key:
                    continue
                prev = data.get(key) or {}
                next_color = norm_color if color_set else self._normalize_color(prev.get("color"))
                if not clean_note and not next_color:
                    data.pop(key, None)
                else:
                    entry = {"note": clean_note, "updated_at": now}
                    if next_color:
                        entry["color"] = next_color
                    data[key] = entry
            self._write_unlocked(data)


def is_no_video_note_entry(entry: dict | None) -> bool:
    """Return True when an account note flags the account as unable to generate videos."""
    if not isinstance(entry, dict):
        return False
    if entry.get("color") == "red":
        return True
    folded = _fold_vi(entry.get("note", ""))
    return "khong tao duoc video" in folded or "khong the tao video" in folded


def is_can_video_note_entry(entry: dict | None) -> bool:
    """Return True when an account note confirms video generation is available."""
    if not isinstance(entry, dict) or is_no_video_note_entry(entry):
        return False
    folded = _fold_vi(entry.get("note", ""))
    return bool(re.search(r"(?<!khong )(?<!chua )\btao duoc video\b", folded))


def classify_ref_video_eligibility(
    email: str,
    note_entries: dict[str, dict[str, str]] | None,
    managed_emails: set[str] | None = None,
) -> tuple[str, bool]:
    """Classify a ref owner's video capability status ('no_video'|'can_video'|'unchecked'|'manual', eligible)."""
    key = (email or "").strip().casefold()
    entry = (note_entries or {}).get(key)
    if is_no_video_note_entry(entry):
        return ("no_video", False)
    if is_can_video_note_entry(entry):
        return ("can_video", True)
    if managed_emails is not None and key in managed_emails:
        return ("unchecked", False)
    return ("manual", True)


class RefStore:
    """Thread-safe manager for H:\\muse\\ref.txt (email|code|count, max 25)."""

    def __init__(self, path: Path, max_uses: int = MAX_REF_USES):
        self.path = Path(path)
        self.max_uses = max_uses
        self._lock = threading.RLock()

    def _read_entries_unlocked(self):
        text = read_text_with_recovery(self.path)
        if not text:
            return []
        entries = []
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            parts = [p.strip() for p in line.split("|")]
            if len(parts) < 3 or not parts[2].isdigit():
                raise ValueError(f"Định dạng dòng ref không hợp lệ trong {self.path.name}: {line}")
            extra = "|".join(parts[3:]).strip() if len(parts) > 3 else ""
            entries.append([parts[0], parts[1], int(parts[2]), extra])
        return entries

    def _write_entries_unlocked(self, entries):
        lines = [
            f"{email}|{code}|{count}|{extra}" if extra else f"{email}|{code}|{count}"
            for email, code, count, extra in entries
        ]
        text = "\n".join(lines)
        if text:
            text += "\n"
        atomic_write(self.path, text, backup=True)

    def find_owner_by_code(self, code: str) -> str | None:
        """Return the owning email if `code` is already registered in ref.txt."""
        target = (code or "").strip().upper()
        if not target:
            return None
        with self._lock:
            for row_email, row_code, _count, _extra in self._read_entries_unlocked():
                if row_code.upper() == target:
                    return row_email
            return None

    def append_own_ref(self, email: str, code: str):
        clean_code = (code or "").strip()
        with self._lock:
            entries = self._read_entries_unlocked()
            for row in entries:
                if row[1].upper() == clean_code.upper() and row[0].casefold() != email.casefold():
                    raise ValueError(
                        f"Mã mời {clean_code} đã thuộc tài khoản khác ({row[0]}). Giả lập đang mở nhầm nick!"
                    )
            for row in entries:
                if row[0].casefold() == email.casefold():
                    row[1] = clean_code
                    self._write_entries_unlocked(entries)
                    return
            entries.append([email, clean_code, 0, ""])
            self._write_entries_unlocked(entries)

    def get_own_ref(self, email: str) -> str | None:
        """Return previously saved invite code for `email`, if already stored in ref.txt."""
        with self._lock:
            entries = self._read_entries_unlocked()
            for row_email, code, _count, _extra in entries:
                if row_email.casefold() == email.casefold() and code:
                    return code
            return None

    def list_entries(
        self,
        *,
        note_entries: dict[str, dict[str, str]] | None = None,
        managed_emails: set[str] | None = None,
    ):
        with self._lock:
            entries = self._read_entries_unlocked()
            out = []
            for email, code, count, extra in entries:
                remaining = max(0, self.max_uses - count)
                if note_entries is not None or managed_emails is not None:
                    vstatus, ok = classify_ref_video_eligibility(email, note_entries, managed_emails)
                else:
                    vstatus, ok = ("manual", True)
                out.append(
                    {
                        "email": email,
                        "code": code,
                        "count": count,
                        "max_uses": self.max_uses,
                        "remaining": remaining,
                        "note": extra,
                        "video_status": vstatus,
                        "eligible": bool(remaining > 0 and ok),
                    }
                )
            return out

    def pick_eligible_ref(
        self,
        exclude_email: str,
        *,
        note_entries: dict[str, dict[str, str]] | None = None,
        managed_emails: set[str] | None = None,
        exclude_codes: set[str] | None = None,
    ) -> str | None:
        skip_codes = {c.strip().upper() for c in (exclude_codes or ()) if c and c.strip()}
        with self._lock:
            entries = self._read_entries_unlocked()
            for email, code, count, _extra in entries:
                if (
                    count >= self.max_uses
                    or email.casefold() == exclude_email.casefold()
                    or code.strip().upper() in skip_codes
                ):
                    continue
                if note_entries is not None or managed_emails is not None:
                    _vstatus, ok = classify_ref_video_eligibility(email, note_entries, managed_emails)
                    if not ok:
                        continue
                return code
            return None

    def increment_ref(self, code: str):
        with self._lock:
            entries = self._read_entries_unlocked()
            for row in entries:
                if row[1].upper() == code.upper():
                    row[2] += 1
                    self._write_entries_unlocked(entries)
                    return row[2]
            raise ValueError(f"Không tìm thấy mã mời {code} trong {self.path.name}.")

    def mark_exhausted(self, code: str) -> int:
        """Mark `code` as having reached max_uses so future picks skip it."""
        target = (code or "").strip().upper()
        with self._lock:
            entries = self._read_entries_unlocked()
            for row in entries:
                if row[1].strip().upper() == target:
                    row[2] = max(row[2], self.max_uses)
                    self._write_entries_unlocked(entries)
                    return row[2]
        return self.max_uses


class ResultLogger:
    """Thread-safe logger for H:\\muse\\ket_qua.txt recording DONE and FAIL-by-step."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def completed_emails(self) -> set[str]:
        with self._lock:
            done = set()
            for line in read_text_with_recovery(self.path).splitlines():
                parts = [p.strip() for p in line.split("|")]
                if len(parts) >= 2 and parts[0] == "DONE":
                    done.add(parts[1].casefold())
            return done

    def created_emails(self, *, explicit_only: bool = False) -> set[str]:
        """Return casefolded emails that have reached the Muse account creation milestone."""
        with self._lock:
            rows = parse_results_file(self.path)
            if explicit_only:
                return {
                    row["email"].casefold()
                    for row in rows
                    if row["status"] in {"created", "done"}
                }
            return {
                row["email"].casefold()
                for row in rows
                if row.get("created")
            }

    def _append_line(self, line: str):
        with self._lock:
            existing = read_text_with_recovery(self.path)
            if existing and not existing.endswith("\n"):
                existing += "\n"
            atomic_write(self.path, existing + line + "\n", backup=True)

    def log_created(
        self,
        email: str,
        instance: str,
        own_ref: str = "",
        redeemed_code: str = "",
        note: str = "Tạo tài khoản Muse thành công",
        tz: str = "",
    ):
        """Record the permanent CREATED milestone once Muse enters main_chat."""
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        extra = ""
        if own_ref:
            extra += f" | my_ref={own_ref}"
        if redeemed_code:
            extra += f" | redeemed={redeemed_code}"
        clean_tz = (tz or "").replace("|", "/").strip()
        if clean_tz:
            extra += f" | tz={clean_tz}"
        safe_note = note.replace("|", "/")
        self._append_line(
            f"CREATED | {email} | instance={instance or '-'} | time={ts}{extra}"
            + (f" | note={safe_note}" if safe_note else "")
        )

    def log_done(
        self,
        email: str,
        password: str,
        own_ref: str,
        redeemed_code: str,
        instance: str,
        note: str = "",
        tz: str = "",
    ):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        clean_tz = (tz or "").replace("|", "/").strip()
        tz_part = f" | tz={clean_tz}" if clean_tz else ""
        safe_note = note.replace("|", "/")
        self._append_line(
            f"DONE | {email} | pass={password} | my_ref={own_ref or '-'} | "
            f"redeemed={redeemed_code or '-'} | instance={instance} | time={ts}{tz_part}"
            + (f" | note={safe_note}" if safe_note else "")
        )

    def log_fail(
        self,
        email: str,
        step: str,
        instance: str,
        error: str,
        own_ref: str = "",
        redeemed_code: str = "",
        created: bool = False,
    ):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        clean_err = re.sub(r"\s+", " ", str(error)).replace("|", "/").strip()
        extra = ""
        if created:
            extra += " | created=1"
        if own_ref:
            extra += f" | my_ref={own_ref}"
        if redeemed_code:
            extra += f" | redeemed={redeemed_code}"
        self._append_line(
            f"FAIL | {email} | step={step} | instance={instance or '-'} | time={ts}{extra} | error={clean_err}"
        )

    def latest_progress(self, email: str) -> tuple[str, str]:
        """Return latest saved (my_ref, redeemed) strings for `email` from ket_qua.txt."""
        with self._lock:
            target = email.casefold()
            my_ref = ""
            redeemed = ""
            passed_ref_step = False
            for row in parse_results_file(self.path):
                if row["email"].casefold() != target:
                    continue
                if row["my_ref"]:
                    my_ref = row["my_ref"]
                if row["redeemed"]:
                    redeemed = row["redeemed"]
                if row["status"] == "done" or row["step"] in POST_REF_STEPS:
                    passed_ref_step = True
            if not redeemed and passed_ref_step:
                redeemed = ALREADY_REDEEMED_SENTINEL
            return my_ref, redeemed


def parse_results_file(path: Path):
    """Parse structured DONE/CREATED/FAIL records from ket_qua.txt."""
    target = Path(path)
    content = read_text_with_recovery(target)
    if not content:
        return []
    rows = []
    for raw in content.splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 2 or parts[0] not in {"DONE", "CREATED", "FAIL"}:
            continue
        record = {
            "status": parts[0].lower(),
            "email": parts[1],
            "password": "",
            "my_ref": "",
            "redeemed": "",
            "step": "",
            "instance": "",
            "tz": "",
            "time": "",
            "note": "",
            "error": "",
            "created": parts[0] in {"DONE", "CREATED"},
        }
        for field in parts[2:]:
            if "=" not in field:
                continue
            k, _, v = field.partition("=")
            k = k.strip()
            v = v.strip()
            if v == "-":
                v = ""
            if k == "pass":
                record["password"] = v
            elif k == "created":
                if v.lower() in {"1", "true", "yes"}:
                    record["created"] = True
            elif k in record:
                record[k] = v
        if record["my_ref"] or record["step"] in POST_CREATE_STEPS:
            record["created"] = True
        rows.append(record)
    return rows


def owner_store_path_for(result_path: Path) -> Path:
    """Return vm_owners.json path paired with `result_path` (isolated in temp dirs for tests)."""
    res = Path(result_path).resolve()
    if res.parent == PROJECT.resolve():
        return TOOL / "work" / "vm_owners.json"
    return res.with_name("vm_owners.json")


class VmOwnerStore:
    """Thread-safe 1-to-1 binding between BlueStacks instances and account emails."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def _read_unlocked(self) -> dict[str, str]:
        content = read_text_with_recovery(self.path)
        if not content:
            return {}
        try:
            raw = json.loads(content)
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        return {
            str(k): str(v).strip()
            for k, v in raw.items()
            if isinstance(k, str) and isinstance(v, str) and str(v).strip()
        }

    def _write_unlocked(self, data: dict[str, str]):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self.path, json.dumps(data, indent=2, ensure_ascii=False) + "\n", backup=True)

    def load_map(self) -> dict[str, str]:
        with self._lock:
            return dict(self._read_unlocked())

    def prune_missing(self, existing_instances: set[str]):
        with self._lock:
            data = self._read_unlocked()
            cleaned = {inst: owner for inst, owner in data.items() if inst in existing_instances}
            if cleaned != data:
                self._write_unlocked(cleaned)

    def seed_from_results(self, result_logger: ResultLogger, existing_instances: set[str]):
        """Infer missing ownership for surviving VMs from ket_qua.txt without stealing."""
        with self._lock:
            data = self._read_unlocked()
            candidates_by_inst: dict[str, list[dict[str, str]]] = {}
            for row in parse_results_file(result_logger.path):
                inst = row.get("instance", "").strip()
                email = row.get("email", "").strip()
                if not inst or not email or inst not in existing_instances or inst in data:
                    continue
                candidates_by_inst.setdefault(inst, []).append(row)

            changed = False
            for inst, rows in candidates_by_inst.items():
                chosen = next((r["email"].strip() for r in rows if r.get("my_ref")), None)
                if not chosen:
                    chosen = next(
                        (
                            r["email"].strip()
                            for r in rows
                            if r.get("status") == "done"
                            or STEP_LABELS.get(r.get("step", ""), {}).get("index", 0) >= 4
                        ),
                        None,
                    )
                if chosen:
                    data[inst] = chosen
                    changed = True
            if changed:
                self._write_unlocked(data)

    def get_owner(self, instance: str) -> str | None:
        with self._lock:
            return self._read_unlocked().get(instance)

    def get_instance_for_email(self, email: str, existing_instances: set[str]) -> str | None:
        target = (email or "").strip().casefold()
        if not target:
            return None
        with self._lock:
            data = self._read_unlocked()
            for inst, owner in reversed(list(data.items())):
                if inst in existing_instances and owner.casefold() == target:
                    return inst
            return None

    def claim(self, instance: str, email: str):
        clean_email = (email or "").strip()
        if not instance or not clean_email:
            return
        with self._lock:
            data = self._read_unlocked()
            cur = data.get(instance)
            if cur and cur.casefold() != clean_email.casefold():
                raise RuntimeError(
                    f"Giả lập {instance} đang thuộc về tài khoản {cur}, không thể dùng cho {clean_email}."
                )
            if cur != clean_email:
                data[instance] = clean_email
                self._write_unlocked(data)

    def release(self, instance: str):
        with self._lock:
            data = self._read_unlocked()
            if instance in data:
                del data[instance]
                self._write_unlocked(data)


class BlueStacks:
    """Manage BlueStacks 5.22.166.1003 Android 11 (Rvc64) instances safely."""

    def __init__(self):
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\BlueStacks_nxt",
            0,
            winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
        ) as key:
            self.path = Path(winreg.QueryValueEx(key, "InstallDir")[0])
            self.version = winreg.QueryValueEx(key, "Version")[0]
            actual_data = Path(winreg.QueryValueEx(key, "UserDefinedDir")[0]).resolve()
        if actual_data != DATA.resolve():
            if (actual_data / "bluestacks.conf").is_file() and (actual_data / "Engine" / "Rvc64").is_dir():
                _set_data_root(actual_data)
            else:
                raise RuntimeError(f"Thư mục dữ liệu BlueStacks không hợp lệ: {actual_data}")
        if not CONFIG.is_file() or not TEMPLATE.is_dir():
            raise RuntimeError("Thiếu cấu hình BlueStacks (bluestacks.conf hoặc Engine/Rvc64). Hãy chạy Cấu hình BlueStacks.")
        if not str(self.version).startswith("5."):
            raise RuntimeError(
                f"Công cụ dùng mẫu Android 11 của BlueStacks 5.22.166.1003. Máy đang có {self.version}."
            )
        self.vm = self.path / "BstkVMMgr.exe"
        self.player = self.path / "HD-Player.exe"
        sdk_adb = Path(os.environ["LOCALAPPDATA"]) / "Android/Sdk/platform-tools/adb.exe"
        self.adb = sdk_adb if sdk_adb.is_file() else self.path / "HD-Adb.exe"
        self._lock = threading.RLock()

    @staticmethod
    def _prune_missing_mim_entries(organization: list[dict], *, exclude_instance: str = "") -> list[dict]:
        """Remove stale MimMetaData entries whose instance folder no longer exists on disk."""
        kept = []
        for item in organization:
            if not isinstance(item, dict):
                continue
            inst = str(item.get("InstanceName") or "").strip()
            if exclude_instance and inst == exclude_instance:
                continue
            if item.get("IsFolder") or not inst or inst == "Rvc64" or (ENGINE / inst).is_dir():
                kept.append(item)
        return kept

    _VM_RPC_RETRY_TERMS = (
        "rpc_s_call_failed",
        "0x800706be",
        "rpc_s_server_unavailable",
        "0x800706ba",
        "co_e_server_exec_failure",
        "0x80080005",
        "0x80010108",
        "callee has been disconnected",
    )

    def _vm_cmd(self, *args, timeout=60, check=True, retries: int = 3):
        """Run BstkVMMgr.exe with bounded retries when BstkSVC COM/RPC restarts or drops."""
        attempts = max(1, int(retries))
        for attempt in range(1, attempts + 1):
            try:
                return command(self.vm, *args, timeout=timeout, check=check)
            except RuntimeError as err:
                msg = str(err).casefold()
                if attempt < attempts and any(term in msg for term in self._VM_RPC_RETRY_TERMS):
                    time.sleep(1.5 * attempt)
                    continue
                raise

    def _register_vm_with_retry(self, instance: str, vm_config: Path, retries: int = 3):
        """Register a VM with BstkVMMgr, recovering cleanly if BstkSVC drops mid-RPC."""
        attempts = max(1, int(retries))
        for attempt in range(1, attempts + 1):
            try:
                self._vm_cmd("registervm", vm_config, timeout=60, retries=1)
                return
            except RuntimeError as err:
                msg = str(err).casefold()
                if attempt < attempts and any(term in msg for term in self._VM_RPC_RETRY_TERMS):
                    time.sleep(1.5 * attempt)
                    if instance in self.registered():
                        return
                    continue
                raise

    def registered(self):
        return set(re.findall(r'^"([^"]+)"\s+\{', self._vm_cmd("list", "vms"), re.MULTILINE))

    def running_vms(self):
        return set(
            re.findall(r'^"([^"]+)"\s+\{', self._vm_cmd("list", "runningvms"), re.MULTILINE)
        )

    def _close_multi_instance_manager(self) -> bool:
        """Close HD-MultiInstanceManager if running; return True if a process was stopped."""
        mgr = command(
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "Get-Process HD-MultiInstanceManager -ErrorAction SilentlyContinue "
            "| Select-Object -ExpandProperty ProcessName; exit 0",
            check=False,
        ).strip()
        if not mgr:
            return False
        command(
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "Stop-Process -Name HD-MultiInstanceManager -Force -ErrorAction SilentlyContinue; exit 0",
            check=False,
        )
        time.sleep(0.8)
        return True

    def check_idle(self, auto_close_manager: bool = True):
        running = command(self.vm, "list", "runningvms").strip()
        players = command(
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "Get-Process HD-Player -ErrorAction SilentlyContinue "
            "| Select-Object -ExpandProperty ProcessName; exit 0",
        ).strip()
        if running or players:
            detail = ", ".join(re.findall(r'"([^"]+)"', running)) or players
            raise RuntimeError(
                f"Đang có cửa sổ BlueStacks chạy ({detail}). Hãy đóng giả lập trước khi tạo mới cấu hình."
            )

        mgr = command(
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "Get-Process HD-MultiInstanceManager -ErrorAction SilentlyContinue "
            "| Select-Object -ExpandProperty ProcessName; exit 0",
        ).strip()
        if mgr:
            if not auto_close_manager:
                raise RuntimeError(
                    "Đóng BlueStacks Multi-Instance Manager trước khi tạo mới cấu hình."
                )
            self._close_multi_instance_manager()
            time.sleep(0.7)
            still = command(
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-Process HD-MultiInstanceManager -ErrorAction SilentlyContinue "
                "| Select-Object -ExpandProperty ProcessName; exit 0",
            ).strip()
            if still:
                raise RuntimeError(
                    "Không đóng được BlueStacks Multi-Instance Manager; hãy đóng thủ công trước khi tạo mới."
                )

    def numbered_instances(self):
        """Return mapping display_name -> (instance_id, adb_port)."""
        values = config_values()
        mapping = {}
        for key, value in values.items():
            if re.fullmatch(r"bst\.instance\.[^.]+\.display_name", key):
                instance = key.split(".")[2]
                if INSTANCE.fullmatch(instance):
                    port_str = values.get(f"bst.instance.{instance}.status.adb_port") or values.get(
                        f"bst.instance.{instance}.adb_port", ""
                    )
                    if port_str.isdecimal():
                        mapping[value.strip()] = (instance, int(port_str))
        return mapping

    def create(self, instance: str, display_name: str, slot: int) -> int:
        with self._lock:
            values = config_values()
            prefix = f"bst.instance.{instance}."
            ports = {
                int(value)
                for key, value in values.items()
                if key.endswith(".adb_port") and value.isdecimal()
            }
            port = next(number for number in range(5700, 6200) if number not in ports)
            choices = [
                (2, 2048, 540, 960, 240),
                (2, 3072, 540, 960, 240),
            ]
            cpus, ram, width, height, dpi = choices[slot % len(choices)]
            folder = ENGINE / instance
            metadata = json.loads(META.read_text(encoding="utf-8-sig"))
            config_before = CONFIG.read_text(encoding="utf-8-sig")
            folder.mkdir()
            registered = False
            try:
                tree = ET.parse(TEMPLATE / "Rvc64.bstk")
                machine = tree.find(f"{{{NAMESPACE}}}Machine")
                if machine is None or machine.find(f"{{{NAMESPACE}}}Snapshot") is not None:
                    raise RuntimeError("Không tìm được cấu hình Android 11 sạch để tạo instance.")
                machine.set("uuid", "{" + str(uuid.uuid4()) + "}")
                machine.set("name", instance)
                machine.attrib.pop("lastStateChange", None)
                old_to_new = {}
                disks = {
                    "fastboot.vdi": "fastboot.vdi",
                    "Root.vhd": "Root.vhd",
                    "Data.vhdx": "Data_orig.vhdx",
                }
                for disk in machine.iter(f"{{{NAMESPACE}}}HardDisk"):
                    name = disk.get("location")
                    if name not in disks:
                        raise RuntimeError("Mẫu có ổ đĩa ngoài danh sách đã kiểm tra.")
                    target = folder / name
                    shutil.copyfile(TEMPLATE / disks[name], target)
                    medium_id = str(uuid.uuid4())
                    self._vm_cmd("internalcommands", "sethduuid", target, medium_id, timeout=45)
                    old_to_new[disk.get("uuid")] = "{" + medium_id + "}"
                    disk.set("uuid", "{" + medium_id + "}")
                for image in machine.iter(f"{{{NAMESPACE}}}Image"):
                    image.set("uuid", old_to_new[image.get("uuid")])
                for adapter in machine.iter(f"{{{NAMESPACE}}}Adapter"):
                    if adapter.get("MACAddress"):
                        adapter.set("MACAddress", "080027" + uuid.uuid4().hex[:6].upper())
                for node in machine.iter(f"{{{NAMESPACE}}}CPU"):
                    node.set("count", str(cpus))
                for node in machine.iter(f"{{{NAMESPACE}}}Memory"):
                    node.set("RAMSize", str(ram))
                for name in ("Android.bstk.in", "oem_Rvc64.cfg", "root.vhd.bvs"):
                    if (TEMPLATE / name).is_file():
                        shutil.copyfile(TEMPLATE / name, folder / name)
                vm_config = folder / f"{instance}.bstk"
                tree.write(vm_config, encoding="utf-8", xml_declaration=True)
                self._register_vm_with_retry(instance, vm_config)
                registered = True

                base_prefix = "bst.instance.Rvc64."
                settings = {
                    key[len(base_prefix):]: value
                    for key, value in values.items()
                    if key.startswith(base_prefix) and not key.startswith(base_prefix + "status.")
                }
                settings.update(
                    {
                        "display_name": display_name,
                        "adb_port": str(port),
                        "status.adb_port": str(port),
                        "android_id": uuid.uuid4().hex[:16],
                        "android_google_ad_id": "",
                        "device_country_code": US_DEVICE_COUNTRY_CODE,
                        "device_carrier_code": US_DEVICE_CARRIER_CODE,
                        "cpus": str(cpus),
                        "ram": str(ram),
                        "fb_width": str(width),
                        "fb_height": str(height),
                        "dpi": str(dpi),
                        "first_boot": "1",
                        "app_launch_count": "0",
                        "google_account_logins": "",
                        "google_login_popup_shown": "0",
                        "launch_date": "",
                        "boot_duration": "-1",
                        "gl_win_height": "-1",
                        "gl_win_x": "0",
                        "gl_win_y": "0",
                    }
                )
                changes = {prefix + key: value for key, value in settings.items()}
                changes["bst.next_vm_id"] = str(int(instance.split("_")[1]) + 1)
                update_config(changes)
                entries = self._prune_missing_mim_entries(metadata["Organization"])
                metadata["Organization"] = entries
                identifier = max((item["ID"] for item in entries), default=-1) + 1
                entries.append(
                    {
                        "ID": identifier,
                        "Name": display_name,
                        "IsFolder": False,
                        "ParentFolder": -1,
                        "IsOpen": False,
                        "IsVisible": True,
                        "InstanceName": instance,
                    }
                )
                atomic_write(META, json.dumps(metadata, indent=2, ensure_ascii=False) + "\n")
                (folder / ".muse-tool").touch()
                return port
            except BaseException:
                if registered:
                    self._vm_cmd("unregistervm", instance, check=False)
                atomic_write(CONFIG, config_before)
                metadata["Organization"] = [
                    item for item in metadata["Organization"] if item.get("InstanceName") != instance
                ]
                atomic_write(META, json.dumps(metadata, indent=2, ensure_ascii=False) + "\n")
                if folder.exists():
                    folder.rename(folder.with_name(f"failed-{instance}-{uuid.uuid4().hex[:8]}"))
                raise

    def create_batch(
        self,
        count: int,
        *,
        start_tab_number: int = 1,
        tab_names: list[str] | tuple[str, ...] | None = None,
        allow_running_clones: bool = False,
        log_cb=None,
    ) -> list[tuple[str, int, int]]:
        """Safely verify template state + free disk space, then clone `count` new VMs."""
        if count <= 0:
            return []
        if allow_running_clones:
            running = self.running_vms()
            if "Rvc64" in running:
                raise RuntimeError("Instance gốc Rvc64 đang chạy; hãy đóng Rvc64 trước khi clone giả lập mới.")
            try:
                self._close_multi_instance_manager()
            except (OSError, subprocess.SubprocessError):
                pass
        else:
            self.check_idle()

        disk_need = (TEMPLATE / "Root.vhd").stat().st_size + 4 * 1024**3
        if shutil.disk_usage(DATA).free < disk_need * count:
            raise RuntimeError(f"Ổ đĩa chứa {DATA} không đủ dung lượng cho các giả lập Android mới.")

        with self._lock:
            update_config({"bst.enable_adb_access": "1", "bst.enable_adb_remote_access": "0"})
            registered = self.registered()
            values = config_values()
            next_id = int(values.get("bst.next_vm_id", "1") or "1")
            used_tabs = {
                int(name) for name in self.numbered_instances().keys() if name.isdecimal()
            }
            tab_num = max(1, int(start_tab_number))
            created: list[tuple[str, int, int]] = []
            for slot in range(count):
                if slot > 0:
                    time.sleep(0.8)
                while f"Rvc64_{next_id}" in registered or (ENGINE / f"Rvc64_{next_id}").exists():
                    next_id += 1
                chosen_tab = None
                if tab_names is not None and slot < len(tab_names):
                    cand = str(tab_names[slot]).strip()
                    if cand.isdecimal() and int(cand) >= 1 and int(cand) not in used_tabs:
                        chosen_tab = int(cand)
                if chosen_tab is None:
                    while tab_num in used_tabs:
                        tab_num += 1
                    chosen_tab = tab_num
                    tab_num += 1
                inst = f"Rvc64_{next_id}"
                port = self.create(inst, str(chosen_tab), slot)
                registered.add(inst)
                used_tabs.add(chosen_tab)
                created.append((inst, port, chosen_tab))
                if log_cb is not None:
                    log_cb(f"Đã clone giả lập mới {inst} (Tab {chosen_tab}, ADB {port}).")
                next_id += 1
            return created

    def retire(self, instance: str):
        if not INSTANCE.fullmatch(instance):
            raise RuntimeError("BlueStacks giữ instance gốc Rvc64 làm mẫu Android 11.")
        original = ENGINE / instance
        if original.is_symlink() or original.resolve().parent != ENGINE.resolve():
            raise RuntimeError("Đường dẫn instance không hợp lệ.")
        with self._lock:
            registered = self.registered()
            if instance not in registered or not original.is_dir():
                raise RuntimeError(f"Không tìm thấy instance {instance}.")
            archive = TOOL / "work" / "retired" / f"{instance}-{time.strftime('%Y%m%d-%H%M%S')}"
            archive.mkdir(parents=True, exist_ok=False)
            config_before = CONFIG.read_text(encoding="utf-8-sig")
            meta_before = META.read_text(encoding="utf-8-sig")
            (archive / "bluestacks.conf").write_text(config_before, encoding="utf-8")
            (archive / META.name).write_text(meta_before, encoding="utf-8")
            command(self.vm, "unregistervm", instance)
            try:
                original.rename(archive / instance)
                update_config({}, remove_prefix=f"bst.instance.{instance}.")
                metadata = json.loads(meta_before)
                metadata["Organization"] = [
                    item for item in metadata["Organization"] if item.get("InstanceName") != instance
                ]
                atomic_write(META, json.dumps(metadata, indent=2, ensure_ascii=False) + "\n")
            except BaseException:
                if (archive / instance).is_dir():
                    (archive / instance).rename(original)
                atomic_write(CONFIG, config_before)
                atomic_write(META, meta_before)
                command(self.vm, "registervm", original / f"{instance}.bstk")
                raise

    def _find_player_pids(self, instance: str) -> list[int]:
        """Find running HD-Player PIDs associated with `instance` via WMI or Player.log."""
        pids = set()
        # 1. Check active HD-Player PIDs on Windows
        ps_out = command(
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "Get-CimInstance Win32_Process -Filter \"Name='HD-Player.exe'\" "
            "| ForEach-Object { \"$($_.ProcessId)|$($_.CommandLine)\" }; exit 0",
            check=False,
        )
        active_pids = set()
        inst_re = re.compile(rf"--instance\s+{re.escape(instance)}\b")
        for line in ps_out.splitlines():
            if "|" not in line:
                continue
            pid_str, _, cmd = line.partition("|")
            if pid_str.strip().isdigit():
                pid = int(pid_str.strip())
                active_pids.add(pid)
                if inst_re.search(cmd):
                    pids.add(pid)

        # 2. Match remaining active PIDs via recent Player.log entries for this instance
        log_path = DATA / "Logs" / "Player.log"
        if active_pids and log_path.is_file():
            try:
                tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-4000:]
                tag_re = re.compile(rf"^\d{{4}}-\d{{2}}-\d{{2}}\s+\S+\s+(\d+)\s+\d+\s+\S+\s+{re.escape(instance)}\b")
                for line in reversed(tail):
                    m = tag_re.match(line)
                    if m:
                        pid = int(m.group(1))
                        if pid in active_pids:
                            pids.add(pid)
            except OSError:
                pass
        return sorted(pids)

    def shutdown_instance(self, instance: str, proc=None, adb_port: int | None = None):
        if not INSTANCE.fullmatch(instance):
            raise RuntimeError(f"Từ chối thao tác trên {instance}; giữ nguyên mẫu Rvc64.")

        player_pids = self._find_player_pids(instance)
        is_running = instance in self.running_vms()
        if not is_running and not player_pids and proc is None:
            return

        if adb_port is None:
            port_str = config_values().get(f"bst.instance.{instance}.adb_port", "")
            if port_str.isdecimal():
                adb_port = int(port_str)

        # 1. Disconnect ADB serial first so closing HD-Player doesn't leave stale sockets
        if adb_port is not None:
            try:
                subprocess.run(
                    [str(self.adb), "-P", str(ADB_SERVER_PORT), "disconnect", f"127.0.0.1:{adb_port}"],
                    capture_output=True,
                    timeout=8,
                    creationflags=_no_window_flags(),
                )
            except (OSError, subprocess.SubprocessError):
                pass

        # 2. Close spawned HD-Player process cleanly from Windows (avoids Android reboot -p popup)
        if proc is not None:
            try:
                proc.terminate()
                try:
                    proc.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=4)
            except (OSError, subprocess.SubprocessError):
                pass

        # 3. Stop any remaining HD-Player PID belonging specifically to this instance
        for pid in player_pids:
            try:
                subprocess.run(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-Command",
                        f"Stop-Process -Id {pid} -Force -ErrorAction SilentlyContinue",
                    ],
                    capture_output=True,
                    timeout=10,
                    creationflags=_no_window_flags(),
                )
            except (OSError, subprocess.SubprocessError):
                pass

        # 4. Ensure VM is stopped in BstkVMMgr
        if instance in self.running_vms():
            try:
                command(self.vm, "controlvm", instance, "poweroff", timeout=20, check=False)
            except (OSError, subprocess.SubprocessError):
                pass
        time.sleep(1.5)

    def delete_instance(self, instance: str, proc=None, adb_port: int | None = None):
        """Shut down and permanently delete a numbered BlueStacks instance (never Rvc64)."""
        if not INSTANCE.fullmatch(instance):
            raise RuntimeError("Chỉ được xóa instance dạng Rvc64_<số>. Không bao giờ xóa Rvc64 gốc.")
        target = ENGINE / instance
        if target.is_symlink() or (target.exists() and target.resolve().parent != ENGINE.resolve()):
            raise RuntimeError("Đường dẫn instance không hợp lệ.")

        self.shutdown_instance(instance, proc=proc, adb_port=adb_port)

        with self._lock:
            if not self.running_vms():
                try:
                    self._close_multi_instance_manager()
                except (OSError, subprocess.SubprocessError):
                    pass
            backup_dir = TOOL / "work" / "backups" / f"{instance}-{time.strftime('%Y%m%d-%H%M%S')}"
            backup_dir.mkdir(parents=True, exist_ok=True)
            config_before = CONFIG.read_text(encoding="utf-8-sig")
            meta_before = META.read_text(encoding="utf-8-sig")
            (backup_dir / "bluestacks.conf").write_text(config_before, encoding="utf-8")
            (backup_dir / META.name).write_text(meta_before, encoding="utf-8")

            if instance in self.registered():
                command(self.vm, "unregistervm", instance, timeout=30)

            update_config({}, remove_prefix=f"bst.instance.{instance}.")
            metadata = json.loads(meta_before)
            metadata["Organization"] = self._prune_missing_mim_entries(
                metadata["Organization"], exclude_instance=instance
            )
            atomic_write(META, json.dumps(metadata, indent=2, ensure_ascii=False) + "\n")

            if target.exists():
                last_err = None
                for _ in range(5):
                    try:
                        shutil.rmtree(target)
                        last_err = None
                        break
                    except OSError as err:
                        last_err = err
                        time.sleep(1.5)
                if last_err is not None:
                    raise RuntimeError(f"Đã gỡ VM khỏi danh sách nhưng chưa xóa hết thư mục {target}: {last_err}")


FORBIDDEN_MUSE_SCREEN_TERMS = (
    "waitlist",
    "join waitlist",
    "join the waitlist",
    "you're on the waitlist",
    "isn't available in your country",
    "not available in your country",
    "joined!",
    "confirm your age",
    "use a credit card",
)
EXISTING_META_ACCOUNT_TERMS = (
    "continue with your meta account",
    "we found a meta account",
    "use muse with your existing account",
    "will have access to muse",
)


def _normalize_ui_text(text: str) -> str:
    """Normalize Android UI text for reliable comparisons across apostrophes and whitespace."""
    cleaned = (text or "").replace("\u2019", "'").replace("\u2018", "'").replace("\u02bc", "'")
    return " ".join(cleaned.split()).casefold()


def parse_bounds(bounds: str) -> tuple[int, int, int, int] | None:
    """Parse Android UIAutomator bounds string '[x1,y1][x2,y2]'."""
    coords = [int(value) for value in re.findall(r"\d+", bounds or "")]
    if len(coords) != 4 or coords[0] >= coords[2] or coords[1] >= coords[3]:
        return None
    return coords[0], coords[1], coords[2], coords[3]


def muse_nodes_only(nodes: list[dict]) -> list[dict]:
    """Keep only nodes belonging to the Muse Android package."""
    return [n for n in nodes if n.get("package") == MUSE_PKG]


def muse_screen_text(nodes: list[dict]) -> str:
    """Join normalized text and content-desc across visible Muse nodes."""
    scoped = muse_nodes_only(nodes) if any(n.get("package") for n in nodes) else nodes
    parts = []
    for node in scoped:
        for key in ("text", "content-desc"):
            val = _normalize_ui_text(node.get(key) or "")
            if val:
                parts.append(val)
    return " | ".join(parts)


def is_forbidden_muse_waitlist_screen(nodes: list[dict]) -> bool:
    """Return True if Muse is currently showing a waitlist or age-verification screen."""
    muse_nodes = muse_nodes_only(nodes)
    if not muse_nodes:
        return False
    joined = muse_screen_text(muse_nodes)
    return any(term in joined for term in FORBIDDEN_MUSE_SCREEN_TERMS)


def extract_button_labels(nodes: list[dict], button_node: dict) -> list[str]:
    """Collect normalized visible labels on or inside a clickable Muse button container."""
    labels: list[str] = []
    seen: set[str] = set()

    def add_node_texts(node: dict):
        for key in ("text", "content-desc"):
            val = _normalize_ui_text(node.get(key) or "")
            if val and val not in seen:
                seen.add(val)
                labels.append(val)

    add_node_texts(button_node)
    box = parse_bounds(button_node.get("bounds", ""))
    if box is not None:
        bx1, by1, bx2, by2 = box
        for node in nodes:
            nbox = parse_bounds(node.get("bounds", ""))
            if nbox is None:
                continue
            cx = (nbox[0] + nbox[2]) // 2
            cy = (nbox[1] + nbox[3]) // 2
            if bx1 <= cx <= bx2 and by1 <= cy <= by2:
                add_node_texts(node)
    return labels


def find_safe_muse_button(
    nodes: list[dict],
    allowed_labels: set[str],
    *,
    required_screen_terms: tuple[str, ...] = (),
    forbidden_screen_terms: tuple[str, ...] = FORBIDDEN_MUSE_SCREEN_TERMS,
) -> dict | None:
    """Find an enabled Muse action button only if screen & button labels are strictly safe."""
    muse_nodes = muse_nodes_only(nodes)
    if not muse_nodes:
        return None
    joined = muse_screen_text(muse_nodes)
    if any(term in joined for term in forbidden_screen_terms):
        return None
    norm_req = tuple(_normalize_ui_text(t) for t in required_screen_terms if _normalize_ui_text(t))
    if norm_req and not any(term in joined for term in norm_req):
        return None

    norm_allowed = {_normalize_ui_text(lbl) for lbl in allowed_labels if _normalize_ui_text(lbl)}
    if not norm_allowed:
        return None

    primary_cands = [
        n for n in muse_nodes
        if n.get("resource-id") == "primary_button" and n.get("enabled", "true") != "false"
    ]
    fallback_cands = [
        n for n in muse_nodes
        if n.get("resource-id") != "primary_button"
        and n.get("enabled", "true") != "false"
        and (
            _normalize_ui_text(n.get("text") or "") in norm_allowed
            or _normalize_ui_text(n.get("content-desc") or "") in norm_allowed
        )
    ]

    for cand in primary_cands + fallback_cands:
        labels = extract_button_labels(muse_nodes, cand)
        if not labels:
            continue
        if any(bad in lbl for lbl in labels for bad in ("waitlist", "joined", "credit card")):
            continue
        if any(lbl in norm_allowed for lbl in labels):
            return cand
    return None


def find_urban_control_button(nodes: list[dict]) -> dict | None:
    """Find the central Play/Pause VPN toggle button across Urban VPN v2.2.2 and v2.3.3."""
    return next(
        (n for n in nodes if n.get("resource-id") == f"{URBAN_PKG}:id/controlButton"),
        None,
    ) or next(
        (n for n in nodes if "connect vpn" in (n.get("content-desc") or "").casefold()),
        None,
    )


def find_urban_country_node(nodes: list[dict], country: str, prefer_premium: bool = True) -> dict | None:
    """Find matching country label node in Urban VPN Locations, preferring Premium rows (★)."""
    target_norm = _normalize_ui_text(country)
    label_nodes = [
        n for n in nodes
        if n.get("resource-id") == f"{URBAN_PKG}:id/locationItemLabel"
    ]
    # Fallback for older v2.3.3 dumps where locationItemLabel id isn't used
    if not label_nodes:
        label_nodes = [
            n for n in nodes
            if (n.get("text") or "").strip() and Android.bounds_top(n.get("bounds", "")) >= 140
        ]

    premium_icons = [
        box for box in (
            parse_bounds(n.get("bounds", ""))
            for n in nodes
            if n.get("resource-id") == f"{URBAN_PKG}:id/locationItemPremiumIcon"
        )
        if box is not None
    ]

    def has_premium_badge(node: dict) -> bool:
        box = parse_bounds(node.get("bounds", ""))
        if box is None:
            return False
        y1, y2 = box[1], box[3]
        for ix1, iy1, ix2, iy2 in premium_icons:
            icy = (iy1 + iy2) // 2
            if (y1 - 28) <= icy <= (y2 + 28):
                return True
        return False

    exact = [n for n in label_nodes if _normalize_ui_text(n.get("text") or "") == target_norm]
    partial = [n for n in label_nodes if target_norm in _normalize_ui_text(n.get("text") or "")]
    candidates = exact or partial
    if not candidates:
        return None

    candidates.sort(
        key=lambda n: (
            0 if (prefer_premium and has_premium_badge(n)) else (1 if prefer_premium else 0),
            Android.bounds_top(n.get("bounds", "")),
        )
    )
    return candidates[0]


VIDEO_CHECK_PROMPT = "Tao video con meo 5s"
NO_VIDEO_NOTE = "Không tạo được video"
CAN_VIDEO_NOTE = "Tạo được video"

_VIDEO_NEGATIVE_PHRASES = (
    "khong tao duoc video",
    "khong the tao video",
    "chua tao duoc video",
    "chua the tao video",
    "khong ho tro tao video",
    "chua ho tro tao video",
    "tao video khong kha dung",
    "video khong kha dung",
    "khong kha dung o quoc gia",
    "khong kha dung o khu vuc",
    "tao anh thay the",
    "tao anh thay video",
    "can't create video",
    "cannot create video",
    "cant create video",
    "can't generate video",
    "cannot generate video",
    "cant generate video",
    "can't make video",
    "cannot make video",
    "cant make video",
    "unable to create video",
    "unable to generate video",
    "video generation is not available",
    "video generation isn't available",
    "video creation is not available",
    "video creation isn't available",
    "not available in your country",
    "not available in your region",
    "don't support video",
    "do not support video",
    "doesn't support video",
    "does not support video",
)
_VIDEO_NEGATIVE_PATTERNS = (
    re.compile(r"\b(?:tinh nang )?tao video\b.{0,35}\b(?:khong|chua)\s+kha dung\b"),
    re.compile(r"\b(?:khong|chua)\s+kha dung\b.{0,50}\b(?:quoc gia|khu vuc|vung|country|region)\b"),
    re.compile(r"\bkhong\s+tao\s+(?:them\s+)?duoc\b"),
    re.compile(r"\btao anh\b.{0,35}\bthay the\b"),
    re.compile(r"\bthu lai cung(?:\s+se)?\s+khong duoc\b"),
    re.compile(r"\bvideo\b.{0,35}\bnot available\b.{0,45}\b(?:country|region|area)\b"),
)
_VIDEO_NEGATIVE_LEAD_RE = re.compile(
    r"^\s*(?:khong|no)\b[,.\s!\u2014:-]+.{0,50}\b(?:khong|chua|can'?t|cannot|unable|not)\b.{0,25}\bvideo\b"
)
_VIDEO_POSITIVE_PATTERNS = (
    re.compile(r"(?<!khong )(?<!chua )\btao duoc video\b"),
    re.compile(r"(?<!khong )(?<!chua )\bco the tao video\b"),
    re.compile(r"^\s*co[,.\s!]+.{0,35}\bvideo\b"),
    re.compile(r"\b(?:tao )?toi da \d+ clip\b"),
    re.compile(r"\byes[,.\s!]+i can (?:create|generate|make)\b.{0,25}\bvideo\b"),
    re.compile(r"\bi can (?:create|generate|make) (?:short )?videos?\b"),
    re.compile(r"(?<!not )\b(?:creating|generating|making) (?:a )?video\b"),
    re.compile(r"(?<!khong )\bdang tao video\b"),
    re.compile(r"\blam tiep canh nay dai hon\b"),
    re.compile(r"\bthanh video dai hon\b"),
)


def _fold_vi(text: str) -> str:
    """Fold Vietnamese diacritics and apostrophes to lowercase ASCII for resilient matching."""
    cleaned = (
        (text or "")
        .replace("\u0111", "d")
        .replace("\u0110", "D")
        .replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u02bc", "'")
    )
    decomposed = unicodedata.normalize("NFD", cleaned)
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return " ".join(stripped.split()).casefold()


def classify_video_capability_reply(reply_texts: list[str]) -> str:
    """Classify Muse chat reply bubbles as 'no_video', 'can_video', or 'unknown'."""
    folded_bubbles = [_fold_vi(t) for t in reply_texts if (t or "").strip()]
    folded_bubbles = [b for b in folded_bubbles if b]
    if not folded_bubbles:
        return "unknown"
    joined = " ".join(folded_bubbles)

    if any(phrase in joined for phrase in _VIDEO_NEGATIVE_PHRASES):
        return "no_video"
    if any(pat.search(joined) for pat in _VIDEO_NEGATIVE_PATTERNS):
        return "no_video"
    for bubble in folded_bubbles:
        if any(pat.search(bubble) for pat in _VIDEO_NEGATIVE_PATTERNS):
            return "no_video"
        if _VIDEO_NEGATIVE_LEAD_RE.search(bubble):
            return "no_video"

    for bubble in folded_bubbles:
        if any(pat.search(bubble) for pat in _VIDEO_POSITIVE_PATTERNS):
            return "can_video"
    if any(pat.search(joined) for pat in _VIDEO_POSITIVE_PATTERNS):
        return "can_video"
    return "unknown"


def has_creating_video_indicator(nodes: list[dict]) -> bool:
    """Return True if Muse UI shows a live 'Creating video' indicator anywhere on screen."""
    scoped = muse_nodes_only(nodes) if any(n.get("package") for n in nodes) else nodes
    negations = (
        "not creating",
        "not generating",
        "not making",
        "can't create",
        "cannot create",
        "cant create",
        "khong dang tao",
        "khong tao",
        "khong the tao",
    )
    indicators = (
        "creating video",
        "creating a video",
        "generating video",
        "generating a video",
        "making video",
        "making a video",
        "dang tao video",
    )
    for n in scoped:
        for key in ("text", "content-desc"):
            val = _fold_vi(n.get(key) or "")
            if not val:
                continue
            if any(neg in val for neg in negations):
                continue
            if any(ind in val for ind in indicators):
                return True
    return False


def is_muse_promo_sheet(nodes: list[dict]) -> bool:
    """Return True if Muse is showing a promo/feature bottom sheet over chat."""
    scoped = muse_nodes_only(nodes) if any(n.get("package") for n in nodes) else nodes
    if not scoped:
        return False
    joined = muse_screen_text(scoped)
    if not joined:
        return False
    if any(
        term in joined
        for term in (
            "waitlist",
            "isn't available in your country",
            "not available in your country",
            "confirm your age",
            "use a credit card",
            "enter your code",
            "6-digit code",
            "verification code",
            "welcome to muse",
            "invite friends",
            "your invite code",
            "redeem referral code",
            "get started with muse",
        )
    ):
        return False
    if "connect to shop smarter" in joined or "shop smarter and faster with muse" in joined:
        return True
    if (
        "your muse now has a voice" in joined
        or "talk out loud to your muse" in joined
        or "pick your favorite voice" in joined
    ):
        return True
    labels = {
        _normalize_ui_text(n.get(key) or "")
        for n in scoped
        for key in ("text", "content-desc")
    }
    if "browse all" in labels and any(
        kw in joined
        for kw in ("walmart", "expedia", "shop and save", "book and save", "connect to shop")
    ):
        return True
    if "talk to muse" in labels and bool(labels & {"not now", "maybe later", "skip"}):
        return True
    return False


def is_muse_video_age_verify_screen(nodes: list[dict]) -> bool:
    """Return True if Muse shows a video-selfie / ID age verification gate (distinct from credit-card confirm_age)."""
    scoped = muse_nodes_only(nodes) if any(n.get("package") for n in nodes) else nodes
    if not scoped:
        return False
    if any(n.get("resource-id") == "hatch-message-input" for n in scoped):
        return False
    joined = muse_screen_text(scoped)
    if not joined:
        return False
    if any(
        term in joined
        for term in (
            "waitlist",
            "enter your code",
            "6-digit code",
            "verification code",
            "welcome to muse",
            "get started with muse",
        )
    ):
        return False
    folded = _fold_vi(joined)
    direct_phrases = (
        "video selfie",
        "selfie video",
        "video verification",
        "facial age estimation",
        "estimate your age",
        "face scan",
        "yoti",
        "xac minh tuoi bang video",
        "video tu suong",
    )
    if any(phrase in joined or phrase in folded for phrase in direct_phrases):
        return True
    age_cues = (
        "confirm your age",
        "verify your age",
        "confirm your identity",
        "age verification",
        "old enough",
        "xac minh tuoi",
    )
    video_id_cues = (
        "take a video",
        "record a video",
        "short video",
        "video",
        "selfie",
        "take a selfie",
        "upload your id",
        "upload an id",
        "government id",
        "photo id",
        "id card",
    )
    if any(cue in joined or cue in folded for cue in age_cues) and any(
        cue in joined or cue in folded for cue in video_id_cues
    ):
        return True
    return False


def classify_muse_screen(nodes: list[dict]) -> str:
    """Classify the current Muse Android screen from UIAutomator nodes."""
    muse_nodes = muse_nodes_only(nodes)
    if not muse_nodes:
        return "unknown"
    joined = muse_screen_text(muse_nodes)
    if not joined:
        return "unknown"

    if "captcha" in joined or "verify you are human" in joined or "security check" in joined:
        return "captcha"
    if is_muse_video_age_verify_screen(muse_nodes):
        return "verify_age_video"
    main_chat_ids = {
        "hatch-chat-view",
        "hatch-message-input",
        "hatch-invite-friends-button",
        "hatch-fixed-nav-bar",
        "hatch-fixed-tab-chat",
    }
    if any(n.get("resource-id") in main_chat_ids for n in muse_nodes):
        return "main_chat"
    if (
        "open side panel" in joined
        or "start voice call" in joined
        or ("invite" in joined and "chat" in joined)
        or "your invite code" in joined
        or "redeem referral code" in joined
        or "invite friends" in joined
    ):
        return "main_chat"
    if "you're on the waitlist" in joined or ("waitlist" in joined and "joined!" in joined):
        return "already_waitlisted"
    if (
        "waitlist" in joined
        or "isn't available in your country" in joined
        or "not available in your country" in joined
    ):
        return "join_waitlist"
    if "confirm your age" in joined or "use a credit card" in joined:
        return "confirm_age"
    if "get started with muse" in joined or (
        "your personal ai agent" in joined
        and "continue" in joined
        and "welcome to muse" not in joined
        and "email" not in joined
    ):
        return "get_started"

    edits = [
        n for n in muse_nodes
        if "EditText" in n.get("class", "")
        and n.get("enabled") == "true"
        and n.get("resource-id") != "hatch-message-input"
    ]
    if any(term in joined for term in EXISTING_META_ACCOUNT_TERMS) or (
        not edits
        and "continue" in joined
        and any(
            k in joined
            for k in ("use another account", "log into another account", "switch account", "create new account")
        )
    ):
        return "existing_meta_account"

    has_bday = any(_normalize_ui_text(n.get("content-desc") or "").startswith("birthday") for n in muse_nodes)
    if has_bday or "finish creating your account" in joined or (
        edits and any(k in joined for k in ("what's your name", "your name", "first name", "full name"))
    ):
        return "profile_dob"
    if any(k in joined for k in ("enter your code", "6-digit code", "verification code")):
        return "otp"
    if "welcome to muse" in joined or len([e for e in edits if e.get("password") != "true"]) == 1:
        return "email"
    return "unknown"


def _find_existing_account_continue_button(nodes: list[dict]) -> dict | None:
    """Find the enabled Continue button inside the 'Continue with your Meta Account' card."""
    safe = find_safe_muse_button(
        nodes,
        {"continue"},
        required_screen_terms=EXISTING_META_ACCOUNT_TERMS,
    )
    if safe is not None:
        return safe

    candidates: list[dict] = []
    for n in muse_nodes_only(nodes):
        if n.get("enabled", "true") == "false" or parse_bounds(n.get("bounds", "")) is None:
            continue
        labels = extract_button_labels(nodes, n)
        if not labels:
            continue
        if any(bad in lbl for lbl in labels for bad in ("create new", "waitlist", "continue with your meta account")):
            continue
        if any(lbl == "continue" or lbl.startswith("continue as ") for lbl in labels):
            candidates.append(n)
    if not candidates:
        return None
    candidates.sort(
        key=lambda n: (
            0 if Android.bounds_top(n.get("bounds", "")) >= 250 else 1,
            0 if n.get("clickable") == "true" else 1,
            Android.bounds_top(n.get("bounds", "")),
        )
    )
    return candidates[0]


def find_chrome_page_edits(nodes: list[dict]) -> list[dict]:
    """Return enabled in-page EditText fields, strictly excluding Chrome's toolbar url_bar and Muse chat."""
    edits: list[dict] = []
    for n in nodes:
        if "EditText" not in n.get("class", ""):
            continue
        if n.get("enabled", "true") == "false":
            continue
        rid = (n.get("resource-id") or "").casefold()
        if rid == "hatch-message-input":
            continue
        if any(tok in rid for tok in ("url_bar", "search_box", "omnibox")):
            continue
        if rid.startswith("com.android.chrome:id/") and Android.bounds_top(n.get("bounds", "")) < 160:
            continue
        edits.append(n)
    edits.sort(key=lambda n: Android.bounds_top(n.get("bounds", "")))
    return edits


class Android:
    """ADB + UIAutomator automation driver for a single Android 11 instance."""

    def __init__(self, adb_path: Path, port: int, *, trace: TabTraceLogger | None = None):
        self.adb = adb_path
        self.serial = f"127.0.0.1:{port}"
        self.server = ADB_SERVER_PORT
        self.muse_tap_log: list[str] = []
        self.trace = trace
        self._last_geoip: tuple[str, str, str] = ("", "", "")
        self._urban_uid_cache: str | None = None

    def _trace_action(self, name: str, **details):
        if self.trace is not None:
            self.trace.action(name, **details)

    def _reconnect_adb(self):
        command(self.adb, "-P", self.server, "disconnect", self.serial, timeout=8, check=False)
        time.sleep(0.5)
        command(self.adb, "-P", self.server, "connect", self.serial, timeout=10, check=False)

    def call(self, *args, timeout=25, check=True, retry_on_timeout: bool = True):
        try:
            return command(self.adb, "-P", self.server, "-s", self.serial, *args, timeout=timeout, check=check)
        except subprocess.TimeoutExpired:
            if not retry_on_timeout or (args and args[0] in {"install", "install-multiple", "connect", "disconnect"}):
                raise
            self._reconnect_adb()
            return command(self.adb, "-P", self.server, "-s", self.serial, *args, timeout=timeout, check=check)

    def shell(self, *args, timeout=25, check=True, retry_on_timeout: bool = True):
        return self.call(
            "shell",
            shlex.join([str(arg) for arg in args]),
            timeout=timeout,
            check=check,
            retry_on_timeout=retry_on_timeout,
        )

    def wait_boot(self):
        started = time.monotonic()
        self._trace_action("wait_boot_start")
        finish = time.monotonic() + 180
        while time.monotonic() < finish:
            try:
                if self.call("get-state", timeout=6, check=False).strip() != "device":
                    command(self.adb, "-P", self.server, "connect", self.serial, timeout=10, check=False)
                if self.shell("getprop", "sys.boot_completed", timeout=8, check=False).strip() == "1":
                    sdk = self.shell("getprop", "ro.build.version.sdk").strip()
                    if sdk != "30":
                        raise RuntimeError("ADB không trỏ tới Android 11 (SDK 30).")
                    self._trace_action("wait_boot_ok", sdk=sdk, elapsed_s=round(time.monotonic() - started, 2))
                    return
            except subprocess.TimeoutExpired:
                pass
            time.sleep(2)
        self._trace_action("wait_boot_timeout", elapsed_s=round(time.monotonic() - started, 2))
        raise RuntimeError("Hết thời gian khởi động Android 11 hoặc kết nối ADB.")

    def nodes(self):
        path = "/data/local/tmp/muse-tool-window.xml"
        try:
            self.shell("rm", "-f", path, check=False)
            self.shell("uiautomator", "dump", path, timeout=16, check=False)
            xml_txt = self.shell("cat", path, check=False)
            if not xml_txt.strip().startswith("<"):
                return []
            return [node.attrib for node in ET.fromstring(xml_txt).iter("node")]
        except (ET.ParseError, subprocess.TimeoutExpired):
            return []
        finally:
            self.shell("rm", "-f", path, check=False)

    @staticmethod
    def bounds_center(bounds: str):
        coords = [int(value) for value in re.findall(r"\d+", bounds or "")]
        if len(coords) != 4 or coords[0] >= coords[2] or coords[1] >= coords[3]:
            raise RuntimeError(f"Tọa độ nút Android không hợp lệ: {bounds!r}")
        return (coords[0] + coords[2]) // 2, (coords[1] + coords[3]) // 2

    @staticmethod
    def bounds_top(bounds: str):
        coords = [int(value) for value in re.findall(r"\d+", bounds or "")]
        return coords[1] if len(coords) == 4 else 0

    def tap_bounds(self, bounds: str, *, label: str = "", rid: str = ""):
        x, y = self.bounds_center(bounds)
        self._trace_action("tap", x=x, y=y, bounds=bounds, label=label[:60] if label else "", rid=rid)
        self.shell("input", "tap", x, y)

    def tap(self, node):
        raw_label = _normalize_ui_text(f"{node.get('text') or ''} {node.get('content-desc') or ''}")
        if "waitlist" in raw_label:
            self._trace_action("tap_blocked_waitlist", label=raw_label, bounds=node.get("bounds", ""))
            raise RuntimeError(f"Chặn bấm nhầm nút waitlist: {raw_label!r}")
        self.tap_bounds(
            node.get("bounds", ""),
            label=raw_label,
            rid=str(node.get("resource-id") or ""),
        )

    def tap_safe_muse_button(
        self,
        allowed_labels: set[str],
        *,
        required_screen_terms: tuple[str, ...] = (),
    ) -> bool:
        """Dump live UI right before tapping and refuse to click any waitlist/unexpected button."""
        nodes = self.nodes()
        btn = find_safe_muse_button(
            nodes,
            allowed_labels,
            required_screen_terms=required_screen_terms,
        )
        if not btn:
            return False
        labels = extract_button_labels(nodes, btn)
        self.muse_tap_log.append(f"{time.strftime('%H:%M:%S')} labels={labels} bounds={btn.get('bounds')}")
        self._trace_action("tap_safe_muse_button", labels=labels, bounds=btn.get("bounds"))
        self.tap(btn)
        return True

    def swipe(self, x1: int, y1: int, x2: int, y2: int, dur_ms: int = 220):
        self._trace_action("swipe", x1=x1, y1=y1, x2=x2, y2=y2, dur_ms=dur_ms)
        self.shell("input", "swipe", x1, y1, x2, y2, dur_ms)

    def input_text(self, text: str, *, secret: bool = False):
        self._trace_action("input_text", value="***" if secret else text)
        escaped = text.replace(" ", "%s")
        self.shell("input", "text", escaped)

    def _focus_and_type_text(self, edit_node: dict, text: str, *, is_password: bool = False) -> bool:
        """Tap target EditText, confirm focus on page field, type text, and verify value for non-passwords."""
        def value_present(cur_nodes) -> bool:
            compact_target = re.sub(r"[\s-]+", "", text).casefold()
            if not compact_target:
                return True
            for n in find_chrome_page_edits(cur_nodes):
                val = re.sub(r"[\s-]+", "", (n.get("text") or "")).casefold()
                if compact_target in val:
                    return True
            return False

        target_node = edit_node
        for _ in range(2):
            self.tap(target_node)
            time.sleep(0.6)
            cur = self.nodes()
            if not any(n.get("focused") == "true" for n in find_chrome_page_edits(cur)):
                self.tap(target_node)
                time.sleep(0.6)
            self.input_text(text, secret=is_password)
            time.sleep(1.0)
            if is_password:
                return True
            after = self.nodes()
            if value_present(after):
                return True
            page_edits = find_chrome_page_edits(after)
            if page_edits:
                code_match = next(
                    (
                        n for n in page_edits
                        if "code" in _normalize_ui_text((n.get("text") or "") + " " + (n.get("content-desc") or ""))
                    ),
                    None,
                )
                target_node = code_match or page_edits[0]
        return False

    def back(self):
        self._trace_action("keyevent", key="KEYCODE_BACK")
        self.shell("input", "keyevent", "KEYCODE_BACK")

    def screencap(self, dest: Path):
        dest.parent.mkdir(parents=True, exist_ok=True)
        remote = "/data/local/tmp/muse-error-screen.png"
        self.shell("screencap", "-p", remote, check=False)
        self.call("pull", remote, str(dest), timeout=15, check=False)

    def dump_ui_xml(self, dest: Path) -> bool:
        """Dump full live uiautomator XML hierarchy to `dest` without raising."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        remote = "/data/local/tmp/muse-error-window.xml"
        try:
            self.shell("rm", "-f", remote, check=False)
            self.shell("uiautomator", "dump", remote, timeout=16, check=False)
            xml_txt = self.shell("cat", remote, timeout=12, check=False)
            if xml_txt.strip().startswith("<"):
                atomic_write(dest, xml_txt)
                return True
        except (OSError, subprocess.SubprocessError):
            pass
        finally:
            try:
                self.shell("rm", "-f", remote, timeout=8, check=False)
            except (OSError, subprocess.SubprocessError):
                pass
        return False

    def capture_error_diagnostics(
        self,
        dest_base: Path,
        *,
        step: str,
        error: str,
        instance: str,
        email: str,
    ) -> dict:
        """Save error screenshot (.png), UI tree (.xml), and metadata (.meta.json)."""
        dest_base.parent.mkdir(parents=True, exist_ok=True)
        png_path = dest_base.with_suffix(".png")
        xml_path = dest_base.with_suffix(".xml")
        meta_path = dest_base.with_suffix(".meta.json")

        has_png = False
        has_xml = False
        tz = ""
        fg = ""
        try:
            self.screencap(png_path)
            has_png = png_path.is_file()
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            has_xml = self.dump_ui_xml(xml_path)
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            tz = self.get_timezone()
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            fg = self.shell("dumpsys", "window", timeout=10, check=False)
            m = re.search(r"mCurrentFocus=([^\r\n]+)", fg)
            fg = m.group(1).strip() if m else ""
        except (OSError, subprocess.SubprocessError):
            fg = ""

        cc, geo_tz, geo_ip = self._last_geoip
        meta = {
            "captured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "host_platform": platform.platform(),
            "instance": instance,
            "serial": self.serial,
            "email": email,
            "step": step,
            "error": error,
            "android_timezone": tz,
            "last_geoip": {"country_code": cc, "timezone": geo_tz, "ip": geo_ip},
            "foreground_focus": fg,
            "muse_tap_log": list(self.muse_tap_log[-25:]),
            "trace_log": str(self.trace.path) if self.trace is not None else "",
            "screenshot": png_path.name if has_png else "",
            "ui_xml": xml_path.name if has_xml else "",
        }
        try:
            atomic_write(meta_path, json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
        except OSError:
            pass
        if self.trace is not None:
            self.trace.error(
                f"ERROR_CAPTURED step={step} png={has_png} xml={has_xml} tz={tz!r} fg={fg!r} msg={error}"
            )
        return {"has_png": has_png, "png_name": png_path.name if has_png else "", "has_xml": has_xml}

    def screen_size(self) -> tuple[int, int]:
        cached = getattr(self, "_screen_size", None)
        if cached is not None:
            return cached
        out = self.shell("wm", "size", check=False)
        m = re.search(r"(\d+)\s*x\s*(\d+)", out)
        size = (int(m.group(1)), int(m.group(2))) if m else (540, 960)
        self._screen_size = size
        return size

    def ensure_apps(self, urban_apks: list[Path], muse_apk: Path):
        for pkg in (URBAN_PKG, MUSE_PKG):
            installed = self.shell("pm", "path", pkg, check=False)
            if not installed.startswith("package:"):
                if pkg == URBAN_PKG:
                    self._urban_uid_cache = None
                    self._trace_action("install_apk", pkg=pkg, files=[p.name for p in urban_apks])
                    if len(urban_apks) == 1:
                        self.call("install", "-r", urban_apks[0], timeout=110)
                    else:
                        self.call("install-multiple", "-r", *urban_apks, timeout=110)
                else:
                    self._trace_action("install_apk", pkg=pkg, files=[muse_apk.name])
                    self.call("install", "-r", muse_apk, timeout=110)
                if not self.shell("pm", "path", pkg, check=False).startswith("package:"):
                    raise RuntimeError(f"Không xác nhận được gói {pkg} sau khi cài.")
            else:
                self._trace_action("app_already_installed", pkg=pkg)
        self.suppress_muse_notifications()

    # ---------- Urban VPN ----------
    def urban_uid(self) -> str | None:
        if self._urban_uid_cache:
            return self._urban_uid_cache
        pkg = self.shell("cmd", "package", "list", "packages", "-U", URBAN_PKG, check=False)
        m = re.search(rf"package:{re.escape(URBAN_PKG)}\s+uid:(\d+)\b", pkg)
        uid = m.group(1) if m else None
        if uid:
            self._urban_uid_cache = uid
        return uid

    def vpn_connected(self, uid: str | None = None) -> bool:
        try:
            tun = self.shell("ip", "-o", "-4", "addr", "show", "tun0", timeout=8, check=False)
            if "inet " not in tun:
                return False
            uid = uid or self.urban_uid()
            if not uid:
                return False
            networks = self.shell("dumpsys", "connectivity", "--short", timeout=10, check=False)
            if "type: VPN" not in networks:
                networks = self.shell("dumpsys", "connectivity", timeout=12, check=False)
            return any(
                "type: VPN" in line
                and "state: CONNECTED/CONNECTED" in line
                and (re.search(rf"\bOwnerUid: {uid}\b", line) or "OwnerUid:" not in line)
                for line in networks.splitlines()
            )
        except subprocess.TimeoutExpired:
            self._reconnect_adb()
            return False

    def _launch_urban(self):
        out = self.shell("am", "start", "-n", f"{URBAN_PKG}/.ui.activity.MainActivity", check=False)
        if "error:" in out.casefold() or "exception" in out.casefold():
            out2 = self.shell("am", "start", "-n", f"{URBAN_PKG}/.MainActivity", check=False)
            if "error:" in out2.casefold() or "exception" in out2.casefold():
                self.shell("monkey", "-p", URBAN_PKG, "-c", "android.intent.category.LAUNCHER", "1", check=False)

    def _dismiss_urban_popups(self, nodes) -> bool:
        texts = {_normalize_ui_text(n.get("text") or "") for n in nodes}
        # 1. Android VpnService system permission dialog
        for n in nodes:
            if n.get("package", "") == "com.android.vpndialogs":
                lbl = _normalize_ui_text(n.get("text") or n.get("content-desc") or "")
                if lbl in {"ok", "allow"}:
                    self.tap(n)
                    return True

        # 2. Urban v2.2.2 TRUMods splash/community popup (never tap JOIN TELEGRAM)
        if "modded by trumods" in texts or "join telegram" in texts:
            dont_show = next(
                (
                    n for n in nodes
                    if _normalize_ui_text(n.get("text") or "") == "don't show again"
                    and n.get("checked") != "true"
                ),
                None,
            )
            if dont_show:
                self.tap(dont_show)
                time.sleep(0.3)
            close_btn = next((n for n in nodes if _normalize_ui_text(n.get("text") or "") == "close"), None)
            if close_btn:
                self.tap(close_btn)
                return True

        # 3. Plans unavailable dialog -> Close
        if "plans are unavailable" in texts:
            btn = next(
                (n for n in nodes if n.get("resource-id") == "android:id/button2"),
                None,
            ) or next((n for n in nodes if _normalize_ui_text(n.get("text") or "") == "close"), None)
            if btn:
                self.tap(btn)
                return True

        # 4. Data sharing -> Decline
        if "data sharing & market research" in texts:
            btn = next((n for n in nodes if _normalize_ui_text(n.get("text") or "") == "decline"), None)
            if btn:
                self.tap(btn)
                return True

        # 5. Onboarding controls by resource-id or safe label (never tap Safe Browsing "Agree")
        safe_ids = {
            f"{URBAN_PKG}:id/paymentContinueFree",
            f"{URBAN_PKG}:id/acceptEulaButton",
            f"{URBAN_PKG}:id/skipButton",
        }
        for n in nodes:
            if n.get("package", "") != URBAN_PKG:
                continue
            rid = n.get("resource-id") or ""
            lbl = _normalize_ui_text(n.get("text") or n.get("content-desc") or "")
            if rid in safe_ids or lbl in {"continue", "choose free", "skip", "accept", "not now", "close"}:
                self.tap(n)
                return True
        return False

    def disconnect_urban(self) -> bool:
        self._trace_action("urban_disconnect_start")
        uid = self.urban_uid()
        if not self.vpn_connected(uid):
            self._trace_action("urban_disconnect_noop")
            return False
        self._launch_urban()
        time.sleep(1.2)
        nodes: list[dict] = []
        for _ in range(5):
            nodes = self.nodes()
            if self._dismiss_urban_popups(nodes):
                time.sleep(1.2)
                continue
            break
        if self.vpn_connected(uid):
            if not nodes:
                nodes = self.nodes()
            btn = find_urban_control_button(nodes)
            if not btn:
                home_btn = next(
                    (
                        n for n in nodes
                        if n.get("resource-id") == f"{URBAN_PKG}:id/home_fragment"
                        or _normalize_ui_text(n.get("text") or "") == "home"
                    ),
                    None,
                )
                if home_btn:
                    self.tap(home_btn)
                    time.sleep(1.2)
                    nodes = self.nodes()
                    btn = find_urban_control_button(nodes)
            if btn:
                self.tap(btn)
            else:
                w, h = self.screen_size()
                self.shell("input", "tap", w // 2, int(h * 0.36))
            for _ in range(20):
                time.sleep(0.6)
                try:
                    tun = self.shell("ip", "-o", "-4", "addr", "show", "tun0", timeout=8, check=False)
                    if "inet " not in tun or not self.vpn_connected(uid):
                        self._trace_action("urban_disconnected")
                        return True
                except subprocess.TimeoutExpired:
                    self._reconnect_adb()
            raise RuntimeError("Không ngắt được kết nối Urban VPN.")
        return True

    def _select_urban_country_row(
        self,
        country: str,
        prefer_premium: bool = True,
        initial_nodes: list[dict] | None = None,
    ) -> dict:
        target_low = _normalize_ui_text(country)
        for attempt_idx in range(3):
            if attempt_idx == 0 and initial_nodes:
                nodes = initial_nodes
            else:
                if attempt_idx > 0:
                    self._launch_urban()
                    time.sleep(1.2)
                nodes = self.nodes()

            if self._dismiss_urban_popups(nodes):
                time.sleep(1.2)
                nodes = self.nodes()

            already_on_locs = any(
                n.get("resource-id") in {
                    f"{URBAN_PKG}:id/search_button",
                    f"{URBAN_PKG}:id/search_src_text",
                    f"{URBAN_PKG}:id/locationItemLabel",
                }
                for n in nodes
            )
            if not already_on_locs:
                loc_tab = (
                    next((n for n in nodes if n.get("resource-id") == f"{URBAN_PKG}:id/locations_fragment"), None)
                    or next((n for n in nodes if _normalize_ui_text(n.get("text") or "") == "locations"), None)
                    or next((n for n in nodes if _normalize_ui_text(n.get("text") or "") == "change"), None)
                )
                if loc_tab:
                    self.tap(loc_tab)
                    time.sleep(1.2)
                    nodes = self.nodes()
                    if self._dismiss_urban_popups(nodes):
                        time.sleep(1.0)
                        nodes = self.nodes()

            close_search = next(
                (
                    n for n in nodes
                    if n.get("resource-id") == f"{URBAN_PKG}:id/search_close_btn"
                    or _normalize_ui_text(n.get("content-desc") or "") == "clear query"
                ),
                None,
            )
            if close_search:
                self.tap(close_search)
                time.sleep(0.4)
                nodes = self.nodes()

            edit = (
                next((n for n in nodes if n.get("resource-id") == f"{URBAN_PKG}:id/search_src_text"), None)
                or next((n for n in nodes if "EditText" in n.get("class", "")), None)
            )
            if edit is None:
                search_btn = next(
                    (
                        n for n in nodes
                        if n.get("resource-id") == f"{URBAN_PKG}:id/search_button"
                        or _normalize_ui_text(n.get("content-desc") or "") == "search"
                        or (
                            n.get("class", "").endswith(".Button")
                            and self.bounds_top(n.get("bounds", "")) < 150
                            and n.get("resource-id") != f"{URBAN_PKG}:id/menuButton"
                        )
                    ),
                    None,
                )
                if search_btn:
                    self.tap(search_btn)
                    time.sleep(0.7)
                    nodes = self.nodes()
                    edit = (
                        next((n for n in nodes if n.get("resource-id") == f"{URBAN_PKG}:id/search_src_text"), None)
                        or next((n for n in nodes if "EditText" in n.get("class", "")), None)
                    )

            if edit is not None:
                cur_query = _normalize_ui_text(edit.get("text") or "")
                if cur_query and cur_query != target_low and "search" not in cur_query:
                    close_again = next(
                        (
                            n for n in nodes
                            if n.get("resource-id") == f"{URBAN_PKG}:id/search_close_btn"
                            or _normalize_ui_text(n.get("content-desc") or "") == "clear query"
                        ),
                        None,
                    )
                    if close_again:
                        self.tap(close_again)
                        time.sleep(0.4)
                self.tap(edit)
                time.sleep(0.25)
                self.input_text(country)
                time.sleep(1.0)
            else:
                time.sleep(0.8)

            for poll_idx in range(2):
                nodes = self.nodes()
                target = find_urban_country_node(nodes, country, prefer_premium=prefer_premium)
                if target is not None:
                    return target
                if poll_idx == 0:
                    time.sleep(1.2)
            # Dismiss soft keyboard if list was hidden beneath it, then check once more
            self.back()
            time.sleep(0.7)
            nodes = self.nodes()
            target = find_urban_country_node(nodes, country, prefer_premium=prefer_premium)
            if target is not None:
                return target

        raise RuntimeError(f"Không tìm thấy quốc gia {country} trong Urban VPN.")

    def connect_urban_country(self, country: str, prefer_premium: bool = True, max_attempts: int = 2):
        self._trace_action("urban_connect_start", country=country, prefer_premium=prefer_premium)
        uid = self.urban_uid()

        for attempt_idx in range(max(1, max_attempts)):
            if attempt_idx == 0:
                already_in_urban = self.disconnect_urban()
                if not already_in_urban:
                    self._launch_urban()
                    time.sleep(1.5)
            else:
                self._trace_action("urban_connect_retry", country=country, attempt=attempt_idx + 1)
                self.shell("am", "force-stop", URBAN_PKG, check=False)
                time.sleep(0.8)
                self._launch_urban()
                time.sleep(1.8)

            nodes: list[dict] = []
            for _ in range(10):
                nodes = self.nodes()
                texts = {_normalize_ui_text(n.get("text") or "") for n in nodes}
                if self._dismiss_urban_popups(nodes):
                    time.sleep(1.3)
                    continue
                has_home_or_locs = (
                    find_urban_control_button(nodes) is not None
                    or "locations" in texts
                    or any(n.get("resource-id") == f"{URBAN_PKG}:id/locations_fragment" for n in nodes)
                )
                if has_home_or_locs:
                    break
                time.sleep(1.2)

            target = self._select_urban_country_row(
                country,
                prefer_premium=prefer_premium,
                initial_nodes=nodes,
            )
            self.tap(target)

            connect_started_at = time.monotonic()
            attempt_deadline = connect_started_at + 28.0
            re_tapped = False
            last_ui_check = 0.0
            first_ui_delay = 1.4

            while time.monotonic() < attempt_deadline:
                try:
                    if self.vpn_connected(uid):
                        time.sleep(0.8)
                        self._trace_action("urban_connected", country=country, prefer_premium=prefer_premium)
                        return

                    now = time.monotonic()
                    elapsed_since_tap = now - connect_started_at
                    if elapsed_since_tap >= first_ui_delay and (now - last_ui_check) >= 2.2:
                        last_ui_check = now
                        nodes = self.nodes()
                        if self._dismiss_urban_popups(nodes):
                            # Give Urban VPN a fresh 11s window after dismissing VpnService OK or popups
                            connect_started_at = time.monotonic()
                            attempt_deadline = max(attempt_deadline, connect_started_at + 26.0)
                            last_ui_check = connect_started_at
                            time.sleep(1.0)
                            continue
                        if not re_tapped and (time.monotonic() - connect_started_at) >= 11.0:
                            timer_node = next((n for n in nodes if n.get("resource-id") == f"{URBAN_PKG}:id/timerView"), None)
                            timer_val = (timer_node.get("text") or "").strip() if timer_node else ""
                            btn = find_urban_control_button(nodes)
                            if btn and (not timer_node or timer_val in {"", "00:00"}):
                                self.tap(btn)
                                re_tapped = True
                                connect_started_at = time.monotonic()
                                last_ui_check = connect_started_at
                except subprocess.TimeoutExpired:
                    self._reconnect_adb()
                time.sleep(0.8)

        raise RuntimeError(f"Urban VPN không kết nối được tới {country}.")

    # ---------- US Timezone Sync ----------
    def get_timezone(self) -> str:
        """Read current Android system timezone property."""
        return self.shell("getprop", "persist.sys.timezone", timeout=8, check=False).strip()

    def query_geoip(self) -> tuple[str, str, str]:
        """Query GeoIP from inside Android and return (country_code, timezone, ip)."""
        nc_cmd = (
            'printf "GET /json?fields=status,countryCode,timezone,query HTTP/1.0\\r\\n'
            'Host: ip-api.com\\r\\n\\r\\n" | toybox nc -w 5 ip-api.com 80'
        )
        raw = self.shell("sh", "-c", nc_cmd, timeout=10, check=False)
        cc, tz, ip = parse_geoip_info(raw)
        if not cc and not tz:
            wget_raw = self.shell(
                "sh",
                "-c",
                'wget -qO- -T 5 "http://ip-api.com/json?fields=status,countryCode,timezone,query" 2>/dev/null || true',
                timeout=10,
                check=False,
            )
            cc, tz, ip = parse_geoip_info(wget_raw)
        self._last_geoip = (cc, tz, ip)
        self._trace_action("geoip", cc=cc, tz=tz, ip=ip)
        return cc, tz, ip

    def detect_vpn_us_timezone(self) -> str:
        """Query GeoIP from inside Android (over VPN tun0) and return normalized US timezone."""
        cc, tz, _ip = self.query_geoip()
        if cc == "US" and is_us_timezone(tz):
            return normalize_us_timezone(tz)
        return DEFAULT_US_TIMEZONE

    def set_timezone(self, tz: str) -> str:
        """Disable auto timezone and apply normalized US timezone cleanly via non-root ADB."""
        target = normalize_us_timezone(tz)
        self.shell("settings", "put", "global", "auto_time_zone", "0", check=False)
        cur = self.get_timezone()
        if is_us_timezone(cur) and normalize_us_timezone(cur) == target:
            return cur
        self.shell("setprop", "persist.sys.timezone", target, check=False)
        self.shell("service", "call", "alarm", "3", "s16", target, check=False)
        actual = self.get_timezone()
        if not is_us_timezone(actual):
            raise RuntimeError(
                f"Không đổi được múi giờ Android sang US ({target}); hiện tại vẫn là {actual or 'trống'}."
            )
        return actual

    def ensure_us_timezone(
        self,
        *,
        match_vpn_ip: bool = True,
        emit=None,
        force_stop_muse: bool = True,
        require_us_ip: bool = True,
    ) -> str:
        """Ensure Android runs on a US timezone matching connected US VPN IP before opening Muse."""
        target = DEFAULT_US_TIMEZONE
        if match_vpn_ip:
            cc, tz, ip = self.query_geoip()
            if require_us_ip and cc and cc != "US":
                for retry_idx, pref_prem in enumerate((True, False), 1):
                    if emit:
                        emit(step_label=f"VPN lọt IP {cc} ({ip or '?'}) — kết nối lại US lần {retry_idx}...")
                    self.connect_urban_country("United States", prefer_premium=pref_prem)
                    cc, tz, ip = self.query_geoip()
                    if not cc or cc == "US":
                        break
                if cc and cc != "US":
                    raise RuntimeError(
                        f"Urban VPN bị lọt IP ngoài Mỹ ({cc} / {ip or 'unknown'}), đã dừng để tránh Muse gắn cờ vùng Việt Nam."
                    )
            if cc == "US" and is_us_timezone(tz):
                target = normalize_us_timezone(tz)
        before = self.get_timezone()
        actual = self.set_timezone(target)
        if force_stop_muse and before != actual:
            self.shell("am", "force-stop", MUSE_PKG, check=False)
        self._trace_action("ensure_us_timezone", before=before, target=target, actual=actual)
        if emit:
            emit(vpn_timezone=actual)
        return actual

    # ---------- Muse Signup Flow ----------
    def handle_existing_meta_account(self, email: str = "") -> str:
        """Handle 'Continue with your Meta Account' saved-account screen safely."""
        nodes = muse_nodes_only(self.nodes())
        if classify_muse_screen(nodes) != "existing_meta_account":
            return ""

        joined = muse_screen_text(nodes)
        visible_emails = re.findall(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", joined)
        target_email = (email or "").strip().casefold()
        if target_email and visible_emails and target_email not in {e.casefold() for e in visible_emails}:
            switch_terms = ("use another account", "log into another account", "switch account", "create new account")
            switch_btn = None
            for n in nodes:
                if n.get("enabled", "true") == "false" or parse_bounds(n.get("bounds", "")) is None:
                    continue
                labels = extract_button_labels(nodes, n)
                if any(term in lbl for lbl in labels for term in switch_terms):
                    switch_btn = n
                    if n.get("clickable") == "true":
                        break
            if switch_btn is None:
                raise RuntimeError(
                    f"Màn hình Continue with your Meta Account hiển thị email khác ({', '.join(visible_emails)}) nhưng không thấy nút đổi tài khoản."
                )
            self.tap(switch_btn)
            time.sleep(2.0)
            return "switched"

        btn = _find_existing_account_continue_button(nodes)
        w, h = self.screen_size()
        box = parse_bounds(btn.get("bounds", "")) if btn else None
        if btn is None or box is None or box[3] > int(h * 0.80):
            self.swipe(w // 2, int(h * 0.72), w // 2, int(h * 0.40), 250)
            time.sleep(0.8)
            nodes = muse_nodes_only(self.nodes())
            btn = _find_existing_account_continue_button(nodes)
        if btn is None:
            raise RuntimeError("Thấy màn hình Continue with your Meta Account nhưng không tìm được nút Continue.")
        self.tap(btn)
        time.sleep(3.0)
        return "continued"

    def fill_muse_email(self, email: str):
        self.shell("am", "start", "-n", f"{MUSE_PKG}/.main.AuraMainActivity")
        deadline = time.monotonic() + 50
        while time.monotonic() < deadline:
            screen = muse_nodes_only(self.nodes())
            stage = classify_muse_screen(screen)
            if stage in {"main_chat", "get_started", "confirm_age", "verify_age_video", "join_waitlist", "already_waitlisted"}:
                raise RuntimeError(f"Muse đã qua bước điền email (trạng thái hiện tại: {stage}).")
            if stage == "existing_meta_account":
                action = self.handle_existing_meta_account(email)
                if action == "continued":
                    return
                if action == "switched":
                    time.sleep(1.5)
                    continue
            editable = [
                n for n in screen
                if n.get("class") == "android.widget.EditText"
                and n.get("password") != "true"
                and n.get("enabled") == "true"
                and n.get("resource-id") != "hatch-message-input"
            ]
            if len(editable) == 1:
                field = editable[0]
                if (field.get("text") or "").strip().casefold() != email.casefold():
                    self.tap(field)
                    time.sleep(0.4)
                    self.input_text(email)
                    time.sleep(1.0)
                    screen = muse_nodes_only(self.nodes())
                if not any((n.get("text") or "").strip().casefold() == email.casefold() for n in screen):
                    raise RuntimeError("Muse chưa hiển thị đúng email sau khi điền.")
                if not self.tap_safe_muse_button({"continue", "next"}, required_screen_terms=(email,)):
                    raise RuntimeError("Không tìm thấy nút Continue an toàn ở màn hình điền email.")
                return
            if is_forbidden_muse_waitlist_screen(screen):
                raise RuntimeError("Muse đang ở màn hình waitlist/xác minh tuổi thay vì màn hình nhập email.")
            time.sleep(2)
        raise RuntimeError("Không thấy ô nhập email trên màn hình Welcome to Muse.")

    def submit_muse_otp(self, account: Account, before_uids: set[str], emit=None):
        deadline = time.monotonic() + 35
        otp_field = None
        while time.monotonic() < deadline:
            nodes = muse_nodes_only(self.nodes())
            joined = muse_screen_text(nodes)
            stage = classify_muse_screen(nodes)
            if stage == "captcha" or "captcha" in joined or "verify you are human" in joined:
                raise RuntimeError("Muse yêu cầu xác minh CAPTCHA.")
            if "registration blocked" in joined:
                raise RuntimeError("Meta chặn đăng ký (Registration Blocked) với email/IP này.")
            if stage in {
                "existing_meta_account",
                "profile_dob",
                "main_chat",
                "get_started",
                "confirm_age",
                "verify_age_video",
                "join_waitlist",
                "already_waitlisted",
            }:
                return ""
            if "enter your code" in joined or "6-digit code" in joined:
                otp_field = next(
                    (
                        n for n in nodes
                        if "EditText" in n.get("class", "")
                        and n.get("resource-id") != "hatch-message-input"
                    ),
                    None,
                )
                if otp_field:
                    break
            time.sleep(1.5)
        if not otp_field:
            raise RuntimeError("Không chuyển sang màn hình nhập OTP trên Muse.")

        otp, _, _, _ = wait_for_new_otp(account, before_uids, timeout=120, interval=4)
        if emit:
            emit(signup_otp=otp)
        self.tap(otp_field)
        time.sleep(0.4)
        self.input_text(otp)
        time.sleep(1.5)

        nodes = muse_nodes_only(self.nodes())
        joined = muse_screen_text(nodes)
        if is_forbidden_muse_waitlist_screen(nodes) or not any(
            k in joined for k in ("enter your code", "6-digit code", "verification code")
        ):
            time.sleep(2.5)
            return otp

        self.tap_safe_muse_button(
            {"confirm", "continue", "next"},
            required_screen_terms=("enter your code", "6-digit code", "verification code"),
        )
        time.sleep(4)
        return otp

    def fill_muse_name_and_dob(self, emit=None, email: str = ""):
        deadline = time.monotonic() + 45
        existing_acc_taps = 0
        while time.monotonic() < deadline:
            nodes = muse_nodes_only(self.nodes())
            joined = muse_screen_text(nodes)
            stage = classify_muse_screen(nodes)

            if stage == "captcha" or "captcha" in joined or "verify you are human" in joined:
                raise RuntimeError("Muse yêu cầu xác minh CAPTCHA.")
            if "registration blocked" in joined:
                raise RuntimeError("Meta chặn đăng ký (Registration Blocked) với email/IP này.")

            if (
                stage in {"main_chat", "confirm_age", "verify_age_video", "join_waitlist", "already_waitlisted", "get_started"}
                or is_forbidden_muse_waitlist_screen(nodes)
                or "get started with muse" in joined
            ):
                return

            if stage == "existing_meta_account":
                if existing_acc_taps >= 2:
                    raise RuntimeError(
                        "Đã bấm Continue trên màn hình Continue with your Meta Account nhưng Muse không chuyển bước."
                    )
                self.handle_existing_meta_account(email)
                existing_acc_taps += 1
                time.sleep(2.0)
                continue

            # Handle Name screen if Muse asks for Name before/after DOB (never type into chat box)
            edits = [
                n for n in nodes
                if "EditText" in n.get("class", "")
                and n.get("enabled") == "true"
                and n.get("resource-id") != "hatch-message-input"
            ]
            if edits and any(k in joined for k in ("what's your name", "your name", "first name", "full name")) and "birthday" not in joined:
                first = random.choice(FIRST_NAMES)
                last = random.choice(LAST_NAMES)
                full_name = f"{first} {last}"
                if len(edits) >= 2:
                    self.tap(edits[0])
                    time.sleep(0.3)
                    self.input_text(first)
                    self.tap(edits[1])
                    time.sleep(0.3)
                    self.input_text(last)
                else:
                    self.tap(edits[0])
                    time.sleep(0.3)
                    self.input_text(full_name)
                if emit:
                    emit(full_name=full_name)
                time.sleep(0.8)
                self.tap_safe_muse_button(
                    {"continue", "next", "confirm"},
                    required_screen_terms=("what's your name", "your name", "first name", "full name"),
                )
                time.sleep(3)
                continue

            # Handle Birthday screen ("Finish creating your account")
            bday_btn = next(
                (n for n in nodes if (n.get("content-desc") or "").casefold().startswith("birthday")),
                None,
            )
            if bday_btn:
                dob_str = self._pick_random_dob_over_19(bday_btn)
                if emit and dob_str:
                    emit(dob=dob_str)
                tapped = self.tap_safe_muse_button(
                    {"confirm", "continue", "next"},
                    required_screen_terms=("birthday", "finish creating your account"),
                )
                if not tapped:
                    cur = muse_nodes_only(self.nodes())
                    cur_txt = muse_screen_text(cur)
                    cur_stage = classify_muse_screen(cur)
                    if (
                        cur_stage in {"main_chat", "confirm_age", "verify_age_video", "join_waitlist", "already_waitlisted", "get_started"}
                        or is_forbidden_muse_waitlist_screen(cur)
                        or "get started with muse" in cur_txt
                    ):
                        return
                    raise RuntimeError("Không thấy nút Confirm an toàn trên màn hình chọn ngày sinh.")
                time.sleep(6)

                # Fail immediately on Registration Blocked; otherwise retry once if "Something went wrong"
                after = muse_nodes_only(self.nodes())
                after_txt = muse_screen_text(after)
                if "registration blocked" in after_txt:
                    raise RuntimeError("Meta chặn đăng ký (Registration Blocked) với email/IP này.")
                if "something went wrong" in after_txt:
                    ok_btn = next((n for n in after if (n.get("text") or "").strip().casefold() == "ok"), None)
                    if ok_btn:
                        self.tap(ok_btn)
                        time.sleep(2)
                        retry_nodes = muse_nodes_only(self.nodes())
                        retry_txt = muse_screen_text(retry_nodes)
                        retry_stage = classify_muse_screen(retry_nodes)
                        if (
                            retry_stage in {"main_chat", "confirm_age", "verify_age_video", "join_waitlist", "already_waitlisted", "get_started"}
                            or is_forbidden_muse_waitlist_screen(retry_nodes)
                            or "get started with muse" in retry_txt
                        ):
                            return
                        if self.tap_safe_muse_button(
                            {"confirm"},
                            required_screen_terms=("birthday", "finish creating your account"),
                        ):
                            time.sleep(6)
                return

            time.sleep(2)
        raise RuntimeError("Không thấy màn hình nhập tên hoặc ngày sinh trên Muse.")

    def _pick_random_dob_over_19(self, bday_btn):
        target_year = random.randint(1996, 2004)
        self.tap(bday_btn)
        time.sleep(1.5)
        nodes = self.nodes()
        month_sb = next((n for n in nodes if (n.get("content-desc") or "").casefold() == "month"), None)
        day_sb = next((n for n in nodes if (n.get("content-desc") or "").casefold() == "day"), None)
        year_sb = next((n for n in nodes if (n.get("content-desc") or "").casefold() == "year"), None)
        done_btn = next((n for n in nodes if (n.get("text") or "").strip().casefold() == "done"), None)

        if month_sb:
            mx, my = self.bounds_center(month_sb["bounds"])
            for _ in range(random.randint(1, 6)):
                self.swipe(mx, my - 90, mx, my + 90, 180)
                time.sleep(0.2)
        if day_sb:
            dx, dy = self.bounds_center(day_sb["bounds"])
            for _ in range(random.randint(1, 5)):
                self.swipe(dx, dy + 85, dx, dy - 85, 180)
                time.sleep(0.2)
        if year_sb:
            yx, yy = self.bounds_center(year_sb["bounds"])
            # From 2026, swipe down roughly 9-11 times to land around 1996-2004
            for _ in range(8):
                self.swipe(yx, yy - 105, yx, yy + 105, 160)
                time.sleep(0.18)

        if done_btn:
            self.tap(done_btn)
        time.sleep(1.0)

        for _ in range(10):
            cur_nodes = self.nodes()
            cur_btn = next(
                (n for n in cur_nodes if (n.get("content-desc") or "").casefold().startswith("birthday")),
                None,
            )
            desc = (cur_btn.get("content-desc") or "") if cur_btn else ""
            m = re.search(r"(\d{4})$", desc)
            if m:
                yr = int(m.group(1))
                if 1995 <= yr <= 2005:
                    return desc.replace("Birthday,", "").strip()
                self.tap(cur_btn)
                time.sleep(1.0)
                pnodes = self.nodes()
                ysb = next((n for n in pnodes if (n.get("content-desc") or "").casefold() == "year"), None)
                dbtn = next((n for n in pnodes if (n.get("text") or "").strip().casefold() == "done"), None)
                if not ysb:
                    break
                yx, yy = self.bounds_center(ysb["bounds"])
                steps = max(1, abs(target_year - yr) // 3)
                for _ in range(min(steps, 15)):
                    if yr < target_year:
                        self.swipe(yx, yy + 75, yx, yy - 85, 220)
                    else:
                        self.swipe(yx, yy - 75, yx, yy + 85, 220)
                    time.sleep(0.15)
                if dbtn:
                    self.tap(dbtn)
                time.sleep(0.9)
            else:
                break
        return ""

    def dismiss_muse_promo_sheet(self, nodes: list[dict] | None = None, attempts: int = 4) -> bool:
        """Dismiss Muse promo/feature bottom sheets if present; never tap Connect, Browse all, Talk to Muse, or Learn more."""
        cur_nodes = nodes if nodes is not None else self.nodes()
        if not is_muse_promo_sheet(cur_nodes):
            return False

        safe_close_labels = {"close", "dismiss", "not now", "skip", "no thanks", "maybe later"}
        tapped_close_bounds: set[str] = set()
        tried_back = False
        max_attempts = max(1, attempts)
        for attempt_idx in range(max_attempts):
            if not is_muse_promo_sheet(cur_nodes):
                return True
            scoped = muse_nodes_only(cur_nodes) if any(n.get("package") for n in cur_nodes) else cur_nodes
            close_btn = next(
                (
                    n for n in scoped
                    if parse_bounds(n.get("bounds", "")) is not None
                    and (n.get("bounds") or "") not in tapped_close_bounds
                    and any(
                        _normalize_ui_text(n.get(key) or "") in safe_close_labels
                        for key in ("text", "content-desc")
                    )
                ),
                None,
            )
            did_back_this_step = False
            if close_btn is not None:
                tapped_close_bounds.add(close_btn.get("bounds") or "")
                self.tap(close_btn)
            elif not tried_back:
                tried_back = True
                did_back_this_step = True
                self.back()
            elif attempt_idx < max_attempts - 1:
                w, h = self.screen_size()
                self.swipe(w // 2, int(h * 0.22), w // 2, int(h * 0.88), 260)
            else:
                w, h = self.screen_size()
                self.swipe(w // 2, int(h * 0.22), w // 2, int(h * 0.90), 180)
                time.sleep(0.4)
                did_back_this_step = True
                self.back()

            time.sleep(1.0)
            cur_nodes = self.nodes()
            if (
                did_back_this_step
                and not muse_nodes_only(cur_nodes)
                and (not cur_nodes or any(n.get("package") for n in cur_nodes))
            ):
                self.shell("am", "start", "-n", f"{MUSE_PKG}/.main.AuraMainActivity")
                time.sleep(1.5)
                cur_nodes = self.nodes()
            if not is_muse_promo_sheet(cur_nodes):
                return True
        return True

    def detect_muse_state(self, timeout: int = 35):
        deadline = time.monotonic() + timeout
        retried_err = 0
        relaunch_done = False
        handled_existing = False
        missing_since = None
        onboarding_stage = ""
        onboarding_hits = 0
        while time.monotonic() < deadline:
            time.sleep(2)
            nodes = muse_nodes_only(self.nodes())
            if not nodes:
                onboarding_stage = ""
                onboarding_hits = 0
                if missing_since is None:
                    missing_since = time.monotonic()
                if time.monotonic() - missing_since >= 8 and not relaunch_done:
                    self.shell("am", "start", "-n", f"{MUSE_PKG}/.main.AuraMainActivity")
                    relaunch_done = True
                continue
            missing_since = None
            if self.dismiss_muse_promo_sheet(nodes):
                onboarding_stage = ""
                onboarding_hits = 0
                continue

            joined = muse_screen_text(nodes)
            if "registration blocked" in joined:
                raise RuntimeError("Meta chặn đăng ký (Registration Blocked) với email/IP này.")
            if "something went wrong" in joined and retried_err < 2:
                ok_btn = next((n for n in nodes if _normalize_ui_text(n.get("text") or "") == "ok"), None)
                if ok_btn:
                    onboarding_stage = ""
                    onboarding_hits = 0
                    self.tap(ok_btn)
                    retried_err += 1
                    time.sleep(2)
                    continue

            stage = classify_muse_screen(nodes)
            if stage in {"captcha", "verify_age_video", "already_waitlisted", "join_waitlist", "confirm_age", "main_chat", "get_started"}:
                self._trace_action("detect_muse_state", stage=stage)
                return stage, nodes
            if stage in {"email", "otp", "profile_dob"}:
                if stage == onboarding_stage:
                    onboarding_hits += 1
                else:
                    onboarding_stage = stage
                    onboarding_hits = 1
                if onboarding_hits >= 2:
                    self._trace_action("detect_muse_state", stage=stage)
                    return stage, nodes
                continue
            onboarding_stage = ""
            onboarding_hits = 0
            if stage == "existing_meta_account" and not handled_existing:
                self.handle_existing_meta_account()
                handled_existing = True
                time.sleep(2.0)
                continue
        return "unknown", []

    def detect_resume_stage(self, timeout: int = 25) -> str:
        """Open Muse and detect which onboarding/post-onboarding stage the account is already on."""
        self.shell("am", "start", "-n", f"{MUSE_PKG}/.main.AuraMainActivity")
        time.sleep(3)
        deadline = time.monotonic() + timeout
        retried_err = False
        first_poll = True
        while time.monotonic() < deadline:
            if not first_poll:
                time.sleep(2)
            first_poll = False
            nodes = muse_nodes_only(self.nodes())
            if not nodes:
                continue
            if self.dismiss_muse_promo_sheet(nodes):
                continue
            stage = classify_muse_screen(nodes)
            if stage != "unknown":
                self._trace_action("detect_resume_stage", stage=stage)
                return stage
            joined = muse_screen_text(nodes)
            if "something went wrong" in joined and not retried_err:
                ok_btn = next((n for n in nodes if _normalize_ui_text(n.get("text") or "") == "ok"), None)
                if ok_btn:
                    self.tap(ok_btn)
                    retried_err = True
                    time.sleep(2)
        return "email"

    def bypass_muse_to_main_chat(
        self,
        max_retries: int = DEFAULT_MAX_RETRIES,
        emit=None,
        stop_event=None,
        initial_state: str | None = None,
        account: Account | None = None,
    ):
        if initial_state:
            state = initial_state
        else:
            state, _ = self.detect_muse_state(timeout=30)
        if emit:
            emit(muse_state=state)
        if state == "main_chat":
            return
        if state == "captcha":
            raise RuntimeError("Muse yêu cầu xác minh CAPTCHA.")
        if state == "verify_age_video":
            raise AccountVerificationRequired(VIDEO_AGE_VERIFY_MSG)

        already_waitlist_hits = 1 if state == "already_waitlisted" else 0
        country_pick_idx = 0
        last_non_us = None
        attempt = 0
        email_recovery_count = 0
        dob_recovery_count = 0

        def pick_next_country() -> str:
            nonlocal country_pick_idx, last_non_us
            if country_pick_idx % 2 == 0:
                choice = "United States"
            else:
                pool = [c for c in NON_US_COUNTRIES if c != last_non_us] or NON_US_COUNTRIES
                choice = random.choice(pool)
                last_non_us = choice
            country_pick_idx += 1
            return choice

        def connect_next_vpn():
            nonlocal last_non_us
            country = pick_next_country()
            if country == "United States":
                if emit:
                    emit(vpn_country=country, vpn_attempt=attempt)
                self.connect_urban_country(country)
                self.ensure_us_timezone(match_vpn_ip=True, emit=emit, force_stop_muse=False)
                return

            candidates = [country] + [c for c in NON_US_COUNTRIES if c != country]
            last_err: Exception | None = None
            for cand in candidates[:3]:
                if emit:
                    emit(vpn_country=cand, vpn_attempt=attempt)
                try:
                    self.connect_urban_country(cand)
                    last_non_us = cand
                    return
                except RuntimeError as err:
                    last_err = err
                    self._trace_action("urban_country_fallback", failed_country=cand, error=str(err))
            if last_err is not None:
                raise last_err

        while True:
            while state != "get_started":
                if stop_event is not None and stop_event.is_set():
                    raise CancelledError("Đã dừng theo yêu cầu người dùng.")
                if state == "captcha":
                    raise RuntimeError("Muse yêu cầu xác minh CAPTCHA.")
                if state == "verify_age_video":
                    raise AccountVerificationRequired(VIDEO_AGE_VERIFY_MSG)
                if state == "already_waitlisted":
                    if already_waitlist_hits >= 2:
                        raise RuntimeError(
                            "Server Meta tự trả trạng thái You're on the waitlist (Joined!) qua 2 lần đổi IP liên tiếp (tool không bấm nút Join waitlist)."
                        )
                else:
                    already_waitlist_hits = 0
                if state == "main_chat":
                    return
                if state == "profile_dob":
                    if dob_recovery_count < 2:
                        dob_recovery_count += 1
                        self._trace_action("step7_recover_dob", attempt=dob_recovery_count)
                        self.fill_muse_name_and_dob(emit=emit, email=account.address if account else "")
                        state, _ = self.detect_muse_state(timeout=30)
                        if emit:
                            emit(muse_state=state)
                        continue
                    raise RuntimeError("Muse bị kẹt ở màn hình điền tên/ngày sinh khi đang ở bước 7.")
                if state == "email":
                    if account is not None and email_recovery_count < 2:
                        email_recovery_count += 1
                        attempt += 1
                        self._trace_action(
                            "step7_recover_email",
                            email=account.address,
                            attempt=email_recovery_count,
                        )
                        if emit:
                            emit(vpn_country="United States", vpn_attempt=attempt)
                        self.connect_urban_country("United States")
                        self.ensure_us_timezone(match_vpn_ip=True, emit=emit, force_stop_muse=True)
                        rec_stage = self.detect_resume_stage(timeout=25)
                        if rec_stage == "email":
                            before_uids = snapshot_uids(account)
                            self.fill_muse_email(account.address)
                            self.submit_muse_otp(account, before_uids, emit=emit)
                            self.fill_muse_name_and_dob(emit=emit, email=account.address)
                        elif rec_stage == "otp":
                            self.submit_muse_otp(account, set(), emit=emit)
                            self.fill_muse_name_and_dob(emit=emit, email=account.address)
                        elif rec_stage == "profile_dob":
                            self.fill_muse_name_and_dob(emit=emit, email=account.address)
                        elif rec_stage == "existing_meta_account":
                            before_uids = snapshot_uids(account)
                            self.handle_existing_meta_account(account.address)
                            post_stage = self.detect_resume_stage(timeout=20)
                            if post_stage == "otp":
                                self.submit_muse_otp(account, before_uids, emit=emit)
                                self.fill_muse_name_and_dob(emit=emit, email=account.address)
                        state, _ = self.detect_muse_state(timeout=30)
                        if emit:
                            emit(muse_state=state)
                        continue
                    raise RuntimeError(
                        "Muse bị đẩy về màn hình điền email khi đang ở bước 7 (đã thử khôi phục nhưng không qua được)."
                    )
                if state == "otp":
                    if account is not None and email_recovery_count < 2:
                        email_recovery_count += 1
                        self._trace_action(
                            "step7_recover_otp",
                            email=account.address,
                            attempt=email_recovery_count,
                        )
                        self.submit_muse_otp(account, set(), emit=emit)
                        self.fill_muse_name_and_dob(emit=emit, email=account.address)
                        state, _ = self.detect_muse_state(timeout=30)
                        if emit:
                            emit(muse_state=state)
                        continue
                    raise RuntimeError("Muse bị đẩy về màn hình nhập OTP khi đang ở bước 7.")
                attempt += 1
                if attempt > max_retries:
                    raise RuntimeError(f"xác minh fail (quá {max_retries} lần thử; trạng thái cuối: {state})")

                if state == "confirm_age":
                    # Add card -> close Muse, open Urban & disconnect VPN (or pick next country if VPN already off)
                    self.shell("am", "force-stop", MUSE_PKG)
                    time.sleep(1.0)
                    if self.vpn_connected():
                        country = "NoVPN"
                        if emit:
                            emit(vpn_country=country, vpn_attempt=attempt)
                        self.disconnect_urban()
                    else:
                        connect_next_vpn()
                elif state in {"join_waitlist", "already_waitlisted"}:
                    # Waitlist -> keep Muse alive in background, open Urban, alternate US / Random country
                    connect_next_vpn()
                else:
                    self.shell("am", "force-stop", MUSE_PKG)
                    time.sleep(1.0)
                    connect_next_vpn()

                self.shell("am", "start", "-n", f"{MUSE_PKG}/.main.AuraMainActivity")
                time.sleep(3)
                state, _ = self.detect_muse_state(timeout=35)
                if state == "already_waitlisted":
                    already_waitlist_hits += 1
                else:
                    already_waitlist_hits = 0
                if emit:
                    emit(muse_state=state)

            tapped = self.tap_safe_muse_button(
                {"continue"},
                required_screen_terms=("get started with muse", "your personal ai agent"),
            )
            if not tapped:
                state, _ = self.detect_muse_state(timeout=15)
                if emit:
                    emit(muse_state=state)
                if state != "get_started":
                    continue
                raise RuntimeError("Thấy Get started with Muse nhưng không tìm được nút Continue an toàn.")

            # Wait through Getting Ready to main chat
            deadline = time.monotonic() + 45
            relaunch_attempts = 0
            bounced_to_retry = False
            while time.monotonic() < deadline:
                time.sleep(2)
                cur = muse_nodes_only(self.nodes())
                if not cur:
                    if relaunch_attempts < 2:
                        self.shell("am", "start", "-n", f"{MUSE_PKG}/.main.AuraMainActivity")
                        relaunch_attempts += 1
                        time.sleep(2.5)
                    continue
                if self.dismiss_muse_promo_sheet(cur):
                    continue
                joined = muse_screen_text(cur)
                if "open side panel" in joined or "start voice call" in joined or ("invite" in joined and "chat" in joined):
                    return
                if "you're on the waitlist" in joined or ("waitlist" in joined and "joined!" in joined):
                    raise RuntimeError("Tài khoản đã bị bấm Join waitlist (You're on the waitlist), không thể vào màn hình chính.")
                if is_forbidden_muse_waitlist_screen(cur):
                    state, _ = self.detect_muse_state(timeout=10)
                    if emit:
                        emit(muse_state=state)
                    bounced_to_retry = True
                    break
            if bounced_to_retry:
                continue
            raise RuntimeError("Đã bấm Continue nhưng chưa vào được màn hình chat chính của Muse.")

    # ---------- Invite & Redeem ----------
    def suppress_muse_notifications(self):
        """Best-effort disable Android heads-up notification popups and Muse notification alerts."""
        self.shell("settings", "put", "global", "heads_up_notifications_enabled", "0", check=False)
        self.shell("cmd", "appops", "set", MUSE_PKG, "POST_NOTIFICATION", "ignore", check=False)

    def _dismiss_heads_up_if_present(self, nodes: list[dict]) -> bool:
        """Detect a heads-up notification banner covering the top bar and swipe it away."""
        has_banner = False
        for n in nodes:
            if n.get("package") != "com.android.systemui":
                continue
            box = parse_bounds(n.get("bounds", ""))
            if box is None:
                continue
            _, y1, _, y2 = box
            if y1 >= 350:
                continue
            rid = (n.get("resource-id") or "").casefold()
            txt = _normalize_ui_text((n.get("text") or "") + " " + (n.get("content-desc") or ""))
            if (
                "expand_button" in rid
                or "status_bar_latest_event_content" in rid
                or "reply" in txt
                or "notification" in txt
                or (y2 - y1 > 80)
            ):
                has_banner = True
                break
        if not has_banner:
            return False
        try:
            w, _ = self.screen_size()
        except Exception:
            w = 540
        cx = max(120, w // 2)
        self.swipe(cx, 160, cx, 10, 180)
        self._trace_action("dismiss_heads_up_notification", x=cx)
        time.sleep(0.6)
        return True

    def _ensure_muse_foreground(self, nodes: list[dict] | None = None) -> list[dict]:
        """Ensure Muse is in the foreground (not UrbanVPN/launcher) and return current UI nodes."""
        cur = nodes if nodes is not None else self.nodes()
        if any(n.get("package") for n in cur) and not muse_nodes_only(cur):
            self._trace_action("relaunch_muse_foreground")
            self.shell("am", "start", "-n", f"{MUSE_PKG}/.main.AuraMainActivity", check=False)
            time.sleep(2.0)
            return self.nodes()
        return cur

    @staticmethod
    def _find_invite_button(nodes: list[dict]):
        return (
            next((n for n in nodes if n.get("resource-id") == "hatch-invite-friends-button"), None)
            or next((n for n in nodes if (n.get("content-desc") or "").strip().casefold() == "invite"), None)
            or next((n for n in nodes if (n.get("text") or "").strip().casefold() == "invite"), None)
        )

    def copy_invite_code(self) -> str:
        def find_code(cur_nodes) -> str:
            for n in cur_nodes:
                desc = (n.get("content-desc") or "").strip()
                txt = (n.get("text") or "").strip()
                m = re.search(r"your invite code,\s*([A-Za-z0-9]{5,10})\b", desc, re.I) or re.search(
                    r"your invite code,\s*([A-Za-z0-9]{5,10})\b", txt, re.I
                )
                if m:
                    return m.group(1).upper()
            for n in cur_nodes:
                compact = re.sub(r"\s+", "", (n.get("text") or ""))
                if re.fullmatch(r"[A-Z0-9]{6}", compact) and len((n.get("text") or "").strip()) >= 9:
                    return compact
            return ""

        self.suppress_muse_notifications()
        find_deadline = time.monotonic() + 20.0
        tried_back = False
        own_code = ""
        invite_btn = None
        m_nodes: list[dict] = []

        while time.monotonic() < find_deadline:
            nodes = self.nodes()
            if self._dismiss_heads_up_if_present(nodes):
                continue
            has_pkg = any(n.get("package") for n in nodes)
            if has_pkg and not muse_nodes_only(nodes):
                self._trace_action("relaunch_muse_foreground")
                self.shell("am", "start", "-n", f"{MUSE_PKG}/.main.AuraMainActivity", check=False)
                time.sleep(2.0)
                continue
            m_nodes = muse_nodes_only(nodes) if has_pkg else nodes
            if self.dismiss_muse_promo_sheet(m_nodes):
                time.sleep(0.6)
                continue
            own_code = find_code(m_nodes)
            if own_code:
                break
            invite_btn = self._find_invite_button(m_nodes)
            if invite_btn:
                break
            on_main_chat = (
                classify_muse_screen(m_nodes) == "main_chat"
                or any(n.get("resource-id") == "hatch-message-input" for n in m_nodes)
            )
            if not on_main_chat and not tried_back:
                dismiss = next(
                    (n for n in m_nodes if (n.get("content-desc") or "").strip().casefold() in {"dismiss", "back"}),
                    None,
                )
                if dismiss:
                    self.tap(dismiss)
                else:
                    self.back()
                tried_back = True
                time.sleep(1.2)
            else:
                time.sleep(1.2)

        if not own_code:
            if not invite_btn:
                raise RuntimeError("Không thấy nút hộp quà Invite trên màn hình chính Muse.")
            tap_time = time.monotonic()
            retried_invite = False
            self.tap(invite_btn)

            deadline = tap_time + 25.0
            while time.monotonic() < deadline:
                time.sleep(2)
                nodes = self.nodes()
                if self._dismiss_heads_up_if_present(nodes):
                    nodes = self.nodes()
                m_nodes = muse_nodes_only(nodes) if any(n.get("package") for n in nodes) else nodes
                own_code = find_code(m_nodes)
                if own_code:
                    break
                if not retried_invite and (time.monotonic() - tap_time) >= 6.0:
                    still_invite = self._find_invite_button(m_nodes)
                    if still_invite is not None:
                        self._trace_action("retry_invite_tap")
                        self.tap(still_invite)
                        retried_invite = True

        if not own_code:
            raise RuntimeError("Không đọc được mã mời từ màn hình Invite friends.")

        copy_btn = next((n for n in m_nodes if (n.get("content-desc") or "").strip().casefold() == "copy"), None)
        if copy_btn:
            self.tap(copy_btn)
            time.sleep(0.5)
        self._trace_action("copy_invite_code", own_code=own_code)
        return own_code

    def redeem_referral_code(self, code: str, *, clear_existing: bool = False) -> bool:
        def find_redeem_edit(ns: list[dict]):
            return next(
                (
                    n for n in ns
                    if "EditText" in n.get("class", "") and n.get("resource-id") != "hatch-message-input"
                ),
                None,
            )

        def find_redeem_open(ns: list[dict]):
            return next(
                (n for n in ns if "redeem referral code" in (n.get("content-desc") or "").casefold()),
                None,
            ) or next((n for n in ns if (n.get("text") or "").strip().casefold() == "redeem"), None)

        self.suppress_muse_notifications()
        nodes = self._ensure_muse_foreground()
        if self._dismiss_heads_up_if_present(nodes):
            nodes = self._ensure_muse_foreground(self.nodes())
        m_nodes = muse_nodes_only(nodes) if any(n.get("package") for n in nodes) else nodes
        joined0 = muse_screen_text(m_nodes)

        # If STEP_08 was skipped (still on main_chat), open Invite friends first
        if "invite friends" not in joined0 and "your invite code" not in joined0 and find_redeem_edit(m_nodes) is None:
            invite_btn = self._find_invite_button(m_nodes)
            if invite_btn:
                self.tap(invite_btn)
                invite_deadline = time.monotonic() + 8.0
                while time.monotonic() < invite_deadline:
                    time.sleep(1.5)
                    nodes = self._ensure_muse_foreground()
                    if self._dismiss_heads_up_if_present(nodes):
                        nodes = self.nodes()
                    m_nodes = muse_nodes_only(nodes) if any(n.get("package") for n in nodes) else nodes
                    joined0 = muse_screen_text(m_nodes)
                    if (
                        "invite friends" in joined0
                        or "your invite code" in joined0
                        or find_redeem_open(m_nodes) is not None
                        or find_redeem_edit(m_nodes) is not None
                    ):
                        break

        redeem_open = find_redeem_open(m_nodes)
        edit = find_redeem_edit(m_nodes)
        if not redeem_open and edit is None:
            if (
                "invite friends" in joined0
                or "your invite code" in joined0
                or is_redeem_success_screen(joined0)
                or "already redeemed" in joined0
            ):
                return False
            raise RuntimeError("Không tìm thấy nút Redeem trên màn hình Invite.")

        if redeem_open and edit is None:
            tap_start = time.monotonic()
            retried_open = False
            self.tap(redeem_open)
            open_deadline = tap_start + 15.0
            while time.monotonic() < open_deadline:
                time.sleep(1.5)
                nodes = self._ensure_muse_foreground()
                if self._dismiss_heads_up_if_present(nodes):
                    nodes = self.nodes()
                m_nodes = muse_nodes_only(nodes) if any(n.get("package") for n in nodes) else nodes
                edit = find_redeem_edit(m_nodes)
                if edit is not None:
                    break
                joined_wait = muse_screen_text(m_nodes)
                if is_redeem_success_screen(joined_wait) or "already redeemed" in joined_wait:
                    return False
                if not retried_open and (time.monotonic() - tap_start) >= 4.0:
                    still_open = find_redeem_open(m_nodes)
                    if still_open is not None:
                        self._trace_action("retry_redeem_open_tap")
                        self.tap(still_open)
                        retried_open = True

        if edit is None:
            joined_after = muse_screen_text(m_nodes)
            if is_redeem_success_screen(joined_after) or "already redeemed" in joined_after:
                return False
            raise RuntimeError("Không thấy ô nhập mã giới thiệu.")

        self.tap(edit)
        time.sleep(0.4)
        if clear_existing:
            self.shell("input", "keyevent", "KEYCODE_MOVE_END", check=False)
            self.shell("input", "keyevent", *(["KEYCODE_DEL"] * 8), check=False)
            time.sleep(0.4)
        self.input_text(code)
        time.sleep(2.0)

        # If not auto-submitted, tap safe Redeem button
        self.tap_safe_muse_button(
            {"redeem", "submit", "continue", "apply"},
            required_screen_terms=("redeem", "referral", "invite"),
        )

        submit_time = time.monotonic()
        retried_submit = False
        deadline = submit_time + 20.0
        while time.monotonic() < deadline:
            time.sleep(1.5)
            nodes = self.nodes()
            if self._dismiss_heads_up_if_present(nodes):
                nodes = self.nodes()
            joined = muse_screen_text(nodes)
            if is_redeem_success_screen(joined):
                self._trace_action("redeem_referral_ok", code=code)
                return True
            if "already redeemed" in joined:
                self._trace_action("redeem_referral_already", code=code)
                return False
            if any(k in joined for k in REDEEM_EXHAUSTED_TERMS):
                self._trace_action("redeem_referral_exhausted", code=code)
                raise ReferralCodeExhausted(f"Mã mời {code} đã hết lượt sử dụng trên Muse.")
            if any(k in joined for k in ("invalid", "expired", "already", "limit", "error")):
                self._trace_action("redeem_referral_rejected", code=code, screen=joined[:160])
                raise RuntimeError(f"Muse từ chối mã mời {code}: {joined[:160]}")
            if not retried_submit and (time.monotonic() - submit_time) >= 6.0:
                if self.tap_safe_muse_button(
                    {"redeem", "submit", "continue", "apply"},
                    required_screen_terms=("redeem", "referral", "invite"),
                ):
                    self._trace_action("retry_redeem_submit_tap", code=code)
                    retried_submit = True
        raise RuntimeError(f"Không xác nhận được kết quả nhập mã mời {code}.")

    # ---------- Meta Account -> Chrome Forgot Password -> Reset ----------
    def navigate_to_meta_forgot_password(
        self,
        account: Account | None = None,
        before_uids: set[str] | None = None,
        emit=None,
    ):
        # Return to Muse main chat
        for _ in range(6):
            nodes = self.nodes()
            side = next((n for n in nodes if (n.get("content-desc") or "").strip().casefold() == "open side panel"), None)
            if side:
                self.tap(side)
                time.sleep(1.5)
                break
            dismiss = next(
                (n for n in nodes if (n.get("content-desc") or "").strip().casefold() in {"dismiss", "back"}),
                None,
            )
            if dismiss:
                self.tap(dismiss)
            else:
                self.back()
            time.sleep(1.5)
        else:
            raise RuntimeError("Không quay lại được màn hình chính Muse.")

        nodes = self.nodes()
        settings_btn = next(
            (n for n in nodes if "setting" in ((n.get("text") or "") + " " + (n.get("content-desc") or "")).casefold()),
            None,
        )
        if not settings_btn:
            raise RuntimeError("Không thấy nút Settings trong menu 2 gạch ngang.")
        self.tap(settings_btn)
        time.sleep(2)

        meta_btn = None
        w, h = self.screen_size()
        for _ in range(5):
            nodes = self.nodes()
            meta_btn = next(
                (n for n in nodes if "meta account" in ((n.get("text") or "") + " " + (n.get("content-desc") or "")).casefold()),
                None,
            )
            if meta_btn:
                break
            self.swipe(w // 2, int(h * 0.85), w // 2, int(h * 0.20), 280)
            time.sleep(1.0)
        if not meta_btn:
            raise RuntimeError("Không thấy mục Meta Account ở cuối trang Settings.")
        self.tap(meta_btn)

        login_btn = None
        for _ in range(14):
            time.sleep(1.8)
            nodes = self.nodes()
            login_btn = next(
                (
                    n for n in nodes
                    if any(
                        kw in ((n.get("text") or "") + " " + (n.get("content-desc") or "")).casefold()
                        for kw in ("login and security", "password and security")
                    )
                ),
                None,
            )
            if login_btn:
                break
        if not login_btn:
            raise RuntimeError("Meta Account không tải được mục Login and security.")
        self.tap(login_btn)

        cp_btn = None
        for _ in range(12):
            time.sleep(1.5)
            nodes = self.nodes()
            cp_btn = next(
                (n for n in nodes if "change password" in ((n.get("text") or "") + " " + (n.get("content-desc") or "")).casefold()),
                None,
            )
            if cp_btn:
                break
        if not cp_btn:
            raise RuntimeError("Không thấy nút Change password.")
        self.tap(cp_btn)
        time.sleep(2)

        forgot_btn = None
        for _ in range(12):
            nodes = self.nodes()
            joined = " ".join(((n.get("text") or "") + " " + (n.get("content-desc") or "")) for n in nodes).casefold()
            if is_try_again_later_screen(joined):
                raise PasswordResetDeferred(PASSWORD_DEFERRED_MSG)
            # Handle Meta Account's blocking "Check your email" OTP sheet before looking behind it
            if "check your email" in joined or "enter the code we sent to" in joined:
                if account is not None:
                    code_val, _, _, _ = wait_for_new_otp(account, before_uids or set(), timeout=90, interval=4)
                    if emit:
                        emit(reset_otp=code_val)
                    cur_nodes = self.nodes()
                    edits = find_chrome_page_edits(cur_nodes)
                    code_edit = next(
                        (
                            n for n in edits
                            if "code" in _normalize_ui_text((n.get("text") or "") + " " + (n.get("content-desc") or ""))
                        ),
                        None,
                    ) or (edits[0] if edits else None)
                    if not code_edit:
                        raise RuntimeError("Không thấy ô nhập Code trên hộp thoại Check your email.")
                    if not self._focus_and_type_text(code_edit, code_val):
                        raise RuntimeError("Không điền được mã OTP vào ô Code trên Check your email.")
                    after_nodes = self.nodes()
                    cont_modal = next(
                        (
                            n for n in after_nodes
                            if _normalize_ui_text(n.get("text") or "") in {"continue", "next", "confirm"}
                        ),
                        None,
                    )
                    if cont_modal:
                        self.tap(cont_modal)
                    time.sleep(3)
                    continue
                close_modal = next(
                    (
                        n for n in nodes
                        if _normalize_ui_text(n.get("content-desc") or n.get("text") or "") in {"close", "dismiss"}
                    ),
                    None,
                )
                if close_modal:
                    self.tap(close_modal)
                else:
                    self.back()
                time.sleep(1.5)
                continue

            forgot_btn = next(
                (
                    n for n in nodes
                    if any(
                        kw in ((n.get("text") or "") + " " + (n.get("content-desc") or "")).casefold()
                        for kw in ("forgot your password", "forgot password")
                    )
                ),
                None,
            )
            if forgot_btn:
                break
            acc_row = next(
                (
                    n for n in nodes
                    if "@outlook." in ((n.get("text") or "") + " " + (n.get("content-desc") or "")).casefold()
                    or "@hotmail." in ((n.get("text") or "") + " " + (n.get("content-desc") or "")).casefold()
                ),
                None,
            )
            if acc_row:
                self.tap(acc_row)
            time.sleep(1.5)
        if not forgot_btn:
            raise RuntimeError("Không thấy nút Forgot your password.")
        self.tap(forgot_btn)

    def chrome_find_account(self, email: str):
        deadline = time.monotonic() + 30
        edit = None
        while time.monotonic() < deadline:
            time.sleep(2)
            nodes = self.nodes()
            joined = " ".join(((n.get("text") or "") + " " + (n.get("content-desc") or "")) for n in nodes).casefold()
            if "captcha" in joined or "verify you are human" in joined:
                raise RuntimeError("Chrome auth.meta.com yêu cầu xác minh CAPTCHA.")
            if is_try_again_later_screen(joined):
                raise PasswordResetDeferred(PASSWORD_DEFERRED_MSG)
            use_without = next(
                (
                    n for n in nodes
                    if n.get("package") == CHROME_PKG
                    and (n.get("text") or "").strip().casefold() in {"use without an account", "got it", "no thanks"}
                ),
                None,
            )
            if use_without:
                self.tap(use_without)
                continue
            if "forgot password" in joined or "find account" in joined:
                edits = find_chrome_page_edits(nodes)
                if edits:
                    edit = edits[0]
                    break
        if not edit:
            raise RuntimeError("Không mở được trang Forgot password trên Chrome.")

        if not self._focus_and_type_text(edit, email):
            raise RuntimeError("Chưa điền được email vào trang Find account trên Chrome.")

        nodes = self.nodes()
        find_btn = next((n for n in nodes if (n.get("text") or "").strip().casefold() == "find account"), None)
        if not find_btn:
            raise RuntimeError("Không thấy nút Find account trên Chrome.")
        self.tap(find_btn)

        for _ in range(12):
            time.sleep(1.5)
            nodes = self.nodes()
            joined = " ".join((n.get("text") or "") for n in nodes).casefold()
            if is_try_again_later_screen(joined):
                raise PasswordResetDeferred(PASSWORD_DEFERRED_MSG)
            if "choose a way to log in" in joined or "get code via email" in joined:
                return
        raise RuntimeError("Không chuyển sang trang Choose a way to log in trên Chrome.")

    def chrome_reset_password(self, account: Account, before_uids: set[str], new_password: str, emit=None):
        nodes = self.nodes()
        cont = next((n for n in nodes if (n.get("text") or "").strip().casefold() == "continue"), None)
        if not cont:
            raise RuntimeError("Không thấy nút Continue ở trang Choose a way to log in.")
        self.tap(cont)

        time.sleep(2.5)
        post_cont_nodes = self.nodes()
        post_cont_joined = " ".join(
            ((n.get("text") or "") + " " + (n.get("content-desc") or "")) for n in post_cont_nodes
        ).casefold()
        if "captcha" in post_cont_joined or "verify you are human" in post_cont_joined:
            raise RuntimeError("Chrome auth.meta.com yêu cầu xác minh CAPTCHA.")
        if is_try_again_later_screen(post_cont_joined):
            raise PasswordResetDeferred(PASSWORD_DEFERRED_MSG)

        otp, _, _, _ = wait_for_new_otp(account, before_uids, timeout=120, interval=4)
        if emit:
            emit(reset_otp=otp)

        otp_field = None
        for _ in range(10):
            time.sleep(1.2)
            nodes = self.nodes()
            joined = " ".join((n.get("text") or "") for n in nodes).casefold()
            if "captcha" in joined or "verify you are human" in joined:
                raise RuntimeError("Chrome auth.meta.com yêu cầu xác minh CAPTCHA.")
            if is_try_again_later_screen(joined):
                raise PasswordResetDeferred(PASSWORD_DEFERRED_MSG)
            edits = find_chrome_page_edits(nodes)
            if edits:
                otp_field = next(
                    (
                        n for n in edits
                        if "code" in _normalize_ui_text((n.get("text") or "") + " " + (n.get("content-desc") or ""))
                    ),
                    None,
                ) or edits[0]
                break
        if not otp_field:
            raise RuntimeError("Không thấy ô nhập mã Code trên Chrome.")

        if not self._focus_and_type_text(otp_field, otp):
            raise RuntimeError("Không điền được mã OTP vào ô Code trên Chrome.")

        nodes = self.nodes()
        cont2 = next((n for n in nodes if (n.get("text") or "").strip().casefold() in {"continue", "next"}), None)
        if not cont2:
            raise RuntimeError("Không thấy nút Continue sau khi điền OTP reset password.")
        self.tap(cont2)

        pw_edits = []
        for _ in range(15):
            time.sleep(1.5)
            nodes = self.nodes()
            joined = " ".join((n.get("text") or "") for n in nodes).casefold()
            if is_try_again_later_screen(joined):
                raise PasswordResetDeferred(PASSWORD_DEFERRED_MSG)
            if "create a new password" in joined or "new password" in joined:
                pw_edits = find_chrome_page_edits(nodes)
                if pw_edits:
                    break
        if not pw_edits:
            raise RuntimeError("Không thấy trang Create a new password trên Chrome.")

        for edit in pw_edits[:2]:
            self._focus_and_type_text(edit, new_password, is_password=True)
            time.sleep(0.4)

        nodes = self.nodes()
        cont3 = next(
            (
                n for n in nodes
                if (n.get("text") or "").strip().casefold() in {"continue", "next", "save", "change password"}
            ),
            None,
        )
        if not cont3:
            raise RuntimeError("Không thấy nút Continue trên trang đặt mật khẩu mới.")
        self.tap(cont3)

        for _ in range(15):
            time.sleep(1.5)
            nodes = self.nodes()
            joined = " ".join(((n.get("text") or "") + " " + (n.get("content-desc") or "")) for n in nodes).casefold()
            if is_try_again_later_screen(joined):
                raise PasswordResetDeferred(PASSWORD_DEFERRED_MSG)
            if is_password_reset_success_screen(joined):
                return
        if has_password_reset_confirmation(account):
            return
        raise RuntimeError("Chưa xác nhận được màn hình Your password is reset.")

    def check_muse_video_capability(
        self,
        *,
        prompt: str = VIDEO_CHECK_PROMPT,
        timeout: float = 45.0,
        emit=None,
        stop_event: threading.Event | None = None,
    ) -> dict:
        """Send a chat prompt in Muse main chat and classify whether video generation works."""
        noise_ui = {"muse", "invite", "message", "chat", "feed", "ideas", "goals", "library"}
        time_re = re.compile(r"^\d{1,2}:\d{2}\s*(?:am|pm)?$")

        def check_stop():
            if stop_event is not None and stop_event.is_set():
                raise CancelledError("Đã dừng kiểm tra tạo video theo yêu cầu.")

        def scoped_nodes(raw_nodes: list[dict]) -> list[dict]:
            return muse_nodes_only(raw_nodes) if any(n.get("package") for n in raw_nodes) else raw_nodes

        def find_chat_input(raw_nodes: list[dict]) -> dict | None:
            s_nodes = scoped_nodes(raw_nodes)
            exact = next(
                (n for n in s_nodes if n.get("resource-id") == "hatch-message-input" and parse_bounds(n.get("bounds", ""))),
                None,
            )
            if exact is not None:
                return exact
            for n in s_nodes:
                if "EditText" not in n.get("class", ""):
                    continue
                box = parse_bounds(n.get("bounds", ""))
                if box is not None and box[1] >= 500:
                    return n
            return None

        def find_scroll_latest(raw_nodes: list[dict]) -> dict | None:
            for n in scoped_nodes(raw_nodes):
                if "scroll to latest message" in _normalize_ui_text(n.get("content-desc") or ""):
                    if parse_bounds(n.get("bounds", "")) is not None:
                        return n
            return None

        def extract_chat_bubbles(raw_nodes: list[dict], input_top: int) -> list[tuple[str, tuple[int, int, int, int]]]:
            out: list[tuple[str, tuple[int, int, int, int]]] = []
            for n in scoped_nodes(raw_nodes):
                if n.get("resource-id") == "hatch-message-input":
                    continue
                txt = " ".join((n.get("text") or "").split()).strip()
                if not txt:
                    continue
                if "TextView" not in n.get("class", "") and n.get("class"):
                    continue
                box = parse_bounds(n.get("bounds", ""))
                if box is None or box[3] > input_top + 4:
                    continue
                folded = _fold_vi(txt)
                if not folded or folded in noise_ui or folded in {"...", "typing", "thinking"} or time_re.fullmatch(folded):
                    continue
                out.append((txt, box))
            return out

        def find_send_button(raw_nodes: list[dict], input_box: tuple[int, int, int, int]) -> dict | None:
            s_nodes = scoped_nodes(raw_nodes)
            ix1, iy1, ix2, iy2 = input_box
            icy = (iy1 + iy2) // 2
            for n in s_nodes:
                if n.get("clickable") != "true":
                    continue
                desc_txt = _normalize_ui_text(
                    f"{n.get('content-desc') or ''} {n.get('text') or ''} {n.get('resource-id') or ''}"
                )
                if "send" in desc_txt and "voice" not in desc_txt:
                    if parse_bounds(n.get("bounds", "")) is not None:
                        return n
            candidates = []
            for n in s_nodes:
                if n.get("clickable") != "true" or n.get("resource-id") == "hatch-message-input":
                    continue
                desc = _normalize_ui_text(n.get("content-desc") or "")
                if desc == "voice input":
                    continue
                box = parse_bounds(n.get("bounds", ""))
                if box is None:
                    continue
                bcy = (box[1] + box[3]) // 2
                if box[0] >= ix2 - 10 and abs(bcy - icy) <= 55:
                    candidates.append((box[0], n))
            if candidates:
                candidates.sort(key=lambda item: item[0])
                return candidates[0][1]
            return None

        input_node = None
        raw_nodes: list[dict] = []
        find_deadline = time.monotonic() + 15.0
        while time.monotonic() < find_deadline:
            check_stop()
            raw_nodes = self.nodes()
            if self.dismiss_muse_promo_sheet(raw_nodes):
                time.sleep(0.5)
                continue
            input_node = find_chat_input(raw_nodes)
            if input_node is not None:
                break
            time.sleep(1.5)
        if input_node is None:
            raise RuntimeError("Không tìm thấy ô nhập chat Muse.")

        scroll_btn = find_scroll_latest(raw_nodes)
        if scroll_btn is not None:
            self.tap(scroll_btn)
            time.sleep(0.6)
            raw_nodes = self.nodes()
            input_node = find_chat_input(raw_nodes) or input_node

        input_box = parse_bounds(input_node.get("bounds", ""))
        if input_box is None:
            raise RuntimeError("Không đọc được tọa độ ô nhập chat Muse.")
        input_top = input_box[1]

        def nodes_have_voice_call(raw_list: list[dict]) -> bool:
            return any(
                n.get("resource-id") == "hatch-voice-call-button"
                or "voice call" in _normalize_ui_text(n.get("content-desc") or "")
                for n in scoped_nodes(raw_list)
            )

        has_voice_call = nodes_have_voice_call(raw_nodes)
        before_has_creating = has_creating_video_indicator(raw_nodes)
        before_counts = Counter(txt for txt, _box in extract_chat_bubbles(raw_nodes, input_top))
        prompt_fold = _fold_vi(prompt)
        prompt_to_type = prompt if prompt.isascii() else _fold_vi(prompt)

        typed_ok = False
        for _ in range(3):
            check_stop()
            self.tap(input_node)
            time.sleep(0.5)
            self.input_text(prompt_to_type)
            time.sleep(1.0)
            after_type = self.nodes()
            if self.dismiss_muse_promo_sheet(after_type):
                raw_nodes = self.nodes()
                input_node = find_chat_input(raw_nodes) or input_node
                input_box = parse_bounds(input_node.get("bounds", "")) or input_box
                input_top = input_box[1]
                continue
            cur_input = find_chat_input(after_type)
            if cur_input is not None:
                cur_val = _fold_vi(cur_input.get("text") or "")
                if (
                    "tao video" in cur_val
                    or "con meo" in cur_val
                    or (len(prompt_fold) >= 6 and prompt_fold[:6] in cur_val)
                ):
                    typed_ok = True
                    input_node = cur_input
                    input_box = parse_bounds(cur_input.get("bounds", "")) or input_box
                    break
            raw_nodes = after_type
        if not typed_ok:
            after_type = self.nodes()

        for _ in range(2):
            check_stop()
            send_btn = find_send_button(after_type, input_box)
            if send_btn is not None:
                self.tap(send_btn)
            else:
                self.shell("input", "keyevent", "66")
            time.sleep(1.2)
            post_send = self.nodes()
            cur_input = find_chat_input(post_send)
            cur_val = _fold_vi((cur_input or {}).get("text") or "")
            if not cur_val or cur_val == "message":
                break
            after_type = post_send

        last_new_texts: list[str] = []
        stable_polls = 0
        creating_confirm_polls = 0
        scrolled_during_wait = False
        poll_deadline = time.monotonic() + max(5.0, float(timeout))
        while time.monotonic() < poll_deadline:
            check_stop()
            cur_nodes = self.nodes()
            if self.dismiss_muse_promo_sheet(cur_nodes):
                continue
            has_voice_call = has_voice_call or nodes_have_voice_call(cur_nodes)
            cur_input = find_chat_input(cur_nodes)
            cur_input_top = (parse_bounds(cur_input.get("bounds", "")) or input_box)[1] if cur_input else input_top
            bubbles = extract_chat_bubbles(cur_nodes, cur_input_top)

            prompt_bottom = None
            for txt, box in bubbles:
                ft = _fold_vi(txt)
                if prompt_fold in ft or "tao video con meo" in ft or "ban co the tao video" in ft:
                    if box[0] >= 160 or ft == prompt_fold:
                        prompt_bottom = box[3]

            latest_box = None
            for n in scoped_nodes(cur_nodes):
                if n.get("resource-id") == "hatch-message-assistant-latest":
                    lb = parse_bounds(n.get("bounds", ""))
                    if lb is not None and (prompt_bottom is None or lb[3] > prompt_bottom):
                        latest_box = lb
                        break

            remaining = Counter(before_counts)
            new_texts: list[str] = []
            for txt, box in bubbles:
                ft = _fold_vi(txt)
                if prompt_fold in ft or "tao video con meo" in ft or "ban co the tao video" in ft:
                    continue
                if remaining.get(txt, 0) > 0:
                    remaining[txt] -= 1
                    continue
                if prompt_bottom is not None and box[1] < prompt_bottom - 5:
                    continue
                if latest_box is not None and (box[1] < latest_box[1] - 5 or box[3] > latest_box[3] + 5):
                    continue
                new_texts.append(txt)

            if new_texts:
                verdict = classify_video_capability_reply(new_texts)
                if verdict in {"no_video", "can_video"}:
                    self._trace_action("check_video_result", capability=verdict, reply=" | ".join(new_texts)[:180], has_voice_call=has_voice_call)
                    return {
                        "capability": verdict,
                        "reply": " | ".join(new_texts),
                        "has_voice_call": has_voice_call,
                    }
                if new_texts == last_new_texts:
                    stable_polls += 1
                else:
                    last_new_texts = new_texts
                    stable_polls = 0
            else:
                stable_polls += 1

            if (not before_has_creating) and has_creating_video_indicator(cur_nodes):
                creating_confirm_polls += 1
                if creating_confirm_polls >= 2:
                    self._trace_action("check_video_result", capability="can_video", reply="Creating video", has_voice_call=has_voice_call)
                    return {
                        "capability": "can_video",
                        "reply": "Creating video",
                        "has_voice_call": has_voice_call,
                    }
            else:
                creating_confirm_polls = 0

            if stable_polls >= 2 and not scrolled_during_wait:
                scroll_btn = find_scroll_latest(cur_nodes)
                if scroll_btn is not None:
                    self.tap(scroll_btn)
                    scrolled_during_wait = True
                    stable_polls = 0
                    time.sleep(1.0)
                    continue

            if last_new_texts and stable_polls >= 5:
                break
            time.sleep(2.0)

        self._trace_action("check_video_result", capability="unknown", reply=" | ".join(last_new_texts)[:180], has_voice_call=has_voice_call)
        return {
            "capability": "unknown",
            "reply": " | ".join(last_new_texts),
            "has_voice_call": has_voice_call,
        }


def _run_step(step_name: str, fn, emit=None, stop_event=None, trace: TabTraceLogger | None = None):
    active_trace = trace or (getattr(emit, "_trace", None) if emit is not None else None)
    if stop_event is not None and stop_event.is_set():
        if active_trace is not None:
            active_trace.warn(f"STEP_ABORTED {step_name} (user stop)")
        raise StepError(step_name, "Đã dừng theo yêu cầu người dùng.")
    if active_trace is not None:
        active_trace.info(f"STEP_START {step_name}")
    t0 = time.monotonic()
    if emit:
        info = STEP_LABELS.get(step_name, {})
        emit(
            step=step_name,
            step_index=info.get("index", 0),
            step_total=info.get("total", len(STEP_ORDER)),
            step_label=info.get("label", step_name),
            step_status="running",
        )
    try:
        result = fn()
        elapsed = round(time.monotonic() - t0, 2)
        if active_trace is not None:
            active_trace.info(f"STEP_DONE {step_name} ({elapsed}s)")
        if emit:
            emit(step=step_name, step_status="done")
        return result
    except StepError as err:
        elapsed = round(time.monotonic() - t0, 2)
        if active_trace is not None:
            active_trace.error(f"STEP_FAIL {err.step} ({elapsed}s): {err.message}")
        raise
    except PasswordResetDeferred as error:
        elapsed = round(time.monotonic() - t0, 2)
        if active_trace is not None:
            active_trace.warn(f"STEP_DEFERRED {step_name} ({elapsed}s): {error}")
        raise StepError(step_name, str(error), deferred=True) from error
    except AccountVerificationRequired as error:
        elapsed = round(time.monotonic() - t0, 2)
        if active_trace is not None:
            active_trace.error(f"STEP_VERIFY_REQUIRED {step_name} ({elapsed}s): {error}")
        raise StepError(step_name, str(error), requires_verify=True) from error
    except (CancelledError, OSError, ValueError, RuntimeError, MailError, subprocess.SubprocessError) as error:
        elapsed = round(time.monotonic() - t0, 2)
        if active_trace is not None:
            active_trace.error(f"STEP_FAIL {step_name} ({elapsed}s): {error}\n{traceback.format_exc().rstrip()}")
        raise StepError(step_name, str(error)) from error


def compute_window_layout(count: int, work_area: tuple[int, int, int, int], scale: float = 0.74):
    """Compute non-overlapping compact portrait positions (x, y, w, h) inside work_area."""
    if count <= 0:
        return []
    left, top, right, bottom = work_area
    wa_w = max(320, right - left)
    wa_h = max(320, bottom - top)
    margin = 12
    gap = 10
    scale = max(0.50, min(0.95, float(scale)))

    if count <= 5:
        rows = 1
    elif count <= 10:
        rows = 2
    elif count <= 15:
        rows = 3
    else:
        rows = 4
    cols = (count + rows - 1) // rows

    avail_w = max(240, wa_w - 2 * margin - (cols - 1) * gap)
    avail_h = max(240, wa_h - 2 * margin - (rows - 1) * gap)

    if rows == 1:
        win_h = min(int(wa_h * scale), 700, avail_h)
    else:
        win_h = min(int(avail_h / rows), int(wa_h * min(scale, 0.94 / rows)))

    win_w = int(win_h * 0.56) + 38
    max_col_w = max(180, avail_w // cols)
    if win_w > max_col_w:
        win_w = max_col_w
        win_h = max(240, min(win_h, int((win_w - 38) / 0.56)))

    positions = []
    for idx in range(count):
        r = idx // cols
        c = idx % cols
        x = left + margin + c * (win_w + gap)
        y = top + margin + r * (win_h + gap)
        positions.append((x, y, win_w, win_h))
    return positions


def _get_work_area():
    if os.name != "nt":
        return (0, 0, 1920, 1040)
    import ctypes
    from ctypes import wintypes

    rect = wintypes.RECT()
    if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
        return (rect.left, rect.top, rect.right, rect.bottom)
    return (0, 0, 1920, 1040)


def _hd_player_pids() -> set[int]:
    if os.name != "nt":
        return set()
    out = command(
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        "Get-Process HD-Player -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id; exit 0",
        check=False,
    )
    return {int(tok) for tok in out.split() if tok.isdigit()}


def _window_sort_key(item):
    title = item.get("title", "").strip()
    if title.isdecimal():
        return (0, int(title), item["pid"], item["hwnd"])
    return (1, 0, title, item["pid"])


def list_bluestacks_windows(target_pids: set[int] | None = None):
    """Return visible top-level BlueStacks HD-Player windows."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    pids = set(target_pids) if target_pids is not None else _hd_player_pids()
    if not pids:
        return []

    user32 = ctypes.windll.user32
    GW_OWNER = 4
    windows = []
    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        if user32.GetWindow(hwnd, GW_OWNER):
            return True
        wpid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if wpid.value not in pids:
            return True
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w < 180 or h < 200:
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        windows.append({
            "hwnd": int(hwnd),
            "pid": int(wpid.value),
            "title": buf.value.strip(),
            "x": int(rect.left),
            "y": int(rect.top),
            "w": int(w),
            "h": int(h),
        })
        return True

    user32.EnumWindows(EnumProc(callback), 0)
    windows.sort(key=_window_sort_key)
    return windows


def arrange_bluestacks_windows(target_pids: set[int] | None = None, scale: float = 0.74):
    """Tile and shrink all visible BlueStacks windows into a neat compact layout."""
    if os.name != "nt":
        return []
    import ctypes

    windows = list_bluestacks_windows(target_pids=target_pids)
    if not windows:
        return []

    work_area = _get_work_area()
    layout = compute_window_layout(len(windows), work_area, scale=scale)
    user32 = ctypes.windll.user32
    SW_RESTORE = 9

    arranged = []
    for win, (x, y, w, h) in zip(windows, layout):
        hwnd = win["hwnd"]
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.MoveWindow(hwnd, x, y, w, h, True)
        arranged.append({**win, "x": x, "y": y, "w": w, "h": h})
    return arranged


class WindowArrangeCoordinator:
    """Wait until all active batch windows open, then arrange & shrink them once."""

    def __init__(
        self,
        expected_count: int,
        scale: float = 0.74,
        arrange_fn=arrange_bluestacks_windows,
        list_fn=list_bluestacks_windows,
        log_cb=None,
    ):
        self.expected_count = max(1, int(expected_count))
        self.scale = scale
        self._arrange_fn = arrange_fn
        self._list_fn = list_fn
        self._log_cb = log_cb
        self._lock = threading.RLock()
        self._ready_pids = set()
        self._arranged_once = False

    def notify_window_ready(self, pid: int, timeout: float = 20.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._list_fn(target_pids={pid}):
                break
            time.sleep(0.5)

        should_arrange = False
        with self._lock:
            self._ready_pids.add(pid)
            if len(self._ready_pids) >= self.expected_count or self._arranged_once:
                should_arrange = True
                self._arranged_once = True

        if should_arrange:
            time.sleep(1.2)
            with self._lock:
                arranged = self._arrange_fn(scale=self.scale)
                if self._log_cb and arranged:
                    self._log_cb(f"Đã sắp xếp & thu nhỏ {len(arranged)} cửa sổ BlueStacks.")


def run_account_pipeline(
    blue: BlueStacks,
    account: Account,
    instance: str,
    adb_port: int,
    urban_apks: list[Path],
    muse_apk: Path,
    ref_store: RefStore,
    result_logger: ResultLogger,
    *,
    new_password: str,
    max_retries: int,
    attach_only: bool,
    keep_vm: bool,
    progress_cb=None,
    stop_event=None,
    window_coordinator=None,
):
    """Run all automated steps for one account; log DONE or exact FAIL step."""
    proc = None
    trace = TabTraceLogger(instance, adb_port, account.address, action="pipeline")
    android = Android(blue.adb, adb_port, trace=trace)
    owner_store = VmOwnerStore(owner_store_path_for(result_logger.path))
    owner_store.claim(instance, account.address)
    prev_ref, prev_redeemed = result_logger.latest_progress(account.address)
    own_ref = ref_store.get_own_ref(account.address) or prev_ref
    redeemed_code = prev_redeemed
    already_logged_created = account.address.casefold() in result_logger.created_emails(explicit_only=True)
    account_created = (account.address.casefold() in result_logger.created_emails()) or bool(own_ref)

    def emit(**fields):
        if progress_cb is not None:
            progress_cb(account.address, instance, fields)

    emit._trace = trace
    trace.info(
        f"PIPELINE_START attach={attach_only} keep_vm={keep_vm} created={account_created} "
        f"prev_ref={own_ref or '-'} prev_redeemed={redeemed_code or '-'}"
    )
    append_session_log("INFO", f"[{instance}|{adb_port}] Bắt đầu pipeline cho {account.address} (trace={trace.path.name})")

    emit(
        status="running",
        account_created=account_created,
        instance=instance,
        password=new_password,
        own_ref=own_ref,
        redeemed_code=redeemed_code,
        vpn_country="United States",
        vpn_attempt=0,
        step="STEP_01_INSTANCE_PREP",
        step_index=1,
        step_total=len(STEP_ORDER),
        step_label=STEP_LABELS["STEP_01_INSTANCE_PREP"]["label"],
        step_status="done",
    )

    def mark_done(*step_keys: str):
        for step_key in step_keys:
            meta = STEP_LABELS[step_key]
            emit(
                step=step_key,
                step_index=meta["index"],
                step_total=meta["total"],
                step_label=meta["label"],
                step_status="done",
            )

    try:
        def step2():
            nonlocal proc
            if not attach_only:
                proc = subprocess.Popen([str(blue.player), "--instance", instance])
                if window_coordinator is not None:
                    window_coordinator.notify_window_ready(proc.pid)
            android.wait_boot()
            android.ensure_apps(urban_apks, muse_apk)

        _run_step("STEP_02_BOOT_AND_APPS", step2, emit=emit, stop_event=stop_event)

        def step3():
            if not (attach_only and android.vpn_connected()):
                android.connect_urban_country("United States")
            return android.ensure_us_timezone(match_vpn_ip=True, emit=emit, force_stop_muse=True)

        active_tz = _run_step("STEP_03_URBAN_CONNECT_US", step3, emit=emit, stop_event=stop_event)
        emit(vpn_country="United States", vpn_timezone=active_tz)

        resume_stage = _run_step(
            "STEP_02_BOOT_AND_APPS",
            lambda: android.detect_resume_stage(timeout=25),
            emit=emit,
            stop_event=stop_event,
        )
        emit(muse_state=resume_stage)

        before_existing_uids: set[str] = set()
        if resume_stage == "existing_meta_account":
            before_existing_uids = _run_step(
                "STEP_04_MUSE_EMAIL",
                lambda: snapshot_uids(account),
                emit=emit,
                stop_event=stop_event,
            )
            _run_step(
                "STEP_04_MUSE_EMAIL",
                lambda: android.handle_existing_meta_account(account.address),
                emit=emit,
                stop_event=stop_event,
            )
            resume_stage = _run_step(
                "STEP_02_BOOT_AND_APPS",
                lambda: android.detect_resume_stage(timeout=25),
                emit=emit,
                stop_event=stop_event,
            )
            emit(muse_state=resume_stage)

        if resume_stage == "captcha":
            _run_step(
                "STEP_04_MUSE_EMAIL",
                lambda: (_ for _ in ()).throw(RuntimeError("Muse yêu cầu xác minh CAPTCHA.")),
                emit=emit,
                stop_event=stop_event,
            )
        if resume_stage == "verify_age_video":
            _run_step(
                "STEP_07_MUSE_STATE_AND_RETRY",
                lambda: (_ for _ in ()).throw(AccountVerificationRequired(VIDEO_AGE_VERIFY_MSG)),
                emit=emit,
                stop_event=stop_event,
            )

        if resume_stage == "email":
            before_signup_uids = _run_step("STEP_04_MUSE_EMAIL", lambda: snapshot_uids(account), emit=emit, stop_event=stop_event)
            _run_step("STEP_04_MUSE_EMAIL", lambda: android.fill_muse_email(account.address), emit=emit, stop_event=stop_event)
            _run_step(
                "STEP_05_MUSE_SIGNUP_OTP",
                lambda: android.submit_muse_otp(account, before_signup_uids, emit=emit),
                emit=emit,
                stop_event=stop_event,
            )
            _run_step(
                "STEP_06_MUSE_PROFILE_DOB",
                lambda: android.fill_muse_name_and_dob(emit=emit, email=account.address),
                emit=emit,
                stop_event=stop_event,
            )
            _run_step(
                "STEP_07_MUSE_STATE_AND_RETRY",
                lambda: android.bypass_muse_to_main_chat(max_retries=max_retries, emit=emit, stop_event=stop_event, account=account),
                emit=emit,
                stop_event=stop_event,
            )
        elif resume_stage == "otp":
            mark_done("STEP_04_MUSE_EMAIL")
            _run_step(
                "STEP_05_MUSE_SIGNUP_OTP",
                lambda: android.submit_muse_otp(account, before_existing_uids, emit=emit),
                emit=emit,
                stop_event=stop_event,
            )
            _run_step(
                "STEP_06_MUSE_PROFILE_DOB",
                lambda: android.fill_muse_name_and_dob(emit=emit, email=account.address),
                emit=emit,
                stop_event=stop_event,
            )
            _run_step(
                "STEP_07_MUSE_STATE_AND_RETRY",
                lambda: android.bypass_muse_to_main_chat(max_retries=max_retries, emit=emit, stop_event=stop_event, account=account),
                emit=emit,
                stop_event=stop_event,
            )
        elif resume_stage == "profile_dob":
            mark_done("STEP_04_MUSE_EMAIL", "STEP_05_MUSE_SIGNUP_OTP")
            _run_step(
                "STEP_06_MUSE_PROFILE_DOB",
                lambda: android.fill_muse_name_and_dob(emit=emit, email=account.address),
                emit=emit,
                stop_event=stop_event,
            )
            _run_step(
                "STEP_07_MUSE_STATE_AND_RETRY",
                lambda: android.bypass_muse_to_main_chat(max_retries=max_retries, emit=emit, stop_event=stop_event, account=account),
                emit=emit,
                stop_event=stop_event,
            )
        elif resume_stage in {"confirm_age", "join_waitlist", "get_started", "already_waitlisted"}:
            mark_done("STEP_04_MUSE_EMAIL", "STEP_05_MUSE_SIGNUP_OTP", "STEP_06_MUSE_PROFILE_DOB")
            _run_step(
                "STEP_07_MUSE_STATE_AND_RETRY",
                lambda: android.bypass_muse_to_main_chat(
                    max_retries=max_retries,
                    emit=emit,
                    stop_event=stop_event,
                    initial_state=resume_stage,
                    account=account,
                ),
                emit=emit,
                stop_event=stop_event,
            )
        elif resume_stage == "main_chat":
            mark_done(
                "STEP_04_MUSE_EMAIL",
                "STEP_05_MUSE_SIGNUP_OTP",
                "STEP_06_MUSE_PROFILE_DOB",
                "STEP_07_MUSE_STATE_AND_RETRY",
            )

        if not already_logged_created:
            account_created = True
            already_logged_created = True
            result_logger.log_created(
                account.address,
                instance,
                own_ref=own_ref,
                redeemed_code=redeemed_code,
                tz=active_tz,
            )
            emit(account_created=True)
        elif not account_created:
            account_created = True
            emit(account_created=True)

        note_store = AccountNoteStore(note_store_path_for(result_logger.path))
        existing_note = note_store.load_entries().get(account.address.casefold())
        already_checked_video = is_can_video_note_entry(existing_note)

        def _ensure_video_checked():
            nonlocal already_checked_video
            if already_checked_video:
                return
            emit(
                step="STEP_08_COPY_INVITE_CODE",
                step_index=STEP_LABELS["STEP_08_COPY_INVITE_CODE"]["index"],
                step_total=len(STEP_ORDER),
                step_label="Check tạo video trên Muse...",
                step_status="running",
            )
            try:
                vres = android.check_muse_video_capability(emit=emit, stop_event=stop_event)
            except (RuntimeError, OSError, subprocess.SubprocessError):
                emit(video_capability="unknown")
                return
            cap = (vres or {}).get("capability", "unknown")
            if cap == "no_video":
                note_store.set_many([account.address], NO_VIDEO_NOTE, color="red")
                already_checked_video = True
                emit(user_note=NO_VIDEO_NOTE, note_color="red", video_capability="no_video")
            elif cap == "can_video":
                note_store.set_many([account.address], CAN_VIDEO_NOTE, color="")
                already_checked_video = True
                emit(user_note=CAN_VIDEO_NOTE, note_color="", video_capability="can_video")
            else:
                emit(video_capability="unknown")

        existing_ref = ref_store.get_own_ref(account.address) or own_ref
        if existing_ref:
            if not already_checked_video:
                _run_step("STEP_08_COPY_INVITE_CODE", _ensure_video_checked, emit=emit, stop_event=stop_event)
            own_ref = existing_ref
            if not ref_store.get_own_ref(account.address):
                ref_store.append_own_ref(account.address, own_ref)
            emit(own_ref=own_ref)
            mark_done("STEP_08_COPY_INVITE_CODE")
        else:
            def step8():
                nonlocal own_ref
                _ensure_video_checked()
                own_ref = android.copy_invite_code()
                ref_store.append_own_ref(account.address, own_ref)
                emit(own_ref=own_ref)

            _run_step("STEP_08_COPY_INVITE_CODE", step8, emit=emit, stop_event=stop_event)

        if redeemed_code:
            emit(redeemed_code=redeemed_code)
            mark_done("STEP_09_REDEEM_REFERRAL")
        else:
            def step9():
                nonlocal redeemed_code
                tried_codes: set[str] = set()
                for attempt_idx in range(5):
                    cur_notes = note_store.load_entries()
                    managed = result_logger.created_emails() | {account.address.casefold()}
                    candidate = ref_store.pick_eligible_ref(
                        exclude_email=account.address,
                        note_entries=cur_notes,
                        managed_emails=managed,
                        exclude_codes=tried_codes,
                    )
                    if not candidate:
                        return
                    try:
                        if android.redeem_referral_code(candidate, clear_existing=(attempt_idx > 0)):
                            ref_store.increment_ref(candidate)
                            redeemed_code = candidate
                        else:
                            redeemed_code = ALREADY_REDEEMED_SENTINEL
                        emit(redeemed_code=redeemed_code)
                        return
                    except ReferralCodeExhausted:
                        ref_store.mark_exhausted(candidate)
                        tried_codes.add(candidate.strip().upper())
                        continue

            _run_step("STEP_09_REDEEM_REFERRAL", step9, emit=emit, stop_event=stop_event)

        if has_password_reset_confirmation(account):
            mark_done(
                "STEP_10_OPEN_META_FORGOT_PW",
                "STEP_11_CHROME_FIND_ACCOUNT",
                "STEP_12_CHROME_RESET_PASSWORD",
            )
        else:
            before_meta_uids = _run_step(
                "STEP_10_OPEN_META_FORGOT_PW",
                lambda: snapshot_uids(account),
                emit=emit,
                stop_event=stop_event,
            )
            _run_step(
                "STEP_10_OPEN_META_FORGOT_PW",
                lambda: android.navigate_to_meta_forgot_password(
                    account=account,
                    before_uids=before_meta_uids,
                    emit=emit,
                ),
                emit=emit,
                stop_event=stop_event,
            )
            _run_step("STEP_11_CHROME_FIND_ACCOUNT", lambda: android.chrome_find_account(account.address), emit=emit, stop_event=stop_event)

            before_reset_uids = _run_step("STEP_12_CHROME_RESET_PASSWORD", lambda: snapshot_uids(account), emit=emit, stop_event=stop_event)
            _run_step(
                "STEP_12_CHROME_RESET_PASSWORD",
                lambda: android.chrome_reset_password(account, before_reset_uids, new_password, emit=emit),
                emit=emit,
                stop_event=stop_event,
            )

        if not keep_vm:
            _run_step(
                "STEP_13_SHUTDOWN_AND_DELETE_VM",
                lambda: blue.delete_instance(instance, proc=proc, adb_port=adb_port),
                emit=emit,
                stop_event=stop_event,
            )
            owner_store.release(instance)
            note = "Hoàn thành, đã tắt và xóa giả lập"
        else:
            note = "Hoàn thành (giữ lại giả lập)"

        result_logger.log_done(account.address, new_password, own_ref, redeemed_code, instance, note, tz=active_tz)
        trace.info(f"PIPELINE_DONE own_ref={own_ref or '-'} redeemed={redeemed_code or '-'} tz={active_tz or '-'}")
        append_session_log("INFO", f"[{instance}] DONE {account.address} | ref={own_ref or '-'} | redeemed={redeemed_code or '-'}")
        emit(status="done", account_created=True, note=note)
        return own_ref, redeemed_code

    except StepError as error:
        safe_email = re.sub(r"[^A-Za-z0-9_.-]+", "_", account.address)
        shot_name = f"{safe_email}_{error.step}.png"
        diag_base = TOOL / "work" / "errors" / f"{safe_email}_{error.step}"
        diag_info = android.capture_error_diagnostics(
            diag_base,
            step=error.step,
            error=error.message,
            instance=instance,
            email=account.address,
        )
        has_shot = bool(diag_info.get("has_png"))
        append_session_log("ERROR", f"[{instance}] FAIL {account.address} @ {error.step}: {error.message}")
        is_failed_unsaved_tempmail = (getattr(account, "provider", "hotmail") == "mailtm") and not account_created
        if (not keep_vm or is_failed_unsaved_tempmail) and not attach_only:
            try:
                blue.delete_instance(instance, proc=proc, adb_port=adb_port)
                owner_store.release(instance)
            except (OSError, RuntimeError, subprocess.SubprocessError):
                try:
                    blue.shutdown_instance(instance, proc=proc, adb_port=adb_port)
                except (OSError, RuntimeError, subprocess.SubprocessError):
                    pass
        if not is_failed_unsaved_tempmail:
            result_logger.log_fail(
                account.address,
                error.step,
                instance,
                error.message,
                own_ref=own_ref,
                redeemed_code=redeemed_code,
                created=account_created,
            )
        is_verify_err = bool(getattr(error, "requires_verify", False)) and not account_created
        fail_note = (
            "Đã tạo thành công — Chưa đổi MK (để sau chạy lại)"
            if (account_created and error.deferred)
            else (
                "Đã tạo thành công — chờ hoàn tất bước phụ"
                if account_created
                else (
                    VIDEO_AGE_VERIFY_NOTE
                    if is_verify_err
                    else ("Chưa đổi MK (để sau chạy lại)" if error.deferred else "")
                )
            )
        )
        emit(
            status="created" if account_created else ("verify" if is_verify_err else "fail"),
            account_created=account_created,
            password="",
            own_ref=own_ref,
            redeemed_code=redeemed_code,
            note=fail_note,
            step=error.step,
            step_label=VIDEO_AGE_VERIFY_NOTE if is_verify_err else STEP_LABELS.get(error.step, {}).get("label", error.step),
            step_status="fail",
            error_step=error.step,
            error_message=error.message,
            error_screenshot=shot_name if has_shot else "",
            requires_verify=is_verify_err,
        )
        raise
    finally:
        trace.close()


def sorted_numbered_tabs(blue: BlueStacks) -> list[tuple[int, str, int]]:
    """Return existing numbered BlueStacks tabs sorted ascending as (tab_number, instance, port)."""
    numbered = blue.numbered_instances()
    return sorted(
        ((int(name), inst, port) for name, (inst, port) in numbered.items() if name.isdecimal()),
        key=lambda item: item[0],
    )


def _execute_wave(
    blue: BlueStacks,
    wave_assignments: list[tuple[Account, str, int]],
    urban_apks: list[Path],
    muse_apk: Path,
    ref_store: RefStore,
    result_logger: ResultLogger,
    *,
    jobs: int,
    new_password: str,
    max_retries: int,
    attach_only: bool,
    keep_vm: bool,
    arrange_windows: bool,
    stop_event=None,
    progress_cb=None,
    log_cb=None,
    pipeline_runner=run_account_pipeline,
    arrange_fn=arrange_bluestacks_windows,
    on_result=None,
) -> list[tuple[str, str, str]]:
    workers = max(1, min(jobs, len(wave_assignments)))
    coordinator = None
    if arrange_windows:
        if attach_only:
            arrange_fn()
        else:
            coordinator = WindowArrangeCoordinator(
                expected_count=workers,
                arrange_fn=arrange_fn,
                log_cb=log_cb,
            )

    failures: list[tuple[str, str, str]] = []
    extra_kwargs = {"window_coordinator": coordinator} if coordinator is not None else {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(
                pipeline_runner,
                blue,
                acc,
                inst,
                port,
                urban_apks,
                muse_apk,
                ref_store,
                result_logger,
                new_password=new_password,
                max_retries=max_retries,
                attach_only=attach_only,
                keep_vm=keep_vm,
                progress_cb=progress_cb,
                stop_event=stop_event,
                **extra_kwargs,
            ): (acc, inst)
            for acc, inst, port in wave_assignments
        }
        for future in as_completed(futures):
            acc, inst = futures[future]
            try:
                own_ref, redeemed = future.result()
                if on_result is not None:
                    on_result(acc, inst, own_ref, redeemed, None)
            except StepError as err:
                failures.append((acc.address, err.step, str(err.message)))
                if on_result is not None:
                    on_result(acc, inst, "", "", err)
            except Exception as err:
                failures.append((acc.address, "UNKNOWN", str(err)))
                if on_result is not None:
                    on_result(acc, inst, "", "", err)
    return failures


def run_waves(
    blue: BlueStacks,
    accounts: list[Account],
    urban_apks: list[Path],
    muse_apk: Path,
    ref_store: RefStore,
    result_logger: ResultLogger,
    *,
    mode: str,
    tabs: list[str] | tuple[str, ...] = (),
    jobs: int = DEFAULT_JOBS,
    new_password: str = DEFAULT_PASSWORD,
    max_retries: int = DEFAULT_MAX_RETRIES,
    keep_vm: bool = False,
    arrange_windows: bool = True,
    stop_event=None,
    progress_cb=None,
    log_cb=None,
    pipeline_runner=run_account_pipeline,
    arrange_fn=arrange_bluestacks_windows,
    on_result=None,
) -> list[tuple[str, str, str]]:
    """Run accounts across one or more waves, cloning new VMs automatically when needed."""
    if not accounts:
        return []

    def emit_log(msg: str):
        if log_cb is not None:
            log_cb(msg)

    common_kwargs = {
        "jobs": jobs,
        "new_password": new_password,
        "max_retries": max_retries,
        "keep_vm": keep_vm,
        "arrange_windows": arrange_windows,
        "stop_event": stop_event,
        "progress_cb": progress_cb,
        "log_cb": log_cb,
        "pipeline_runner": pipeline_runner,
        "arrange_fn": arrange_fn,
        "on_result": on_result,
    }

    owner_store = VmOwnerStore(owner_store_path_for(result_logger.path))
    sorted_tabs = sorted_numbered_tabs(blue)
    existing_by_inst = {inst: (tab_num, port) for tab_num, inst, port in sorted_tabs}
    tab_by_num = {str(tab_num): (inst, port) for tab_num, inst, port in sorted_tabs}
    existing_set = set(existing_by_inst.keys())
    owner_store.prune_missing(existing_set)
    owner_store.seed_from_results(result_logger, existing_set)

    if mode == "tabs":
        numbered = blue.numbered_instances()
        if len(tabs) < len(accounts):
            raise RuntimeError("Số tab trong --tabs ít hơn số tài khoản cần chạy.")
        assignments = []
        for acc, tab_name in zip(accounts, tabs):
            if tab_name not in numbered:
                raise RuntimeError(f"Không tìm thấy tab '{tab_name}' trong BlueStacks.")
            inst, port = numbered[tab_name]
            owner = owner_store.get_owner(inst)
            if owner and owner.casefold() != acc.address.casefold():
                raise RuntimeError(f"Tab '{tab_name}' ({inst}) đang giữ dữ liệu của tài khoản khác ({owner}).")
            owner_store.claim(inst, acc.address)
            assignments.append((acc, inst, port))
        return _execute_wave(
            blue, assignments, urban_apks, muse_apk, ref_store, result_logger,
            attach_only=False, **common_kwargs,
        )

    def _assign_from_existing_tabs(allow_mismatch_unowned: bool):
        assigned: list[tuple[Account, str, int]] = []
        unassigned: list[Account] = []
        used_insts: set[str] = set()
        for acc in accounts:
            owned_inst = owner_store.get_instance_for_email(acc.address, existing_set)
            if owned_inst and owned_inst not in used_insts:
                tab_num, port = existing_by_inst[owned_inst]
                used_insts.add(owned_inst)
                assigned.append((acc, owned_inst, port))
                emit_log(f"Nick #{acc.line} ({acc.address}) -> mở lại giả lập riêng {owned_inst} (Tab {tab_num}).")
                continue
            exact = tab_by_num.get(str(acc.line))
            if exact:
                inst, port = exact
                if owner_store.get_owner(inst) is None and inst not in used_insts:
                    owner_store.claim(inst, acc.address)
                    used_insts.add(inst)
                    assigned.append((acc, inst, port))
                    emit_log(f"Nick #{acc.line} ({acc.address}) -> dùng tab trống số {acc.line} ({inst}).")
                    continue
            unassigned.append(acc)

        if allow_mismatch_unowned and unassigned:
            free_tabs = [
                (tab_num, inst, port)
                for tab_num, inst, port in sorted_tabs
                if owner_store.get_owner(inst) is None and inst not in used_insts
            ]
            still_unassigned: list[Account] = []
            for acc in unassigned:
                if free_tabs:
                    tab_num, inst, port = free_tabs.pop(0)
                    owner_store.claim(inst, acc.address)
                    used_insts.add(inst)
                    assigned.append((acc, inst, port))
                    emit_log(f"Nick #{acc.line} ({acc.address}) -> dùng tab trống số {tab_num} ({inst}).")
                else:
                    still_unassigned.append(acc)
            unassigned = still_unassigned
        return assigned, unassigned

    if mode == "reuse_numbered":
        assignments, unassigned = _assign_from_existing_tabs(allow_mismatch_unowned=True)
        if unassigned:
            raise RuntimeError(
                f"Không đủ tab trống cho {len(unassigned)} tài khoản (các tab đang giữ nick bị lỗi). "
                "Hãy chuyển sang chế độ 'Tự dùng tab có sẵn, hết thì tạo mới'."
            )
        return _execute_wave(
            blue, assignments, urban_apks, muse_apk, ref_store, result_logger,
            attach_only=False, **common_kwargs,
        )

    if mode == "attach":
        running_vms = blue.running_vms()
        assignments, unassigned = _assign_from_existing_tabs(allow_mismatch_unowned=True)
        if unassigned:
            raise RuntimeError(
                f"Không đủ tab trống đang chạy cho {len(unassigned)} tài khoản ({len(running_vms)} tab đang mở)."
            )
        return _execute_wave(
            blue, assignments, urban_apks, muse_apk, ref_store, result_logger,
            attach_only=True, **common_kwargs,
        )

    if mode not in {"auto_create", "clone"}:
        raise ValueError(f"Chế độ giả lập không hợp lệ: {mode}")

    create_params = inspect.signature(blue.create_batch).parameters

    def _call_create_batch(count: int, next_tab: int, desired_names: list[str], *, allow_running_clones: bool = False):
        kwargs = {"start_tab_number": next_tab, "log_cb": log_cb}
        if "tab_names" in create_params:
            kwargs["tab_names"] = desired_names
        if allow_running_clones and "allow_running_clones" in create_params:
            kwargs["allow_running_clones"] = True
        return blue.create_batch(count, **kwargs)

    workers = max(1, min(MAX_JOBS, int(jobs), len(accounts)))
    all_failures: list[tuple[str, str, str]] = []
    pending = deque(accounts)
    in_flight_insts: set[str] = set()

    def _acquire_slots(batch_accs: list[Account], *, allow_running_clones: bool) -> list[tuple[Account, str, int]]:
        if not batch_accs:
            return []
        current_tabs = sorted_numbered_tabs(blue)
        cur_by_inst = {inst: (tab_num, port) for tab_num, inst, port in current_tabs}
        cur_by_num = {str(tab_num): (inst, port) for tab_num, inst, port in current_tabs}
        cur_existing_set = set(cur_by_inst.keys())
        owner_store.prune_missing(cur_existing_set)

        if mode == "clone":
            next_tab = max((item[0] for item in current_tabs), default=0) + 1
            desired_names = [str(acc.line) for acc in batch_accs]
            emit_log(
                f"Đang clone {len(batch_accs)} giả lập (tab {', '.join(desired_names)}) từ Rvc64..."
            )
            created = _call_create_batch(
                len(batch_accs), next_tab, desired_names, allow_running_clones=allow_running_clones
            )
            slots: list[tuple[Account, str, int]] = []
            for acc, (inst, port, _tab) in zip(batch_accs, created):
                owner_store.claim(inst, acc.address)
                in_flight_insts.add(inst)
                slots.append((acc, inst, port))
            return slots

        slot_assignment: dict[int, tuple[str, int]] = {}
        to_create: list[Account] = []
        for acc in batch_accs:
            owned_inst = owner_store.get_instance_for_email(acc.address, cur_existing_set)
            if owned_inst and owned_inst not in in_flight_insts:
                tab_num, port = cur_by_inst[owned_inst]
                in_flight_insts.add(owned_inst)
                slot_assignment[id(acc)] = (owned_inst, port)
                emit_log(f"Nick #{acc.line} ({acc.address}) -> mở lại giả lập riêng {owned_inst} (Tab {tab_num}).")
                continue
            exact = cur_by_num.get(str(acc.line))
            if exact:
                inst, port = exact
                if owner_store.get_owner(inst) is None and inst not in in_flight_insts:
                    owner_store.claim(inst, acc.address)
                    in_flight_insts.add(inst)
                    slot_assignment[id(acc)] = (inst, port)
                    emit_log(f"Nick #{acc.line} ({acc.address}) -> dùng tab trống số {acc.line} ({inst}).")
                    continue
            to_create.append(acc)

        if to_create:
            next_tab = max((item[0] for item in current_tabs), default=0) + 1
            desired_names = [str(acc.line) for acc in to_create]
            emit_log(
                f"Đang clone {len(to_create)} giả lập (tab {', '.join(desired_names)}) từ Rvc64..."
            )
            created = _call_create_batch(
                len(to_create), next_tab, desired_names, allow_running_clones=allow_running_clones
            )
            for acc, (inst, port, _tab) in zip(to_create, created):
                owner_store.claim(inst, acc.address)
                in_flight_insts.add(inst)
                slot_assignment[id(acc)] = (inst, port)

        return [(acc, *slot_assignment[id(acc)]) for acc in batch_accs]

    coordinator = (
        WindowArrangeCoordinator(
            expected_count=workers,
            arrange_fn=arrange_fn,
            log_cb=log_cb,
        )
        if arrange_windows
        else None
    )
    extra_kwargs = {"window_coordinator": coordinator} if coordinator is not None else {}

    def _submit_slot(pool, acc: Account, inst: str, port: int):
        return pool.submit(
            pipeline_runner,
            blue,
            acc,
            inst,
            port,
            urban_apks,
            muse_apk,
            ref_store,
            result_logger,
            new_password=new_password,
            max_retries=max_retries,
            attach_only=False,
            keep_vm=keep_vm,
            progress_cb=progress_cb,
            stop_event=stop_event,
            **extra_kwargs,
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        active_futures = {}
        initial_batch: list[Account] = []
        while len(initial_batch) < workers and pending and not (stop_event is not None and stop_event.is_set()):
            initial_batch.append(pending.popleft())

        if initial_batch:
            try:
                initial_slots = _acquire_slots(initial_batch, allow_running_clones=True)
            except Exception as err:
                for failed_acc in initial_batch:
                    all_failures.append((failed_acc.address, "STEP_00_CLONE_VM", str(err)))
                    if on_result is not None:
                        on_result(failed_acc, "", "", "", err)
                return all_failures
            for acc, inst, port in initial_slots:
                fut = _submit_slot(pool, acc, inst, port)
                active_futures[fut] = (acc, inst)

        while active_futures:
            done_set, _ = wait(list(active_futures.keys()), return_when=FIRST_COMPLETED)
            for future in done_set:
                acc, inst = active_futures.pop(future)
                in_flight_insts.discard(inst)
                try:
                    own_ref, redeemed = future.result()
                    if on_result is not None:
                        on_result(acc, inst, own_ref, redeemed, None)
                except StepError as err:
                    all_failures.append((acc.address, err.step, str(err.message)))
                    if on_result is not None:
                        on_result(acc, inst, "", "", err)
                except Exception as err:
                    all_failures.append((acc.address, "UNKNOWN", str(err)))
                    if on_result is not None:
                        on_result(acc, inst, "", "", err)

            while len(active_futures) < workers and pending and not (stop_event is not None and stop_event.is_set()):
                next_acc = pending.popleft()
                try:
                    slots = _acquire_slots([next_acc], allow_running_clones=True)
                except Exception as err:
                    all_failures.append((next_acc.address, "STEP_00_CLONE_VM", str(err)))
                    if on_result is not None:
                        on_result(next_acc, "", "", "", err)
                    continue
                for acc_item, inst_item, port_item in slots:
                    fut = _submit_slot(pool, acc_item, inst_item, port_item)
                    active_futures[fut] = (acc_item, inst_item)

    return all_failures


def open_account_session(
    blue: BlueStacks,
    account: Account,
    instance: str,
    adb_port: int,
    urban_apks: list[Path],
    muse_apk: Path,
    *,
    already_running: bool = False,
    window_coordinator: WindowArrangeCoordinator | None = None,
    progress_cb=None,
    stop_event: threading.Event | None = None,
    trace: TabTraceLogger | None = None,
) -> dict:
    """Open an account in BlueStacks with US VPN, synced US timezone, auto-login, and keep VM open."""
    owns_trace = trace is None
    if trace is None:
        trace = TabTraceLogger(instance, adb_port, account.address, action="open_session")

    def emit(**fields):
        if progress_cb is not None:
            progress_cb(account.address, instance, fields)

    def check_stop():
        if stop_event is not None and stop_event.is_set():
            raise CancelledError("Đã dừng thao tác mở nick theo yêu cầu.")

    android = Android(blue.adb, adb_port, trace=trace)
    try:
        trace.info(f"OPEN_SESSION_START already_running={already_running}")
        append_session_log("INFO", f"[{instance}|{adb_port}] Mở phiên {account.address} (trace={trace.path.name})")
        emit(
            instance=instance,
            step_label="Mở nick: Khởi động Android & App",
            step_status="running",
        )
        check_stop()

        if not already_running:
            proc = subprocess.Popen([str(blue.player), "--instance", instance])
            if window_coordinator is not None:
                window_coordinator.notify_window_ready(proc.pid)

        android.wait_boot()
        android.ensure_apps(urban_apks, muse_apk)

        check_stop()
        emit(step_label="Mở nick: Bật Urban VPN & Múi giờ US")
        if not android.vpn_connected():
            last_vpn_err = None
            for attempt, pref_prem in enumerate((True, False), 1):
                check_stop()
                if attempt > 1:
                    emit(step_label="Mở nick: Thử kết nối lại Urban VPN US...")
                try:
                    if "prefer_premium" in inspect.signature(android.connect_urban_country).parameters:
                        android.connect_urban_country("United States", prefer_premium=pref_prem)
                    else:
                        android.connect_urban_country("United States")
                    last_vpn_err = None
                    break
                except (RuntimeError, OSError, subprocess.SubprocessError) as vpn_err:
                    last_vpn_err = vpn_err
                    if attempt == 2:
                        raise
            if last_vpn_err is not None:
                raise last_vpn_err
        active_tz = android.ensure_us_timezone(match_vpn_ip=True, emit=emit, force_stop_muse=True)
        emit(vpn_country="United States", vpn_timezone=active_tz)

        check_stop()
        emit(step_label="Mở nick: Mở Muse & tự đăng nhập")
        stage = android.detect_resume_stage(timeout=25)
        emit(muse_state=stage)

        if stage == "captcha":
            raise RuntimeError("Muse yêu cầu xác minh CAPTCHA.")
        if stage == "verify_age_video":
            raise AccountVerificationRequired(VIDEO_AGE_VERIFY_MSG)

        before_uids: set[str] = set()
        if stage == "existing_meta_account":
            before_uids = snapshot_uids(account)
            android.handle_existing_meta_account(account.address)
            stage = android.detect_resume_stage(timeout=25)
            emit(muse_state=stage)

        if stage == "email":
            before_uids = snapshot_uids(account)
            android.fill_muse_email(account.address)
            check_stop()
            emit(step_label="Mở nick: Đợi & điền OTP đăng nhập")
            android.submit_muse_otp(account, before_uids, emit=emit)
        elif stage == "otp":
            emit(step_label="Mở nick: Đợi & điền OTP đăng nhập")
            android.submit_muse_otp(account, before_uids, emit=emit)

        final_stage = stage
        get_started_taps = 0
        existing_taps = 0
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            check_stop()
            nodes = muse_nodes_only(android.nodes())
            if android.dismiss_muse_promo_sheet(nodes):
                continue
            cur_stage = classify_muse_screen(nodes)
            if cur_stage != "unknown":
                final_stage = cur_stage
                emit(muse_state=cur_stage)
            if cur_stage == "main_chat":
                break
            if cur_stage == "existing_meta_account":
                if existing_taps >= 2:
                    break
                android.handle_existing_meta_account(account.address)
                existing_taps += 1
                continue
            if cur_stage == "get_started":
                if get_started_taps >= 2:
                    break
                android.tap_safe_muse_button(
                    {"continue"},
                    required_screen_terms=("get started with muse", "your personal ai agent"),
                )
                get_started_taps += 1
                time.sleep(3)
                continue
            if cur_stage == "verify_age_video":
                raise AccountVerificationRequired(VIDEO_AGE_VERIFY_MSG)
            if cur_stage in {"confirm_age", "join_waitlist", "already_waitlisted", "profile_dob", "captcha"}:
                break
            time.sleep(2)

        trace.info(f"OPEN_SESSION_DONE stage={final_stage} tz={active_tz}")
        return {
            "instance": instance,
            "vpn_timezone": active_tz,
            "stage": final_stage,
        }
    except Exception as err:
        trace.error(f"OPEN_SESSION_FAIL: {err}\n{traceback.format_exc().rstrip()}")
        safe_email = re.sub(r"[^A-Za-z0-9_.-]+", "_", account.address)
        android.capture_error_diagnostics(
            TOOL / "work" / "errors" / f"{safe_email}_OPEN_SESSION",
            step="OPEN_SESSION",
            error=str(err),
            instance=instance,
            email=account.address,
        )
        raise
    finally:
        if owns_trace:
            trace.close()


def open_accounts_batch(
    blue: BlueStacks,
    accounts: list[Account],
    urban_apks: list[Path],
    muse_apk: Path,
    result_file: Path,
    *,
    arrange_windows: bool = True,
    stop_event: threading.Event | None = None,
    progress_cb=None,
    log_cb=None,
    open_runner=open_account_session,
    arrange_fn=arrange_bluestacks_windows,
    on_result=None,
):
    """Clone/reuse VMs for 1..5 accounts, launch with US VPN/TZ & auto-login, and leave open."""
    if not accounts:
        return []

    def emit_log(msg: str):
        if log_cb is not None:
            log_cb(msg)

    owner_store = VmOwnerStore(owner_store_path_for(result_file))
    sorted_tabs = sorted_numbered_tabs(blue)
    existing_by_inst = {inst: (tab_num, port) for tab_num, inst, port in sorted_tabs}
    existing_set = set(existing_by_inst.keys())
    owner_store.prune_missing(existing_set)
    running_vms = blue.running_vms()

    slot_map: dict[int, tuple[str, int]] = {}
    need_clone: list[Account] = []
    for acc in accounts:
        owned_inst = owner_store.get_instance_for_email(acc.address, existing_set)
        if owned_inst:
            tab_num, port = existing_by_inst[owned_inst]
            slot_map[id(acc)] = (owned_inst, port)
            emit_log(f"Mở nick #{acc.line} ({acc.address}) -> dùng lại giả lập riêng {owned_inst} (Tab {tab_num}).")
        else:
            need_clone.append(acc)

    if need_clone:
        next_tab = max((item[0] for item in sorted_tabs), default=0) + 1
        desired_names = [str(acc.line) for acc in need_clone]
        emit_log(f"Đang clone {len(need_clone)} giả lập US mới (tab {', '.join(desired_names)}) để mở nick...")
        kwargs = {"start_tab_number": next_tab, "log_cb": log_cb}
        if "tab_names" in inspect.signature(blue.create_batch).parameters:
            kwargs["tab_names"] = desired_names
        created = blue.create_batch(len(need_clone), **kwargs)
        for acc, (inst, port, _tab) in zip(need_clone, created):
            owner_store.claim(inst, acc.address)
            slot_map[id(acc)] = (inst, port)

    assignments = [(acc, *slot_map[id(acc)]) for acc in accounts]
    to_launch = sum(1 for _acc, inst, _port in assignments if inst not in running_vms)
    coordinator = None
    if arrange_windows:
        if to_launch > 0:
            coordinator = WindowArrangeCoordinator(
                expected_count=to_launch,
                arrange_fn=arrange_fn,
                log_cb=log_cb,
            )
        else:
            arrange_fn()

    results = []
    workers = max(1, len(assignments))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {}
        for acc, inst, port in assignments:
            is_up = inst in running_vms
            extra = {"window_coordinator": coordinator} if (coordinator is not None and not is_up) else {}
            fut = pool.submit(
                open_runner,
                blue,
                acc,
                inst,
                port,
                urban_apks,
                muse_apk,
                already_running=is_up,
                progress_cb=progress_cb,
                stop_event=stop_event,
                **extra,
            )
            futures[fut] = (acc, inst)

        for future in as_completed(futures):
            acc, inst = futures[future]
            try:
                info = future.result()
                results.append((acc, info, None))
                if on_result is not None:
                    on_result(acc, inst, info, None)
            except Exception as err:
                results.append((acc, None, err))
                if on_result is not None:
                    on_result(acc, inst, None, err)
    return results


def check_video_account_session(
    blue: BlueStacks,
    account: Account,
    instance: str,
    adb_port: int,
    urban_apks: list[Path],
    muse_apk: Path,
    *,
    already_running: bool = False,
    keep_vm: bool = False,
    window_coordinator: WindowArrangeCoordinator | None = None,
    progress_cb=None,
    stop_event: threading.Event | None = None,
    owner_store: VmOwnerStore | None = None,
) -> dict:
    """Open account in BlueStacks, ask Muse if it can create videos, and clean up temporary VM."""
    trace = TabTraceLogger(instance, adb_port, account.address, action="check_video")

    def emit(**fields):
        if progress_cb is not None:
            progress_cb(account.address, instance, fields)

    try:
        info = open_account_session(
            blue,
            account,
            instance,
            adb_port,
            urban_apks,
            muse_apk,
            already_running=already_running,
            window_coordinator=window_coordinator,
            progress_cb=progress_cb,
            stop_event=stop_event,
            trace=trace,
        )
        if info.get("stage") == "main_chat":
            emit(step_label="Check video: Đang hỏi Muse & đọc phản hồi...")
            android = Android(blue.adb, adb_port, trace=trace)
            try:
                res = android.check_muse_video_capability(emit=emit, stop_event=stop_event)
            except Exception as err:
                safe_email = re.sub(r"[^A-Za-z0-9_.-]+", "_", account.address)
                android.capture_error_diagnostics(
                    TOOL / "work" / "errors" / f"{safe_email}_CHECK_VIDEO",
                    step="CHECK_VIDEO",
                    error=str(err),
                    instance=instance,
                    email=account.address,
                )
                raise
            info["capability"] = res.get("capability", "unknown")
            info["reply"] = res.get("reply", "")
            info["has_voice_call"] = bool(res.get("has_voice_call"))
            trace.info(f"CHECK_VIDEO_DONE capability={info['capability']} reply={info['reply'][:160]!r}")
            append_session_log("INFO", f"[{instance}] CHECK_VIDEO {account.address} -> {info['capability']}")
        else:
            info["capability"] = "unknown"
            info["reply"] = ""
            info["has_voice_call"] = False
            trace.warn(f"CHECK_VIDEO_SKIPPED stage={info.get('stage')}")
        return info
    finally:
        trace.close()
        if not already_running and not keep_vm and instance != TEMPLATE.name:
            try:
                blue.delete_instance(instance, adb_port=adb_port)
            except (OSError, RuntimeError, subprocess.SubprocessError):
                pass
            if owner_store is not None:
                try:
                    owner_store.release(instance)
                except (OSError, ValueError):
                    pass


def check_video_accounts_batch(
    blue: BlueStacks,
    accounts: list[Account],
    urban_apks: list[Path],
    muse_apk: Path,
    result_file: Path,
    *,
    jobs: int = DEFAULT_JOBS,
    keep_vm: bool = False,
    arrange_windows: bool = True,
    stop_event: threading.Event | None = None,
    progress_cb=None,
    log_cb=None,
    check_runner=check_video_account_session,
    arrange_fn=arrange_bluestacks_windows,
    on_result=None,
) -> list:
    """Run batch video-capability checks in a continuous rolling pool of `jobs` workers."""
    if not accounts:
        return []

    def emit_log(msg: str):
        if log_cb is not None:
            log_cb(msg)

    owner_store = VmOwnerStore(owner_store_path_for(result_file))
    workers = max(1, min(MAX_JOBS, int(jobs), len(accounts)))
    accepts_owner_store = "owner_store" in inspect.signature(check_runner).parameters
    accepts_keep_vm = "keep_vm" in inspect.signature(check_runner).parameters
    accepts_window_coord = "window_coordinator" in inspect.signature(check_runner).parameters
    create_params = inspect.signature(blue.create_batch).parameters
    all_results = []
    pending = deque(accounts)
    in_flight_insts: set[str] = set()

    def _acquire_check_slots(batch_accs: list[Account]) -> list[tuple[Account, str, int, bool]]:
        sorted_tabs = sorted_numbered_tabs(blue)
        existing_by_inst = {inst: (tab_num, port) for tab_num, inst, port in sorted_tabs}
        existing_set = set(existing_by_inst.keys())
        owner_store.prune_missing(existing_set)
        running_vms = blue.running_vms()

        slot_map: dict[int, tuple[str, int]] = {}
        need_clone: list[Account] = []
        for acc in batch_accs:
            owned_inst = owner_store.get_instance_for_email(acc.address, existing_set)
            if owned_inst and owned_inst not in in_flight_insts:
                tab_num, port = existing_by_inst[owned_inst]
                in_flight_insts.add(owned_inst)
                slot_map[id(acc)] = (owned_inst, port)
                emit_log(f"Check video #{acc.line} ({acc.address}) -> dùng giả lập {owned_inst} (Tab {tab_num}).")
            else:
                need_clone.append(acc)

        if need_clone:
            next_tab = max((item[0] for item in sorted_tabs), default=0) + 1
            desired_names = [str(acc.line) for acc in need_clone]
            emit_log(
                f"Clone {len(need_clone)} giả lập US (tab {', '.join(desired_names)}) để check video..."
            )
            kwargs = {"start_tab_number": next_tab, "log_cb": log_cb}
            if "tab_names" in create_params:
                kwargs["tab_names"] = desired_names
            if "allow_running_clones" in create_params:
                kwargs["allow_running_clones"] = True
            created = blue.create_batch(len(need_clone), **kwargs)
            for acc, (inst, port, _tab) in zip(need_clone, created):
                owner_store.claim(inst, acc.address)
                in_flight_insts.add(inst)
                slot_map[id(acc)] = (inst, port)

        return [(acc, slot_map[id(acc)][0], slot_map[id(acc)][1], slot_map[id(acc)][0] in running_vms) for acc in batch_accs]

    coordinator = None
    if arrange_windows:
        coordinator = WindowArrangeCoordinator(
            expected_count=workers,
            arrange_fn=arrange_fn,
            log_cb=log_cb,
        )

    def _submit_check(pool, acc: Account, inst: str, port: int, is_up: bool):
        extra = {}
        if coordinator is not None and not is_up and accepts_window_coord:
            extra["window_coordinator"] = coordinator
        if accepts_keep_vm:
            extra["keep_vm"] = keep_vm
        if accepts_owner_store:
            extra["owner_store"] = owner_store
        return pool.submit(
            check_runner,
            blue,
            acc,
            inst,
            port,
            urban_apks,
            muse_apk,
            already_running=is_up,
            progress_cb=progress_cb,
            stop_event=stop_event,
            **extra,
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        active_futures = {}
        initial_batch: list[Account] = []
        while len(initial_batch) < workers and pending and not (stop_event is not None and stop_event.is_set()):
            initial_batch.append(pending.popleft())

        if initial_batch:
            try:
                initial_slots = _acquire_check_slots(initial_batch)
            except Exception as err:
                for failed_acc in initial_batch:
                    all_results.append((failed_acc, None, err))
                    if on_result is not None:
                        on_result(failed_acc, "", None, err)
                return all_results
            for acc, inst, port, is_up in initial_slots:
                fut = _submit_check(pool, acc, inst, port, is_up)
                active_futures[fut] = (acc, inst)

        while active_futures:
            done_set, _ = wait(list(active_futures.keys()), return_when=FIRST_COMPLETED)
            for future in done_set:
                acc, inst = active_futures.pop(future)
                in_flight_insts.discard(inst)
                try:
                    info = future.result()
                    all_results.append((acc, info, None))
                    if on_result is not None:
                        on_result(acc, inst, info, None)
                except Exception as err:
                    all_results.append((acc, None, err))
                    if on_result is not None:
                        on_result(acc, inst, None, err)

            while len(active_futures) < workers and pending and not (stop_event is not None and stop_event.is_set()):
                next_acc = pending.popleft()
                try:
                    slots = _acquire_check_slots([next_acc])
                except Exception as err:
                    all_results.append((next_acc, None, err))
                    if on_result is not None:
                        on_result(next_acc, "", None, err)
                    continue
                for acc_item, inst_item, port_item, is_up in slots:
                    fut = _submit_check(pool, acc_item, inst_item, port_item, is_up)
                    active_futures[fut] = (acc_item, inst_item)

    return all_results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=PROJECT / "tk.txt")
    parser.add_argument("--ref-file", type=Path, default=PROJECT / "ref.txt")
    parser.add_argument("--result-file", type=Path, default=PROJECT / "ket_qua.txt")
    parser.add_argument("--apply", action="store_true", help="Chạy quy trình tự động cho các tài khoản.")
    parser.add_argument("--password", default=DEFAULT_PASSWORD, help="Mật khẩu mới sau khi reset Meta.")
    parser.add_argument("--max-retries", type=int, default=DEFAULT_MAX_RETRIES, help="Số lần đổi VPN tối đa (mặc định 20).")
    parser.add_argument("--jobs", type=int, default=DEFAULT_JOBS, help=f"Số giả lập chạy song song (mặc định {DEFAULT_JOBS}).")
    parser.add_argument("--tabs", nargs="*", default=[], help="Chỉ định tên tab đã tạo sẵn (VD: --tabs 2 3).")
    parser.add_argument("--auto-create", action="store_true", help="Dùng tab số có sẵn trước, hết thì tự tạo giả lập mới.")
    parser.add_argument("--reuse-numbered", action="store_true", help="Chỉ dùng các tab số 1, 2, 3... có sẵn.")
    parser.add_argument("--clone", action="store_true", help="Luôn clone giả lập mới từ Rvc64.")
    parser.add_argument("--attach", action="store_true", help="Gắn vào các tab BlueStacks đang mở sẵn trên màn hình.")
    parser.add_argument("--force", action="store_true", help="Chạy cả email đã ghi DONE trong ket_qua.txt.")
    parser.add_argument("--keep-vm", action="store_true", help="Không tắt/xóa giả lập sau khi hoàn tất.")
    parser.add_argument("--no-arrange", action="store_true", help="Không tự động sắp xếp và thu nhỏ cửa sổ BlueStacks.")
    parser.add_argument("--arrange-windows", action="store_true", help="Sắp xếp và thu nhỏ ngay các cửa sổ BlueStacks đang mở.")
    parser.add_argument("--list-instances", action="store_true", help="Xem danh sách ID nội bộ và tên hiển thị.")
    parser.add_argument("--delete-instance", nargs="+", default=[], metavar="ID", help="Tắt và xóa hẳn instance Rvc64_*.")
    parser.add_argument("--retire", nargs="*", default=[], metavar="ID", help="Gỡ instance khỏi BlueStacks và lưu bản khôi phục.")
    args = parser.parse_args()

    if args.jobs < 1:
        parser.error("--jobs phải từ 1 trở lên.")
    if args.max_retries < 1:
        parser.error("--max-retries phải từ 1 trở lên.")

    if args.list_instances:
        for key, value in config_values().items():
            if re.fullmatch(r"bst\.instance\.[^.]+\.display_name", key):
                print(f"{key.split('.')[2]}  {value}")
        return 0

    if args.arrange_windows:
        arranged = arrange_bluestacks_windows()
        print(f"Đã sắp xếp & thu nhỏ {len(arranged)} cửa sổ BlueStacks.")
        return 0

    if args.delete_instance:
        blue = BlueStacks()
        for instance in args.delete_instance:
            blue.delete_instance(instance)
            print(f"Đã tắt và xóa hoàn toàn giả lập {instance}.")
        return 0

    if args.retire:
        blue = BlueStacks()
        blue.check_idle()
        for instance in args.retire:
            blue.retire(instance)
            print(f"Đã gỡ {instance} và lưu vào work\\retired.")
        return 0

    lines, accounts = read_accounts(args.input)
    result_logger = ResultLogger(args.result_file)
    done_emails = set() if args.force else result_logger.completed_emails()
    pending_accounts = [acc for acc in accounts if acc.address.casefold() not in done_emails]

    print(f"{lines} dòng trong {args.input.name}, {len(accounts)} tài khoản hợp lệ, {len(pending_accounts)} tài khoản cần chạy.", flush=True)
    if done_emails:
        print(f"Bỏ qua {len(accounts) - len(pending_accounts)} tài khoản đã DONE trong {args.result_file.name}.", flush=True)
    if not args.apply or not pending_accounts:
        return 0

    urban_apks, muse_apk = resolve_apk_packages()
    blue = BlueStacks()
    create_data_backup(
        "pre_cli_run",
        project_dir=args.input.resolve().parent,
        tool_dir=TOOL,
        bs_data_dir=DATA,
    )

    lock = TOOL / "work" / "run.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("x", encoding="utf-8") as handle:
        handle.write(str(os.getpid()))

    try:
        if args.tabs:
            run_mode = "tabs"
        elif args.reuse_numbered:
            run_mode = "reuse_numbered"
        elif args.attach:
            run_mode = "attach"
        elif args.clone:
            run_mode = "clone"
        else:
            run_mode = "auto_create"

        command(blue.adb, "-P", ADB_SERVER_PORT, "start-server", timeout=20)
        ref_store = RefStore(args.ref_file, max_uses=MAX_REF_USES)
        print(
            f"Bắt đầu chạy {len(pending_accounts)} tài khoản (chế độ {run_mode}, tối đa {min(args.jobs, len(pending_accounts))} luồng song song)...",
            flush=True,
        )

        done_count = 0
        count_lock = threading.Lock()

        def on_result(acc, inst, own_ref, redeemed, err):
            nonlocal done_count
            with count_lock:
                done_count += 1
                idx = done_count
            if err is None:
                print(
                    f"[{idx}/{len(pending_accounts)}] DONE {acc.address} ({inst}) | "
                    f"my_ref={own_ref} | redeemed={redeemed or '-'}",
                    flush=True,
                )
            elif isinstance(err, StepError):
                print(
                    f"[{idx}/{len(pending_accounts)}] FAIL {acc.address} ({inst}) | {err.step}: {err.message}",
                    file=sys.stderr,
                    flush=True,
                )
            else:
                print(
                    f"[{idx}/{len(pending_accounts)}] FAIL {acc.address} ({inst}): {err}",
                    file=sys.stderr,
                    flush=True,
                )

        failures = run_waves(
            blue,
            pending_accounts,
            urban_apks,
            muse_apk,
            ref_store,
            result_logger,
            mode=run_mode,
            tabs=args.tabs,
            jobs=args.jobs,
            new_password=args.password,
            max_retries=args.max_retries,
            keep_vm=args.keep_vm,
            arrange_windows=not args.no_arrange,
            log_cb=lambda msg: print(msg, flush=True),
            on_result=on_result,
        )
        if failures:
            raise RuntimeError(
                f"Có {len(failures)} tài khoản lỗi (đã ghi chi tiết bước lỗi vào {args.result_file.name})."
            )
        return 0
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, MailError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        print(f"Lỗi: {error}", file=sys.stderr)
        raise SystemExit(1)
