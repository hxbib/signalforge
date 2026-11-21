"""Which US state a visitor is probably in, for the tax estimate. State level only.

One HTTPS GET to https://ipwho.is/<ip> per address (2 s, 64 KB, no redirects), answer kept in memory for 10
minutes. Private, loopback, reserved and malformed addresses are answered None without any network call.
The address is never logged and never written to disk; the in-memory cache is keyed by a salted digest, so the
address itself is not kept after the call returns.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import secrets
import threading
import time

from app.estimate import net
from app.estimate.states import region, valid_state

HOST = "ipwho.is"
FIELDS = "success,country_code,region_code"   # nothing finer than the state is requested
TIMEOUT_S = 2.0
MAX_BYTES = 64_000
CACHE_S = 600
RETRY_S = 60          # a failed lookup is not repeated for this long
MAX_ENTRIES = 4096

_SALT = secrets.token_bytes(16)
_cache: dict[bytes, tuple[float, dict | None]] = {}
_flights: dict[bytes, threading.Lock] = {}     # one lookup at a time per address
_lock = threading.Lock()


def public_address(ip) -> str | None:
    """Canonical text of a public internet address, else None."""
    if not isinstance(ip, str) or not 0 < len(ip.strip()) <= 45:
        return None
    try:
        address = ipaddress.ip_address(ip.strip())
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address):
        if address.scope_id:
            return None
        if address.ipv4_mapped:
            address = address.ipv4_mapped
    if (address.is_loopback or address.is_private or address.is_link_local or address.is_multicast
            or address.is_reserved or address.is_unspecified or not address.is_global):
        return None
    return str(address)


def _lookup(address: str) -> dict:
    """The lookup document for one public address. Raises on any transport or format problem."""
    status, body, _ = net.get(HOST, f"/{address}?fields={FIELDS}", timeout=TIMEOUT_S, cap=MAX_BYTES,
                              accept="application/json")
    if status != 200:
        raise net.Failed(f"HTTP {status}")
    doc = json.loads(body.decode("utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("not a lookup document")
    return doc


def region_for(ip: str | None) -> dict | None:
    """{"state": "NY", "name": "New York", "source": "ip"} when the address is located in a US state or DC,
    else None. Never raises."""
    address = public_address(ip)
    if address is None:
        return None
    key = hashlib.blake2b(address.encode(), key=_SALT, digest_size=16).digest()
    with _lock:
        flight = _flights.setdefault(key, threading.Lock())
    with flight:
        now = time.monotonic()
        with _lock:
            hit = _cache.get(key)
        if hit and now < hit[0]:
            found = hit[1]
        else:
            found, keep = None, CACHE_S
            try:
                doc = _lookup(address)
                located = doc.get("success") is True and doc.get("country_code") == "US"
                code = valid_state(doc.get("region_code")) if located else None
                found = region(code, "ip") if code else None
            except Exception:
                keep = RETRY_S
            with _lock:
                if len(_cache) >= MAX_ENTRIES:
                    expired = [k for k, (until, _) in _cache.items() if until <= now]
                    for old in expired or list(_cache)[:MAX_ENTRIES // 4]:
                        _cache.pop(old, None)
                _cache[key] = (now + keep, found)
        with _lock:
            _flights.pop(key, None)
    return dict(found) if found else None
