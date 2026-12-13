"""Download a file once, with a size check, so a cut-off transfer never looks like a finished one."""
from pathlib import Path

import httpx


def fetch_once(url: str, dest: Path, timeout: float = 600) -> Path:
    """Stream url to dest unless dest already exists. Writes to a .part file and renames at the end."""
    if dest.exists() and dest.stat().st_size > 0:
        print(f"Using cached {dest.name}")
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    print(f"Downloading {url}")
    with httpx.stream("GET", url, timeout=timeout, follow_redirects=True) as r:
        r.raise_for_status()
        expected = int(r.headers.get("content-length", 0))
        got = 0
        with open(part, "wb") as fh:
            for chunk in r.iter_bytes(1 << 20):
                fh.write(chunk)
                got += len(chunk)
    if expected and got != expected:
        part.unlink(missing_ok=True)
        raise IOError(f"{url}: got {got} bytes, expected {expected}. Run it again.")
    part.rename(dest)
    print(f"Saved {dest.name} ({got / 1e6:.0f} MB)")
    return dest
