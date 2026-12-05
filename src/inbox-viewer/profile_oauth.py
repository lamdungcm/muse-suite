"""Store profile credentials with Windows Data Protection API."""

import ctypes
import json
import os
import tempfile
from ctypes import wintypes
from pathlib import Path


class TokenFileError(ValueError):
    pass


class DataBlob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_byte))]


def dpapi_transform(data, *, protect):
    if os.name != "nt":
        raise TokenFileError("File OAuth dùng cơ chế bảo vệ dữ liệu của Windows.")
    buffer = ctypes.create_string_buffer(data)
    source = DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)))
    output = DataBlob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel.LocalFree.restype = ctypes.c_void_p
    transform = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    transform.argtypes = (
        ctypes.POINTER(DataBlob), ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DataBlob),
    )
    transform.restype = wintypes.BOOL
    # Use the current Windows user and disallow interactive DPAPI prompts.
    if not transform(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise TokenFileError("Windows không xử lý được file OAuth cho người dùng hiện tại.")
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        kernel.LocalFree(output.data)


def load_profile_credential(path):
    try:
        record = json.loads(dpapi_transform(path.read_bytes(), protect=False))
    except OSError:
        raise TokenFileError("Không đọc được file OAuth hồ sơ.") from None
    except (UnicodeError, json.JSONDecodeError):
        raise TokenFileError("File OAuth hồ sơ không đúng định dạng.") from None
    required = ("client_id", "email", "refresh_token")
    if not isinstance(record, dict) or not all(isinstance(record.get(key), str) and record[key] for key in required):
        raise TokenFileError("File OAuth hồ sơ thiếu thông tin cần thiết.")
    return record


def save_profile_credential(path, client_id, email, refresh_token):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"client_id": client_id, "email": email, "refresh_token": refresh_token}
    encrypted = dpapi_transform(json.dumps(record).encode("utf-8"), protect=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(encrypted)
        temporary.replace(path)
    except OSError:
        raise TokenFileError("Không ghi được file OAuth hồ sơ.") from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
