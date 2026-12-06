"""Local web control center (Muse Tool) for H:\\muse\\muse tool."""

from __future__ import annotations

import argparse
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import csv
from datetime import datetime
import inspect
import io
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.parse import unquote, urlsplit
import webbrowser

from mail_otp import (
    Account,
    MailError,
    mailtm_create_account,
    mailtm_delete_account,
    parse_hotmail_lines,
    read_accounts,
    read_latest_otp_auto,
)
import muse_tool


TOOL = muse_tool.TOOL
PROJECT = muse_tool.PROJECT
WEB_DIR = muse_tool.BUNDLE_DIR / "web"
ERROR_SHOT_DIR = TOOL / "work" / "errors"
DEFAULT_PORT = 8770
SAFE_PNG_NAME = re.compile(r"^[A-Za-z0-9_.-]+\.png\Z")
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
}
MANUAL_STATUS_LABELS = {
    "dead": "Acc chết / Bị quét",
    "verify": "Chờ xác minh",
    "created": "Đã tạo thành công",
    "done": "Hoàn thành",
    "pending": "Chờ chạy",
    "auto": "Tự động theo kết quả",
}
ALLOWED_MANUAL_STATUSES = set(MANUAL_STATUS_LABELS.keys())


def status_store_path_for(result_path: Path) -> Path:
    """Return account_status.json path paired with `result_path` (isolated in temp dirs for tests)."""
    res = Path(result_path).resolve()
    if res.parent == muse_tool.PROJECT.resolve():
        return muse_tool.TOOL / "work" / "account_status.json"
    return res.with_name("account_status.json")


class ManualStatusStore:
    """Thread-safe manual account status overrides (dead, verify, etc.)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def _read_unlocked(self) -> dict[str, dict]:
        content = muse_tool.read_text_with_recovery(self.path)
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
            if not isinstance(k, str) or not isinstance(v, dict):
                continue
            st = str(v.get("status") or "").strip().lower()
            if st in ALLOWED_MANUAL_STATUSES and st != "auto":
                out[k.strip().casefold()] = {
                    "status": st,
                    "updated_at": str(v.get("updated_at") or ""),
                }
        return out

    def _write_unlocked(self, data: dict[str, dict]):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        muse_tool.atomic_write(self.path, json.dumps(data, indent=2, ensure_ascii=False) + "\n", backup=True)

    def load_map(self) -> dict[str, dict]:
        with self._lock:
            return dict(self._read_unlocked())

    def set_many(self, emails: list[str], status: str):
        clean_status = (status or "").strip().lower()
        if clean_status not in ALLOWED_MANUAL_STATUSES:
            raise ValueError(f"Trạng thái không hợp lệ: {status}")
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            data = self._read_unlocked()
            for email in emails:
                key = (email or "").strip().casefold()
                if not key:
                    continue
                if clean_status == "auto":
                    data.pop(key, None)
                else:
                    data[key] = {"status": clean_status, "updated_at": now}
            self._write_unlocked(data)

    def clear(self, emails: list[str]):
        self.set_many(emails, "auto")


def tempmail_store_path_for(input_file: Path) -> Path:
    """Return tempmail_created.txt path paired with `input_file`."""
    return Path(input_file).resolve().with_name("tempmail_created.txt")


class TempMailStore:
    """Thread-safe persistence for created mail.tm accounts (email|mail_password)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def _read_pairs_unlocked(self) -> list[tuple[str, str]]:
        content = muse_tool.read_text_with_recovery(self.path)
        if not content:
            return []
        pairs: list[tuple[str, str]] = []
        seen: set[str] = set()
        for raw in content.splitlines():
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            fields = [p.strip() for p in stripped.split("|")]
            if len(fields) < 2:
                continue
            address, pw = fields[0], fields[1]
            if not address or "@" not in address or not pw or pw.lower() == "catchmail":
                continue
            key = address.casefold()
            if key in seen:
                continue
            seen.add(key)
            pairs.append((address, pw))
        return pairs

    def load_accounts(self, *, start_line: int = 1, exclude_emails: set[str] | None = None) -> list[Account]:
        with self._lock:
            pairs = self._read_pairs_unlocked()
        excluded = {e.casefold() for e in (exclude_emails or set())}
        out: list[Account] = []
        line_no = start_line
        for address, pw in pairs:
            if address.casefold() in excluded:
                continue
            out.append(
                Account(
                    line=line_no,
                    address=address,
                    mail_password=pw,
                    refresh_token="",
                    client_id="",
                    provider="mailtm",
                )
            )
            line_no += 1
        return out

    def save_created(self, address: str, mail_password: str) -> bool:
        clean_addr = (address or "").strip()
        clean_pw = (mail_password or "").strip()
        if not clean_addr or not clean_pw:
            return False
        with self._lock:
            pairs = self._read_pairs_unlocked()
            if any(addr.casefold() == clean_addr.casefold() for addr, _ in pairs):
                return False
            self.path.parent.mkdir(parents=True, exist_ok=True)
            existing = muse_tool.read_text_with_recovery(self.path)
            if existing and not existing.endswith("\n"):
                existing += "\n"
            muse_tool.atomic_write(self.path, existing + f"{clean_addr}|{clean_pw}\n", backup=True)
            return True


note_store_path_for = muse_tool.note_store_path_for
AccountNoteStore = muse_tool.AccountNoteStore

SUB_STAGE_KEYS = ("sub_get_ref", "sub_redeem_ref", "sub_change_pw")
ALLOWED_RUN_STATUS_FILTERS = {
    "pending",
    "fail",
    "created",
    "sub_get_ref",
    "sub_redeem_ref",
    "sub_change_pw",
    "done",
    "over_48h",
    "verify",
    "dead",
}
RUN_STATUS_LABELS = {
    "pending": "Chờ chạy",
    "fail": "Lỗi",
    "created": "Bước phụ",
    "sub_get_ref": "Lấy ref",
    "sub_redeem_ref": "Nhập ref",
    "sub_change_pw": "Đổi MK",
    "done": "Hoàn thành",
    "over_48h": "Quá 48h",
    "verify": "Xác minh",
    "dead": "Acc chết",
}


def _parse_local_ts(value: str):
    txt = (value or "").strip()
    if not txt:
        return None
    try:
        return datetime.strptime(txt, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _compute_time_meta(st: dict, now_dt: Optional[datetime] = None) -> dict:
    """Compute display timestamp, elapsed hours, and >48h flag from creation/completion timestamps."""
    now_dt = now_dt or datetime.now()
    created_at = (st.get("created_at") or "").strip()
    completed_at = (st.get("completed_at") or "").strip()
    status = (st.get("status") or "").strip().lower()
    display_time = completed_at if (status == "done" and completed_at) else (created_at or (st.get("updated_at") or "").strip())

    anchor_str = ""
    if status == "done":
        anchor_str = completed_at or created_at
    elif created_at:
        anchor_str = created_at
    elif st.get("account_created"):
        anchor_str = (st.get("updated_at") or "").strip()

    anchor_dt = _parse_local_ts(anchor_str)
    age_hours = None
    over_48h = False
    if anchor_dt is not None:
        diff_hours = max(0.0, (now_dt - anchor_dt).total_seconds() / 3600.0)
        age_hours = round(diff_hours, 1)
        over_48h = diff_hours > 48.0
    return {
        "created_at": created_at,
        "completed_at": completed_at,
        "display_time": display_time,
        "age_hours": age_hours,
        "over_48h": over_48h,
    }


def _is_deferred_password_err(err_msg: str) -> bool:
    low = (err_msg or "").casefold()
    return "chưa đổi mk" in low or "try again later" in low


def _compute_sub_stage(st: dict) -> str:
    """Return one of SUB_STAGE_KEYS for accounts in post-creation/sub-step stage, or empty string."""
    status = (st.get("status") or "pending").strip().lower()
    if status == "created":
        if not (st.get("own_ref") or "").strip():
            return "sub_get_ref"
        if not (st.get("redeemed_code") or "").strip():
            return "sub_redeem_ref"
        return "sub_change_pw"
    if status == "fail" and _is_deferred_password_err(st.get("error_message") or ""):
        return "sub_change_pw"
    return ""


def _matches_status_filter(st: dict, filter_key: str) -> bool:
    if filter_key == "over_48h":
        return bool(_compute_time_meta(st).get("over_48h"))
    if filter_key in SUB_STAGE_KEYS:
        return _compute_sub_stage(st) == filter_key
    return (st.get("status") or "pending").strip().lower() == filter_key


def _default_step_map():
    return {key: "pending" for key, _ in muse_tool.STEP_ORDER}


def _export_status_label(st: dict) -> str:
    status = (st.get("status") or "pending").strip().lower()
    err_msg = st.get("error_message") or ""
    user_note = st.get("user_note") or ""
    if status == "running":
        return "Đang chạy"
    if status == "created":
        return "Đã tạo thành công"
    if status == "done":
        return "Hoàn thành (DONE)"
    if status == "verify":
        if "xác minh tuổi bằng video" in f"{err_msg} {user_note}".casefold():
            return "Lỗi nặng (Xác minh video)"
        return "Chờ xác minh"
    if status == "dead":
        return "Acc chết"
    if status == "fail":
        low = err_msg.casefold()
        if "chưa đổi mk" in low or "try again later" in low:
            return "Chưa đổi MK"
        return "Lỗi chưa tạo"
    return "Chờ chạy"


class AutomationController:
    """Thread-safe state, log, and background runner controller for Muse Tool."""

    def __init__(
        self,
        input_file: Path = PROJECT / "tk.txt",
        ref_file: Path = PROJECT / "ref.txt",
        result_file: Path = PROJECT / "ket_qua.txt",
        blue_factory=muse_tool.BlueStacks,
        pipeline_runner=muse_tool.run_account_pipeline,
        open_runner=muse_tool.open_account_session,
        video_check_runner=muse_tool.check_video_account_session,
        tempmail_creator=mailtm_create_account,
    ):
        self.input_file = Path(input_file)
        self.ref_file = Path(ref_file)
        self.result_file = Path(result_file)
        self._blue_factory = blue_factory
        self._pipeline_runner = pipeline_runner
        self._open_runner = open_runner
        self._video_check_runner = video_check_runner
        self._tempmail_creator = tempmail_creator
        self._lock = threading.RLock()

        self.tempmail_store = TempMailStore(tempmail_store_path_for(self.input_file))
        self.hotmail_accounts = []
        self.tempmail_accounts = []
        self.accounts = []
        self._saved_tempmails = set()
        self.load_error = None
        self.run_error = None
        self.account_states = {}
        self.ref_entries = []
        self.result_rows = []
        self.instances = []
        self.logs = deque(maxlen=300)

        self.running = False
        self.stop_event = threading.Event()
        self.active_jobs = 0
        self.tracked_batch_emails = []
        self.last_config = {
            "jobs": muse_tool.DEFAULT_JOBS,
            "password": muse_tool.DEFAULT_PASSWORD,
            "max_retries": muse_tool.DEFAULT_MAX_RETRIES,
            "mode": "auto_create",
            "mail_mode": "hotmail",
            "tempmail_count": 5,
            "keep_vm": False,
            "force": False,
            "skip_created": True,
            "arrange_windows": True,
        }
        self.reload()

    def _project_root(self) -> Path:
        return self.input_file.resolve().parent

    def _logs_root(self) -> Path:
        return self._project_root() / "logs"

    def _backups_root(self) -> Path:
        return self._project_root() / "backups"

    def create_backup(self, reason: str = "manual_ui") -> dict:
        proj = self._project_root()
        is_default_proj = proj == PROJECT.resolve()
        tool_dir = muse_tool.TOOL if is_default_proj else (
            proj / "data" / "muse-studio" if (proj / "data" / "muse-studio").is_dir() else proj
        )
        bs_data_dir = muse_tool.DATA if is_default_proj else (proj / "BlueStacks_nxt")
        info = muse_tool.create_data_backup(
            reason,
            project_dir=proj,
            tool_dir=tool_dir,
            bs_data_dir=bs_data_dir,
            backups_dir=self._backups_root(),
        )
        snap_name = Path(info["backup_dir"]).name
        self._log(
            "info",
            f"Đã sao lưu dữ liệu ({reason}): {snap_name} ({info.get('files_count', 0)} file).",
        )
        return info

    def list_log_files(self, limit: int = 120) -> dict:
        logs_root = self._logs_root()
        entries = []
        for category in ("sessions", "tabs", "apps"):
            cat_dir = logs_root / category
            if not cat_dir.is_dir():
                continue
            for p in cat_dir.iterdir():
                if not p.is_file():
                    continue
                try:
                    stat = p.stat()
                except OSError:
                    continue
                entries.append({
                    "category": category,
                    "name": p.name,
                    "path": f"{category}/{p.name}",
                    "size": stat.st_size,
                    "mtime": int(stat.st_mtime),
                })
        entries.sort(key=lambda item: (-item["mtime"], item["path"]))
        if limit > 0:
            entries = entries[:limit]
        return {
            "logs_dir": str(logs_root),
            "backups_dir": str(self._backups_root()),
            "files": entries,
        }

    def _log(self, level: str, message: str):
        with self._lock:
            self.logs.append({
                "time": time.strftime("%H:%M:%S"),
                "level": level,
                "message": message,
            })
        try:
            muse_tool.append_session_log(level, message, log_dir=self._logs_root() / "sessions")
        except OSError:
            pass

    def _read_instances_safe(self):
        try:
            if not muse_tool.CONFIG.is_file():
                return []
            values = muse_tool.config_values()
        except OSError:
            return []

        running_set = set()
        try:
            blue = self._blue_factory()
            running_set = blue.running_vms()
        except (OSError, RuntimeError, subprocess_error_tuple()):
            pass

        owner_map = {}
        try:
            owner_map = muse_tool.VmOwnerStore(muse_tool.owner_store_path_for(self.result_file)).load_map()
        except OSError:
            pass

        items = []
        for key, display_name in values.items():
            if re.fullmatch(r"bst\.instance\.[^.]+\.display_name", key):
                inst = key.split(".")[2]
                adb_port = values.get(f"bst.instance.{inst}.status.adb_port") or values.get(
                    f"bst.instance.{inst}.adb_port", ""
                )
                is_master = inst == "Rvc64"
                items.append({
                    "instance": inst,
                    "display_name": display_name,
                    "adb_port": adb_port,
                    "is_master": is_master,
                    "is_running": inst in running_set,
                    "owner": "" if is_master else owner_map.get(inst, ""),
                })
        items.sort(key=lambda item: (0 if item["is_master"] else 1, _sort_tab_key(item["display_name"], item["instance"])))
        return items

    def reload(self):
        with self._lock:
            self.run_error = None
            try:
                _, self.hotmail_accounts = read_accounts(self.input_file, allow_empty=True)
                self.load_error = None
            except MailError as err:
                self.hotmail_accounts = []
                self.load_error = str(err)

            hotmail_emails = {acc.address.casefold() for acc in self.hotmail_accounts}
            next_line = max((acc.line for acc in self.hotmail_accounts), default=0) + 1
            self.tempmail_accounts = self.tempmail_store.load_accounts(
                start_line=next_line,
                exclude_emails=hotmail_emails,
            )
            self._saved_tempmails = {acc.address.casefold() for acc in self.tempmail_accounts}
            self.accounts = list(self.hotmail_accounts) + list(self.tempmail_accounts)

            try:
                self.ref_entries = muse_tool.RefStore(self.ref_file, max_uses=muse_tool.MAX_REF_USES).list_entries()
            except (OSError, ValueError) as err:
                self.ref_entries = []
                self._log("error", f"Lỗi đọc ref.txt: {err}")

            self.result_rows = muse_tool.parse_results_file(self.result_file)
            manual_map = ManualStatusStore(status_store_path_for(self.result_file)).load_map()
            note_entries = AccountNoteStore(note_store_path_for(self.result_file)).load_entries()
            ref_by_email = {e["email"].casefold(): e["code"] for e in self.ref_entries if e.get("code")}
            latest_by_email = {}
            progress_by_email = {}
            for row in self.result_rows:
                ekey = row["email"].casefold()
                latest_by_email[ekey] = row
                prog = progress_by_email.setdefault(
                    ekey,
                    {
                        "my_ref": "",
                        "redeemed": "",
                        "passed_ref": False,
                        "created": False,
                        "tz": "",
                        "created_at": "",
                        "completed_at": "",
                    },
                )
                if row["my_ref"]:
                    prog["my_ref"] = row["my_ref"]
                if row["redeemed"]:
                    prog["redeemed"] = row["redeemed"]
                if row.get("tz"):
                    prog["tz"] = row["tz"]
                if row["status"] == "done" or row["step"] in muse_tool.POST_REF_STEPS:
                    prog["passed_ref"] = True
                if row.get("created") or row["status"] in {"done", "created"} or row["my_ref"] or row["step"] in muse_tool.POST_CREATE_STEPS:
                    prog["created"] = True
                    if not prog["created_at"] and row.get("time"):
                        prog["created_at"] = row["time"]
                if row["status"] == "done" and row.get("time"):
                    prog["completed_at"] = row["time"]

            new_states = {}
            for acc in self.accounts:
                key = acc.address.casefold()
                existing = self.account_states.get(key)
                if existing and existing.get("status") == "running":
                    note_entry = note_entries.get(key)
                    if note_entry:
                        existing["user_note"] = note_entry.get("note", "")
                        existing["note_color"] = note_entry.get("color", "")
                    else:
                        existing["user_note"] = existing.get("user_note", "")
                        existing["note_color"] = existing.get("note_color", "")
                    new_states[key] = existing
                    continue

                hist = latest_by_email.get(key)
                prog = progress_by_email.get(
                    key, {"my_ref": "", "redeemed": "", "passed_ref": False, "created": False, "tz": ""}
                )
                saved_own_ref = prog["my_ref"] or ref_by_email.get(key, "")
                saved_redeemed = prog["redeemed"]
                if not saved_redeemed and prog.get("passed_ref"):
                    saved_redeemed = muse_tool.ALREADY_REDEEMED_SENTINEL
                is_created = bool(prog.get("created") or saved_own_ref)
                steps_map = _default_step_map()
                if hist and hist["status"] == "done":
                    for k in steps_map:
                        steps_map[k] = "done"
                    new_states[key] = {
                        "line": acc.line,
                        "address": acc.address,
                        "provider": acc.provider,
                        "mail_password": acc.mail_password if acc.provider == "mailtm" else "",
                        "status": "done",
                        "manual_status": "",
                        "account_created": True,
                        "instance": hist["instance"],
                        "step": "STEP_13_SHUTDOWN_AND_DELETE_VM",
                        "step_index": len(muse_tool.STEP_ORDER),
                        "step_total": len(muse_tool.STEP_ORDER),
                        "step_label": muse_tool.STEP_LABELS["STEP_13_SHUTDOWN_AND_DELETE_VM"]["label"],
                        "step_status": "done",
                        "vpn_country": "",
                        "vpn_attempt": 0,
                        "muse_state": "main_chat",
                        "full_name": "",
                        "dob": "",
                        "signup_otp": "",
                        "reset_otp": "",
                        "own_ref": hist["my_ref"] or saved_own_ref,
                        "redeemed_code": hist["redeemed"] or saved_redeemed,
                        "password": hist["password"],
                        "note": hist["note"],
                        "error_step": "",
                        "error_message": "",
                        "error_screenshot": "",
                        "updated_at": hist["time"],
                        "steps": steps_map,
                    }
                elif is_created:
                    for k, meta in muse_tool.STEP_LABELS.items():
                        if meta["index"] <= 7:
                            steps_map[k] = "done"
                    if saved_own_ref:
                        steps_map["STEP_08_COPY_INVITE_CODE"] = "done"
                    if saved_redeemed:
                        steps_map["STEP_09_REDEEM_REFERRAL"] = "done"
                    if hist and hist["status"] == "fail":
                        failed_idx = muse_tool.STEP_LABELS.get(hist["step"], {}).get("index", 7)
                        for k, meta in muse_tool.STEP_LABELS.items():
                            if meta["index"] < failed_idx:
                                steps_map[k] = "done"
                        if hist["step"] in muse_tool.POST_CREATE_STEPS and not (
                            hist["step"] == "STEP_08_COPY_INVITE_CODE" and saved_own_ref
                        ):
                            steps_map[hist["step"]] = "fail"
                        safe_email = re.sub(r"[^A-Za-z0-9_.-]+", "_", acc.address)
                        shot_name = f"{safe_email}_{hist['step']}.png"
                        has_shot = (ERROR_SHOT_DIR / shot_name).is_file()
                        step_key = hist["step"]
                        step_index = max(7, failed_idx)
                        step_label = muse_tool.STEP_LABELS.get(step_key, {}).get("label", step_key)
                        step_status = "fail"
                        err_step = hist["step"]
                        err_msg = hist["error"]
                        note = (
                            "Đã tạo thành công — Chưa đổi MK (để sau chạy lại)"
                            if "chưa đổi mk" in (err_msg or "").casefold()
                            else "Đã tạo thành công — chờ hoàn tất bước phụ"
                        )
                    else:
                        shot_name = ""
                        has_shot = False
                        step_key = "STEP_07_MUSE_STATE_AND_RETRY"
                        step_index = 7
                        step_label = "Đã tạo xong • Chờ bước phụ"
                        step_status = "done"
                        err_step = ""
                        err_msg = ""
                        note = "Đã tạo thành công — chờ hoàn tất bước phụ"
                    new_states[key] = {
                        "line": acc.line,
                        "address": acc.address,
                        "provider": acc.provider,
                        "mail_password": acc.mail_password if acc.provider == "mailtm" else "",
                        "status": "created",
                        "manual_status": "",
                        "account_created": True,
                        "instance": hist["instance"] if hist else "",
                        "step": step_key,
                        "step_index": step_index,
                        "step_total": len(muse_tool.STEP_ORDER),
                        "step_label": step_label,
                        "step_status": step_status,
                        "vpn_country": "",
                        "vpn_attempt": 0,
                        "muse_state": "main_chat",
                        "full_name": "",
                        "dob": "",
                        "signup_otp": "",
                        "reset_otp": "",
                        "own_ref": saved_own_ref,
                        "redeemed_code": saved_redeemed,
                        "password": "",
                        "note": note,
                        "error_step": err_step,
                        "error_message": err_msg,
                        "error_screenshot": shot_name if has_shot else "",
                        "updated_at": hist["time"] if hist else "",
                        "steps": steps_map,
                    }
                elif hist and hist["status"] == "fail":
                    failed_idx = muse_tool.STEP_LABELS.get(hist["step"], {}).get("index", 0)
                    for k, meta in muse_tool.STEP_LABELS.items():
                        if meta["index"] < failed_idx:
                            steps_map[k] = "done"
                        elif k == hist["step"]:
                            steps_map[k] = "fail"
                    safe_email = re.sub(r"[^A-Za-z0-9_.-]+", "_", acc.address)
                    shot_name = f"{safe_email}_{hist['step']}.png"
                    has_shot = (ERROR_SHOT_DIR / shot_name).is_file()
                    err_low = (hist["error"] or "").casefold()
                    is_video_age_hist = "xác minh tuổi bằng video" in err_low
                    new_states[key] = {
                        "line": acc.line,
                        "address": acc.address,
                        "provider": acc.provider,
                        "mail_password": acc.mail_password if acc.provider == "mailtm" else "",
                        "status": "verify" if is_video_age_hist else "fail",
                        "manual_status": "",
                        "account_created": False,
                        "instance": hist["instance"],
                        "step": hist["step"],
                        "step_index": failed_idx,
                        "step_total": len(muse_tool.STEP_ORDER),
                        "step_label": (
                            muse_tool.VIDEO_AGE_VERIFY_NOTE
                            if is_video_age_hist
                            else muse_tool.STEP_LABELS.get(hist["step"], {}).get("label", hist["step"])
                        ),
                        "step_status": "fail",
                        "vpn_country": "",
                        "vpn_attempt": 0,
                        "muse_state": "",
                        "full_name": "",
                        "dob": "",
                        "signup_otp": "",
                        "reset_otp": "",
                        "own_ref": saved_own_ref,
                        "redeemed_code": saved_redeemed,
                        "password": "",
                        "note": (
                            muse_tool.VIDEO_AGE_VERIFY_NOTE
                            if is_video_age_hist
                            else ("Chưa đổi MK (để sau chạy lại)" if "chưa đổi mk" in err_low else "")
                        ),
                        "error_step": hist["step"],
                        "error_message": hist["error"],
                        "error_screenshot": shot_name if has_shot else "",
                        "updated_at": hist["time"],
                        "steps": steps_map,
                    }
                else:
                    new_states[key] = {
                        "line": acc.line,
                        "address": acc.address,
                        "provider": acc.provider,
                        "mail_password": acc.mail_password if acc.provider == "mailtm" else "",
                        "status": "pending",
                        "manual_status": "",
                        "account_created": False,
                        "instance": "",
                        "step": "",
                        "step_index": 0,
                        "step_total": len(muse_tool.STEP_ORDER),
                        "step_label": "Chờ chạy",
                        "step_status": "pending",
                        "vpn_country": "",
                        "vpn_attempt": 0,
                        "muse_state": "",
                        "full_name": "",
                        "dob": "",
                        "signup_otp": "",
                        "reset_otp": "",
                        "own_ref": saved_own_ref,
                        "redeemed_code": saved_redeemed,
                        "password": "",
                        "note": "",
                        "error_step": "",
                        "error_message": "",
                        "error_screenshot": "",
                        "updated_at": "",
                        "steps": steps_map,
                    }

                note_entry = note_entries.get(key) or {}
                override_entry = manual_map.get(key)
                if override_entry:
                    ov = override_entry["status"]
                    st_obj = new_states[key]
                    st_obj["status"] = ov
                    st_obj["manual_status"] = ov
                    if ov in {"created", "done"}:
                        st_obj["account_created"] = True
                    if ov == "dead":
                        st_obj["step_label"] = "Acc chết / Bị quét"
                        st_obj["note"] = "Đã đánh dấu acc chết / bị quét"
                    elif ov == "verify":
                        is_vid_verify = (
                            "xác minh tuổi bằng video" in note_entry.get("note", "").casefold()
                            or "xác minh tuổi bằng video" in (st_obj.get("error_message") or "").casefold()
                        )
                        st_obj["step_label"] = muse_tool.VIDEO_AGE_VERIFY_NOTE if is_vid_verify else "Chờ xác minh"
                        st_obj["note"] = muse_tool.VIDEO_AGE_VERIFY_NOTE if is_vid_verify else "Đang chờ xác minh thủ công"
                    elif ov == "done":
                        st_obj["step_label"] = "Hoàn thành (đánh dấu tay)"
                        st_obj["step_index"] = len(muse_tool.STEP_ORDER)
                        st_obj["note"] = "Đánh dấu hoàn thành thủ công"
                    elif ov == "pending":
                        st_obj["step_label"] = "Chờ chạy"
                        st_obj["step_index"] = 0
                        st_obj["error_step"] = ""
                        st_obj["error_message"] = ""
                        st_obj["note"] = "Đặt lại trạng thái chờ chạy"

                new_states[key]["user_note"] = note_entry.get("note", "")
                new_states[key]["note_color"] = note_entry.get("color", "")
                new_states[key]["created_tz"] = hist.get("tz") or prog.get("tz", "") if hist else prog.get("tz", "")
                new_states[key]["created_at"] = prog.get("created_at", "")
                new_states[key]["completed_at"] = prog.get("completed_at", "")
                new_states[key].update(_compute_time_meta(new_states[key]))

            self.account_states = new_states
            self.instances = self._read_instances_safe()
            self._log(
                "info",
                f"Đã nạp {len(self.hotmail_accounts)} Hotmail, {len(self.tempmail_accounts)} TempMail, {len(self.ref_entries)} mã mời.",
            )

    def _persist_tempmail_if_needed(self, email: str):
        key = (email or "").strip().casefold()
        if not key:
            return
        with self._lock:
            if key in self._saved_tempmails:
                return
            acc = next((a for a in self.accounts if a.address.casefold() == key), None)
            if acc is None or acc.provider != "mailtm":
                return
            saved = self.tempmail_store.save_created(acc.address, acc.mail_password)
            self._saved_tempmails.add(key)
            if acc not in self.tempmail_accounts:
                self.tempmail_accounts.append(acc)
            if saved:
                self._log(
                    "success",
                    f"[{acc.address}] Đã lưu TempMail tạo thành công (email|mk) vào {self.tempmail_store.path.name}.",
                )

    def _on_progress(self, email: str, instance: str, fields: dict):
        with self._lock:
            key = email.casefold()
            st = self.account_states.get(key)
            if st is None:
                return
            st["instance"] = instance or st["instance"]
            st["updated_at"] = time.strftime("%H:%M:%S")

            step_key = fields.get("step")
            step_status = fields.get("step_status")
            if step_key and step_key in st["steps"]:
                if step_status == "running":
                    for k, meta in muse_tool.STEP_LABELS.items():
                        cur_idx = muse_tool.STEP_LABELS[step_key]["index"]
                        if meta["index"] < cur_idx and st["steps"][k] == "pending":
                            st["steps"][k] = "done"
                    st["steps"][step_key] = "running"
                elif step_status in {"done", "fail"}:
                    st["steps"][step_key] = step_status

            was_created = bool(st.get("account_created"))
            for k, v in fields.items():
                if k in st and k != "steps":
                    st[k] = v
            if fields.get("vpn_timezone") and (fields.get("account_created") or not st.get("created_tz")):
                st["created_tz"] = fields["vpn_timezone"]

            if not was_created and fields.get("account_created"):
                if not st.get("created_at"):
                    st["created_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                self._log("success", f"[{email}] MỐC: Tạo tài khoản Muse thành công!")
                self._persist_tempmail_if_needed(email)

            if step_status == "running" and fields.get("step_label"):
                self._log("info", f"[{email}] ({instance}) {fields['step_label']}...")
            elif fields.get("signup_otp"):
                self._log("success", f"[{email}] Nhận OTP đăng ký: {fields['signup_otp']}")
            elif fields.get("reset_otp"):
                self._log("success", f"[{email}] Nhận OTP reset MK: {fields['reset_otp']}")
            elif fields.get("own_ref"):
                self._log("success", f"[{email}] Mã mời mới: {fields['own_ref']}")
                try:
                    self.ref_entries = muse_tool.RefStore(self.ref_file, max_uses=muse_tool.MAX_REF_USES).list_entries()
                except (OSError, ValueError):
                    pass
            elif fields.get("redeemed_code"):
                self._log("success", f"[{email}] Đã nhập mã mời: {fields['redeemed_code']}")
            if fields.get("video_capability") == "no_video":
                self._log("warn", f"[{email}] Check tạo video: KHÔNG TẠO ĐƯỢC VIDEO (đã tô đỏ, lưu ref nhưng bỏ qua khi dùng).")
            elif fields.get("video_capability") == "can_video":
                self._log("success", f"[{email}] Check tạo video: TẠO ĐƯỢC VIDEO (mã ref đủ điều kiện sử dụng).")

    def _enriched_refs_unlocked(self):
        note_entries_mem = {
            k: {"note": st.get("user_note", ""), "color": st.get("note_color", "")}
            for k, st in self.account_states.items()
            if st.get("user_note") or st.get("note_color")
        }
        managed_emails = set(self.account_states.keys())
        now_dt = datetime.now()
        out = []
        for entry in self.ref_entries:
            vstatus, ok = muse_tool.classify_ref_video_eligibility(
                entry.get("email", ""),
                note_entries_mem,
                managed_emails,
            )
            rem = int(entry.get("remaining", 0))
            owner_st = self.account_states.get((entry.get("email") or "").casefold())
            tmeta = _compute_time_meta(owner_st, now_dt=now_dt) if owner_st else {
                "created_at": "",
                "completed_at": "",
                "display_time": "",
                "age_hours": None,
                "over_48h": False,
            }
            out.append({
                **entry,
                "video_status": vstatus,
                "eligible": bool(rem > 0 and ok),
                "created_at": tmeta["created_at"],
                "completed_at": tmeta["completed_at"],
                "display_time": tmeta["display_time"],
                "age_hours": tmeta["age_hours"],
                "over_48h": tmeta["over_48h"],
            })
        return out

    def snapshot(self):
        with self._lock:
            ordered_accounts = sorted(self.account_states.values(), key=lambda x: x["line"])
            now_dt = datetime.now()
            counts = {
                "total": len(ordered_accounts),
                "running": 0,
                "created": 0,
                "done": 0,
                "verify": 0,
                "dead": 0,
                "fail": 0,
                "pending": 0,
                "over_48h": 0,
                "done_over_48h": 0,
            }
            sub_counts = {k: 0 for k in SUB_STAGE_KEYS}
            for item in ordered_accounts:
                sub = _compute_sub_stage(item)
                item["sub_stage"] = sub
                tmeta = _compute_time_meta(item, now_dt=now_dt)
                item.update(tmeta)
                s = item["status"]
                if s in counts:
                    counts[s] += 1
                if sub in sub_counts:
                    sub_counts[sub] += 1
                if tmeta["over_48h"]:
                    counts["over_48h"] += 1
                    if s == "done":
                        counts["done_over_48h"] += 1
            mail_counts = {
                "hotmail": sum(1 for item in ordered_accounts if item.get("provider", "hotmail") == "hotmail"),
                "tempmail": sum(1 for item in ordered_accounts if item.get("provider") == "mailtm"),
            }
            return {
                "running": self.running,
                "active_jobs": self.active_jobs,
                "stopping": self.stop_event.is_set(),
                "load_error": self.load_error,
                "run_error": self.run_error,
                "config": dict(self.last_config),
                "counts": counts,
                "sub_counts": sub_counts,
                "mail_counts": mail_counts,
                "steps_catalog": [
                    {"key": key, "index": idx, "label": label}
                    for idx, (key, label) in enumerate(muse_tool.STEP_ORDER, 1)
                ],
                "accounts": ordered_accounts,
                "tracked_batch_emails": list(getattr(self, "tracked_batch_emails", [])),
                "refs": self._enriched_refs_unlocked(),
                "results": list(self.result_rows),
                "instances": list(self.instances),
                "logs": list(self.logs),
            }

    def add_ref(self, email: str, code: str):
        clean_email = (email or "").strip()
        clean_code = (code or "").strip().upper()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", clean_email):
            raise ValueError("Email mã mời không hợp lệ.")
        if not re.fullmatch(r"[A-Z0-9]{4,12}", clean_code):
            raise ValueError("Mã mời phải gồm 4–12 ký tự chữ/số.")
        store = muse_tool.RefStore(self.ref_file, max_uses=muse_tool.MAX_REF_USES)
        store.append_own_ref(clean_email, clean_code)
        with self._lock:
            self.ref_entries = store.list_entries()
            self._log("success", f"Đã thêm/cập nhật mã mời: {clean_email} -> {clean_code}")

    def export_accounts(self, emails, fmt: str = "email") -> tuple[int, str]:
        """Return count and newline-joined lines for selected emails ('email' or 'full' with OAuth2)."""
        clean_fmt = (fmt or "email").strip().lower()
        if clean_fmt not in {"email", "full"}:
            raise ValueError("Định dạng copy phải là 'email' hoặc 'full'.")
        if not isinstance(emails, list) or not emails:
            raise ValueError("Hãy chọn ít nhất 1 tài khoản để copy.")
        target_set = {str(e).strip().casefold() for e in emails if str(e).strip()}
        if not target_set:
            raise ValueError("Danh sách tài khoản đã chọn không hợp lệ.")
        with self._lock:
            accounts = list(self.accounts)
        lines = []
        for acc in accounts:
            if acc.address.casefold() not in target_set:
                continue
            if clean_fmt == "email":
                lines.append(acc.address)
            elif acc.provider == "mailtm":
                lines.append(f"{acc.address}|{acc.mail_password}")
            else:
                lines.append(f"{acc.address}|{acc.mail_password}|{acc.refresh_token}|{acc.client_id}")
        if not lines:
            raise ValueError("Không tìm thấy tài khoản nào khớp danh sách đã chọn.")
        return len(lines), "\n".join(lines)

    def import_hotmail_accounts(self, raw_text: str, mode: str = "append") -> dict:
        """Validate and save Hotmail/Outlook email|mk|refresh_token|client_id lines into tk.txt."""
        clean_mode = (mode or "append").strip().lower()
        if clean_mode not in {"append", "replace"}:
            raise ValueError("Chế độ nhập phải là 'append' hoặc 'replace'.")
        with self._lock:
            if self.running:
                raise RuntimeError("Hãy dừng tool trước khi nhập danh sách mail.")
        parsed = parse_hotmail_lines(raw_text)

        existing_rows: list[tuple[str, str, str, str]] = []
        if clean_mode == "append" and self.input_file.is_file():
            try:
                _, cur_accs = read_accounts(self.input_file, allow_empty=True)
                existing_rows = [
                    (a.address, a.mail_password, a.refresh_token, a.client_id)
                    for a in cur_accs
                ]
            except MailError:
                existing_rows = []

        seen = {row[0].casefold() for row in existing_rows}
        merged = list(existing_rows)
        added = 0
        skipped_dup = 0
        for row in parsed:
            key = row[0].casefold()
            if key in seen:
                skipped_dup += 1
                continue
            seen.add(key)
            merged.append(row)
            added += 1

        content = "\n".join(f"{a}|{p}|{rt}|{cid}" for a, p, rt, cid in merged)
        if content:
            content += "\n"
        self.input_file.parent.mkdir(parents=True, exist_ok=True)
        muse_tool.atomic_write(self.input_file, content, backup=True)
        self.reload()
        self._log(
            "success",
            f"Đã nhập Hotmail/Outlook ({clean_mode}): +{added} mới, bỏ qua {skipped_dup} trùng. Tổng Hotmail: {len(self.hotmail_accounts)}.",
        )
        return {
            "added": added,
            "skipped_dup": skipped_dup,
            "total_hotmail": len(self.hotmail_accounts),
        }

    def export_all_accounts_file(
        self,
        *,
        fmt: str = "txt",
        emails: list[str] | None = None,
        include_oauth: bool = True,
    ) -> tuple[str, str, bytes]:
        """Export all (or filtered) accounts with status and metadata as TXT or CSV bytes."""
        clean_fmt = (fmt or "txt").strip().lower()
        if clean_fmt not in {"txt", "csv"}:
            raise ValueError("Định dạng xuất file phải là 'txt' hoặc 'csv'.")
        target_set = (
            {str(e).strip().casefold() for e in emails if str(e).strip()}
            if isinstance(emails, list) and emails
            else None
        )
        with self._lock:
            accounts = list(self.accounts)
            states = {k: dict(v) for k, v in self.account_states.items()}

        rows_data: list[list[str]] = []
        for acc in accounts:
            key = acc.address.casefold()
            if target_set is not None and key not in target_set:
                continue
            st = states.get(key) or {}
            status_str = _export_status_label(st)
            provider_str = "TempMail (mail.tm)" if acc.provider == "mailtm" else "Hotmail/Outlook"
            oauth_str = ""
            if include_oauth and acc.provider == "hotmail" and acc.refresh_token and acc.client_id:
                oauth_str = f"{acc.refresh_token}|{acc.client_id}"
            tmeta = _compute_time_meta(st)
            over_str = "Quá 48h" if tmeta["over_48h"] else ("Trong 48h" if tmeta["age_hours"] is not None else "")
            err_str = ""
            if st.get("error_step") or st.get("error_message"):
                err_str = f"{st.get('error_step', '')}: {st.get('error_message', '')}".strip(": ")
            rows_data.append([
                str(acc.line),
                status_str,
                provider_str,
                acc.address,
                acc.mail_password or "",
                st.get("password") or "",
                st.get("own_ref") or "",
                st.get("redeemed_code") or "",
                st.get("created_tz") or "",
                tmeta["created_at"],
                tmeta["completed_at"],
                over_str,
                st.get("user_note") or st.get("note") or "",
                err_str,
                oauth_str,
            ])

        if not rows_data:
            raise ValueError("Không có tài khoản nào để xuất file.")

        stamp = time.strftime("%Y%m%d_%H%M%S")
        headers = [
            "STT",
            "Trạng thái",
            "Loại mail",
            "Email",
            "MK Mail",
            "MK Muse",
            "Mã mời",
            "Đã nhập Ref",
            "Múi giờ",
            "Tạo lúc",
            "Hoàn thành lúc",
            "Quá 48h",
            "Ghi chú",
            "Lỗi",
        ]
        if include_oauth:
            headers.append("OAuth2")

        if clean_fmt == "csv":
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(headers)
            for r in rows_data:
                writer.writerow(r if include_oauth else r[:-1])
            return f"muse_accounts_{stamp}.csv", "text/csv; charset=utf-8", buf.getvalue().encode("utf-8-sig")

        def _clean_pipe(val: str) -> str:
            return re.sub(r"[\r\n]+", " ", str(val or "")).replace("|", "/").strip()

        lines = ["# " + " | ".join(headers)]
        for r in rows_data:
            cols = r if include_oauth else r[:-1]
            lines.append(" | ".join(_clean_pipe(c) for c in cols))
        payload_bytes = ("\n".join(lines) + "\n").encode("utf-8")
        return f"muse_accounts_{stamp}.txt", "text/plain; charset=utf-8", payload_bytes

    def read_otp_auto(self, raw_input: str, *, limit: int = 8, sender_filter: str = "") -> dict:
        """Auto-detect mail format/provider and fetch latest OTP codes without blocking state lock."""
        with self._lock:
            known = list(self.accounts)
        result = read_latest_otp_auto(
            raw_input,
            known_accounts=known,
            limit=limit,
            sender_filter=sender_filter,
        )
        otp_info = result.get("latest_otp") or "chưa thấy OTP"
        self._log(
            "info",
            f"Đọc OTP [{result.get('provider_label')}] {result.get('email')}: {otp_info} ({len(result.get('messages') or [])} thư).",
        )
        return result

    def set_accounts_status(self, emails, status: str) -> int:
        """Manually switch status for selected accounts (e.g. dead, verify, auto)."""
        clean_status = (status or "").strip().lower()
        if clean_status not in ALLOWED_MANUAL_STATUSES:
            raise ValueError("Trạng thái cần chuyển không hợp lệ.")
        if not isinstance(emails, list) or not emails:
            raise ValueError("Hãy chọn ít nhất 1 tài khoản để chuyển trạng thái.")
        target_set = {str(e).strip().casefold() for e in emails if str(e).strip()}
        if not target_set:
            raise ValueError("Danh sách tài khoản đã chọn không hợp lệ.")

        with self._lock:
            matched = []
            for acc in self.accounts:
                k = acc.address.casefold()
                if k in target_set:
                    st = self.account_states.get(k)
                    if st and st.get("status") == "running":
                        raise RuntimeError(f"Tài khoản {acc.address} đang chạy, chưa thể đổi trạng thái.")
                    matched.append(acc.address)
            if not matched:
                raise ValueError("Không tìm thấy tài khoản nào khớp danh sách đã chọn.")
            ManualStatusStore(status_store_path_for(self.result_file)).set_many(matched, clean_status)
            self.reload()
            label = MANUAL_STATUS_LABELS.get(clean_status, clean_status)
            self._log("info", f"Đã chuyển {len(matched)} tài khoản sang trạng thái: {label}.")
            return len(matched)

    def set_accounts_note(self, emails, note: str, color: Optional[str] = None) -> int:
        """Save or clear persistent user note/color for selected accounts (works even during a run)."""
        if not isinstance(emails, list) or not emails:
            raise ValueError("Hãy chọn ít nhất 1 tài khoản để ghi chú.")
        target_set = {str(e).strip().casefold() for e in emails if str(e).strip()}
        if not target_set:
            raise ValueError("Danh sách tài khoản đã chọn không hợp lệ.")
        clean_note = re.sub(r"[\r\n\t]+", " ", str(note or "")).strip()[:240]
        color_set = color is not None
        norm_color = AccountNoteStore._normalize_color(color) if color_set else ""

        with self._lock:
            matched = []
            for acc in self.accounts:
                k = acc.address.casefold()
                if k in target_set:
                    matched.append(acc.address)
            if not matched:
                raise ValueError("Không tìm thấy tài khoản nào khớp danh sách đã chọn.")
            AccountNoteStore(note_store_path_for(self.result_file)).set_many(matched, clean_note, color=color)
            for em in matched:
                st = self.account_states.get(em.casefold())
                if st is not None:
                    st["user_note"] = clean_note
                    if color_set:
                        st["note_color"] = norm_color
            if clean_note:
                color_tag = " [Đỏ]" if norm_color == "red" else ""
                self._log("info", f"Đã cập nhật ghi chú{color_tag} cho {len(matched)} tài khoản: {clean_note}")
            elif color_set and norm_color == "red":
                self._log("info", f"Đã tô đỏ đánh dấu cho {len(matched)} tài khoản.")
            elif color_set:
                self._log("info", f"Đã xóa ghi chú & bỏ tô đỏ cho {len(matched)} tài khoản.")
            else:
                self._log("info", f"Đã xóa ghi chú cho {len(matched)} tài khoản.")
            return len(matched)

    def delete_instance(self, instance: str):
        with self._lock:
            if self.running:
                raise RuntimeError("Đang có phiên chạy tự động, hãy dừng trước khi xóa giả lập.")
        blue = self._blue_factory()
        blue.delete_instance(instance)
        muse_tool.VmOwnerStore(muse_tool.owner_store_path_for(self.result_file)).release(instance)
        with self._lock:
            self.instances = self._read_instances_safe()
            self._log("info", f"Đã tắt và xóa giả lập {instance}.")

    def arrange_windows(self, scale: float = 0.74):
        scale = max(0.55, min(0.95, float(scale)))
        arranged = muse_tool.arrange_bluestacks_windows(scale=scale)
        with self._lock:
            if arranged:
                self._log("info", f"Đã sắp xếp & thu nhỏ {len(arranged)} cửa sổ BlueStacks.")
            else:
                self._log("warn", "Không tìm thấy cửa sổ BlueStacks nào đang mở để sắp xếp.")
        return arranged

    def stop_run(self):
        with self._lock:
            if not self.running:
                return False
            self.stop_event.set()
            self._log("warn", "Đã gửi lệnh dừng. Các luồng sẽ dừng sau bước hiện tại...")
            return True

    def start_run(self, payload: dict):
        with self._lock:
            if self.running:
                raise RuntimeError("Tool đang chạy rồi.")

            jobs = int(payload.get("jobs", muse_tool.DEFAULT_JOBS))
            if not 1 <= jobs <= muse_tool.MAX_JOBS:
                raise ValueError(f"Số luồng phải từ 1 đến {muse_tool.MAX_JOBS}.")
            password = str(payload.get("password") or muse_tool.DEFAULT_PASSWORD).strip()
            if len(password) < 6:
                raise ValueError("Mật khẩu mặc định cần ít nhất 6 ký tự.")
            max_retries = int(payload.get("max_retries", muse_tool.DEFAULT_MAX_RETRIES))
            if not 1 <= max_retries <= 50:
                raise ValueError("Số lần thử VPN tối đa phải từ 1 đến 50.")
            mode = str(payload.get("mode") or "auto_create")
            if mode not in {"auto_create", "reuse_numbered", "attach", "clone"}:
                raise ValueError("Chế độ giả lập không hợp lệ.")
            mail_mode = str(payload.get("mail_mode") or "hotmail").strip().lower()
            if mail_mode not in {"hotmail", "tempmail"}:
                raise ValueError("Chế độ mail phải là 'hotmail' hoặc 'tempmail'.")
            tempmail_count = int(payload.get("tempmail_count", 5))
            if not 1 <= tempmail_count <= 500:
                raise ValueError("Số nick TempMail phải từ 1 đến 500.")

            keep_vm = bool(payload.get("keep_vm", False))
            force = bool(payload.get("force", False))
            skip_created = bool(payload.get("skip_created", True))
            arrange_windows = bool(payload.get("arrange_windows", True))
            requested_emails = payload.get("emails")
            raw_statuses = payload.get("statuses")
            requested_statuses: list[str] = []
            if isinstance(raw_statuses, list):
                seen_st: set[str] = set()
                for item in raw_statuses:
                    sk = str(item or "").strip().lower()
                    if not sk:
                        continue
                    if sk not in ALLOWED_RUN_STATUS_FILTERS:
                        raise ValueError(f"Tình trạng lọc '{sk}' không hợp lệ.")
                    if sk not in seen_st:
                        seen_st.add(sk)
                        requested_statuses.append(sk)

            if mail_mode == "tempmail" and not requested_emails and not requested_statuses:
                self.last_config = {
                    "jobs": jobs,
                    "password": password,
                    "max_retries": max_retries,
                    "mode": mode,
                    "mail_mode": "tempmail",
                    "tempmail_count": tempmail_count,
                    "keep_vm": keep_vm,
                    "force": force,
                    "skip_created": skip_created,
                    "arrange_windows": arrange_windows,
                }
                try:
                    self.create_backup("pre_run")
                except OSError as exc:
                    self._log("warn", f"Không thể tự sao lưu trước khi chạy: {exc}")

                self.stop_event.clear()
                self.run_error = None
                self.running = True
                self.active_jobs = min(jobs, tempmail_count)
                self.tracked_batch_emails = []
                self._log(
                    "info",
                    f"Bắt đầu chạy chế độ TempMail (mail.tm): tạo tối đa {tempmail_count} nick với {self.active_jobs} luồng ({mode}).",
                )
                thread = threading.Thread(
                    target=self._run_tempmail_worker,
                    args=(tempmail_count, jobs, password, max_retries, mode, keep_vm, arrange_windows),
                    daemon=True,
                )
                thread.start()
                return {
                    "started": tempmail_count,
                    "skipped": 0,
                    "mail_mode": "tempmail",
                    "started_emails": [],
                }

            ref_by_email = {e["email"].casefold(): e["code"] for e in self.ref_entries if e.get("code")}
            if requested_emails:
                if not self.accounts:
                    raise RuntimeError(self.load_error or "Không có tài khoản nào trong danh sách.")
                target_set = {str(e).strip().casefold() for e in requested_emails if str(e).strip()}
                candidate_accounts = [acc for acc in self.accounts if acc.address.casefold() in target_set]
            elif requested_statuses:
                if self.load_error and not self.accounts:
                    raise RuntimeError(self.load_error)
                candidate_accounts = []
                for acc in self.accounts:
                    st = self.account_states.get(acc.address.casefold()) or {"status": "pending"}
                    if st.get("status") == "running":
                        continue
                    if any(_matches_status_filter(st, sk) for sk in requested_statuses):
                        candidate_accounts.append(acc)
                if not candidate_accounts:
                    labels = ", ".join(RUN_STATUS_LABELS.get(sk, sk) for sk in requested_statuses)
                    raise RuntimeError(f"Không có tài khoản nào thuộc các tình trạng đã chọn ({labels}).")
            else:
                if self.load_error:
                    raise RuntimeError(self.load_error)
                candidate_accounts = [acc for acc in self.accounts if acc.provider == "hotmail"]
                if not candidate_accounts:
                    raise RuntimeError(
                        "Chưa có tài khoản Hotmail/Outlook. Vui lòng nhập mail dạng email|mk|refresh_token|client_id."
                    )

            res_logger = muse_tool.ResultLogger(self.result_file)
            done_set = set() if force else res_logger.completed_emails()
            created_set = (
                set()
                if (force or not skip_created)
                else (res_logger.created_emails() | set(ref_by_email.keys()))
            )
            manual_map = ManualStatusStore(status_store_path_for(self.result_file)).load_map()
            status_set = set(requested_statuses)
            explicit_sub_or_created = bool(status_set & ({"created", *SUB_STAGE_KEYS}))
            explicit_terminal = {s for s in ("done", "dead", "verify") if s in status_set}
            targets = []
            skipped = 0
            for acc in candidate_accounts:
                key = acc.address.casefold()
                ov = manual_map.get(key, {}).get("status", "")
                st_obj = self.account_states.get(key) or {}
                st_status = st_obj.get("status", "")
                if requested_statuses:
                    if st_status in explicit_terminal or ov in explicit_terminal:
                        targets.append(acc)
                        continue
                    if explicit_sub_or_created and (
                        st_status == "created"
                        or ov == "created"
                        or any(_matches_status_filter(st_obj, sk) for sk in SUB_STAGE_KEYS if sk in status_set)
                    ):
                        targets.append(acc)
                        continue
                if ov == "pending":
                    targets.append(acc)
                    continue
                if ov in {"dead", "verify"} and not force and ov not in explicit_terminal:
                    skipped += 1
                    continue
                if not force and st_status in {"dead", "verify"} and st_status not in explicit_terminal:
                    skipped += 1
                    continue
                if not force and (ov == "done" or key in done_set or st_status == "done") and "done" not in explicit_terminal:
                    skipped += 1
                    continue
                if not force and skip_created and not explicit_sub_or_created and (ov == "created" or key in created_set or st_status == "created"):
                    skipped += 1
                    continue
                targets.append(acc)

            if not targets:
                if requested_emails and skipped > 0:
                    raise RuntimeError(
                        "Không có tài khoản nào cần chạy (các nick đã chọn đều đã Hoàn thành / Đã tạo hoặc bị loại trừ)."
                    )
                if requested_statuses:
                    raise RuntimeError("Không có tài khoản nào thuộc các tình trạng đã chọn cần chạy.")
                raise RuntimeError("Không có tài khoản nào cần chạy (các nick đã DONE/Đã tạo hoặc chưa được chọn).")

            self.last_config = {
                "jobs": jobs,
                "password": password,
                "max_retries": max_retries,
                "mode": mode,
                "mail_mode": mail_mode,
                "tempmail_count": tempmail_count,
                "keep_vm": keep_vm,
                "force": force,
                "skip_created": skip_created,
                "arrange_windows": arrange_windows,
            }
            try:
                self.create_backup("pre_run")
            except OSError as exc:
                self._log("warn", f"Không thể tự sao lưu trước khi chạy: {exc}")

            self.stop_event.clear()
            self.run_error = None
            self.running = True
            self.active_jobs = min(jobs, len(targets))

            for acc in targets:
                key = acc.address.casefold()
                st = self.account_states.get(key)
                if st:
                    st.update({
                        "status": "pending",
                        "account_created": bool(st.get("account_created")),
                        "step": "",
                        "step_index": 0,
                        "step_label": "Trong hàng đợi",
                        "step_status": "pending",
                        "error_step": "",
                        "error_message": "",
                        "error_screenshot": "",
                        "signup_otp": "",
                        "reset_otp": "",
                        "own_ref": st.get("own_ref") or ref_by_email.get(key, ""),
                        "redeemed_code": st.get("redeemed_code", ""),
                        "password": "",
                        "note": "",
                        "vpn_country": "",
                        "vpn_attempt": 0,
                        "steps": _default_step_map(),
                    })

            self.tracked_batch_emails = [acc.address for acc in targets]
            skip_note = (
                f" (bỏ qua {skipped} nick đã xong/đã tạo)"
                if requested_emails and skipped > 0
                else ""
            )
            status_note = (
                f" [{', '.join(RUN_STATUS_LABELS.get(sk, sk) for sk in requested_statuses)}]"
                if requested_statuses
                else ""
            )
            self._log("info", f"Bắt đầu chạy {len(targets)} tài khoản{status_note} với {self.active_jobs} luồng ({mode}){skip_note}.")
            thread = threading.Thread(
                target=self._run_worker,
                args=(targets, jobs, password, max_retries, mode, keep_vm, arrange_windows),
                daemon=True,
            )
            thread.start()
            return {
                "started": len(targets),
                "skipped": skipped,
                "mail_mode": mail_mode,
                "started_emails": list(self.tracked_batch_emails),
            }

    def _discard_failed_tempmail(self, acc: Account, inst: str = "", blue=None):
        key = (acc.address or "").strip().casefold()
        with self._lock:
            self.accounts = [a for a in self.accounts if a.address.casefold() != key]
            self.tempmail_accounts = [a for a in self.tempmail_accounts if a.address.casefold() != key]
            self.account_states.pop(key, None)
            self.tracked_batch_emails = [e for e in self.tracked_batch_emails if e.casefold() != key]

        if inst:
            try:
                blue_inst = blue or self._blue_factory()
                existing_insts = {vm_inst for vm_inst, _port in blue_inst.numbered_instances().values()}
                if inst in existing_insts:
                    blue_inst.delete_instance(inst)
            except (OSError, RuntimeError, ValueError, *subprocess_error_tuple()):
                pass
            try:
                muse_tool.VmOwnerStore(muse_tool.owner_store_path_for(self.result_file)).release(inst)
            except OSError:
                pass

        with self._lock:
            self.instances = self._read_instances_safe()

        threading.Thread(
            target=mailtm_delete_account,
            args=(acc,),
            daemon=True,
        ).start()
        self._log("warn", f"TempMail lỗi {acc.address} ({inst or '-'}) -> đã xóa mail và xóa tab.")

    def _make_result_handler(self, blue=None):
        def on_result(acc, inst, own_ref, redeemed, err):
            if err is None:
                self._persist_tempmail_if_needed(acc.address)
                ManualStatusStore(status_store_path_for(self.result_file)).clear([acc.address])
                now_str = time.strftime("%Y-%m-%d %H:%M:%S")
                with self._lock:
                    st = self.account_states.get(acc.address.casefold())
                    if st is not None:
                        if not st.get("created_at"):
                            st["created_at"] = now_str
                        st["completed_at"] = now_str
                        st["updated_at"] = now_str
                self._log(
                    "success",
                    f"HOÀN TẤT {acc.address} ({inst}) | ref={own_ref or '-'} | redeemed={redeemed or '-'}",
                )
                return

            with self._lock:
                st = self.account_states.get(acc.address.casefold())
                created_flag = bool(
                    (st and st.get("account_created"))
                    or (acc.address.casefold() in self._saved_tempmails)
                )

            if getattr(acc, "provider", "hotmail") == "mailtm" and not created_flag:
                if isinstance(err, muse_tool.StepError):
                    self._log("error", f"LỖI {acc.address} ({inst}) tại {err.step}: {err.message}")
                else:
                    self._log("error", f"LỖI {acc.address} ({inst}): {err}")
                self._discard_failed_tempmail(acc, inst, blue=blue)
                return

            if isinstance(err, muse_tool.StepError) and getattr(err, "requires_verify", False):
                ManualStatusStore(status_store_path_for(self.result_file)).set_many([acc.address], "verify")
                AccountNoteStore(note_store_path_for(self.result_file)).set_many(
                    [acc.address], muse_tool.VIDEO_AGE_VERIFY_NOTE, color="red"
                )
                with self._lock:
                    st = self.account_states.get(acc.address.casefold())
                    if st is not None:
                        st["status"] = "verify"
                        st["manual_status"] = "verify"
                        st["step_label"] = muse_tool.VIDEO_AGE_VERIFY_NOTE
                        st["note"] = err.message
                        st["user_note"] = muse_tool.VIDEO_AGE_VERIFY_NOTE
                        st["note_color"] = "red"
                self._log(
                    "error",
                    f"LỖI NẶNG (XÁC MINH TUỔI VIDEO) {acc.address} ({inst}): {err.message} -> đã tách riêng sang Chờ xác minh.",
                )
            elif isinstance(err, muse_tool.StepError) and getattr(err, "deferred", False):
                if created_flag:
                    self._persist_tempmail_if_needed(acc.address)
                self._log("info", f"CHƯA ĐỔI MK {acc.address} ({inst}): {err.message}")
            elif isinstance(err, muse_tool.StepError):
                if created_flag:
                    self._persist_tempmail_if_needed(acc.address)
                self._log("error", f"LỖI {acc.address} ({inst}) tại {err.step}: {err.message}")
            else:
                self._log("error", f"LỖI {acc.address} ({inst}): {err}")
        return on_result

    def _run_tempmail_worker(self, total_count, jobs, password, max_retries, mode, keep_vm, arrange_windows=True):
        try:
            urban_apks, muse_apk = muse_tool.resolve_apk_packages()
            blue = self._blue_factory()
            muse_tool.command(blue.adb, "-P", muse_tool.ADB_SERVER_PORT, "start-server", timeout=20)

            ref_store = muse_tool.RefStore(self.ref_file, max_uses=muse_tool.MAX_REF_USES)
            result_logger = muse_tool.ResultLogger(self.result_file)
            on_result = self._make_result_handler(blue=blue)
            owner_store = muse_tool.VmOwnerStore(muse_tool.owner_store_path_for(result_logger.path))
            create_params = inspect.signature(blue.create_batch).parameters

            workers = max(1, min(muse_tool.MAX_JOBS, int(jobs), int(total_count)))
            coordinator = (
                muse_tool.WindowArrangeCoordinator(
                    expected_count=workers,
                    arrange_fn=muse_tool.arrange_bluestacks_windows,
                    log_cb=lambda msg: self._log("info", msg),
                )
                if arrange_windows and mode != "attach"
                else None
            )
            extra_kwargs = {"window_coordinator": coordinator} if coordinator is not None else {}
            if arrange_windows and mode == "attach":
                muse_tool.arrange_bluestacks_windows()

            in_flight_insts: set[str] = set()
            consecutive_create_failures = 0

            def _create_and_register_tempmail() -> Account | None:
                nonlocal consecutive_create_failures
                created_acc = None
                last_err = None
                for _retry in range(2):
                    try:
                        with self._lock:
                            next_line = max((a.line for a in self.accounts), default=0) + 1
                        created_acc = self._tempmail_creator(line=next_line)
                        break
                    except MailError as err:
                        last_err = err
                        time.sleep(1.0)
                if created_acc is None:
                    consecutive_create_failures += 1
                    self._log("error", f"Không tạo được TempMail từ mail.tm: {last_err}")
                    return None
                consecutive_create_failures = 0

                with self._lock:
                    next_line = max((a.line for a in self.accounts), default=0) + 1
                    if created_acc.line != next_line:
                        created_acc = Account(
                            line=next_line,
                            address=created_acc.address,
                            mail_password=created_acc.mail_password,
                            refresh_token="",
                            client_id="",
                            provider="mailtm",
                            mailtm_token=created_acc.mailtm_token,
                        )
                    self.accounts.append(created_acc)
                    key = created_acc.address.casefold()
                    self.account_states[key] = {
                        "line": created_acc.line,
                        "address": created_acc.address,
                        "provider": "mailtm",
                        "mail_password": created_acc.mail_password,
                        "status": "pending",
                        "manual_status": "",
                        "account_created": False,
                        "instance": "",
                        "step": "",
                        "step_index": 0,
                        "step_total": len(muse_tool.STEP_ORDER),
                        "step_label": "TempMail vừa tạo • chuẩn bị chạy",
                        "step_status": "pending",
                        "vpn_country": "",
                        "vpn_attempt": 0,
                        "muse_state": "",
                        "full_name": "",
                        "dob": "",
                        "signup_otp": "",
                        "reset_otp": "",
                        "own_ref": "",
                        "redeemed_code": "",
                        "password": "",
                        "note": "",
                        "error_step": "",
                        "error_message": "",
                        "error_screenshot": "",
                        "updated_at": "",
                        "steps": _default_step_map(),
                        "user_note": "",
                        "note_color": "",
                        "created_tz": "",
                    }
                    self.tracked_batch_emails.append(created_acc.address)
                self._log("info", f"Đã tạo hộp thư mail.tm: {created_acc.address}")
                return created_acc

            def _acquire_vm_for_tempmail(acc: Account) -> tuple[str, int, bool]:
                sorted_tabs = muse_tool.sorted_numbered_tabs(blue)
                cur_by_inst = {inst: (tab_num, port) for tab_num, inst, port in sorted_tabs}
                cur_by_num = {str(tab_num): (inst, port) for tab_num, inst, port in sorted_tabs}
                cur_existing_set = set(cur_by_inst.keys())
                owner_store.prune_missing(cur_existing_set)

                if mode in {"reuse_numbered", "attach"}:
                    for _tab_num, inst, port in sorted_tabs:
                        if owner_store.get_owner(inst) is None and inst not in in_flight_insts:
                            owner_store.claim(inst, acc.address)
                            in_flight_insts.add(inst)
                            return inst, port, (mode == "attach")
                    raise RuntimeError("Không đủ tab trống cho TempMail.")

                if mode == "auto_create":
                    exact = cur_by_num.get(str(acc.line))
                    if exact:
                        inst, port = exact
                        if owner_store.get_owner(inst) is None and inst not in in_flight_insts:
                            owner_store.claim(inst, acc.address)
                            in_flight_insts.add(inst)
                            return inst, port, False
                    for _tab_num, inst, port in sorted_tabs:
                        if owner_store.get_owner(inst) is None and inst not in in_flight_insts:
                            owner_store.claim(inst, acc.address)
                            in_flight_insts.add(inst)
                            return inst, port, False

                next_tab = max((item[0] for item in sorted_tabs), default=0) + 1
                kwargs = {"start_tab_number": next_tab, "log_cb": lambda msg: self._log("info", msg)}
                if "tab_names" in create_params:
                    kwargs["tab_names"] = [str(acc.line)]
                if "allow_running_clones" in create_params:
                    kwargs["allow_running_clones"] = True
                created = blue.create_batch(1, **kwargs)
                inst, port, _tab = created[0]
                owner_store.claim(inst, acc.address)
                in_flight_insts.add(inst)
                return inst, port, False

            def _submit_one(pool, acc: Account, inst: str, port: int, attach_only: bool):
                return pool.submit(
                    self._pipeline_runner,
                    blue,
                    acc,
                    inst,
                    port,
                    urban_apks,
                    muse_apk,
                    ref_store,
                    result_logger,
                    new_password=password,
                    max_retries=max_retries,
                    attach_only=attach_only,
                    keep_vm=keep_vm,
                    progress_cb=self._on_progress,
                    stop_event=self.stop_event,
                    **extra_kwargs,
                )

            attempted = 0
            active_futures = {}
            with ThreadPoolExecutor(max_workers=workers) as pool:
                while len(active_futures) < workers and attempted < total_count and not self.stop_event.is_set():
                    acc = _create_and_register_tempmail()
                    if acc is None:
                        if consecutive_create_failures >= 3:
                            with self._lock:
                                self.run_error = "Không tạo được email tạm từ mail.tm. Kiểm tra kết nối mạng."
                            break
                        continue
                    attempted += 1
                    try:
                        inst, port, attach_only = _acquire_vm_for_tempmail(acc)
                    except Exception as err:
                        on_result(acc, "", "", "", err)
                        continue
                    fut = _submit_one(pool, acc, inst, port, attach_only)
                    active_futures[fut] = (acc, inst)

                while active_futures:
                    done_set, _ = wait(list(active_futures.keys()), return_when=FIRST_COMPLETED)
                    for future in done_set:
                        acc, inst = active_futures.pop(future)
                        in_flight_insts.discard(inst)
                        try:
                            own_ref, redeemed = future.result()
                            on_result(acc, inst, own_ref, redeemed, None)
                        except muse_tool.StepError as err:
                            on_result(acc, inst, "", "", err)
                        except Exception as err:
                            on_result(acc, inst, "", "", err)

                    while len(active_futures) < workers and attempted < total_count and not self.stop_event.is_set():
                        acc = _create_and_register_tempmail()
                        if acc is None:
                            if consecutive_create_failures >= 3:
                                with self._lock:
                                    self.run_error = "Không tạo được email tạm từ mail.tm. Kiểm tra kết nối mạng."
                                break
                            continue
                        attempted += 1
                        try:
                            inst, port, attach_only = _acquire_vm_for_tempmail(acc)
                        except Exception as err:
                            on_result(acc, "", "", "", err)
                            continue
                        fut = _submit_one(pool, acc, inst, port, attach_only)
                        active_futures[fut] = (acc, inst)
        except Exception as err:
            with self._lock:
                self.run_error = str(err)
            self._log("error", f"Lỗi chạy TempMail: {err}")
        finally:
            with self._lock:
                self.running = False
                self.active_jobs = 0
                try:
                    self.ref_entries = muse_tool.RefStore(self.ref_file, max_uses=muse_tool.MAX_REF_USES).list_entries()
                except (OSError, ValueError):
                    pass
                self.result_rows = muse_tool.parse_results_file(self.result_file)
                self.instances = self._read_instances_safe()
                self._log("info", "Đã kết thúc phiên chạy TempMail.")

    def _run_worker(self, targets, jobs, password, max_retries, mode, keep_vm, arrange_windows=True):
        lock = muse_tool.TOOL / "work" / "run.lock"
        lock_acquired = False
        try:
            urban_apks, muse_apk = muse_tool.resolve_apk_packages()
            blue = self._blue_factory()
            muse_tool.command(blue.adb, "-P", muse_tool.ADB_SERVER_PORT, "start-server", timeout=20)

            ref_store = muse_tool.RefStore(self.ref_file, max_uses=muse_tool.MAX_REF_USES)
            result_logger = muse_tool.ResultLogger(self.result_file)
            on_result = self._make_result_handler(blue=blue)

            muse_tool.run_waves(
                blue,
                targets,
                urban_apks,
                muse_apk,
                ref_store,
                result_logger,
                mode=mode,
                jobs=jobs,
                new_password=password,
                max_retries=max_retries,
                keep_vm=keep_vm,
                arrange_windows=arrange_windows,
                stop_event=self.stop_event,
                progress_cb=self._on_progress,
                log_cb=lambda msg: self._log("info", msg),
                pipeline_runner=self._pipeline_runner,
                on_result=on_result,
            )
        except Exception as err:
            with self._lock:
                self.run_error = str(err)
            self._log("error", f"Lỗi khởi chạy phiên làm việc: {err}")
        finally:
            if lock_acquired:
                lock.unlink(missing_ok=True)
            with self._lock:
                self.running = False
                self.active_jobs = 0
                try:
                    self.ref_entries = muse_tool.RefStore(self.ref_file, max_uses=muse_tool.MAX_REF_USES).list_entries()
                except (OSError, ValueError):
                    pass
                self.result_rows = muse_tool.parse_results_file(self.result_file)
                self.instances = self._read_instances_safe()
                self._log("info", "Đã kết thúc phiên chạy.")

    def _restore_prev_state_unlocked(self, key: str, prev: dict | None):
        if not prev or key not in self.account_states:
            return
        st = self.account_states[key]
        for field in (
            "status",
            "manual_status",
            "account_created",
            "step",
            "step_index",
            "step_label",
            "step_status",
            "error_step",
            "error_message",
            "error_screenshot",
            "own_ref",
            "redeemed_code",
            "password",
            "updated_at",
        ):
            if field in prev:
                st[field] = prev[field]
        if "steps" in prev:
            st["steps"] = dict(prev["steps"])

    def start_open_accounts(self, payload: dict) -> int:
        """Clone/reuse VMs, connect US VPN & timezone, auto-login, and keep VMs open (up to MAX_JOBS)."""
        with self._lock:
            if self.running:
                raise RuntimeError("Tool đang chạy rồi, hãy đợi hoặc dừng trước khi mở nick.")
            if self.load_error or not self.accounts:
                raise RuntimeError(self.load_error or "Không có tài khoản nào trong tk.txt.")

            raw_emails = payload.get("emails")
            if not isinstance(raw_emails, list) or not raw_emails:
                raise ValueError("Hãy chọn ít nhất 1 tài khoản để mở.")
            email_set = {str(e).strip().casefold() for e in raw_emails if str(e).strip()}
            if not email_set:
                raise ValueError("Danh sách tài khoản cần mở không hợp lệ.")

            targets = [acc for acc in self.accounts if acc.address.casefold() in email_set]
            if not targets:
                raise ValueError("Không tìm thấy tài khoản nào khớp trong tk.txt.")
            if len(targets) > muse_tool.MAX_JOBS:
                raise ValueError(f"Chỉ mở tối đa {muse_tool.MAX_JOBS} nick cùng lúc để tránh quá tải.")

            arrange_windows = bool(payload.get("arrange_windows", True))
            saved_prev = {}
            for acc in targets:
                key = acc.address.casefold()
                st = self.account_states.get(key)
                if st:
                    prev_copy = dict(st)
                    prev_copy["steps"] = dict(st.get("steps") or {})
                    saved_prev[key] = prev_copy
                    st.update({
                        "status": "running",
                        "step_label": "Mở nick: Đang chuẩn bị giả lập...",
                        "step_status": "running",
                        "note": "",
                    })

            try:
                self.create_backup("pre_open")
            except OSError as exc:
                self._log("warn", f"Không thể tự sao lưu trước khi mở nick: {exc}")

            self.stop_event.clear()
            self.run_error = None
            self.running = True
            self.active_jobs = len(targets)
            self._log(
                "info",
                f"Bắt đầu mở {len(targets)} nick (tự clone, VPN US, múi giờ US, tự login)...",
            )
            thread = threading.Thread(
                target=self._open_worker,
                args=(targets, saved_prev, arrange_windows),
                daemon=True,
            )
            thread.start()
            return len(targets)

    def _open_worker(self, targets, saved_prev: dict, arrange_windows: bool = True):
        try:
            urban_apks, muse_apk = muse_tool.resolve_apk_packages()
            blue = self._blue_factory()
            muse_tool.command(blue.adb, "-P", muse_tool.ADB_SERVER_PORT, "start-server", timeout=20)

            def on_result(acc, inst, info, err):
                key = acc.address.casefold()
                with self._lock:
                    self._restore_prev_state_unlocked(key, saved_prev.get(key))
                    st = self.account_states.get(key)
                    if st is not None:
                        if inst:
                            st["instance"] = inst
                        if err is None:
                            tz = (info or {}).get("vpn_timezone") or "US"
                            stage = (info or {}).get("stage") or "main_chat"
                            st["note"] = (
                                f"Đã mở nick trên {inst} ({tz})"
                                if stage == "main_chat"
                                else f"Đã mở {inst} ({tz}) — màn hình: {stage}"
                            )
                        else:
                            st["note"] = f"Lỗi mở nick: {err}"
                if err is None:
                    tz = (info or {}).get("vpn_timezone") or "US"
                    stage = (info or {}).get("stage") or "main_chat"
                    level = "success" if stage == "main_chat" else "warn"
                    self._log(level, f"ĐÃ MỞ NICK {acc.address} ({inst}, {tz}) | màn hình={stage}")
                else:
                    self._log("error", f"LỖI MỞ NICK {acc.address} ({inst or '-'}): {err}")

            muse_tool.open_accounts_batch(
                blue,
                targets,
                urban_apks,
                muse_apk,
                self.result_file,
                arrange_windows=arrange_windows,
                stop_event=self.stop_event,
                progress_cb=self._on_progress,
                log_cb=lambda msg: self._log("info", msg),
                open_runner=self._open_runner,
                on_result=on_result,
            )
        except Exception as err:
            with self._lock:
                self.run_error = str(err)
            self._log("error", f"Lỗi mở nick: {err}")
        finally:
            with self._lock:
                for acc in targets:
                    key = acc.address.casefold()
                    st = self.account_states.get(key)
                    if st and st.get("status") == "running":
                        self._restore_prev_state_unlocked(key, saved_prev.get(key))
                self.running = False
                self.active_jobs = 0
                self.instances = self._read_instances_safe()
                self._log("info", "Đã hoàn tất thao tác mở nick.")

    def start_check_video_accounts(self, payload: dict) -> dict:
        """Launch batch video-capability check for selected created/done accounts."""
        with self._lock:
            if self.running:
                raise RuntimeError("Tool đang chạy rồi, hãy đợi hoặc dừng trước khi check tạo video.")
            if self.load_error or not self.accounts:
                raise RuntimeError(self.load_error or "Không có tài khoản nào trong tk.txt.")

            raw_emails = payload.get("emails")
            if not isinstance(raw_emails, list) or not raw_emails:
                raise ValueError("Hãy chọn ít nhất 1 tài khoản đã tạo thành công để check tạo video.")
            email_set = {str(e).strip().casefold() for e in raw_emails if str(e).strip()}
            if not email_set:
                raise ValueError("Danh sách tài khoản cần check không hợp lệ.")

            jobs = int(payload.get("jobs", self.last_config.get("jobs", muse_tool.DEFAULT_JOBS)))
            if not 1 <= jobs <= muse_tool.MAX_JOBS:
                raise ValueError(f"Số luồng phải từ 1 đến {muse_tool.MAX_JOBS}.")
            keep_vm = bool(payload.get("keep_vm", False))
            arrange_windows = bool(payload.get("arrange_windows", True))

            matched = [acc for acc in self.accounts if acc.address.casefold() in email_set]
            if not matched:
                raise ValueError("Không tìm thấy tài khoản nào khớp trong tk.txt.")

            note_entries = AccountNoteStore(note_store_path_for(self.result_file)).load_entries()
            targets = []
            skipped_not_created = 0
            skipped_can_video = 0
            for acc in matched:
                key = acc.address.casefold()
                st = self.account_states.get(key)
                if not st or st.get("status") not in {"created", "done"}:
                    skipped_not_created += 1
                    continue
                note_entry = note_entries.get(key) or {
                    "note": st.get("user_note", ""),
                    "color": st.get("note_color", ""),
                }
                if muse_tool.is_can_video_note_entry(note_entry):
                    skipped_can_video += 1
                    continue
                targets.append(acc)
            skipped = skipped_not_created + skipped_can_video
            if not targets:
                if skipped_can_video > 0 and skipped_not_created == 0:
                    raise ValueError(
                        f"Tất cả {skipped_can_video} nick đã chọn đều đã ghi chú Tạo được video, không cần check lại."
                    )
                if skipped_can_video > 0:
                    raise ValueError(
                        f"Không có nick nào cần check (đã bỏ qua {skipped_can_video} nick đã tạo được video "
                        f"và {skipped_not_created} nick chưa tạo xong)."
                    )
                raise ValueError("Chỉ check tạo video cho các nick đã tạo thành công (Đã tạo hoặc Hoàn thành).")

            saved_prev = {}
            for acc in targets:
                key = acc.address.casefold()
                st = self.account_states.get(key)
                if st:
                    prev_copy = dict(st)
                    prev_copy["steps"] = dict(st.get("steps") or {})
                    saved_prev[key] = prev_copy
                    st.update({
                        "status": "running",
                        "step_label": "Check video: Đang chuẩn bị giả lập...",
                        "step_status": "running",
                        "note": "",
                    })

            try:
                self.create_backup("pre_check_video")
            except OSError as exc:
                self._log("warn", f"Không thể tự sao lưu trước khi check video: {exc}")

            self.stop_event.clear()
            self.run_error = None
            self.running = True
            self.tracked_batch_emails = [acc.address for acc in targets]
            self.active_jobs = min(jobs, len(targets))
            skip_parts = []
            if skipped_can_video > 0:
                skip_parts.append(f"{skipped_can_video} nick đã tạo được video")
            if skipped_not_created > 0:
                skip_parts.append(f"{skipped_not_created} nick chưa tạo xong")
            skip_note = f" (bỏ qua {', '.join(skip_parts)})" if skip_parts else ""
            self._log(
                "info",
                f"Bắt đầu check tạo video cho {len(targets)} nick với {self.active_jobs} luồng{skip_note}...",
            )
            thread = threading.Thread(
                target=self._check_video_worker,
                args=(targets, saved_prev, jobs, keep_vm, arrange_windows),
                daemon=True,
            )
            thread.start()
            return {
                "started": len(targets),
                "skipped": skipped,
                "skipped_not_created": skipped_not_created,
                "skipped_can_video": skipped_can_video,
                "started_emails": list(self.tracked_batch_emails),
            }

    def _check_video_worker(
        self,
        targets,
        saved_prev: dict,
        jobs: int,
        keep_vm: bool = False,
        arrange_windows: bool = True,
    ):
        try:
            urban_apks, muse_apk = muse_tool.resolve_apk_packages()
            blue = self._blue_factory()
            muse_tool.command(blue.adb, "-P", muse_tool.ADB_SERVER_PORT, "start-server", timeout=20)
            note_store = AccountNoteStore(note_store_path_for(self.result_file))

            def on_result(acc, inst, info, err):
                key = acc.address.casefold()
                with self._lock:
                    self._restore_prev_state_unlocked(key, saved_prev.get(key))
                    st = self.account_states.get(key)
                    if st is not None and inst:
                        st["instance"] = inst
                    if err is None:
                        cap = (info or {}).get("capability") or "unknown"
                        stage = (info or {}).get("stage") or ""
                        reply_snippet = ((info or {}).get("reply") or "").strip()[:140]
                        if cap == "no_video":
                            note_store.set_many([acc.address], muse_tool.NO_VIDEO_NOTE, color="red")
                            if st is not None:
                                st["user_note"] = muse_tool.NO_VIDEO_NOTE
                                st["note_color"] = "red"
                                st["note"] = (
                                    f"Check video: Không tạo được video — {reply_snippet}"
                                    if reply_snippet
                                    else "Check video: Không tạo được video"
                                )
                            self._log(
                                "warn",
                                f"CHECK VIDEO {acc.address} ({inst}): KHÔNG TẠO ĐƯỢC VIDEO -> đã ghi chú & tô đỏ"
                                + (f" | {reply_snippet}" if reply_snippet else "."),
                            )
                        elif cap == "can_video":
                            note_store.set_many([acc.address], muse_tool.CAN_VIDEO_NOTE, color="")
                            if st is not None:
                                st["user_note"] = muse_tool.CAN_VIDEO_NOTE
                                st["note_color"] = ""
                                st["note"] = "Check video: Tạo được video"
                            self._log("success", f"CHECK VIDEO {acc.address} ({inst}): TẠO ĐƯỢC VIDEO.")
                        else:
                            warn_note = (
                                "Chưa rõ phản hồi AI (cần check lại)"
                                if stage == "main_chat"
                                else f"Chưa check được (màn hình: {stage or 'unknown'})"
                            )
                            note_store.set_many([acc.address], warn_note, color="")
                            if st is not None:
                                st["user_note"] = warn_note
                                st["note_color"] = ""
                                st["note"] = (
                                    f"Check video: {warn_note} — {reply_snippet}"
                                    if reply_snippet
                                    else f"Check video: {warn_note}"
                                )
                            self._log(
                                "warn",
                                f"CHECK VIDEO {acc.address} ({inst}): {warn_note}"
                                + (f" | {reply_snippet}" if reply_snippet else "."),
                            )
                    else:
                        if not isinstance(err, muse_tool.CancelledError):
                            err_note = f"Chưa check được: {str(err).strip()}"[:240]
                            note_store.set_many([acc.address], err_note, color="")
                            if st is not None:
                                st["user_note"] = err_note
                                st["note_color"] = ""
                        if st is not None:
                            st["note"] = f"Lỗi check video: {err}"
                        self._log("error", f"LỖI CHECK VIDEO {acc.address} ({inst or '-'}): {err}")

            muse_tool.check_video_accounts_batch(
                blue,
                targets,
                urban_apks,
                muse_apk,
                self.result_file,
                jobs=jobs,
                keep_vm=keep_vm,
                arrange_windows=arrange_windows,
                stop_event=self.stop_event,
                progress_cb=self._on_progress,
                log_cb=lambda msg: self._log("info", msg),
                check_runner=self._video_check_runner,
                on_result=on_result,
            )
        except Exception as err:
            with self._lock:
                self.run_error = str(err)
            self._log("error", f"Lỗi check tạo video: {err}")
        finally:
            with self._lock:
                for acc in targets:
                    key = acc.address.casefold()
                    st = self.account_states.get(key)
                    if st and st.get("status") == "running":
                        self._restore_prev_state_unlocked(key, saved_prev.get(key))
                self.running = False
                self.active_jobs = 0
                self.instances = self._read_instances_safe()
                self._log("info", "Đã hoàn tất kiểm tra tạo video.")


def subprocess_error_tuple():
    import subprocess
    return (subprocess.SubprocessError,)


def _sort_tab_key(display_name: str, instance: str):
    if display_name.isdecimal():
        return (0, int(display_name), instance)
    return (1, 0, display_name or instance)


class MuseUIRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        return

    def _allowed_hosts(self):
        port = self.server.server_port
        return {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _validate_host(self):
        host = (self.headers.get("Host") or "").strip().lower()
        return host in self._allowed_hosts()

    def _validate_origin(self):
        origin = (self.headers.get("Origin") or "").strip().lower()
        if not origin:
            return True
        parsed = urlsplit(origin)
        return parsed.scheme == "http" and parsed.netloc in self._allowed_hosts()

    def _send_bytes(self, status, body: bytes, content_type: str, cache_control="no-cache"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8", cache_control="no-store")

    def _send_error_json(self, status, message):
        self._send_json(status, {"error": message})

    def _read_json_body(self):
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            raise ValueError("Content-Length không hợp lệ.") from None
        if length <= 0:
            return {}
        if length > 4 * 1024 * 1024:
            raise ValueError("Payload quá lớn.")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Payload JSON phải là object.")
        return data

    def _serve_static(self, path: str):
        entry = STATIC_FILES.get(path)
        if entry is None:
            self._send_error_json(HTTPStatus.NOT_FOUND, "Không tìm thấy tài nguyên.")
            return
        filename, content_type = entry
        file_path = (self.server.web_dir / filename).resolve()
        if file_path.parent != self.server.web_dir.resolve() or not file_path.is_file():
            self._send_error_json(HTTPStatus.NOT_FOUND, "Thiếu file giao diện web.")
            return
        self._send_bytes(HTTPStatus.OK, file_path.read_bytes(), content_type)

    def do_GET(self):
        try:
            self._handle_get()
        except Exception as err:
            try:
                self.server.controller._log("error", f"Lỗi API GET {self.path}: {err}")
            except Exception:
                pass
            try:
                self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, f"Lỗi máy chủ: {err}")
            except OSError:
                pass

    def _handle_get(self):
        if not self._validate_host():
            self._send_error_json(HTTPStatus.FORBIDDEN, "Host không hợp lệ.")
            return

        path = urlsplit(self.path).path
        if not path.startswith("/api/"):
            self._serve_static(path)
            return

        if path == "/api/state":
            self._send_json(HTTPStatus.OK, self.server.controller.snapshot())
            return

        if path == "/api/logs/files":
            self._send_json(HTTPStatus.OK, self.server.controller.list_log_files())
            return

        if path.startswith("/api/errors/"):
            name = unquote(path[len("/api/errors/"):])
            if not SAFE_PNG_NAME.fullmatch(name):
                self._send_error_json(HTTPStatus.BAD_REQUEST, "Tên ảnh không hợp lệ.")
                return
            err_root = self.server.error_dir.resolve()
            target = (err_root / name).resolve()
            if target.parent != err_root or not target.is_file():
                self._send_error_json(HTTPStatus.NOT_FOUND, "Không tìm thấy ảnh lỗi.")
                return
            self._send_bytes(HTTPStatus.OK, target.read_bytes(), "image/png", cache_control="no-store")
            return

        self._send_error_json(HTTPStatus.NOT_FOUND, "API không tồn tại.")

    def do_POST(self):
        try:
            self._handle_post()
        except Exception as err:
            try:
                self.server.controller._log("error", f"Lỗi API POST {self.path}: {err}")
            except Exception:
                pass
            try:
                self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, f"Lỗi máy chủ: {err}")
            except OSError:
                pass

    def _handle_post(self):
        if not self._validate_host() or not self._validate_origin():
            self._send_error_json(HTTPStatus.FORBIDDEN, "Yêu cầu không hợp lệ.")
            return

        path = urlsplit(self.path).path
        ctrl = self.server.controller

        try:
            body = self._read_json_body()
        except (ValueError, json.JSONDecodeError) as err:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(err))
            return

        if path == "/api/reload":
            ctrl.reload()
            self._send_json(HTTPStatus.OK, ctrl.snapshot())
            return

        if path == "/api/backup":
            try:
                reason = str(body.get("reason") or "manual_ui").strip() or "manual_ui"
                info = ctrl.create_backup(reason)
            except (ValueError, OSError, RuntimeError) as err:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(err))
                return
            self._send_json(HTTPStatus.OK, {"backup": info, "state": ctrl.snapshot()})
            return

        if path == "/api/run":
            try:
                res = ctrl.start_run(body)
            except (ValueError, RuntimeError) as err:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(err))
                return
            self._send_json(
                HTTPStatus.OK,
                {
                    "started": res["started"],
                    "skipped": res["skipped"],
                    "mail_mode": res.get("mail_mode", "hotmail"),
                    "started_emails": res.get("started_emails", []),
                    "state": ctrl.snapshot(),
                },
            )
            return

        if path == "/api/stop":
            stopped = ctrl.stop_run()
            self._send_json(HTTPStatus.OK, {"stopping": stopped, "state": ctrl.snapshot()})
            return

        if path == "/api/ref/add":
            try:
                ctrl.add_ref(body.get("email", ""), body.get("code", ""))
            except (ValueError, OSError) as err:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(err))
                return
            self._send_json(HTTPStatus.OK, ctrl.snapshot())
            return

        if path == "/api/accounts/export":
            try:
                count, text = ctrl.export_accounts(body.get("emails"), body.get("format", "email"))
            except ValueError as err:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(err))
                return
            self._send_json(
                HTTPStatus.OK,
                {"count": count, "format": str(body.get("format") or "email").strip().lower(), "text": text},
            )
            return

        if path == "/api/accounts/import":
            try:
                res = ctrl.import_hotmail_accounts(body.get("text", ""), body.get("mode", "append"))
            except (ValueError, MailError, RuntimeError, OSError) as err:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(err))
                return
            self._send_json(HTTPStatus.OK, {**res, "state": ctrl.snapshot()})
            return

        if path == "/api/accounts/export-file":
            try:
                filename, content_type, data_bytes = ctrl.export_all_accounts_file(
                    fmt=str(body.get("format") or "txt"),
                    emails=body.get("emails"),
                    include_oauth=bool(body.get("include_oauth", True)),
                )
            except (ValueError, OSError) as err:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(err))
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data_bytes)))
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data_bytes)
            return

        if path == "/api/otp/read":
            try:
                res = ctrl.read_otp_auto(
                    body.get("input", ""),
                    limit=int(body.get("limit", 8)),
                    sender_filter=str(body.get("sender_filter") or ""),
                )
            except (ValueError, MailError) as err:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(err))
                return
            self._send_json(HTTPStatus.OK, res)
            return

        if path == "/api/accounts/status":
            try:
                updated = ctrl.set_accounts_status(body.get("emails"), body.get("status", ""))
            except (ValueError, RuntimeError) as err:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(err))
                return
            self._send_json(HTTPStatus.OK, {"updated": updated, "state": ctrl.snapshot()})
            return

        if path == "/api/accounts/note":
            try:
                color_arg = body.get("color") if "color" in body else None
                updated = ctrl.set_accounts_note(body.get("emails"), body.get("note", ""), color=color_arg)
            except (ValueError, RuntimeError) as err:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(err))
                return
            self._send_json(HTTPStatus.OK, {"updated": updated, "state": ctrl.snapshot()})
            return

        if path == "/api/accounts/open":
            try:
                count = ctrl.start_open_accounts(body)
            except (ValueError, RuntimeError) as err:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(err))
                return
            self._send_json(HTTPStatus.OK, {"started": count, "state": ctrl.snapshot()})
            return

        if path == "/api/accounts/check-video":
            try:
                res = ctrl.start_check_video_accounts(body)
            except (ValueError, RuntimeError) as err:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(err))
                return
            self._send_json(
                HTTPStatus.OK,
                {
                    "started": res["started"],
                    "skipped": res["skipped"],
                    "skipped_not_created": res.get("skipped_not_created", 0),
                    "skipped_can_video": res.get("skipped_can_video", 0),
                    "started_emails": res.get("started_emails", []),
                    "state": ctrl.snapshot(),
                },
            )
            return

        if path == "/api/instances/delete":
            inst = str(body.get("instance") or "").strip()
            try:
                ctrl.delete_instance(inst)
            except (ValueError, RuntimeError, OSError, *subprocess_error_tuple()) as err:
                ctrl._log("error", f"Lỗi xóa giả lập {inst}: {err}")
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(err))
                return
            self._send_json(HTTPStatus.OK, ctrl.snapshot())
            return

        if path == "/api/windows/arrange":
            try:
                scale = float(body.get("scale", 0.74))
                arranged = ctrl.arrange_windows(scale=scale)
            except (ValueError, TypeError, OSError, RuntimeError) as err:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(err))
                return
            self._send_json(
                HTTPStatus.OK,
                {"arranged": len(arranged), "windows": arranged, "state": ctrl.snapshot()},
            )
            return

        self._send_error_json(HTTPStatus.NOT_FOUND, "API không tồn tại.")


class MuseStudioServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, server_address, controller, web_dir=WEB_DIR, error_dir=ERROR_SHOT_DIR):
        self.controller = controller
        self.web_dir = Path(web_dir)
        self.error_dir = Path(error_dir)
        super().__init__(server_address, MuseUIRequestHandler)


def create_server(controller, host="127.0.0.1", port=DEFAULT_PORT, web_dir=WEB_DIR, error_dir=ERROR_SHOT_DIR):
    try:
        return MuseStudioServer((host, port), controller, web_dir=web_dir, error_dir=error_dir)
    except OSError:
        if port == 0:
            raise
        return MuseStudioServer((host, 0), controller, web_dir=web_dir, error_dir=error_dir)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=PROJECT / "tk.txt")
    parser.add_argument("--ref-file", type=Path, default=PROJECT / "ref.txt")
    parser.add_argument("--result-file", type=Path, default=PROJECT / "ket_qua.txt")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    controller = AutomationController(
        input_file=args.input,
        ref_file=args.ref_file,
        result_file=args.result_file,
    )
    server = create_server(controller, host="127.0.0.1", port=args.port, web_dir=WEB_DIR)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Muse Tool đang chạy tại: {url}", flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        controller.stop_run()
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
