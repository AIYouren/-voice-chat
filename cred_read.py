"""Read a Windows Credential Manager generic credential via CredRead."""
import ctypes
import ctypes.wintypes as wt
import sys
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")


class CREDENTIAL(ctypes.Structure):
    _fields_ = [
        ("Flags", wt.DWORD),
        ("Type", wt.DWORD),
        ("TargetName", ctypes.c_wchar_p),
        ("Comment", ctypes.c_wchar_p),
        ("LastWritten", wt.FILETIME),
        ("CredentialBlobSize", wt.DWORD),
        ("CredentialBlob", ctypes.c_void_p),
        ("TargetAlias", ctypes.c_wchar_p),
        ("UserName", ctypes.c_wchar_p),
        ("UserSid", ctypes.c_void_p),
        ("Persist", wt.DWORD),
    ]


def cred_read(target: str):
    advapi32 = ctypes.windll.advapi32
    ptr = ctypes.POINTER(CREDENTIAL)()
    ok = advapi32.CredReadW(target, 1, 0, ctypes.byref(ptr))
    if not ok:
        return None
    cred = ptr.contents
    blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
    # NUL-strip
    try:
        secret = blob.decode("utf-16-le", "replace")
        secret = secret.rstrip("\x00")
    except Exception:
        secret = blob.decode("utf-8", "replace").rstrip("\x00")
    result = {
        "user": cred.UserName,
        "secret": secret,
        "target": cred.TargetName,
    }
    advapi32.CredFree(ptr)
    return result


if __name__ == "__main__":
    target = sys.argv[1]
    r = cred_read(target)
    if r is None:
        print("NOT_FOUND")
        sys.exit(1)
    print("USER:", r["user"])
    print("SECRET:", r["secret"][:20] + ("..." if len(r["secret"]) > 20 else ""))
    print("SECRET_LEN:", len(r["secret"]))
