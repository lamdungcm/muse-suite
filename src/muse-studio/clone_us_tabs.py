"""Standalone tool to clone 1-3 BlueStacks tabs and configure a US timezone."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import muse_tool  # noqa: E402

MIN_TABS = 1
MAX_TABS = 3
US_TIMEZONES = list(muse_tool.US_TIMEZONE_CITY_MAP.keys())
DEFAULT_TIMEZONE = muse_tool.DEFAULT_US_TIMEZONE


def validate_tab_count(raw) -> int:
    """Validate and return an integer tab count in [1, 3]."""
    if isinstance(raw, bool):
        raise ValueError("Số tab phải là số nguyên từ 1 đến 3.")
    if isinstance(raw, int):
        count = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if not text or not re_is_int(text):
            raise ValueError("Số tab phải là số nguyên từ 1 đến 3.")
        count = int(text)
    else:
        raise ValueError("Số tab phải là số nguyên từ 1 đến 3.")
    if not (MIN_TABS <= count <= MAX_TABS):
        raise ValueError("Số tab phải là số nguyên từ 1 đến 3.")
    return count


def re_is_int(text: str) -> bool:
    """Return True if `text` is a valid signed/unsigned integer literal."""
    if text.startswith(("+", "-")):
        return len(text) > 1 and text[1:].isdigit()
    return text.isdigit()


def resolve_us_timezone(tz: str | None) -> str:
    """Normalize a US timezone string or raise ValueError if invalid."""
    if tz is None or not str(tz).strip():
        return DEFAULT_TIMEZONE
    clean = str(tz).strip()
    if not muse_tool.is_us_timezone(clean):
        raise ValueError(f"Múi giờ US không hợp lệ: {clean}")
    return muse_tool.normalize_us_timezone(clean)


def _sleep_interruptible(seconds: float, stop_event: threading.Event | None) -> bool:
    """Sleep up to `seconds`; return True if interrupted by `stop_event`."""
    if seconds <= 0:
        return bool(stop_event is not None and stop_event.is_set())
    if stop_event is not None:
        return stop_event.wait(seconds)
    time.sleep(seconds)
    return False


def clone_and_set_us_timezone(
    count: int,
    *,
    timezone: str = DEFAULT_TIMEZONE,
    keep_open: bool = True,
    arrange_windows: bool = True,
    log_cb=None,
    stop_event: threading.Event | None = None,
    blue_factory=muse_tool.BlueStacks,
    android_factory=muse_tool.Android,
    popen_fn=subprocess.Popen,
    start_adb_fn=None,
    stagger_seconds: float = 1.5,
    tz_retries: int = 3,
    tz_retry_delay: float = 2.0,
) -> list[dict]:
    """Clone `count` BlueStacks tabs from Rvc64, boot them, and set a US timezone."""
    tab_count = validate_tab_count(count)
    target_tz = resolve_us_timezone(timezone)
    log_lock = threading.Lock()

    def emit_log(msg: str):
        if log_cb is not None:
            with log_lock:
                log_cb(msg)

    emit_log(f"Chuẩn bị clone {tab_count} tab mới và đặt múi giờ {target_tz}...")
    blue = blue_factory()

    existing_tabs = muse_tool.sorted_numbered_tabs(blue)
    next_tab = max((item[0] for item in existing_tabs), default=0) + 1
    emit_log(f"Số tab bắt đầu: {next_tab}")

    created = blue.create_batch(tab_count, start_tab_number=next_tab, log_cb=emit_log)
    if not created:
        return []

    if start_adb_fn is not None:
        start_adb_fn(blue)
    else:
        muse_tool.command(blue.adb, "-P", muse_tool.ADB_SERVER_PORT, "start-server", timeout=20)
    emit_log(f"Đã bật ADB server (port {muse_tool.ADB_SERVER_PORT}).")

    coordinator = (
        muse_tool.WindowArrangeCoordinator(expected_count=len(created), log_cb=emit_log)
        if arrange_windows
        else None
    )

    def setup_one(slot: int, inst: str, port: int, tab_num: int) -> dict:
        if slot > 0 and _sleep_interruptible(slot * stagger_seconds, stop_event):
            emit_log(f"[Tab {tab_num} | {inst}] Đã hủy trước khi khởi động.")
            return {
                "instance": inst,
                "tab": tab_num,
                "adb_port": port,
                "timezone": "",
                "status": "cancelled",
                "error": "Đã hủy theo yêu cầu người dùng.",
            }
        if stop_event is not None and stop_event.is_set():
            emit_log(f"[Tab {tab_num} | {inst}] Đã hủy trước khi khởi động.")
            return {
                "instance": inst,
                "tab": tab_num,
                "adb_port": port,
                "timezone": "",
                "status": "cancelled",
                "error": "Đã hủy theo yêu cầu người dùng.",
            }

        proc = None
        try:
            emit_log(f"[Tab {tab_num} | {inst}] Đang mở BlueStacks (ADB {port})...")
            proc = popen_fn([str(blue.player), "--instance", inst])
            pid = getattr(proc, "pid", None)
            if coordinator is not None and pid:
                threading.Thread(
                    target=coordinator.notify_window_ready,
                    args=(pid,),
                    daemon=True,
                ).start()

            android = android_factory(blue.adb, port)
            android.wait_boot()
            emit_log(f"[Tab {tab_num} | {inst}] Đã boot xong Android, đang đặt múi giờ {target_tz}...")

            actual_tz = ""
            attempts = max(1, int(tz_retries))
            last_err: Exception | None = None
            for attempt in range(1, attempts + 1):
                if stop_event is not None and stop_event.is_set():
                    return {
                        "instance": inst,
                        "tab": tab_num,
                        "adb_port": port,
                        "timezone": "",
                        "status": "cancelled",
                        "error": "Đã hủy theo yêu cầu người dùng.",
                    }
                try:
                    actual_tz = android.set_timezone(target_tz)
                    break
                except Exception as err:
                    last_err = err
                    if attempt >= attempts:
                        raise
                    emit_log(
                        f"[Tab {tab_num} | {inst}] Thử đặt múi giờ lần {attempt} chưa được ({err}), thử lại..."
                    )
                    if _sleep_interruptible(tz_retry_delay, stop_event):
                        return {
                            "instance": inst,
                            "tab": tab_num,
                            "adb_port": port,
                            "timezone": "",
                            "status": "cancelled",
                            "error": "Đã hủy theo yêu cầu người dùng.",
                        }
            if not actual_tz and last_err is not None:
                raise last_err

            emit_log(f"[Tab {tab_num} | {inst}] Đặt múi giờ thành công: {actual_tz}.")

            if not keep_open:
                emit_log(f"[Tab {tab_num} | {inst}] Đang tắt tab sau khi đặt múi giờ...")
                blue.shutdown_instance(inst, proc=proc, adb_port=port)

            return {
                "instance": inst,
                "tab": tab_num,
                "adb_port": port,
                "timezone": actual_tz,
                "status": "ok",
                "error": "",
            }
        except Exception as err:
            emit_log(f"[Tab {tab_num} | {inst}] LỖI: {err}")
            return {
                "instance": inst,
                "tab": tab_num,
                "adb_port": port,
                "timezone": "",
                "status": "error",
                "error": str(err),
            }

    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=len(created)) as pool:
        futures = [
            pool.submit(setup_one, slot, inst, port, tab_num)
            for slot, (inst, port, tab_num) in enumerate(created)
        ]
        for fut in as_completed(futures):
            results.append(fut.result())

    results.sort(key=lambda item: item["tab"])
    return results


def _format_tz_option(tz: str) -> str:
    city = muse_tool.US_TIMEZONE_CITY_MAP.get(tz, "")
    return f"{tz} — {city}" if city else tz


def _parse_tz_option(display: str) -> str:
    return display.split(" — ", 1)[0].strip()


class CloneUsTabsApp:
    """Minimal Tkinter GUI for cloning 1-3 BlueStacks tabs and setting US timezone."""

    def __init__(self, root):
        import tkinter as tk
        from tkinter import ttk, scrolledtext

        self.tk = tk
        self.root = root
        self.root.title("Clone Tab BlueStacks + Múi giờ US")
        self.root.geometry("560x440")
        self.root.minsize(500, 390)

        self._queue: queue.Queue = queue.Queue()
        self._stop_event: threading.Event | None = None
        self._running = False

        container = ttk.Frame(root, padding=14)
        container.pack(fill=tk.BOTH, expand=True)

        header = ttk.Label(
            container,
            text="Clone 1–3 Tab BlueStacks & Đặt Múi Giờ US",
            font=("Segoe UI", 12, "bold"),
        )
        header.pack(anchor=tk.W, pady=(0, 4))

        note = ttk.Label(
            container,
            text="Lưu ý: Đóng tất cả cửa sổ BlueStacks đang chạy trước khi bấm Clone.",
            foreground="#8a4b08",
        )
        note.pack(anchor=tk.W, pady=(0, 10))

        form = ttk.Frame(container)
        form.pack(fill=tk.X, pady=(0, 8))
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="Số tab cần clone (1–3):").grid(row=0, column=0, sticky=tk.W, pady=4, padx=(0, 10))
        self.count_var = tk.StringVar(value="1")
        self.count_spin = ttk.Spinbox(
            form,
            from_=MIN_TABS,
            to=MAX_TABS,
            textvariable=self.count_var,
            width=8,
        )
        self.count_spin.grid(row=0, column=1, sticky=tk.W, pady=4)

        ttk.Label(form, text="Múi giờ US:").grid(row=1, column=0, sticky=tk.W, pady=4, padx=(0, 10))
        tz_options = [_format_tz_option(tz) for tz in US_TIMEZONES]
        self.tz_var = tk.StringVar(value=_format_tz_option(DEFAULT_TIMEZONE))
        self.tz_combo = ttk.Combobox(
            form,
            textvariable=self.tz_var,
            values=tz_options,
            state="readonly",
            width=36,
        )
        self.tz_combo.grid(row=1, column=1, sticky=tk.W, pady=4)

        opts = ttk.Frame(container)
        opts.pack(fill=tk.X, pady=(2, 8))
        self.keep_open_var = tk.BooleanVar(value=True)
        self.keep_open_chk = ttk.Checkbutton(
            opts,
            text="Giữ cửa sổ BlueStacks mở sau khi đặt múi giờ",
            variable=self.keep_open_var,
        )
        self.keep_open_chk.pack(anchor=tk.W, pady=2)

        self.arrange_var = tk.BooleanVar(value=True)
        self.arrange_chk = ttk.Checkbutton(
            opts,
            text="Tự sắp xếp & thu nhỏ cửa sổ",
            variable=self.arrange_var,
        )
        self.arrange_chk.pack(anchor=tk.W, pady=2)

        btns = ttk.Frame(container)
        btns.pack(fill=tk.X, pady=(2, 8))

        self.start_btn = ttk.Button(
            btns,
            text="Bắt đầu Clone & Đặt múi giờ US",
            command=self.on_start,
        )
        self.start_btn.pack(side=tk.LEFT)

        self.stop_btn = ttk.Button(
            btns,
            text="Dừng",
            command=self.on_stop,
            state=tk.DISABLED,
        )
        self.stop_btn.pack(side=tk.LEFT, padx=(8, 0))

        self.status_var = tk.StringVar(value="Sẵn sàng.")
        ttk.Label(container, textvariable=self.status_var, font=("Segoe UI", 9, "bold")).pack(
            anchor=tk.W, pady=(0, 4)
        )

        self.log_box = scrolledtext.ScrolledText(
            container,
            height=12,
            state=tk.DISABLED,
            wrap=tk.WORD,
            font=("Consolas", 9),
        )
        self.log_box.pack(fill=tk.BOTH, expand=True)

        self.root.after(100, self._poll_queue)

    def _append_log(self, text: str):
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_box.configure(state=self.tk.NORMAL)
        self.log_box.insert(self.tk.END, f"[{stamp}] {text}\n")
        self.log_box.see(self.tk.END)
        self.log_box.configure(state=self.tk.DISABLED)

    def _set_running_state(self, running: bool):
        self._running = running
        self.start_btn.configure(state=self.tk.DISABLED if running else self.tk.NORMAL)
        self.stop_btn.configure(state=self.tk.NORMAL if running else self.tk.DISABLED)
        self.count_spin.configure(state=self.tk.DISABLED if running else self.tk.NORMAL)
        self.tz_combo.configure(state=self.tk.DISABLED if running else "readonly")
        self.keep_open_chk.configure(state=self.tk.DISABLED if running else self.tk.NORMAL)
        self.arrange_chk.configure(state=self.tk.DISABLED if running else self.tk.NORMAL)

    def on_start(self):
        from tkinter import messagebox

        if self._running:
            return
        try:
            count = validate_tab_count(self.count_var.get())
            tz = resolve_us_timezone(_parse_tz_option(self.tz_var.get()))
        except ValueError as err:
            messagebox.showerror("Giá trị không hợp lệ", str(err), parent=self.root)
            return

        keep_open = bool(self.keep_open_var.get())
        arrange = bool(self.arrange_var.get())
        self._stop_event = threading.Event()
        self._set_running_state(True)
        self.status_var.set(f"Đang clone {count} tab ({tz})...")
        self._append_log(f"Bắt đầu: {count} tab | Múi giờ: {tz} | Giữ mở: {keep_open}")

        def worker():
            try:
                results = clone_and_set_us_timezone(
                    count,
                    timezone=tz,
                    keep_open=keep_open,
                    arrange_windows=arrange,
                    log_cb=lambda msg: self._queue.put(("log", msg)),
                    stop_event=self._stop_event,
                )
                self._queue.put(("done", results))
            except Exception as err:
                self._queue.put(("fatal", str(err)))

        threading.Thread(target=worker, daemon=True).start()

    def on_stop(self):
        if self._stop_event is not None:
            self._stop_event.set()
            self.status_var.set("Đang yêu cầu dừng...")
            self._append_log("Đã gửi yêu cầu dừng các tab chưa hoàn tất.")

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "log":
                    self._append_log(payload)
                elif kind == "done":
                    results = payload or []
                    ok_count = sum(1 for item in results if item["status"] == "ok")
                    err_count = sum(1 for item in results if item["status"] == "error")
                    summary = f"Hoàn tất: {ok_count}/{len(results)} tab thành công"
                    if err_count:
                        summary += f", {err_count} tab lỗi"
                    self.status_var.set(summary)
                    self._append_log(summary)
                    self._set_running_state(False)
                elif kind == "fatal":
                    self.status_var.set(f"Lỗi: {payload}")
                    self._append_log(f"LỖI: {payload}")
                    self._set_running_state(False)
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Tool nhỏ clone 1–3 tab BlueStacks và tự đặt múi giờ US."
    )
    parser.add_argument(
        "-n",
        "--count",
        type=int,
        help="Số tab cần clone (1 đến 3). Nếu bỏ trống sẽ mở giao diện GUI.",
    )
    parser.add_argument(
        "-t",
        "--timezone",
        default=DEFAULT_TIMEZONE,
        help=f"Múi giờ US cần đặt (mặc định: {DEFAULT_TIMEZONE}).",
    )
    parser.add_argument(
        "--close-after",
        action="store_true",
        help="Tắt các tab sau khi đặt múi giờ xong.",
    )
    parser.add_argument(
        "--no-arrange",
        action="store_true",
        help="Không tự động sắp xếp & thu nhỏ cửa sổ BlueStacks.",
    )
    parser.add_argument(
        "--gui",
        action="store_true",
        help="Mở giao diện đồ họa Tkinter.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.count is not None and not args.gui:
        try:
            count = validate_tab_count(args.count)
            tz = resolve_us_timezone(args.timezone)
        except ValueError as err:
            print(f"Lỗi tham số: {err}", file=sys.stderr)
            return 2

        def cli_log(msg: str):
            stamp = datetime.now().strftime("%H:%M:%S")
            print(f"[{stamp}] {msg}", flush=True)

        try:
            results = clone_and_set_us_timezone(
                count,
                timezone=tz,
                keep_open=not args.close_after,
                arrange_windows=not args.no_arrange,
                log_cb=cli_log,
            )
        except Exception as err:
            print(f"Lỗi: {err}", file=sys.stderr)
            return 1

        ok_all = bool(results) and all(item["status"] == "ok" for item in results)
        for item in results:
            cli_log(
                f"Kết quả Tab {item['tab']} ({item['instance']}, ADB {item['adb_port']}): "
                f"{item['status']} | tz={item['timezone'] or '-'} | err={item['error'] or '-'}"
            )
        return 0 if ok_all else 1

    import tkinter as tk

    root = tk.Tk()
    CloneUsTabsApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
