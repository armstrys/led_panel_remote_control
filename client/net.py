"""HTTP/1.1 + .zclip parsing for the LED client. Builtins only.

The socket pool is injected so the same code runs on CircuitPython
(`socketpool.SocketPool(wifi.radio)`) and on CPython (see tests/test_net.py).
"""

import struct

HEADER_BYTES = 8
CLIP_VERSION = 1
PIXEL_FORMAT_RGB332 = 0


def split_url(url):
    """"http://host:port" -> (host, port)."""
    rest = url.split("://", 1)[-1]
    host, _, port = rest.partition(":")
    return host, int(port or 80)


def _address(pool, host, port):
    """First IPv4 address for host: a hostname may resolve to IPv6 first."""
    infos = pool.getaddrinfo(host, port)
    for info in infos:
        if info[0] == pool.AF_INET:
            return info[4]
    return infos[0][4]


def _open(pool, host, port, path, headers, timeout):
    sock = pool.socket(pool.AF_INET, pool.SOCK_STREAM)
    sock.settimeout(timeout)
    sock.connect(_address(pool, host, port))
    lines = [
        "GET %s HTTP/1.1" % path,
        "Host: %s" % host,
        "Connection: close",
    ]
    for name, value in headers.items():
        lines.append("%s: %s" % (name, value))
    sock.send(("\r\n".join(lines) + "\r\n\r\n").encode())
    return sock


def _parse_head(head):
    lines = head.split(b"\r\n")
    status = int(lines[0].split(b" ")[1])
    headers = {}
    for line in lines[1:]:
        if not line:
            continue
        name, _, value = line.partition(b":")
        headers[name.strip().lower().decode()] = value.strip().decode()
    return status, headers


def _head(sock):
    """Read up to the blank line; returns (head, bytes already past it)."""
    # bytearray throughout: CircuitPython rejects bytes + bytearray and
    # del bytearray[a:b].
    data = bytearray()
    chunk = bytearray(512)
    while b"\r\n\r\n" not in data:
        n = sock.recv_into(chunk)
        if not n:
            raise OSError("connection closed before response headers")
        data += chunk[:n]
        if len(data) > 4096:
            raise OSError("response headers too large")
    head, _, rest = data.partition(b"\r\n\r\n")
    return head, rest


def get(pool, host, port, path, headers=None, timeout=10, limit=65536):
    """Small response (manifest): returns (status, headers, body)."""
    sock = _open(pool, host, port, path, headers or {}, timeout)
    try:
        head, rest = _head(sock)
        status, resp_headers = _parse_head(head)
        body = bytearray()
        if "content-length" in resp_headers:
            want = int(resp_headers["content-length"])
            if want > limit:
                raise OSError("response larger than %d bytes" % limit)
            body += rest[:want]
            chunk = bytearray(512)
            while len(body) < want:
                n = sock.recv_into(chunk)
                if not n:
                    raise OSError("short read")
                body += chunk[:n]
            return status, resp_headers, bytes(body[:want])
        elif status != 304:
            body += rest
            chunk = bytearray(512)
            while True:
                n = sock.recv_into(chunk)
                if not n:
                    break
                body += chunk[:n]
                if len(body) > limit:
                    raise OSError("response larger than %d bytes" % limit)
        return status, resp_headers, bytes(body)
    finally:
        sock.close()



def get_into(pool, host, port, path, headers, buf, timeout=20):
    """Stream an asset into a preallocated buffer: (status, headers, length)."""
    sock = _open(pool, host, port, path, headers or {}, timeout)
    try:
        head, rest = _head(sock)
        status, resp_headers = _parse_head(head)
        if status != 200:
            return status, resp_headers, 0
        if "content-length" not in resp_headers:
            raise OSError("asset response has no content-length")
        want = int(resp_headers["content-length"])
        if want > len(buf):
            raise OSError("asset %d bytes exceeds buffer %d" % (want, len(buf)))
        got = min(len(rest), want)
        buf[:got] = rest[:got]
        chunk = bytearray(2048)
        while got < want:
            n = sock.recv_into(chunk)
            if not n:
                raise OSError("short read: %d of %d bytes" % (got, want))
            take = min(n, want - got)
            buf[got : got + take] = chunk[:take]
            got += take
        return status, resp_headers, got
    finally:
        sock.close()


def parse_zclip(data):
    """Parse the .zclip header. Returns a dict; frames are slices of `data`."""
    magic, version, pixel_format, width, height, frame_count = struct.unpack_from(
        "<2sBBBBH", data, 0
    )
    if magic != b"ZC":
        raise ValueError("not a .zclip: bad magic")
    if version != CLIP_VERSION:
        raise ValueError("unsupported .zclip version %d" % version)
    if pixel_format != PIXEL_FORMAT_RGB332:
        raise ValueError("unsupported pixel_format %d" % pixel_format)
    durations = list(struct.unpack_from("<%dI" % frame_count, data, HEADER_BYTES))
    offset = HEADER_BYTES + 4 * frame_count
    frame_size = width * height
    if len(data) < offset + frame_size * frame_count:
        raise ValueError("truncated .zclip")
    return {
        "width": width,
        "height": height,
        "frame_count": frame_count,
        "frame_size": frame_size,
        "data_offset": offset,
        "durations": durations,
        "duration_ms": sum(durations),
    }
