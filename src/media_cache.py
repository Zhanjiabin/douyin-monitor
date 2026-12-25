"""Persist public Douyin thumbnails. Never proxy arbitrary URLs from web requests."""
import hashlib
import os
import re
from urllib.parse import urlparse
from concurrent.futures import ThreadPoolExecutor
import requests
from config import DATA_DIR

MEDIA_DIR = DATA_DIR / "media"
SAFE_NAME = re.compile(r"[a-f0-9]{64}\.(?:jpg|png|webp)$")
_EPOCH = 0


def media_path(name):
    return MEDIA_DIR / name if SAFE_NAME.fullmatch(name) else None


def cache_token():
    try:
        mtime = MEDIA_DIR.stat().st_mtime_ns
    except OSError:
        mtime = 0
    return (str(MEDIA_DIR), _EPOCH, mtime)


def cached_lookup():
    """Scan MEDIA_DIR once to resolve many URLs without per-item stat() calls."""
    order = {'jpg': 0, 'png': 1, 'webp': 2}
    best = {}
    try:
        with os.scandir(MEDIA_DIR) as entries:
            for entry in entries:
                name = entry.name
                if not SAFE_NAME.fullmatch(name) or not entry.is_file():
                    continue
                stem, ext = name.rsplit('.', 1)
                prev = best.get(stem)
                if prev is None or order[ext] < order[prev[1]]:
                    best[stem] = (f'/media/{name}', ext)
    except OSError:
        return {}
    return {stem: path for stem, (path, _) in best.items()}


def cached_from_lookup(url, lookup):
    if not url or not isinstance(url, str) or not lookup:
        return None
    return lookup.get(hashlib.sha256(url.encode()).hexdigest())


def cached_image(url):
    """Resolve an already saved image without starting a download."""
    if not url or not isinstance(url, str):
        return None
    key = hashlib.sha256(url.encode()).hexdigest()
    for ext in ('jpg', 'png', 'webp'):
        if (MEDIA_DIR / f'{key}.{ext}').is_file():
            return f'/media/{key}.{ext}'
    return None


def cache_image(url):
    if isinstance(url, (list, tuple)):
        # Providers put HEIC first and browser-compatible JPEG second. Reuse
        # any cached variant before trying the bounded list of alternatives.
        candidates=list(dict.fromkeys(v for v in url if isinstance(v,str)))[:6]
        for candidate in candidates:
            if saved:=cached_image(candidate):
                return saved
        return next((saved for candidate in candidates if (saved:=cache_image(candidate))),None)
    if not url:
        return None
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not any(host.endswith("." + d) for d in ("douyinpic.com", "byteimg.com", "ibytedtos.com")):
        return None
    key = hashlib.sha256(url.encode()).hexdigest()
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    saved = cached_image(url)
    if saved:
        return saved
    try:
        with requests.get(url, timeout=(5, 10), stream=True, allow_redirects=False) as response:
            if response.status_code != 200:
                return None
            raw = bytearray()
            for chunk in response.iter_content(32768):
                raw.extend(chunk)
                if len(raw) > 3_000_000:
                    return None
            ext = "jpg" if raw.startswith(b'\xff\xd8\xff') else "png" if raw.startswith(b'\x89PNG\r\n\x1a\n') else "webp" if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP' else None
            if not ext:
                return None
            target = MEDIA_DIR / f"{key}.{ext}"
            temporary = target.with_suffix(".part")
            temporary.write_bytes(raw)
            temporary.replace(target)
            global _EPOCH
            _EPOCH += 1
            return f"/media/{target.name}"
    except (requests.RequestException, OSError):
        return None


def cache_images(urls):
    unique = list(dict.fromkeys(tuple(u) if isinstance(u,list) else u for u in urls if u))
    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(zip(unique, pool.map(cache_image, unique)))
