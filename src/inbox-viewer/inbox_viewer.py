"""Local 3-pane web Outlook inbox viewer for accounts listed in tk.txt."""

import argparse
import imaplib
import json
import os
import re
import sys
import threading
import time
import webbrowser
from email.utils import parseaddr, parsedate_to_datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from read_mail import (
    ImapMailboxUnavailable,
    MailError,
    access_token,
    fetch_imap_message,
    latest_imap_uids,
    message_body,
    open_imap_inbox,
    read_accounts,
    safe_text,
)


def _find_suite_root():
    env_root = os.environ.get("MUSE_SUITE_ROOT", "").strip()
    if env_root:
        return Path(env_root).resolve()
    if getattr(sys, "frozen", False):
        cur = Path(sys.executable).resolve().parent
        for candidate in (cur, *cur.parents):
            if (candidate / "suite_config.json").is_file() or (candidate / "tk.txt").is_file():
                return candidate
        return cur
    return Path(__file__).resolve().parent


SUITE_ROOT = _find_suite_root()
ACCOUNT_FILE = SUITE_ROOT / "tk.txt"
WEB_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "web"
DEFAULT_PORT = 8765
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
}


def mailbox_version(mailbox):
    """Return the IMAP UIDVALIDITY value decoded as a string."""
    _, values = mailbox.response("UIDVALIDITY")
    if not values or not values[-1]:
        raise MailError("Outlook không trả định danh Inbox. Anh thử tải lại danh sách.")
    raw = values[-1]
    return raw.decode("ascii", errors="replace") if isinstance(raw, bytes) else str(raw)


def _parse_sender(raw_from):
    """Extract display name and email address from a From header."""
    cleaned = safe_text(raw_from)
    name, addr = parseaddr(cleaned)
    name = safe_text(name)
    addr = safe_text(addr)
    return name, addr, cleaned


def _parse_date_iso(raw_date):
    """Convert an RFC 2822 Date header to ISO 8601 string, or empty string on failure."""
    text = safe_text(raw_date)
    if not text:
        return ""
    try:
        dt = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        return ""
    if dt is None:
        return ""
    try:
        return dt.isoformat()
    except (TypeError, ValueError):
        return ""


def _extract_html_part(message):
    """Return raw HTML content from the email message if an HTML part exists."""
    part = message.get_body(preferencelist=("html",))
    if part is None or part.get_content_subtype() != "html":
        return ""
    try:
        content = part.get_content()
    except LookupError:
        content = (part.get_payload(decode=True) or b"").decode("utf-8", errors="replace")
    return content if isinstance(content, str) else str(content or "")


_OTP_KEYWORD_BEFORE_RE = re.compile(
    r"(?:code|otp|pin|passcode|verification|verify|security\s*code|confirmation\s*code|"
    r"login\s*code|reset\s*code|one-time|mã\s*xác\s*minh|mã\s*xác\s*nhận|"
    r"mã\s*bảo\s*mật|mã\s*otp|mã\s*số|mã\s*đăng\s*nhập|mã\s*khôi\s*phục)"
    r"[^0-9\n]{0,28}?([0-9]{4,8})\b",
    re.IGNORECASE,
)
_OTP_CODE_BEFORE_RE = re.compile(
    r"\b([0-9]{4,8})\s+(?:is\s+your|là\s+mã|verification|confirmation|security|otp|passcode|reset)\b",
    re.IGNORECASE,
)
_OTP_STANDALONE_LINE_RE = re.compile(r"^\s*([0-9]{4,8})\s*$", re.MULTILINE)
_OTP_SUBJECT_NUM_RE = re.compile(r"\b([0-9]{4,8})\b")


def _is_likely_year(code):
    return len(code) == 4 and (code.startswith("19") or code.startswith("20"))


def extract_otps(subject, text):
    """Extract deduplicated 4-8 digit OTP/verification codes ordered by confidence."""
    subject_str = subject or ""
    text_str = text or ""
    combined = f"{subject_str}\n{text_str}"
    if not combined.strip():
        return []

    found = []
    seen = set()

    def add_code(code):
        if code and code not in seen:
            seen.add(code)
            found.append(code)

    for pattern in (_OTP_KEYWORD_BEFORE_RE, _OTP_CODE_BEFORE_RE):
        for match in pattern.finditer(combined):
            add_code(match.group(1))

    for match in _OTP_STANDALONE_LINE_RE.finditer(text_str):
        code = match.group(1)
        if not _is_likely_year(code):
            add_code(code)

    for match in _OTP_SUBJECT_NUM_RE.finditer(subject_str):
        code = match.group(1)
        if not _is_likely_year(code):
            add_code(code)

    return found


def _make_snippet(text, max_len=160):
    """Collapse whitespace into a concise preview snippet."""
    collapsed = re.sub(r"\s+", " ", (text or "")).strip()
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 1].rstrip() + "…"


def _parse_message_dict(uid_str, message, is_unread=None):
    """Normalize a parsed EmailMessage into a JSON-serializable payload."""
    subject = safe_text(message.get("Subject")) or "(Không có tiêu đề)"
    sender_name, sender_email, sender = _parse_sender(message.get("From"))
    date_text = safe_text(message.get("Date"))
    to_text = safe_text(message.get("To"))
    plain_text = safe_text(message_body(message), multiline=True) or "Thư này không có nội dung văn bản."
    html_body = _extract_html_part(message)
    payload = {
        "uid": uid_str,
        "subject": subject,
        "sender": sender,
        "sender_name": sender_name or sender_email or sender,
        "sender_email": sender_email,
        "to": to_text,
        "date": date_text,
        "date_iso": _parse_date_iso(date_text),
        "text": plain_text,
        "html": html_body,
    }
    if is_unread is not None:
        otps = extract_otps(subject, plain_text)
        payload["is_unread"] = bool(is_unread)
        payload["otps"] = otps
        payload["otp"] = otps[0] if otps else None
        payload["snippet"] = _make_snippet(plain_text)
    return payload


class ImapInbox:
    """Persistent single-account IMAP XOAUTH2 session wrapper."""

    def __init__(self):
        self.account = self.connection = self.mailbox = self.version = None

    def close(self):
        if self.connection is not None:
            self.connection.__exit__(None, None, None)
        self.account = self.connection = self.mailbox = self.version = None

    def connect(self, account):
        if self.account == account:
            return
        self.close()
        _, address, refresh, client_id = account
        connection = open_imap_inbox(address, access_token(refresh, client_id, "imap"))
        self.mailbox = connection.__enter__()
        self.connection = connection
        try:
            self.version = mailbox_version(self.mailbox)
        except MailError:
            self.close()
            raise
        self.account = account

    def perform(self, account, operation, *args):
        for attempt in range(2):
            try:
                self.connect(account)
                return operation(*args)
            except ImapMailboxUnavailable:
                if attempt:
                    raise
                time.sleep(1)
            except (OSError, imaplib.IMAP4.abort):
                self.close()
                if attempt:
                    raise MailError("Outlook ngắt kết nối IMAP trong lúc đọc thư.") from None
            except imaplib.IMAP4.error:
                self.close()
                raise MailError("Outlook không xử lý được lệnh đọc IMAP.") from None

    def list_messages(self, limit):
        rows = []
        for uid in latest_imap_uids(self.mailbox, limit):
            message = fetch_imap_message(self.mailbox, uid, include_body=False)
            if message is None:
                continue
            subject = safe_text(message.get("Subject"))
            sender_name, sender_email, sender = _parse_sender(message.get("From"))
            date_text = safe_text(message.get("Date"))
            rows.append({
                "uid": uid.decode("ascii"),
                "subject": subject or "(Không có tiêu đề)",
                "sender": sender,
                "sender_name": sender_name or sender_email or sender,
                "sender_email": sender_email,
                "date": date_text,
                "date_iso": _parse_date_iso(date_text),
            })
        return self.version, rows

    def read_message(self, version, uid):
        if str(self.version) != str(version):
            raise MailError("Inbox đã thay đổi. Anh tải lại danh sách trước khi mở thư.")
        message = fetch_imap_message(self.mailbox, uid.encode("ascii"), include_body=True)
        if message is None:
            raise MailError("Thư này không còn trong Inbox. Anh thử tải lại danh sách.")
        return _parse_message_dict(uid, message)

    def _search_uids(self, *criteria):
        status, data = self.mailbox.uid("SEARCH", None, *criteria)
        if status != "OK":
            raise MailError("IMAP không tìm được danh sách thư.")
        return (data[0] or b"").split()

    def scan_messages(self, sender="", unread_only=True, limit=10):
        """Scan inbox for messages matching unread status and optional sender filter."""
        sender_clean = (sender or "").strip()
        sender_lower = sender_clean.casefold()
        base_flag = "UNSEEN" if unread_only else "ALL"

        matched_uids = None
        if sender_clean:
            is_safe_ascii = all(32 <= ord(ch) < 127 for ch in sender_clean) and '"' not in sender_clean and "\\" not in sender_clean
            if is_safe_ascii:
                try:
                    matched_uids = self._search_uids(base_flag, "FROM", f'"{sender_clean}"')
                except (MailError, imaplib.IMAP4.error):
                    matched_uids = None

        if matched_uids is None:
            all_base_uids = self._search_uids(base_flag)
            if not sender_clean:
                matched_uids = all_base_uids
            else:
                probe_limit = max(limit * 5, 50)
                candidate_uids = list(reversed(all_base_uids[-probe_limit:]))
                filtered_desc = []
                for uid in candidate_uids:
                    header_msg = fetch_imap_message(self.mailbox, uid, include_body=False)
                    if header_msg is None:
                        continue
                    raw_from = safe_text(header_msg.get("From"))
                    if sender_lower in raw_from.casefold():
                        filtered_desc.append(uid)
                        if len(filtered_desc) >= limit:
                            break
                matched_uids = list(reversed(filtered_desc))

        target_uids = list(reversed(matched_uids[-limit:]))

        unseen_set = None
        if not unread_only and target_uids:
            try:
                unseen_set = set(self._search_uids("UNSEEN"))
            except (MailError, imaplib.IMAP4.error):
                unseen_set = None

        rows = []
        for uid in target_uids:
            message = fetch_imap_message(self.mailbox, uid, include_body=True)
            if message is None:
                continue
            raw_from = safe_text(message.get("From"))
            if sender_clean and sender_lower not in raw_from.casefold():
                continue
            is_unread = True if unread_only else (uid in unseen_set if unseen_set is not None else False)
            rows.append(_parse_message_dict(uid.decode("ascii"), message, is_unread=is_unread))
        return self.version, rows


class MailService:
    """Thread-safe coordinator for account loading and IMAP inbox operations."""

    def __init__(self, account_file=ACCOUNT_FILE, inbox_factory=ImapInbox):
        self.account_file = Path(account_file)
        self._lock = threading.Lock()
        self._inbox_factory = inbox_factory
        self.inbox = inbox_factory()
        self.accounts = []
        self._load_error = None
        self.reload_accounts(close_connection=False)

    def reload_accounts(self, close_connection=True):
        with self._lock:
            if close_connection:
                self.inbox.close()
            try:
                self.accounts = read_accounts(self.account_file)
                self._load_error = None
            except MailError as error:
                self.accounts = []
                self._load_error = str(error)
                raise
            return self._public_accounts()

    def get_accounts(self):
        with self._lock:
            if self._load_error and not self.accounts:
                raise MailError(self._load_error)
            return self._public_accounts()

    def _public_accounts(self):
        return [
            {"index": index, "line": line, "address": address}
            for index, (line, address, _, _) in enumerate(self.accounts)
        ]

    def _account_at(self, index):
        if index < 0 or index >= len(self.accounts):
            raise MailError("Tài khoản không tồn tại trong danh sách đã nạp.")
        return self.accounts[index]

    def list_messages(self, index, limit):
        with self._lock:
            account = self._account_at(index)
            try:
                version, rows = self.inbox.perform(account, self.inbox.list_messages, limit)
            except MailError as error:
                raise MailError(f"Dòng {account[0]} trong tk.txt. {error}") from None
            except (ValueError, OSError):
                raise MailError(f"Dòng {account[0]} trong tk.txt. Không đọc được dữ liệu Outlook.") from None
            return {"version": version, "messages": rows}

    def read_message(self, index, version, uid):
        with self._lock:
            account = self._account_at(index)
            try:
                return self.inbox.perform(account, self.inbox.read_message, version, uid)
            except MailError as error:
                raise MailError(f"Dòng {account[0]} trong tk.txt. {error}") from None
            except (ValueError, OSError):
                raise MailError(f"Dòng {account[0]} trong tk.txt. Không đọc được dữ liệu Outlook.") from None

    def scan_account(self, index, sender="", unread_only=True, limit=10):
        with self._lock:
            account = self._account_at(index)
        scanner = self._inbox_factory()
        try:
            version, rows = scanner.perform(account, scanner.scan_messages, sender, unread_only, limit)
        except MailError as error:
            raise MailError(f"Dòng {account[0]} trong tk.txt. {error}") from None
        except (ValueError, OSError):
            raise MailError(f"Dòng {account[0]} trong tk.txt. Không đọc được dữ liệu Outlook.") from None
        finally:
            scanner.close()

        latest_otp = next((msg["otp"] for msg in rows if msg.get("otp")), None)
        return {
            "account": {"index": index, "line": account[0], "address": account[1]},
            "version": version,
            "sender_filter": sender,
            "unread_only": unread_only,
            "total_matched": len(rows),
            "latest_otp": latest_otp,
            "messages": rows,
        }

    def close(self):
        with self._lock:
            self.inbox.close()


class InboxRequestHandler(BaseHTTPRequestHandler):
    """HTTP handler serving the 3-pane static frontend and JSON mail API."""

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

    def _send_bytes(self, status, body, content_type, cache_control="no-cache"):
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

    def _serve_static(self, path):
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
        if not self._validate_host():
            self._send_error_json(HTTPStatus.FORBIDDEN, "Host không hợp lệ.")
            return

        parsed = urlsplit(self.path)
        path = parsed.path

        if not path.startswith("/api/"):
            self._serve_static(path)
            return

        service = self.server.mail_service
        if path == "/api/accounts":
            try:
                accounts = service.get_accounts()
            except MailError as error:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
                return
            self._send_json(HTTPStatus.OK, {"accounts": accounts})
            return

        parts = [unquote(segment) for segment in path.strip("/").split("/")]
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "accounts" and parts[3] == "scan":
            try:
                index = int(parts[2])
            except ValueError:
                self._send_error_json(HTTPStatus.BAD_REQUEST, "Chỉ số tài khoản không hợp lệ.")
                return
            query = parse_qs(parsed.query)
            sender = (query.get("sender") or [""])[0].strip()
            unread_raw = (query.get("unread_only") or ["1"])[0].strip().lower()
            unread_only = unread_raw not in {"0", "false", "no"}
            try:
                limit = int((query.get("limit") or ["10"])[0])
            except ValueError:
                limit = 10
            limit = max(1, min(50, limit))
            try:
                result = service.scan_account(index, sender=sender, unread_only=unread_only, limit=limit)
            except MailError as error:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
                return
            self._send_json(HTTPStatus.OK, result)
            return

        if len(parts) == 4 and parts[0] == "api" and parts[1] == "accounts" and parts[3] == "messages":
            try:
                index = int(parts[2])
            except ValueError:
                self._send_error_json(HTTPStatus.BAD_REQUEST, "Chỉ số tài khoản không hợp lệ.")
                return
            query = parse_qs(parsed.query)
            try:
                limit = int((query.get("limit") or ["10"])[0])
            except ValueError:
                limit = 10
            limit = max(1, min(50, limit))
            try:
                result = service.list_messages(index, limit)
            except MailError as error:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
                return
            self._send_json(HTTPStatus.OK, result)
            return

        if len(parts) == 5 and parts[0] == "api" and parts[1] == "accounts" and parts[3] == "messages":
            try:
                index = int(parts[2])
            except ValueError:
                self._send_error_json(HTTPStatus.BAD_REQUEST, "Chỉ số tài khoản không hợp lệ.")
                return
            uid = parts[4]
            if not uid or not uid.isascii() or not uid.isdigit():
                self._send_error_json(HTTPStatus.BAD_REQUEST, "UID thư không hợp lệ.")
                return
            query = parse_qs(parsed.query)
            version = (query.get("version") or [""])[0]
            try:
                detail = service.read_message(index, version, uid)
            except MailError as error:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
                return
            self._send_json(HTTPStatus.OK, detail)
            return

        self._send_error_json(HTTPStatus.NOT_FOUND, "API không tồn tại.")

    def do_POST(self):
        if not self._validate_host() or not self._validate_origin():
            self._send_error_json(HTTPStatus.FORBIDDEN, "Yêu cầu không hợp lệ.")
            return

        parsed = urlsplit(self.path)
        if parsed.path == "/api/accounts/reload":
            try:
                accounts = self.server.mail_service.reload_accounts()
            except MailError as error:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
                return
            self._send_json(HTTPStatus.OK, {"accounts": accounts})
            return

        self._send_error_json(HTTPStatus.NOT_FOUND, "API không tồn tại.")


class InboxWebServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, server_address, mail_service, web_dir=WEB_DIR):
        self.mail_service = mail_service
        self.web_dir = Path(web_dir)
        super().__init__(server_address, InboxRequestHandler)


def create_server(mail_service, host="127.0.0.1", port=DEFAULT_PORT, web_dir=WEB_DIR):
    """Create the local ThreadingHTTPServer, falling back to an ephemeral port if busy."""
    try:
        return InboxWebServer((host, port), mail_service, web_dir=web_dir)
    except OSError:
        if port == 0:
            raise
        return InboxWebServer((host, 0), mail_service, web_dir=web_dir)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=ACCOUNT_FILE, help="Đường dẫn file tk.txt")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Cổng HTTP nội bộ")
    parser.add_argument("--no-browser", action="store_true", help="Không tự mở trình duyệt")
    args = parser.parse_args()

    service = MailService(account_file=args.file)
    server = create_server(service, host="127.0.0.1", port=args.port, web_dir=WEB_DIR)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Outlook Inbox Studio đang chạy tại: {url}", flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        service.close()


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
