"""Read Hotmail/Outlook IMAP/Graph and mail.tm messages and extract OTP codes."""

from __future__ import annotations

import imaplib
import json
import random
import re
import secrets
import ssl
import string
import threading
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID


TOKEN_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/token"
IMAP_SCOPE = "offline_access https://outlook.office.com/IMAP.AccessAsUser.All"
GRAPH_MESSAGES_URL = "https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages"
GRAPH_SCOPE = "offline_access https://graph.microsoft.com/Mail.Read"
MAILTM_API_BASE = "https://api.mail.tm"
EMAIL_RE = re.compile(r"[^@\s\x00-\x1f\"'<>|,;]+@[^@\s\x00-\x1f\"'<>|,;]+\.[^@\s\x00-\x1f\"'<>|,;]+")
_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_INVISIBLE_RE = re.compile(r"[\ufeff\u200b\u200c\u200d\u2060]")

MICROSOFT_MAIL_DOMAINS = {
    "outlook.com",
    "hotmail.com",
    "live.com",
    "msn.com",
    "outlook.vn",
    "hotmail.co.uk",
    "hotmail.fr",
    "live.co.uk",
    "windowslive.com",
}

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

_MAILTM_LOCK = threading.Lock()
_MAILTM_DOMAIN_CACHE: tuple[list[str], float] = ([], 0.0)
_MAILTM_TOKEN_CACHE: dict[str, tuple[str, float]] = {}
_MAILTM_NAME_PREFIXES = (
    "alex", "andy", "anna", "ben", "chris", "dan", "david", "emma", "eric", "evan",
    "grace", "hannah", "jack", "james", "jason", "jenny", "john", "kate", "kevin",
    "laura", "leo", "liam", "lily", "lucas", "luna", "mark", "mason", "mia", "mike",
    "nathan", "nina", "noah", "oliver", "paul", "rachel", "ryan", "sam", "sarah",
    "sophia", "tom", "tyler", "zoe",
)


@dataclass(frozen=True)
class Account:
    line: int
    address: str
    mail_password: str
    refresh_token: str = ""
    client_id: str = ""
    provider: str = "hotmail"
    mailtm_token: str = ""


class MailError(Exception):
    pass


class ImapMailboxUnavailable(MailError):
    pass


class _MailTmHttpError(MailError):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _MailHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = None

    def handle_starttag(self, tag, attrs):
        if tag in {"head", "style", "script"}:
            self.hidden = tag
        elif not self.hidden and tag in {"br", "p", "div", "li", "tr"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == self.hidden:
            self.hidden = None

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _is_valid_uuid(value: str) -> bool:
    try:
        UUID(str(value or "").strip())
        return True
    except ValueError:
        return False


def _is_jwt(value: str) -> bool:
    val = (value or "").strip()
    return val.startswith("eyJ") and val.count(".") == 2 and len(val) > 30


def _is_ms_refresh_token(value: str) -> bool:
    val = (value or "").strip()
    return val.startswith(("M.", "0.A", "1.A")) and len(val) >= 24


def _html_to_text(html_str: str) -> str:
    if not html_str:
        return ""
    parser = _MailHTML()
    parser.feed(html_str)
    parser.close()
    return "".join(parser.parts)


def parse_hotmail_lines(raw_text: str) -> list[tuple[str, str, str, str]]:
    """Parse Hotmail/Outlook lines (email|mk|refresh_token|client_id or swapped OAuth cols)."""
    lines = str(raw_text or "").splitlines()
    parsed: list[tuple[str, str, str, str]] = []
    seen: set[str] = set()
    for number, raw in enumerate(lines, 1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        fields = [field.strip() for field in stripped.split("|")]
        if len(fields) != 4:
            raise MailError(
                f"Dòng {number} cần đúng 4 cột phân cách bằng | (email|mk|refresh_token|client_id)."
            )
        address, mail_password, col3, col4 = fields
        if len(address) > 254 or not EMAIL_RE.fullmatch(address):
            raise MailError(f"Email không hợp lệ ở dòng {number}: {address}")
        key = address.casefold()
        if key in seen:
            raise MailError(f"Email trùng lặp ở dòng {number}: {address}.")

        if _is_valid_uuid(col4) and col3 and not _is_valid_uuid(col3):
            refresh_token, client_id = col3, str(UUID(col4))
        elif _is_valid_uuid(col3) and col4 and not _is_valid_uuid(col4):
            refresh_token, client_id = col4, str(UUID(col3))
        elif not col3 or not col4:
            raise MailError(f"Thiếu OAuth2 (refresh_token / client_id) ở dòng {number}.")
        else:
            raise MailError(f"Client ID OAuth2 không hợp lệ ở dòng {number}.")

        seen.add(key)
        parsed.append((address, mail_password, refresh_token, client_id))

    if not parsed:
        raise MailError("Không có dòng tài khoản Hotmail/Outlook nào hợp lệ.")
    return parsed


def read_accounts(path, *, allow_empty: bool = False):
    """Parse 4-column email|mail_password|refresh_token|client_id lines from tk.txt."""
    if allow_empty and not path.exists():
        return 0, []
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError) as error:
        if allow_empty and isinstance(error, FileNotFoundError):
            return 0, []
        raise MailError(f"Không đọc được file tài khoản UTF-8: {error}") from None

    accounts = []
    seen = set()
    for number, raw in enumerate(lines, 1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        fields = [field.strip() for field in stripped.split("|")]
        if len(fields) != 4:
            raise MailError(f"Dòng {number} trong {path.name} cần đúng 4 cột phân cách bằng |.")
        address, mail_password, col3, col4 = fields
        if len(address) > 254 or not EMAIL_RE.fullmatch(address):
            raise MailError(f"Email không hợp lệ ở dòng {number}.")
        if address.casefold() in seen:
            raise MailError(f"Email trùng lặp ở dòng {number}: {address}.")

        if _is_valid_uuid(col4) and col3 and not _is_valid_uuid(col3):
            refresh_token, client_id = col3, str(UUID(col4))
        elif _is_valid_uuid(col3) and col4 and not _is_valid_uuid(col4):
            refresh_token, client_id = col4, str(UUID(col3))
        elif not col3:
            raise MailError(f"Thiếu refresh token ở dòng {number}.")
        else:
            raise MailError(f"Client ID không hợp lệ ở dòng {number}.")

        seen.add(address.casefold())
        accounts.append(Account(number, address, mail_password, refresh_token, client_id, provider="hotmail"))

    if not accounts:
        if allow_empty:
            return len(lines), []
        raise MailError(f"File {path.name} không có tài khoản nào.")
    return len(lines), accounts


def _request_oauth(fields):
    body = urlencode(fields).encode("ascii")
    request = Request(TOKEN_URL, data=body)
    try:
        with build_opener(_NoRedirect()).open(request, timeout=15) as response:
            result = json.load(response)
    except HTTPError as error:
        oauth_error = ""
        oauth_codes = []
        with error:
            try:
                payload = json.loads(error.read(16384))
                if isinstance(payload, dict):
                    oauth_error = payload.get("error") or ""
                    codes = payload.get("error_codes")
                    if isinstance(codes, list):
                        oauth_codes = [f"AADSTS{code}" for code in codes if type(code) is int]
            except (ValueError, OSError):
                pass
        suffix = f" ({', '.join(oauth_codes)})" if oauth_codes else ""
        raise MailError(f"OAuth Microsoft trả về HTTP {error.code}{suffix} ({oauth_error}).") from None
    except (URLError, OSError):
        raise MailError("Không kết nối được tới OAuth Microsoft.") from None
    except ValueError:
        raise MailError("OAuth Microsoft trả về dữ liệu không hợp lệ.") from None

    token = result.get("access_token") if isinstance(result, dict) else None
    if not isinstance(token, str) or not re.fullmatch(r"[\x21-\x7e]+", token):
        raise MailError("Microsoft không trả về access token hợp lệ.")
    return token


def access_token(refresh_token, client_id, *, scope: str = IMAP_SCOPE):
    return _request_oauth({
        "grant_type": "refresh_token",
        "client_id": client_id,
        "refresh_token": refresh_token,
        "scope": scope,
    })


@contextmanager
def open_imap_inbox(address, token):
    auth = f"user={address}\x01auth=Bearer {token}\x01\x01".encode("utf-8")
    mailbox = None
    selected = False
    try:
        mailbox = imaplib.IMAP4_SSL(
            "outlook.office365.com", 993, ssl_context=ssl.create_default_context(), timeout=15
        )
        try:
            mailbox.authenticate("XOAUTH2", lambda challenge: auth if not challenge else b"")
        except imaplib.IMAP4.abort:
            raise
        except imaplib.IMAP4.error as error:
            if "user is authenticated but not connected" in str(error).casefold():
                raise ImapMailboxUnavailable(
                    "Outlook báo đã xác thực, nhưng máy chủ chưa mở được hộp thư IMAP."
                ) from None
            raise MailError("Outlook từ chối đăng nhập IMAP.") from None
        if mailbox.select("INBOX", readonly=True)[0] != "OK":
            raise MailError("Outlook không mở được Inbox.")
        selected = True
        yield mailbox
    except (OSError, imaplib.IMAP4.error) as error:
        if isinstance(error, MailError):
            raise
        raise MailError("Kết nối IMAP Outlook bị lỗi hoặc hết thời gian chờ.") from None
    finally:
        if mailbox is not None:
            try:
                if selected:
                    mailbox.logout()
                else:
                    mailbox.shutdown()
            except (OSError, imaplib.IMAP4.error):
                with suppress(OSError, imaplib.IMAP4.error):
                    mailbox.shutdown()


def safe_text(value, multiline=False):
    value = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    if multiline:
        return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", value).strip()
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", value).strip()


def message_body(message):
    part = message.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        body = part.get_content()
    except LookupError:
        body = (part.get_payload(decode=True) or b"").decode("utf-8", errors="replace")
    if part.get_content_subtype() == "html":
        return _html_to_text(body)
    return body


def _is_likely_year(code):
    return len(code) == 4 and (code.startswith("19") or code.startswith("20"))


def extract_otps(subject, text):
    """Extract deduplicated 4-8 digit OTP codes ordered by confidence."""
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


def _list_all_uids(mailbox):
    status, data = mailbox.uid("SEARCH", None, "ALL")
    if status != "OK":
        raise MailError("IMAP không lấy được danh sách thư.")
    return (data[0] or b"").split()


def _fetch_message(mailbox, uid):
    status, parts = mailbox.uid("FETCH", uid, "(BODY.PEEK[])")
    if status != "OK":
        raise MailError("IMAP không đọc được nội dung thư.")
    for part in parts:
        if isinstance(part, tuple):
            return BytesParser(policy=policy.default).parsebytes(part[1])
    return None


# ---------------- mail.tm API ----------------


def _mailtm_request(
    method: str,
    path: str,
    *,
    payload: dict | None = None,
    token: str | None = None,
    timeout: int = 15,
):
    url = f"{MAILTM_API_BASE}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Accept": "application/json",
        "User-Agent": "MuseTool/1.0",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"

    for attempt in range(3):
        req = Request(url, data=data, headers=headers, method=method.upper())
        try:
            with build_opener(_NoRedirect()).open(req, timeout=timeout) as resp:
                raw = resp.read()
                if not raw:
                    return {}
                return json.loads(raw.decode("utf-8", errors="replace"))
        except HTTPError as error:
            detail = ""
            with error:
                try:
                    err_body = error.read(16384).decode("utf-8", errors="replace")
                    parsed = json.loads(err_body)
                    if isinstance(parsed, dict):
                        detail = (
                            parsed.get("hydra:description")
                            or parsed.get("detail")
                            or parsed.get("message")
                            or ""
                        )
                except (ValueError, OSError):
                    pass
            if error.code == 429 and attempt < 2:
                time.sleep(1.0 + attempt * 1.2)
                continue
            suffix = f": {detail}" if detail else ""
            raise _MailTmHttpError(error.code, f"mail.tm trả về HTTP {error.code}{suffix}") from None
        except (URLError, OSError):
            if attempt < 2:
                time.sleep(0.8)
                continue
            raise MailError("Không kết nối được tới máy chủ mail.tm.") from None
        except ValueError:
            raise MailError("mail.tm trả về dữ liệu JSON không hợp lệ.") from None

    raise MailError("mail.tm vượt quá giới hạn truy vấn.")


def mailtm_get_domains(*, force_refresh: bool = False) -> list[str]:
    global _MAILTM_DOMAIN_CACHE
    with _MAILTM_LOCK:
        cached, cached_at = _MAILTM_DOMAIN_CACHE
        if not force_refresh and cached and (time.monotonic() - cached_at) < 300:
            return list(cached)

    resp = _mailtm_request("GET", "/domains?page=1")
    members = resp.get("hydra:member", []) if isinstance(resp, dict) else (resp if isinstance(resp, list) else [])
    domains = []
    for item in members:
        if not isinstance(item, dict):
            continue
        dom = str(item.get("domain") or "").strip().lower()
        if not dom:
            continue
        if item.get("isActive", True) and not item.get("isPrivate", False):
            domains.append(dom)
    if not domains:
        raise MailError("mail.tm hiện không có tên miền hoạt động nào.")
    with _MAILTM_LOCK:
        _MAILTM_DOMAIN_CACHE = (list(domains), time.monotonic())
    return domains


def mailtm_get_token(address: str, password: str, *, force_refresh: bool = False) -> str:
    key = (address or "").strip().casefold()
    if not force_refresh:
        with _MAILTM_LOCK:
            cached = _MAILTM_TOKEN_CACHE.get(key)
            if cached and (time.monotonic() - cached[1]) < 1200:
                return cached[0]
    if not password:
        raise MailError(f"Thiếu mật khẩu mail.tm cho {address}.")
    resp = _mailtm_request("POST", "/token", payload={"address": address, "password": password})
    token = resp.get("token") if isinstance(resp, dict) else None
    if not isinstance(token, str) or not token:
        raise MailError("mail.tm không trả về token đăng nhập hợp lệ.")
    with _MAILTM_LOCK:
        _MAILTM_TOKEN_CACHE[key] = (token, time.monotonic())
    return token


def _generate_mailtm_username() -> str:
    prefix = random.choice(_MAILTM_NAME_PREFIXES)
    suffix = "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(5))
    return f"{prefix}{suffix}"


def _generate_mailtm_password(length: int = 12) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def mailtm_create_account(line: int = 0, password: str | None = None) -> Account:
    """Create a fresh temporary inbox on mail.tm and return an authenticated Account."""
    domains = mailtm_get_domains()
    pw = (password or "").strip() or _generate_mailtm_password()
    last_err: Exception | None = None
    for attempt in range(4):
        domain = random.choice(domains)
        address = f"{_generate_mailtm_username()}@{domain}"
        try:
            _mailtm_request("POST", "/accounts", payload={"address": address, "password": pw})
            token = mailtm_get_token(address, pw, force_refresh=True)
            return Account(
                line=line,
                address=address,
                mail_password=pw,
                refresh_token="",
                client_id="",
                provider="mailtm",
                mailtm_token=token,
            )
        except _MailTmHttpError as err:
            last_err = err
            if err.status_code == 422 and attempt < 3:
                continue
            raise
    if last_err is not None:
        raise last_err
    raise MailError("Không tạo được tài khoản mail.tm.")


def _resolve_mailtm_token(account: Account, *, force_refresh: bool = False) -> str:
    if not force_refresh:
        key = account.address.casefold()
        with _MAILTM_LOCK:
            cached = _MAILTM_TOKEN_CACHE.get(key)
            if cached and (time.monotonic() - cached[1]) < 1200:
                return cached[0]
        if account.mailtm_token:
            with _MAILTM_LOCK:
                _MAILTM_TOKEN_CACHE[key] = (account.mailtm_token, time.monotonic())
            return account.mailtm_token
    return mailtm_get_token(account.address, account.mail_password, force_refresh=True)


def mailtm_delete_account(account: Account) -> bool:
    """Best-effort delete a temporary mail.tm mailbox and evict cached token."""
    if getattr(account, "provider", "") != "mailtm":
        return False
    key = (account.address or "").strip().casefold()
    try:
        token = _resolve_mailtm_token(account, force_refresh=False)
        me = _mailtm_request("GET", "/me", token=token, timeout=8)
        account_id = str(me.get("id") or "").strip() if isinstance(me, dict) else ""
        if account_id:
            try:
                _mailtm_request("DELETE", f"/accounts/{account_id}", token=token, timeout=8)
            except _MailTmHttpError as err:
                if err.status_code == 401 and account.mail_password:
                    token = mailtm_get_token(account.address, account.mail_password, force_refresh=True)
                    _mailtm_request("DELETE", f"/accounts/{account_id}", token=token, timeout=8)
                else:
                    raise
        return True
    except (MailError, OSError):
        return False
    finally:
        if key:
            with _MAILTM_LOCK:
                _MAILTM_TOKEN_CACHE.pop(key, None)


def _mailtm_list_messages(account: Account) -> list[dict]:
    token = _resolve_mailtm_token(account, force_refresh=False)
    try:
        resp = _mailtm_request("GET", "/messages?page=1", token=token)
    except _MailTmHttpError as err:
        if err.status_code == 401 and account.mail_password:
            token = mailtm_get_token(account.address, account.mail_password, force_refresh=True)
            resp = _mailtm_request("GET", "/messages?page=1", token=token)
        else:
            raise
    members = resp.get("hydra:member", []) if isinstance(resp, dict) else (resp if isinstance(resp, list) else [])
    return [m for m in members if isinstance(m, dict)]


def _mailtm_get_message(account: Account, msg_id: str) -> dict:
    token = _resolve_mailtm_token(account, force_refresh=False)
    try:
        resp = _mailtm_request("GET", f"/messages/{msg_id}", token=token)
    except _MailTmHttpError as err:
        if err.status_code == 401 and account.mail_password:
            token = mailtm_get_token(account.address, account.mail_password, force_refresh=True)
            resp = _mailtm_request("GET", f"/messages/{msg_id}", token=token)
        else:
            raise
    return resp if isinstance(resp, dict) else {}


def _mailtm_extract_sender(msg_obj: dict) -> str:
    sender = msg_obj.get("from")
    if isinstance(sender, dict):
        name = safe_text(sender.get("name"))
        addr = safe_text(sender.get("address"))
        if name and addr and name.casefold() != addr.casefold():
            return f"{name} <{addr}>"
        return addr or name
    return safe_text(sender)


def _mailtm_extract_body(msg_detail: dict) -> str:
    text_part = msg_detail.get("text")
    if isinstance(text_part, str) and text_part.strip():
        return safe_text(text_part, multiline=True)
    html_part = msg_detail.get("html")
    if isinstance(html_part, list):
        html_joined = "\n".join(str(x) for x in html_part if x)
        if html_joined.strip():
            return safe_text(_html_to_text(html_joined), multiline=True)
    elif isinstance(html_part, str) and html_part.strip():
        return safe_text(_html_to_text(html_part), multiline=True)
    return safe_text(msg_detail.get("intro") or "", multiline=True)


# ---------------- Pipeline OTP & Reset helpers ----------------


def snapshot_uids(account: Account) -> set[str]:
    """Return all current INBOX UIDs/IDs for `account` before triggering a new OTP."""
    last_error = None
    for attempt in range(4):
        try:
            if account.provider == "mailtm":
                return {str(m["id"]) for m in _mailtm_list_messages(account) if m.get("id")}
            token = access_token(account.refresh_token, account.client_id)
            with open_imap_inbox(account.address, token) as mailbox:
                return {uid.decode("ascii") for uid in _list_all_uids(mailbox)}
        except (MailError, OSError) as error:
            last_error = error
            if attempt < 3:
                time.sleep(1.5 + attempt)
    if last_error is not None:
        raise last_error
    return set()


def wait_for_new_otp(
    account: Account,
    before_uids: set[str],
    *,
    timeout: int = 120,
    interval: int = 4,
    sender_filter: str = "",
):
    """Poll INBOX (Hotmail IMAP or mail.tm) until a new message yields an OTP."""
    sender_low = sender_filter.strip().casefold()
    deadline = time.monotonic() + timeout
    last_error = None

    while time.monotonic() < deadline:
        try:
            if account.provider == "mailtm":
                messages = _mailtm_list_messages(account)
                for summary in messages[:15]:
                    msg_id = str(summary.get("id") or "")
                    if not msg_id or msg_id in before_uids:
                        continue
                    sender = _mailtm_extract_sender(summary)
                    if sender_low and sender_low not in sender.casefold():
                        continue
                    detail = _mailtm_get_message(account, msg_id)
                    subject = safe_text(detail.get("subject") or summary.get("subject"))
                    body = _mailtm_extract_body(detail) or safe_text(summary.get("intro"), multiline=True)
                    otps = extract_otps(subject, body)
                    if otps:
                        return otps[0], subject, sender or _mailtm_extract_sender(detail), msg_id
            else:
                token = access_token(account.refresh_token, account.client_id)
                with open_imap_inbox(account.address, token) as mailbox:
                    uids = _list_all_uids(mailbox)
                    for uid_bytes in reversed(uids[-15:]):
                        uid_str = uid_bytes.decode("ascii")
                        if uid_str in before_uids:
                            continue
                        msg = _fetch_message(mailbox, uid_bytes)
                        if msg is None:
                            continue
                        sender = safe_text(msg.get("From"))
                        if sender_low and sender_low not in sender.casefold():
                            continue
                        subject = safe_text(msg.get("Subject"))
                        body = safe_text(message_body(msg), multiline=True)
                        otps = extract_otps(subject, body)
                        if otps:
                            return otps[0], subject, sender, uid_str
        except MailError as error:
            last_error = error
        time.sleep(interval)

    if last_error is not None:
        raise MailError(f"Hết thời gian chờ OTP ({timeout}s). Lỗi gần nhất: {last_error}")
    raise MailError(f"Hết thời gian chờ OTP ({timeout}s) nhưng chưa thấy thư mới về hộp thư.")


_PW_RESET_CONFIRM_PHRASES = (
    "your password was changed",
    "your meta password was changed",
    "password has been changed",
    "password was reset",
    "password has been reset",
    "you changed your password",
    "you've changed your password",
)


def has_password_reset_confirmation(account: Account, limit: int = 15) -> bool:
    """Check INBOX for a Meta confirmation email showing password was already changed."""
    for attempt in range(2):
        try:
            if account.provider == "mailtm":
                messages = _mailtm_list_messages(account)
                for summary in messages[:limit]:
                    sender = _mailtm_extract_sender(summary).casefold()
                    if not any(dom in sender for dom in ("meta.com", "facebookmail.com", "facebook.com")):
                        continue
                    subject = safe_text(summary.get("subject"))
                    intro = safe_text(summary.get("intro"), multiline=True)
                    combined = f"{subject} {intro}".replace("\u2019", "'").casefold()
                    if any(phrase in combined for phrase in _PW_RESET_CONFIRM_PHRASES):
                        return True
                    msg_id = str(summary.get("id") or "")
                    if msg_id:
                        detail = _mailtm_get_message(account, msg_id)
                        body = _mailtm_extract_body(detail)
                        full_combined = f"{subject} {body}".replace("\u2019", "'").casefold()
                        if any(phrase in full_combined for phrase in _PW_RESET_CONFIRM_PHRASES):
                            return True
                return False

            token = access_token(account.refresh_token, account.client_id)
            with open_imap_inbox(account.address, token) as mailbox:
                uids = _list_all_uids(mailbox)
                for uid_bytes in reversed(uids[-limit:]):
                    msg = _fetch_message(mailbox, uid_bytes)
                    if msg is None:
                        continue
                    sender = safe_text(msg.get("From")).casefold()
                    if not any(dom in sender for dom in ("meta.com", "facebookmail.com", "facebook.com")):
                        continue
                    subject = safe_text(msg.get("Subject"))
                    body = safe_text(message_body(msg), multiline=True)
                    combined = f"{subject} {body}".replace("\u2019", "'").casefold()
                    if any(phrase in combined for phrase in _PW_RESET_CONFIRM_PHRASES):
                        return True
                return False
        except (MailError, OSError):
            if attempt == 0:
                time.sleep(1.5)
    return False


# ---------------- Unified Auto-Detect OTP Reader ----------------


def _split_flexible_fields(raw_line: str) -> list[str]:
    clean = _INVISIBLE_RE.sub("", str(raw_line or "")).strip()
    if not clean:
        return []
    if "|" in clean:
        raw_parts = [p.strip() for p in clean.split("|") if p.strip()]
    elif ";" in clean:
        raw_parts = [p.strip() for p in clean.split(";") if p.strip()]
    elif "\t" in clean:
        raw_parts = [p.strip() for p in clean.split("\t") if p.strip()]
    elif "," in clean:
        raw_parts = [p.strip() for p in clean.split(",") if p.strip()]
    elif ":" in clean:
        if clean.count(":") >= 2:
            raw_parts = [p.strip() for p in clean.split(":") if p.strip()]
        else:
            left, right = clean.split(":", 1)
            if EMAIL_RE.fullmatch(left.strip(" \"'<>")):
                raw_parts = [left.strip(), right.strip()]
            else:
                raw_parts = [p.strip() for p in clean.split() if p.strip()]
    else:
        raw_parts = [p.strip() for p in clean.split() if p.strip()]

    out: list[str] = []
    for part in raw_parts:
        p = part.strip(" \"'<>").rstrip(",")
        if not p:
            continue
        if "/" in p:
            left_s, right_s = p.rsplit("/", 1)
            ls = left_s.strip(" \"'<>")
            rs = right_s.strip(" \"'<>")
            if (_is_valid_uuid(rs) and len(ls) >= 24) or (_is_valid_uuid(ls) and len(rs) >= 24):
                out.extend([x for x in (ls, rs) if x])
                continue
        if ":" in p and _UUID_RE.search(p):
            sub_colon = [sp.strip(" \"'<>") for sp in p.split(":") if sp.strip(" \"'<>")]
            if len(sub_colon) >= 2:
                out.extend(sub_colon)
                continue
        out.append(p)
    return out


def parse_mail_input_auto(
    raw_input: str,
    *,
    known_accounts: list[Account] | None = None,
) -> tuple[Account, str]:
    """Auto-detect mail format and provider from arbitrary user input."""
    cleaned_input = _INVISIBLE_RE.sub("", str(raw_input or ""))
    lines = [
        ln.strip()
        for ln in cleaned_input.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    if not lines:
        raise MailError("Vui lòng nhập thông tin mail để đọc OTP.")

    text = lines[0]
    if len(lines) > 1 and EMAIL_RE.search(text) and not any(EMAIL_RE.search(nxt) for nxt in lines[1:]):
        merged = text
        for nxt in lines[1:]:
            if merged.endswith(("|", ";", ":", ",", "/")) or nxt[0] in "|;:,/":
                merged += nxt
            elif _UUID_RE.match(nxt) or nxt.startswith(("M.", "0.A", "1.A")):
                merged += "|" + nxt
            else:
                merged += nxt
        text = merged

    parts = _split_flexible_fields(text)
    email_addr = ""
    client_id = ""
    refresh_token = ""
    jwt_token = ""
    others: list[str] = []

    for part in parts:
        if not email_addr and len(part) <= 254 and EMAIL_RE.fullmatch(part):
            email_addr = part
        elif not client_id and _is_valid_uuid(part):
            client_id = str(UUID(part))
        elif not jwt_token and _is_jwt(part):
            jwt_token = part
        elif not refresh_token and _is_ms_refresh_token(part):
            refresh_token = part
        else:
            others.append(part)

    if not email_addr:
        m_email = EMAIL_RE.search(text)
        if m_email:
            email_addr = m_email.group(0).strip(" \"'<>|,;")
    if not client_id:
        m_uuid = _UUID_RE.search(text)
        if m_uuid:
            client_id = str(UUID(m_uuid.group(0)))

    if not email_addr:
        raise MailError(
            "Không nhận diện được địa chỉ email. Hãy nhập email hoặc email|mk hoặc email|mk|refresh_token|client_id."
        )

    if client_id and not refresh_token:
        for p in list(others):
            sub_tokens = [t.strip(" \"'<>|,;") for t in re.split(r"[\s,;]+", p) if t.strip(" \"'<>|,;")]
            for tok in [p] + sub_tokens:
                if not tok or tok == email_addr or tok == client_id:
                    continue
                if _is_ms_refresh_token(tok):
                    refresh_token = tok
                    if p in others:
                        others.remove(p)
                    break
            if refresh_token:
                break
        if not refresh_token:
            long_candidates = [p for p in others if len(p) >= 40 and p != email_addr and p != client_id]
            if long_candidates:
                refresh_token = long_candidates[0]
                others.remove(refresh_token)

    known_map = {a.address.casefold(): a for a in (known_accounts or [])}
    stored = known_map.get(email_addr.casefold())
    domain = email_addr.rsplit("@", 1)[-1].casefold()

    if refresh_token and client_id:
        mail_pw = others[0] if others else (stored.mail_password if stored else "")
        acc = Account(
            line=stored.line if stored else 0,
            address=email_addr,
            mail_password=mail_pw,
            refresh_token=refresh_token,
            client_id=client_id,
            provider="hotmail",
        )
        fmt = "Hotmail/Outlook OAuth2 (email|mk|refresh_token|client_id)"
        return acc, fmt

    if len(parts) == 1:
        if stored is not None:
            prov_name = "Hotmail/Outlook (từ danh sách)" if stored.provider == "hotmail" else "TempMail mail.tm (từ danh sách)"
            return stored, prov_name
        if domain in MICROSOFT_MAIL_DOMAINS:
            raise MailError(
                f"Email {email_addr} là Hotmail/Outlook nhưng chưa có trong danh sách. "
                "Hãy dán đủ email|mk|refresh_token|client_id."
            )
        raise MailError(
            f"Không tìm thấy {email_addr} trong danh sách. "
            "Hãy nhập email|mk (cho mail.tm) hoặc email|mk|refresh_token|client_id (cho Hotmail/Outlook)."
        )

    if domain in MICROSOFT_MAIL_DOMAINS:
        if stored is not None and stored.provider == "hotmail" and stored.refresh_token and stored.client_id:
            return stored, "Hotmail/Outlook (từ danh sách)"
        raise MailError(
            "Phát hiện email Hotmail/Outlook nhưng thiếu OAuth2 (refresh_token & client_id). "
            "Hãy nhập đủ: email|mk|refresh_token|client_id."
        )

    mail_pw = others[0] if others else (stored.mail_password if stored else "")
    if not mail_pw and not jwt_token:
        if stored is not None:
            return stored, "TempMail mail.tm (từ danh sách)"
        raise MailError("Thiếu mật khẩu hoặc token cho mail.tm (định dạng: email|mk).")

    acc = Account(
        line=stored.line if stored else 0,
        address=email_addr,
        mail_password=mail_pw,
        provider="mailtm",
        mailtm_token=jwt_token or (stored.mailtm_token if stored else ""),
    )
    fmt = "TempMail mail.tm (email|token)" if (jwt_token and not mail_pw) else "TempMail mail.tm (email|mk)"
    return acc, fmt


def _read_hotmail_messages_imap(account: Account, *, limit: int = 8, sender_filter: str = "") -> list[dict]:
    sender_low = sender_filter.strip().casefold()
    token = access_token(account.refresh_token, account.client_id, scope=IMAP_SCOPE)
    items: list[dict] = []
    with open_imap_inbox(account.address, token) as mailbox:
        uids = _list_all_uids(mailbox)
        for uid_bytes in reversed(uids[-max(1, limit * 2):]):
            if len(items) >= limit:
                break
            msg = _fetch_message(mailbox, uid_bytes)
            if msg is None:
                continue
            sender = safe_text(msg.get("From"))
            if sender_low and sender_low not in sender.casefold():
                continue
            subject = safe_text(msg.get("Subject"))
            body = safe_text(message_body(msg), multiline=True)
            date_str = safe_text(msg.get("Date"))
            otps = extract_otps(subject, body)
            snippet = re.sub(r"\s+", " ", body).strip()[:220]
            items.append({
                "id": uid_bytes.decode("ascii", errors="replace"),
                "from": sender,
                "subject": subject or "(Không tiêu đề)",
                "date": date_str,
                "otps": otps,
                "snippet": snippet,
            })
    return items


def _read_hotmail_messages_graph(account: Account, *, limit: int = 8, sender_filter: str = "") -> list[dict]:
    sender_low = sender_filter.strip().casefold()
    token = access_token(account.refresh_token, account.client_id, scope=GRAPH_SCOPE)
    query = urlencode({
        "$top": str(max(1, min(25, limit * 2))),
        "$select": "id,subject,from,receivedDateTime,bodyPreview,body",
    })
    req = Request(
        f"{GRAPH_MESSAGES_URL}?{query}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    try:
        with build_opener(_NoRedirect()).open(req, timeout=15) as resp:
            payload = json.load(resp)
    except HTTPError as error:
        raise MailError(f"Microsoft Graph trả về HTTP {error.code}.") from None
    except (URLError, OSError):
        raise MailError("Không kết nối được tới Microsoft Graph.") from None
    except ValueError:
        raise MailError("Microsoft Graph trả về dữ liệu không hợp lệ.") from None

    items: list[dict] = []
    for raw_msg in (payload.get("value") or []) if isinstance(payload, dict) else []:
        if len(items) >= limit:
            break
        if not isinstance(raw_msg, dict):
            continue
        email_obj = ((raw_msg.get("from") or {}).get("emailAddress") or {})
        sender_name = safe_text(email_obj.get("name"))
        sender_addr = safe_text(email_obj.get("address"))
        sender = f"{sender_name} <{sender_addr}>" if (sender_name and sender_addr and sender_name != sender_addr) else (sender_addr or sender_name)
        if sender_low and sender_low not in sender.casefold():
            continue
        subject = safe_text(raw_msg.get("subject"))
        body_obj = raw_msg.get("body") or {}
        content = str(body_obj.get("content") or "")
        if str(body_obj.get("contentType") or "").lower() == "html":
            body = safe_text(_html_to_text(content), multiline=True)
        else:
            body = safe_text(content, multiline=True)
        if not body:
            body = safe_text(raw_msg.get("bodyPreview"), multiline=True)
        otps = extract_otps(subject, body)
        snippet = re.sub(r"\s+", " ", body).strip()[:220]
        items.append({
            "id": str(raw_msg.get("id") or ""),
            "from": sender,
            "subject": subject or "(Không tiêu đề)",
            "date": safe_text(raw_msg.get("receivedDateTime")),
            "otps": otps,
            "snippet": snippet,
        })
    return items


def _read_mailtm_messages(account: Account, *, limit: int = 8, sender_filter: str = "") -> list[dict]:
    sender_low = sender_filter.strip().casefold()
    summaries = _mailtm_list_messages(account)
    items: list[dict] = []
    for summary in summaries:
        if len(items) >= limit:
            break
        msg_id = str(summary.get("id") or "")
        if not msg_id:
            continue
        sender = _mailtm_extract_sender(summary)
        if sender_low and sender_low not in sender.casefold():
            continue
        detail = _mailtm_get_message(account, msg_id)
        subject = safe_text(detail.get("subject") or summary.get("subject"))
        body = _mailtm_extract_body(detail) or safe_text(summary.get("intro"), multiline=True)
        otps = extract_otps(subject, body)
        snippet = re.sub(r"\s+", " ", body).strip()[:220]
        items.append({
            "id": msg_id,
            "from": sender or _mailtm_extract_sender(detail),
            "subject": subject or "(Không tiêu đề)",
            "date": safe_text(detail.get("createdAt") or summary.get("createdAt")),
            "otps": otps,
            "snippet": snippet,
        })
    return items


def read_latest_otp_auto(
    raw_input: str,
    *,
    known_accounts: list[Account] | None = None,
    limit: int = 8,
    sender_filter: str = "",
) -> dict:
    """Auto-detect mail format & provider, fetch recent messages, and extract OTP codes."""
    account, detected_format = parse_mail_input_auto(raw_input, known_accounts=known_accounts)
    clean_limit = max(1, min(20, int(limit or 8)))

    if account.provider == "mailtm":
        messages = _read_mailtm_messages(account, limit=clean_limit, sender_filter=sender_filter)
        provider_label = "TempMail (mail.tm)"
    else:
        try:
            messages = _read_hotmail_messages_imap(account, limit=clean_limit, sender_filter=sender_filter)
            provider_label = "Hotmail / Outlook (IMAP OAuth2)"
        except MailError as imap_err:
            try:
                messages = _read_hotmail_messages_graph(account, limit=clean_limit, sender_filter=sender_filter)
                provider_label = "Hotmail / Outlook (Graph OAuth2)"
            except MailError as graph_err:
                raise MailError(f"{imap_err} | Fallback Graph thất bại: {graph_err}") from None

    latest_otp = ""
    for msg in messages:
        if msg.get("otps"):
            latest_otp = msg["otps"][0]
            break

    return {
        "email": account.address,
        "provider": account.provider,
        "provider_label": provider_label,
        "detected_format": detected_format,
        "latest_otp": latest_otp,
        "messages": messages,
    }
