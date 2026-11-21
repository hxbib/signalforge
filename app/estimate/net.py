"""One bounded HTTPS GET for the estimate lane, on top of the storefront guard in app/merchants/chains.py.

Same rules as the storefront reads: the host must resolve to public addresses only, the connection is pinned to
the validated address with the certificate checked for the hostname, redirects are never followed here, the
time and the bytes read from the network are capped. Nothing is logged and nothing is written to disk.
"""
from __future__ import annotations

import http.client
import ssl
import time
import zlib


class Blocked(Exception):
    """The host is not a public https host; no request was sent."""


class Failed(Exception):
    """The read did not complete. str(exc) is a short plain reason."""


def get(host: str, path: str, *, timeout: float, cap: int, accept: str, gzip: bool = False,
        inflated_cap: int | None = None) -> tuple[int, bytes, dict]:
    """-> (status, body, headers) for one GET of https://<host><path>.

    `timeout` is the deadline for the whole exchange, counted from the call (a name lookup cannot be interrupted;
    one that overruns fails as soon as it returns). `cap` bounds the bytes read from the network; a longer body
    fails rather than being cut. The body is read only for status 200. With gzip=True a gzip-encoded body is
    accepted and inflated to at most `inflated_cap` bytes. headers: {"location", "content-type" (lower-cased)}."""
    from app.merchants import chains

    started = time.monotonic()

    def left() -> float:
        remaining = timeout - (time.monotonic() - started)
        if remaining <= 0:
            raise Failed("timeout")
        return remaining

    try:
        address = chains._resolve(host)
    except chains.Refused as exc:
        raise Blocked(str(exc)) from None
    conn = chains._PinnedHTTPS(host, address, left())
    response = None
    try:
        conn.connect()
        sock = conn.sock
        sock.settimeout(left())
        conn.request("GET", path, headers={"User-Agent": chains.UA, "Accept": accept, "Host": host,
                                           "Accept-Encoding": "gzip" if gzip else "identity"})
        response = conn.getresponse()
        headers = {"location": response.getheader("Location") or "",
                   "content-type": (response.getheader("Content-Type") or "").lower()}
        body = b""
        if response.status == 200:
            chunks, size = [], 0
            while True:
                sock.settimeout(left())
                chunk = response.read1(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size > cap:
                    raise Failed(f"response larger than {_size(cap)}")
            body = b"".join(chunks)
            encoding = (response.getheader("Content-Encoding") or "identity").strip().lower()
            if encoding == "gzip" and gzip:
                body = _inflate(body, inflated_cap or cap)
            elif encoding not in ("identity", ""):
                raise Failed("unsupported content encoding")
        return response.status, body, headers
    except chains.Refused as exc:
        raise Blocked(str(exc)) from None
    except Failed:
        raise
    except TimeoutError:
        raise Failed("timeout") from None
    except ssl.SSLError:
        raise Failed("TLS error") from None
    except (OSError, http.client.HTTPException) as exc:
        raise Failed("timeout" if "timed out" in str(exc).lower() else "network error") from None
    finally:
        if response is not None:
            response.close()
        conn.close()


def _inflate(data: bytes, cap: int) -> bytes:
    try:
        inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
        out = inflater.decompress(data, cap + 1)
    except zlib.error:
        raise Failed("damaged gzip body") from None
    if len(out) > cap or inflater.unconsumed_tail:
        raise Failed(f"page larger than {_size(cap)} once inflated")
    if not inflater.eof:
        raise Failed("damaged gzip body")
    return out


def _size(count: int) -> str:
    return f"{count // 1_000_000} MB" if count >= 1_000_000 else f"{count // 1000} KB"
