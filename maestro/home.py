"""MAESTRO_HOME location, creation and configuration.

State lives outside the code, in MAESTRO_HOME (default ~/.local/share/agenticide-octopus).
Every file read here is treated as untrusted: size limited, symlinks refused,
only regular files accepted.
"""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
from pathlib import Path

DEFAULT_PORT = 8787
MAX_CONFIG_BYTES = 64 * 1024
ADAPTER_NAME_RE = re.compile(r"[a-z0-9_]{1,32}")
MAX_ADAPTERS = 32


def default_config() -> dict:
    """Return a fresh copy of the default configuration."""
    return {"adapters": [], "port": DEFAULT_PORT}


def home_dir() -> Path:
    """Return the MAESTRO_HOME path (not created). Honors the MAESTRO_HOME env var."""
    raw = os.environ.get("MAESTRO_HOME", "").strip()
    if raw and "\x00" not in raw:
        return Path(raw).expanduser().absolute()
    return Path.home() / ".local" / "share" / "agenticide-octopus"


def _owner_ok(st) -> bool:
    getuid = getattr(os, "getuid", None)
    return getuid is None or st.st_uid == getuid()


def verify_private_dir(path: Path) -> None:
    """Raise ValueError unless path is a real directory, owned by us, with no group or other bits.

    Never changes anything: an existing directory with a loose mode is refused,
    not silently tightened.
    """
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise ValueError(f"directory does not exist: {path}") from None
    except OSError as exc:
        raise ValueError(f"cannot inspect {path} ({exc.__class__.__name__})") from None
    if stat.S_ISLNK(st.st_mode):
        raise ValueError(f"refusing symlinked directory: {path}")
    if not stat.S_ISDIR(st.st_mode):
        raise ValueError(f"not a directory: {path}")
    if not _owner_ok(st):
        raise ValueError(f"{path} is owned by another user, refusing to use it")
    mode = stat.S_IMODE(st.st_mode)
    if mode & 0o077:
        raise ValueError(
            f"{path} has mode {oct(mode)}, other users can reach it; run `chmod 700 {path}` and retry"
        )


def _make_private_dir(path: Path) -> None:
    """Create path with mode 0700, or verify an existing one (never a symlink, never chmodded).

    Only a directory created by this call is chmodded to 0700. An existing
    directory must already be private and owned by the current user.
    """
    path = Path(path)
    try:
        os.lstat(path)
        exists = True
    except FileNotFoundError:
        exists = False
    except OSError as exc:
        raise ValueError(f"cannot inspect {path} ({exc.__class__.__name__})") from None
    if not exists:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            pass  # created concurrently; verified below
        else:
            os.chmod(path, 0o700)
    verify_private_dir(path)


def path_is_indirect(path: Path) -> bool:
    """True when some component of path is a symlink (resolve differs from absolute)."""
    p = Path(path)
    try:
        return p.resolve() != p.absolute()
    except OSError:
        return True


def ensure_home() -> Path:
    """Create MAESTRO_HOME and its tickets directory with mode 0700 and return the home path.

    Raises ValueError when an existing directory is a symlink, not a directory,
    owned by another user or reachable by group or others.
    """
    home = home_dir()
    _make_private_dir(home)
    _make_private_dir(home / "tickets")
    return home


def read_small_file(path: Path, limit: int) -> bytes:
    """Read a regular file of at most `limit` bytes without following symlinks.

    Raises ValueError for symlinks, non regular files (FIFOs, devices, directories)
    and oversized files. Raises FileNotFoundError when the file does not exist.
    """
    path = Path(path)
    if path.is_symlink():
        raise ValueError("refusing symlink")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise ValueError(f"cannot open file ({exc.__class__.__name__})") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("not a regular file")
        if st.st_size > limit:
            raise ValueError(f"file too large ({st.st_size} bytes, limit {limit})")
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, limit + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > limit:
                raise ValueError(f"file too large (limit {limit})")
        return b"".join(chunks)
    finally:
        os.close(fd)


def _reject_constant(name: str):
    raise ValueError(f"invalid JSON constant {name}")


def parse_json(data: bytes):
    """Strict JSON parse of untrusted bytes: UTF-8 only, no NaN or Infinity, depth safe."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("not valid UTF-8") from None
    try:
        return json.loads(text, parse_constant=_reject_constant)
    except RecursionError:
        raise ValueError("JSON nested too deeply") from None
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON at line {exc.lineno}") from None


def unsafe_reason(path) -> str:
    """Why a data folder must not be read, or "" when it is private or simply absent.

    Checked on every read, not only at start up: permissions can change while the server runs.
    """
    if not os.path.lexists(path):
        return ""
    try:
        verify_private_dir(Path(path))
    except ValueError as exc:
        return str(exc)
    return ""


def read_config_raw(home: Path | None = None):
    """Return the raw parsed config.json, None when missing. Raises ValueError when unusable."""
    base = Path(home) if home is not None else home_dir()
    reason = unsafe_reason(base)
    if reason:
        raise ValueError(reason)
    try:
        raw = parse_json(read_small_file(base / "config.json", MAX_CONFIG_BYTES))
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ValueError(f"cannot read config.json ({exc.__class__.__name__})") from None
    if not isinstance(raw, dict):
        raise ValueError("config.json is not a JSON object")
    return raw


def write_config(home: Path, cfg: dict) -> Path:
    """Atomically write config.json (0600) through a random temp file, never following symlinks."""
    home = Path(home)
    verify_private_dir(home)
    target = home / "config.json"
    try:
        if stat.S_ISLNK(os.lstat(target).st_mode):
            raise ValueError("config.json is a symlink, refusing to replace it")
    except FileNotFoundError:
        pass
    payload = (json.dumps(cfg, indent=2) + "\n").encode("utf-8")
    fd, tmp = tempfile.mkstemp(prefix=".tmp-config-", suffix=".json", dir=home)
    try:
        try:
            os.fchmod(fd, 0o600)
        except (AttributeError, OSError):
            pass
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return target


def config(home: Path | None = None) -> dict:
    """Load MAESTRO_HOME/config.json. A missing or broken file (or field) gives defaults."""
    cfg = default_config()
    base = Path(home) if home is not None else home_dir()
    if unsafe_reason(base):
        return cfg
    try:
        raw = parse_json(read_small_file(base / "config.json", MAX_CONFIG_BYTES))
    except (OSError, ValueError):
        return cfg
    if not isinstance(raw, dict):
        return cfg
    adapters = raw.get("adapters")
    if isinstance(adapters, list):
        clean = []
        for name in adapters[:MAX_ADAPTERS]:
            if isinstance(name, str) and ADAPTER_NAME_RE.fullmatch(name) and name not in clean:
                clean.append(name)
        cfg["adapters"] = clean
    port = raw.get("port")
    if isinstance(port, int) and not isinstance(port, bool) and 1024 <= port <= 65535:
        cfg["port"] = port
    return cfg
