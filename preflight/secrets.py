"""Token storage. On Windows tokens are encrypted with DPAPI (bound to the Windows user)."""
import base64
import ctypes
import os

PREFIX = "dpapi:"


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _available():
    return os.name == "nt"


def _blob(data):
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _take(blob):
    try:
        return ctypes.string_at(blob.pbData, blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob.pbData)


def encrypt(value):
    if not value or str(value).startswith(PREFIX) or not _available():
        return value or ""
    src, _keep = _blob(str(value).encode("utf-8"))
    out = _Blob()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(src), "preflight", None, None, None,
                                                  0x01, ctypes.byref(out)):
        return value
    return PREFIX + base64.b64encode(_take(out)).decode("ascii")


def decrypt(value):
    if not value or not str(value).startswith(PREFIX):
        return value or ""
    if not _available():
        return ""
    src, _keep = _blob(base64.b64decode(value[len(PREFIX):]))
    out = _Blob()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(src), None, None, None, None,
                                                    0x01, ctypes.byref(out)):
        return ""
    return _take(out).decode("utf-8")
