"""Talk to mihomo (Clash Verge Rev) external controller over its named pipe.

Reads HTTP response by Content-Length; times out with alarm for safety.

Usage:
  python clash_api.py GET /proxies/GLOBAL
  python clash_api.py PUT /proxies/<name> '{"name":"..."}'
"""
import json
import sys
import threading

PIPE = r"\\.\pipe\verge-mihomo"

_CTX = {}


def _timeout():
    raise TimeoutError(_CTX.get("what", "request"))


def _with_timeout(fn, *args, seconds=10):
    t = threading.Timer(seconds, _timeout)
    t.daemon = True
    t.start()
    try:
        return fn(*args)
    finally:
        t.cancel()


def request(method: str, path: str, body: str = ""):
    result = {}
    box = [None]

    def _run():
        try:
            box[0] = _request(method, path, body)
        except Exception as e:
            box[0] = e

    th = threading.Thread(target=_run, daemon=True)
    th.start()
    th.join(timeout=10)
    if th.is_alive():
        raise TimeoutError(f"{method} {path}")
    if isinstance(box[0], Exception):
        raise box[0]
    return box[0]


def _request(method: str, path: str, body: str = ""):
    import ctypes
    from ctypes import wintypes

    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    OPEN_EXISTING = 3

    handle = ctypes.windll.kernel32.CreateFileW(
        PIPE, GENERIC_READ | GENERIC_WRITE, 0, None,
        OPEN_EXISTING, 0, None)
    if handle == -1:
        raise OSError("cannot open pipe (Clash not running?)")

    payload = body.encode("utf-8")
    req = f"{method} {path} HTTP/1.1\r\nHost: localhost\r\n"
    if body:
        req += (f"Content-Type: application/json\r\n"
                f"Content-Length: {len(payload)}\r\n")
    req += "\r\n"
    head = req.encode("utf-8") + payload

    written = wintypes.DWORD()
    ctypes.windll.kernel32.WriteFile(handle, head, len(head),
                                     ctypes.byref(written), None)

    # read until we have full headers
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = ctypes.create_string_buffer(4096)
        n = wintypes.DWORD()
        ctypes.windll.kernel32.ReadFile(handle, chunk, 4096,
                                        ctypes.byref(n), None)
        if n.value == 0:
            break
        buf += chunk.raw[:n.value]

    headers_raw, _, rest = buf.partition(b"\r\n\r\n")
    headers = {}
    for line in headers_raw.decode("utf-8", "replace").split("\r\n")[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    status = headers_raw.decode("utf-8", "replace").split("\r\n", 1)[0]

    body_bytes = rest
    clen = int(headers.get("content-length", 0))
    if headers.get("transfer-encoding", "").lower() == "chunked":
        body_bytes = b""
        while True:
            line = b""
            while not line.endswith(b"\r\n"):
                c = ctypes.create_string_buffer(1)
                n = wintypes.DWORD()
                ctypes.windll.kernel32.ReadFile(handle, c, 1,
                                                ctypes.byref(n), None)
                if n.value == 0:
                    break
                line += c.raw[:1]
            size_str = line.strip().split(b";")[0]
            if not size_str:
                break
            try:
                size = int(size_str, 16)
            except ValueError:
                break
            if size == 0:
                # read trailing CRLF
                tail = ctypes.create_string_buffer(2)
                n2 = wintypes.DWORD()
                ctypes.windll.kernel32.ReadFile(handle, tail, 2,
                                                ctypes.byref(n2), None)
                break
            chunk = ctypes.create_string_buffer(size)
            n = wintypes.DWORD()
            got = 0
            while got < size:
                ctypes.windll.kernel32.ReadFile(
                    handle, ctypes.addressof(chunk) + got, size - got,
                    ctypes.byref(n), None)
                if n.value == 0:
                    break
                got += n.value
            body_bytes += chunk.raw[:got]
            # read trailing CRLF after chunk
            tail = ctypes.create_string_buffer(2)
            n2 = wintypes.DWORD()
            ctypes.windll.kernel32.ReadFile(handle, tail, 2,
                                            ctypes.byref(n2), None)
        # close pipe after response
        ctypes.windll.kernel32.CloseHandle(handle)
        return status, body_bytes.decode("utf-8", "replace")

    while len(body_bytes) < clen:
        chunk = ctypes.create_string_buffer(clen - len(body_bytes))
        n = wintypes.DWORD()
        ctypes.windll.kernel32.ReadFile(handle, chunk,
                                        clen - len(body_bytes),
                                        ctypes.byref(n), None)
        if n.value == 0:
            break
        body_bytes += chunk.raw[:n.value]

    ctypes.windll.kernel32.CloseHandle(handle)
    return status, body_bytes.decode("utf-8", "replace")


def main():
    method = sys.argv[1].upper()
    path = sys.argv[2]
    body = sys.argv[3] if len(sys.argv) > 3 else ""
    _CTX["what"] = f"{method} {path}"
    try:
        status, body_text = request(method, path, body)
    except TimeoutError:
        print("TIMEOUT")
        sys.exit(124)
    print("STATUS:", status)
    if not body_text:
        return
    try:
        obj = json.loads(body_text)
        print(json.dumps(obj, ensure_ascii=False, indent=1)[:5000])
    except Exception:
        print(body_text[:5000])


if __name__ == "__main__":
    main()
