"""Read a Hotmail/Outlook inbox or account profile using Microsoft OAuth."""

import argparse
import imaplib
import json
import os
import re
import ssl
import sys
import time
from contextlib import contextmanager, suppress
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

from profile_oauth import TokenFileError, load_profile_credential, save_profile_credential


TOKEN_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/token"
GRAPH_URL = "https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages"
GRAPH_PROFILE_URL = "https://graph.microsoft.com/v1.0/me"
DEVICE_CODE_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/devicecode"
def _default_profile_token_path():
    env_root = os.environ.get("MUSE_SUITE_ROOT", "").strip()
    if env_root:
        return Path(env_root).resolve() / "data" / "inbox-viewer" / "profile_oauth.dat"
    if getattr(sys, "frozen", False):
        cur = Path(sys.executable).resolve().parent
        for candidate in (cur, *cur.parents):
            if (candidate / "suite_config.json").is_file() or (candidate / "tk.txt").is_file():
                return candidate / "data" / "inbox-viewer" / "profile_oauth.dat"
        return cur / "profile_oauth.dat"
    return Path(__file__).with_name("profile_oauth.dat")


DEFAULT_PROFILE_TOKEN = _default_profile_token_path()
SCOPES = {
    "graph": "https://graph.microsoft.com/Mail.Read",
    "imap": "offline_access https://outlook.office.com/IMAP.AccessAsUser.All",
    "profile": "https://graph.microsoft.com/User.Read",
}
PROFILE_OFFLINE_SCOPE = f"offline_access {SCOPES['profile']}"


class MailError(Exception):
    pass


class ImapMailboxUnavailable(MailError):
    pass


class RequestError(MailError):
    def __init__(self, status, message, oauth_error=None):
        super().__init__(message)
        self.status = status
        self.oauth_error = oauth_error


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def read_accounts(path):
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        raise MailError("Không đọc được file tài khoản UTF-8.") from None

    accounts = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        fields = [field.strip() for field in line.split("|")]
        if len(fields) != 4:
            raise MailError(f"Dòng {number} cần đúng 4 cột phân cách bằng |.")
        address, _, refresh_token, client_id = fields
        if not re.fullmatch(r"[^@\s\x00-\x1f]+@[^@\s\x00-\x1f]+", address):
            raise MailError(f"Email không hợp lệ ở dòng {number}.")
        if not refresh_token:
            raise MailError(f"Thiếu refresh token ở dòng {number}.")
        try:
            UUID(client_id)
        except ValueError:
            raise MailError(f"Client ID không hợp lệ ở dòng {number}.") from None
        accounts.append((number, address, refresh_token, client_id))
    if not accounts:
        raise MailError("File tài khoản trống.")
    return accounts


def request_json(url, service, *, data=None, headers=None):
    request = Request(url, data=data, headers=headers or {})
    try:
        with build_opener(NoRedirect()).open(request, timeout=15) as response:
            result = json.load(response)
    except HTTPError as error:
        status = error.code
        oauth_error = ""
        oauth_codes = []
        with error:
            if service == "OAuth Microsoft":
                try:
                    payload = json.loads(error.read(16384))
                    if isinstance(payload, dict):
                        oauth_error = payload.get("error")
                        codes = payload.get("error_codes")
                        if isinstance(codes, list):
                            oauth_codes = [f"AADSTS{code}" for code in codes if type(code) is int]
                except (ValueError, OSError):
                    pass
        hints = {
            "invalid_grant": "Không đổi được refresh token cho quyền đã yêu cầu. Kiểm tra quyền đã cấp, hiệu lực token và Client ID.",
            "invalid_client": "Kiểm tra Client ID và cấu hình ứng dụng OAuth.",
            "invalid_scope": "Ứng dụng OAuth chưa có quyền đọc thư cho phương thức này.",
            "interaction_required": "Tài khoản cần đăng nhập hoặc cấp quyền lại.",
        }
        hint = hints.get(oauth_error, "") if isinstance(oauth_error, str) else ""
        if service == "Microsoft Graph" and status in (401, 403):
            hint = "Kiểm tra quyền Mail.Read của ứng dụng."
        if service == "Hồ sơ Microsoft Graph" and status in (401, 403):
            hint = "Kiểm tra quyền User.Read của ứng dụng."
        code_suffix = f" ({', '.join(oauth_codes)})" if oauth_codes else ""
        message = f"{service} trả về HTTP {status}{code_suffix}. {hint}".strip()
        raise RequestError(status, message, oauth_error) from None
    except (URLError, OSError) as error:
        reason = error.reason if isinstance(error, URLError) else error
        if isinstance(reason, ConnectionRefusedError):
            raise MailError(f"Kết nối đến {service} bị từ chối. Kiểm tra mạng hoặc proxy.") from None
        raise MailError(f"Không kết nối được đến {service}.") from None
    except ValueError:
        raise MailError(f"{service} trả về dữ liệu không hợp lệ.") from None
    if not isinstance(result, dict):
        raise MailError(f"{service} trả về dữ liệu không hợp lệ.")
    return result


def oauth_form(url, fields):
    return request_json(url, "OAuth Microsoft", data=urlencode(fields).encode("ascii"))


def exchange_refresh_token(refresh_token, client_id, scope):
    return oauth_form(TOKEN_URL, {
        "grant_type": "refresh_token",
        "client_id": client_id,
        "refresh_token": refresh_token,
        "scope": scope,
    })


def validated_access_token(result):
    token = result.get("access_token")
    if not isinstance(token, str) or not re.fullmatch(r"[\x21-\x7e]+", token):
        raise MailError("Microsoft không trả về access token hợp lệ.")
    return token


def access_token(refresh_token, client_id, method):
    return validated_access_token(exchange_refresh_token(refresh_token, client_id, SCOPES[method]))


def graph_profile(token):
    headers = {"Authorization": f"Bearer {token}"}
    basic = "displayName,givenName,surname,mail,userPrincipalName"
    service = "Hồ sơ Microsoft Graph"
    query = urlencode({"$select": f"{basic},birthday,createdDateTime"})
    try:
        return request_json(f"{GRAPH_PROFILE_URL}?{query}", service, headers=headers)
    except RequestError as error:
        if error.status not in (400, 403, 501):
            raise

    query = urlencode({"$select": basic})
    return request_json(f"{GRAPH_PROFILE_URL}?{query}", service, headers=headers)


def confirmed_profile(result, address):
    scopes = {scope.rsplit("/", 1)[-1].casefold() for scope in result.get("scope", "").split()}
    if "user.read" not in scopes:
        raise MailError("Microsoft không cấp quyền User.Read cho token này.")
    profile = graph_profile(validated_access_token(result))
    identifiers = {str(profile.get(field) or "").casefold() for field in ("mail", "userPrincipalName")}
    if address.casefold() not in identifiers:
        raise MailError("Email hồ sơ Microsoft trả về không khớp với tài khoản đã chọn trong tk.txt.")
    return profile


def profile_from_token_file(path, address):
    credential = load_profile_credential(path)
    if credential["email"].casefold() != address.casefold():
        raise MailError("File OAuth không thuộc tài khoản đã chọn trong tk.txt.")
    result = exchange_refresh_token(credential["refresh_token"], credential["client_id"], PROFILE_OFFLINE_SCOPE)
    profile = confirmed_profile(result, address)
    updated_token = result.get("refresh_token")
    if isinstance(updated_token, str) and updated_token and updated_token != credential["refresh_token"]:
        save_profile_credential(path, credential["client_id"], address, updated_token)
    return profile


def authorize_profile(address, client_id, token_file):
    if token_file.exists():
        existing = load_profile_credential(token_file)
        if existing["email"].casefold() != address.casefold():
            raise MailError("File OAuth đã lưu thuộc tài khoản khác. Hãy chọn tên file khác.")

    device = oauth_form(DEVICE_CODE_URL, {"client_id": client_id, "scope": PROFILE_OFFLINE_SCOPE})
    verification_uri = device.get("verification_uri", "")
    target = urlsplit(verification_uri)
    user_code = device.get("user_code", "")
    device_code = device.get("device_code")
    interval = device.get("interval", 5)
    lifetime = device.get("expires_in", 900)
    if (target.scheme != "https" or target.netloc not in {"microsoft.com", "www.microsoft.com", "login.microsoftonline.com"}
            or not re.fullmatch(r"[A-Z0-9-]+", user_code) or not isinstance(device_code, str) or not device_code
            or type(interval) is not int or interval <= 0 or type(lifetime) is not int or lifetime <= 0):
        raise MailError("Microsoft trả về thông tin xác thực thiết bị không hợp lệ.")

    deadline = time.monotonic() + lifetime
    print(f"Địa chỉ xác nhận: {verification_uri}", flush=True)
    print(f"Mã xác nhận: {user_code}", flush=True)
    while time.monotonic() + interval < deadline:
        time.sleep(interval)
        try:
            result = oauth_form(TOKEN_URL, {
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "client_id": client_id,
                "device_code": device_code,
            })
        except RequestError as error:
            if error.oauth_error == "authorization_pending":
                continue
            if error.oauth_error == "slow_down":
                interval += 5
                continue
            if error.oauth_error == "expired_token":
                break
            raise
        confirmed_profile(result, address)
        refresh_token = result.get("refresh_token")
        if not isinstance(refresh_token, str) or not refresh_token:
            raise MailError("Microsoft không trả refresh token cho phiên này.")
        save_profile_credential(token_file, client_id, address, refresh_token)
        return
    raise MailError("Phiên xác nhận OAuth đã hết hạn.")


def graph_messages(token, limit, include_body):
    fields = "subject,from,receivedDateTime"
    if include_body:
        fields += ",body"
    query = urlencode({"$top": limit, "$select": fields, "$orderby": "receivedDateTime desc"})
    url = f"{GRAPH_URL}?{query}"
    headers = {"Authorization": f"Bearer {token}", "Prefer": 'outlook.body-content-type="text"'}
    messages = []
    seen_pages = set()
    while url and len(messages) < limit:
        target = urlsplit(url)
        if target.scheme != "https" or target.netloc != "graph.microsoft.com" or url in seen_pages:
            raise MailError("Microsoft Graph trả về đường dẫn phân trang không hợp lệ.")
        seen_pages.add(url)
        page = request_json(url, "Microsoft Graph", headers=headers)
        for item in page.get("value", []):
            sender = ((item.get("from") or {}).get("emailAddress") or {})
            name, address = sender.get("name"), sender.get("address")
            sender_text = f"{name} <{address}>" if name and address and name != address else address or name
            messages.append((
                sender_text, item.get("receivedDateTime"), item.get("subject"),
                (item.get("body") or {}).get("content"),
            ))
        url = page.get("@odata.nextLink")
    return messages[:limit]


class MailHTML(HTMLParser):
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


def message_body(message):
    part = message.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        body = part.get_content()
    except LookupError:
        body = (part.get_payload(decode=True) or b"").decode("utf-8", errors="replace")
    if part.get_content_subtype() == "html":
        parser = MailHTML()
        parser.feed(body)
        parser.close()
        return "".join(parser.parts)
    return body


@contextmanager
def open_imap_inbox(address, token):
    auth = f"user={address}\x01auth=Bearer {token}\x01\x01".encode("utf-8")
    mailbox = None
    selected = False
    try:
        mailbox = imaplib.IMAP4_SSL(
            "outlook.office365.com", 993, ssl_context=ssl.create_default_context(), timeout=15,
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
            raise MailError(
                "Microsoft đã cấp access token, nhưng Outlook từ chối đăng nhập IMAP. "
                "Kiểm tra IMAP đã bật trong Outlook.com và token thuộc đúng hộp thư."
            ) from None
        if mailbox.select("INBOX", readonly=True)[0] != "OK":
            raise MailError("Outlook đã xác thực IMAP, nhưng không mở được Inbox.")
        selected = True
        yield mailbox
    except (OSError, imaplib.IMAP4.error):
        raise MailError("Kết nối IMAP Outlook bị lỗi hoặc đã hết thời gian chờ.") from None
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


def latest_imap_uids(mailbox, limit):
    status, data = mailbox.uid("SEARCH", None, "ALL")
    if status != "OK":
        raise MailError("IMAP không lấy được danh sách thư.")
    return list(reversed((data[0] or b"").split()[-limit:]))


def fetch_imap_message(mailbox, uid, include_body):
    fetch_item = "(BODY.PEEK[])" if include_body else "(BODY.PEEK[HEADER.FIELDS (FROM DATE SUBJECT)])"
    status, parts = mailbox.uid("FETCH", uid, fetch_item)
    if status != "OK":
        raise MailError("IMAP không đọc được thư.")
    for part in parts:
        if isinstance(part, tuple):
            return BytesParser(policy=policy.default).parsebytes(part[1])
    return None


def imap_messages(address, token, limit, include_body):
    with open_imap_inbox(address, token) as mailbox:
        messages = []
        for uid in latest_imap_uids(mailbox, limit):
            message = fetch_imap_message(mailbox, uid, include_body)
            if message is not None:
                messages.append((
                    message.get("From"), message.get("Date"), message.get("Subject"),
                    message_body(message) if include_body else None,
                ))
        return messages


def safe_text(value, multiline=False):
    value = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    if multiline:
        return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", value).strip()
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", value).strip()


def print_profiles(accounts, token_file=None):
    failed = False
    for line, address, refresh_token, client_id in accounts:
        try:
            if token_file is None:
                token = access_token(refresh_token, client_id, "profile")
                profile = graph_profile(token)
            else:
                profile = profile_from_token_file(token_file, address)
        except (MailError, TokenFileError) as error:
            failed = True
            print(f"Dòng {line} · Hồ sơ (User.Read) · {error}", file=sys.stderr)
            continue

        print(f"\n{safe_text(address)} · Hồ sơ Microsoft")
        full_name = " ".join(filter(None, (safe_text(profile.get("givenName")), safe_text(profile.get("surname")))))
        name = safe_text(profile.get("displayName")) or full_name
        email = safe_text(profile.get("mail")) or safe_text(profile.get("userPrincipalName"))
        print(f"Tên: {name or 'Microsoft không trả dữ liệu'}")
        print(f"Email hồ sơ: {email or 'Microsoft không trả dữ liệu'}")
        for label, field in (("Ngày sinh", "birthday"), ("Ngày tạo", "createdDateTime")):
            value = safe_text(profile.get(field))
            if value.startswith("0001-01-01"):
                value = ""
            print(f"{label}: {value or 'Microsoft không trả dữ liệu'}")
    return int(failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=Path(__file__).with_name("tk.txt"))
    parser.add_argument("--limit", type=int, choices=range(1, 101), metavar="1-100", default=10)
    parser.add_argument("--method", choices=("auto", "graph", "imap"), default="auto")
    parser.add_argument("--account", type=int, metavar="N", help="Vị trí tài khoản trong file, bắt đầu từ 1")
    parser.add_argument("--body", action="store_true", help="Hiển thị cả nội dung thư")
    parser.add_argument("--profile", action="store_true", help="Đọc hồ sơ tài khoản qua quyền Microsoft Graph User.Read")
    parser.add_argument("--authorize-profile", action="store_true", help="Xin User.Read và lưu OAuth riêng bằng Windows DPAPI")
    parser.add_argument("--profile-token", type=Path, help="File OAuth được mã hóa dùng với --profile hoặc --authorize-profile")
    parser.add_argument("--check-input", action="store_true", help="Kiểm tra định dạng file tại máy")
    args = parser.parse_args()
    if args.profile_token is not None and not (args.profile or args.authorize_profile):
        parser.error("--profile-token cần dùng cùng --profile hoặc --authorize-profile")
    if args.profile and args.authorize_profile:
        parser.error("Chạy --authorize-profile và --profile thành hai lệnh riêng")
    try:
        accounts = read_accounts(args.file)
        if args.account is not None:
            if not 1 <= args.account <= len(accounts):
                raise MailError(f"Chọn tài khoản từ 1 đến {len(accounts)}.")
            accounts = [accounts[args.account - 1]]
    except MailError as error:
        print(error, file=sys.stderr)
        return 1
    if args.check_input:
        print(f"Định dạng hợp lệ. Số tài khoản đã chọn: {len(accounts)}.")
        return 0
    if args.authorize_profile:
        if len(accounts) != 1:
            parser.error("Chọn một tài khoản bằng --account khi xin OAuth")
        _, address, _, client_id = accounts[0]
        token_file = args.profile_token or DEFAULT_PROFILE_TOKEN
        try:
            authorize_profile(address, client_id, token_file)
        except (MailError, TokenFileError) as error:
            print(error, file=sys.stderr)
            return 1
        print(f"Đã xác minh User.Read và lưu OAuth đã mã hóa vào {token_file}.")
        return 0
    if args.profile:
        if args.profile_token is not None and len(accounts) != 1:
            parser.error("Chọn một tài khoản bằng --account khi dùng --profile-token")
        return print_profiles(accounts, args.profile_token)

    methods = ("graph", "imap") if args.method == "auto" else (args.method,)
    failed = False
    for line, address, refresh_token, client_id in accounts:
        errors = []
        for method in methods:
            try:
                token = access_token(refresh_token, client_id, method)
                if method == "graph":
                    messages = graph_messages(token, args.limit, args.body)
                else:
                    messages = imap_messages(address, token, args.limit, args.body)
            except MailError as error:
                errors.append(f"{method}: {error}")
                continue

            print(f"\n{safe_text(address)} · Inbox · {method} · {len(messages)} thư")
            for sender, date, subject, body in messages:
                print(f"\n{safe_text(subject) or '(Không có tiêu đề)'}")
                print(f"Từ: {safe_text(sender) or '—'}")
                print(f"Ngày: {safe_text(date) or '—'}")
                if args.body:
                    print(safe_text(body, multiline=True) or "(Không có nội dung văn bản)")
            break
        else:
            failed = True
            print(f"Dòng {line} · " + " | ".join(errors), file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
