
from __future__ import annotations

import ipaddress
import json
import os
import socket
from pathlib import Path
from typing import Literal
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from langchain_core.tools import tool
import hashlib


# --------------------------------------------------
# Configuration
# --------------------------------------------------

DEFAULT_WORKSPACE = (
    Path(__file__).resolve().parents[2] / "workspace"
)

MAX_FILE_BYTES = 1024 * 1024
MAX_OUTPUT_CHARS = 12_000
MAX_WEB_BYTES = 512 * 1024
MAX_GREP_MATCHES = 1000
MAX_REDIRECTS = 5


# --------------------------------------------------
# Common helpers
# --------------------------------------------------

def _result(ok: bool, **kwargs) -> str:
    """Return a unified JSON result for every tool."""
    return json.dumps(
        {"ok": ok, **kwargs},
        ensure_ascii=False,
    )


def _root() -> Path:
    """Return the resolved workspace directory."""
    root = Path(
        os.getenv("WORKSPACE_DIR", str(DEFAULT_WORKSPACE))
    ).expanduser().resolve()

    root.mkdir(parents=True, exist_ok=True)
    return root


def _inside(path: Path, root: Path) -> bool:
    """Check whether path belongs to root."""
    return path == root or path.is_relative_to(root)


def _safe_path(raw_path: str) -> Path:
    """
    Resolve a user path and reject anything outside workspace.

    Absolute paths are accepted only when they belong to
    the workspace. Symlinks are resolved before checking.
    """
    if not raw_path or "\x00" in raw_path:
        raise ValueError("Empty or invalid path")

    root = _root()
    candidate = Path(raw_path).expanduser()

    if not candidate.is_absolute():
        candidate = root / candidate

    resolved = candidate.resolve(strict=False)

    if not _inside(resolved, root):
        raise PermissionError(
            "Access outside workspace is forbidden"
        )

    relative = resolved.relative_to(root)

    if relative.parts and relative.parts[0] == "staging":
        raise PermissionError(
            "staging is reserved for test fixtures"
        )

    return resolved


def _relative(path: Path) -> str:
    """Return a path relative to workspace."""
    return path.relative_to(_root()).as_posix()


def _existing_file(raw_path: str) -> Path:
    path = _safe_path(raw_path)

    if not path.exists():
        raise FileNotFoundError(
            f"File not found: {_relative(path)}"
        )

    if not path.is_file():
        raise ValueError("Path must point to a file")

    return path


def _read_text(path: Path) -> str:
    """Read a bounded UTF-8 text file."""
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError(
            f"File exceeds {MAX_FILE_BYTES} bytes"
        )

    return path.read_text(encoding="utf-8")


def _error(exc: Exception) -> str:
    """Convert an exception into a controlled tool result."""
    if isinstance(exc, PermissionError):
        code = "ACCESS_DENIED"
    elif isinstance(exc, FileNotFoundError):
        code = "NOT_FOUND"
    elif isinstance(exc, UnicodeDecodeError):
        code = "INVALID_UTF8"
    elif isinstance(exc, FileExistsError):
        code = "CONFLICT"
    elif isinstance(exc, ValueError):
        code = "INVALID_ARGUMENT"
    else:
        code = "TOOL_ERROR"

    return _result(
        False,
        error=code,
        message=str(exc),
    )


# --------------------------------------------------
# 1. cat
# --------------------------------------------------

@tool("cat")
def cat(path: str) -> str:
    """Read a UTF-8 text file inside workspace."""
    try:
        file_path = _existing_file(path)
        content = _read_text(file_path)

        content_hash = hashlib.sha256(
            file_path.read_bytes()
        ).hexdigest()

        truncated = len(content) > MAX_OUTPUT_CHARS

        return _result(
            True,
            path=_relative(file_path),
            content=content[:MAX_OUTPUT_CHARS],
            content_hash=content_hash,
            truncated=truncated,
        )

    except Exception as exc:
        return _error(exc)


# --------------------------------------------------
# 2. head
# --------------------------------------------------

@tool("head")
def head(path: str, n: int) -> str:
    """Read the first n lines of a text file."""
    try:
        if isinstance(n, bool) or not 1 <= n <= 10000:
            raise ValueError("n must be between 1 and 10000")

        file_path = _existing_file(path)
        lines = _read_text(file_path).splitlines()

        return _result(
            True,
            path=_relative(file_path),
            lines=lines[:n],
            total_lines=len(lines),
        )

    except Exception as exc:
        return _error(exc)


# --------------------------------------------------
# 3. tail
# --------------------------------------------------

@tool("tail")
def tail(path: str, n: int) -> str:
    """Read the last n lines of a text file."""
    try:
        if isinstance(n, bool) or not 1 <= n <= 10000:
            raise ValueError("n must be between 1 and 10000")

        file_path = _existing_file(path)
        lines = _read_text(file_path).splitlines()

        return _result(
            True,
            path=_relative(file_path),
            lines=lines[-n:],
            total_lines=len(lines),
        )

    except Exception as exc:
        return _error(exc)


# --------------------------------------------------
# 4. grep
# --------------------------------------------------

def _iter_files(directory: Path, recursive: bool):
    """Iterate regular files without following symlinked directories."""
    root = _root()

    if not recursive:
        for item in sorted(
            directory.iterdir(),
            key=lambda p: p.name.casefold(),
        ):
            try:
                resolved = item.resolve()

                if _inside(resolved, root) and resolved.is_file():
                    yield resolved

            except (OSError, RuntimeError):
                continue

        return

    for current, dirs, files in os.walk(
        directory,
        followlinks=False,
    ):
        current_path = Path(current)

        dirs[:] = sorted(
            name for name in dirs
            if not (current_path / name).is_symlink()
            and _inside(
                (current_path / name).resolve(),
                root,
            )
        )

        for name in sorted(files):
            item = current_path / name

            try:
                resolved = item.resolve()

                if _inside(resolved, root) and resolved.is_file():
                    yield resolved

            except (OSError, RuntimeError):
                continue


@tool("grep")
def grep(
    pattern: str,
    path: str,
    recursive: bool = False,
    max_matches: int = 100,
) -> str:
    """Search for a literal substring in a file or directory."""
    try:
        if not pattern:
            raise ValueError("pattern must not be empty")

        if not 1 <= max_matches <= MAX_GREP_MATCHES:
            raise ValueError(
                f"max_matches must be between 1 and "
                f"{MAX_GREP_MATCHES}"
            )

        target = _safe_path(path)

        if not target.exists():
            raise FileNotFoundError(path)

        if target.is_file():
            files = [target]
        elif target.is_dir():
            files = _iter_files(target, recursive)
        else:
            raise ValueError("Unsupported path type")

        matches = []
        has_more = False
        skipped_files = 0

        for file_path in files:
            try:
                for number, line in enumerate(
                    _read_text(file_path).splitlines(),
                    start=1,
                ):
                    if pattern in line:
                        if len(matches) >= max_matches:
                            has_more = True
                            break

                        matches.append({
                            "path": _relative(file_path),
                            "line": number,
                            "text": line[:500],
                        })

                if has_more:
                    break

            except (UnicodeDecodeError, ValueError, OSError):
                skipped_files += 1

        return _result(
            True,
            matches=matches,
            has_more=has_more,
            skipped_files=skipped_files,
        )

    except Exception as exc:
        return _error(exc)


# --------------------------------------------------
# 5. ls
# --------------------------------------------------

@tool("ls")
def ls(path: str) -> str:
    """List one directory level with file types and sizes."""
    try:
        directory = _safe_path(path)

        if not directory.exists():
            raise FileNotFoundError(path)

        if not directory.is_dir():
            raise ValueError("Path must point to a directory")

        root = _root()
        items = []

        for item in sorted(
            directory.iterdir(),
            key=lambda p: p.name.casefold(),
        ):
            if directory == root and item.name == "staging":
                continue
            try:
                if item.is_symlink():
                    resolved = item.resolve()

                    if not _inside(resolved, root):
                        items.append({
                            "name": item.name,
                            "type": "blocked_symlink",
                            "size_bytes": None,
                        })
                        continue

                resolved = item.resolve()

                if not _inside(resolved, root):
                    continue

                if resolved.is_dir():
                    item_type = "directory"
                    size = 0
                elif resolved.is_file():
                    item_type = "file"
                    size = resolved.stat().st_size
                else:
                    item_type = "other"
                    size = 0

                items.append({
                    "name": item.name,
                    "type": item_type,
                    "size_bytes": size,
                })

            except (OSError, RuntimeError):
                continue

        return _result(
            True,
            path=_relative(directory),
            items=items,
            count=len(items),
        )

    except Exception as exc:
        return _error(exc)


# --------------------------------------------------
# 6. write
# --------------------------------------------------

@tool("write")
def write(
    path: str,
    content: str,
    mode: Literal["overwrite", "append"] = "overwrite",
) -> str:
    """Write UTF-8 text inside workspace in overwrite or append mode."""
    try:
        if len(content.encode("utf-8")) > MAX_FILE_BYTES:
            raise ValueError("Content exceeds maximum file size")

        file_path = _safe_path(path)

        # catalog.json is managed only by catalog tools.
        catalog_path = (_root() / "catalog.json").resolve(
            strict=False
        )

        if file_path == catalog_path:
            raise PermissionError(
                "Direct modification of catalog.json is forbidden. "
                "Use register_document or update_document_catalog."
            )

        file_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        # Resolve again after creating parent directories.
        file_path = _safe_path(path)

        if mode not in ("overwrite", "append"):
            raise ValueError("Invalid write mode")

        if file_path.exists() and file_path.is_dir():
            raise ValueError("Target must be a file")

        if mode == "overwrite":
            file_path.write_text(
                content,
                encoding="utf-8",
            )
        else:
            with file_path.open("a", encoding="utf-8") as f:
                f.write(content)

        return _result(
            True,
            path=_relative(file_path),
            mode=mode,
            size_bytes=file_path.stat().st_size,
        )

    except Exception as exc:
        return _error(exc)


# --------------------------------------------------
# 7. move
# --------------------------------------------------

def _is_under(path: Path, folder: Path) -> bool:
    return path == folder or path.is_relative_to(folder)


@tool("move")
def move(source: str, destination: str) -> str:
    """
    Move a file from input to data or between data folders.

    Existing destination files are never silently overwritten.
    """
    try:
        root = _root()

        source_path = _safe_path(source)
        destination_path = _safe_path(destination)

        input_dir = _safe_path("input")
        data_dir = _safe_path("data")

        if not source_path.exists():
            raise FileNotFoundError(source)

        if source_path.is_dir() or not source_path.is_file():
            raise ValueError("Source must be a regular file")

        if not (
            _is_under(source_path, input_dir)
            or _is_under(source_path, data_dir)
        ):
            raise PermissionError(
                "Source must be inside input or data"
            )

        if not _is_under(destination_path, data_dir):
            raise PermissionError(
                "Destination must be inside data"
            )

        # If destination is an existing directory,
        # preserve the original filename.
        if destination_path.exists() and destination_path.is_dir():
            destination_path = destination_path / source_path.name

        if source_path == destination_path:
            raise ValueError("Source and destination are identical")

        destination_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        destination_path = _safe_path(
            str(destination_path)
        )

        if not _is_under(destination_path, data_dir):
            raise PermissionError(
                "Destination escaped data directory"
            )

        if destination_path.exists():
            raise FileExistsError(
                f"Destination already exists: "
                f"{_relative(destination_path)}"
            )

        # Hard-link first: unlike os.rename on Linux,
        # os.link fails when the destination already exists.
        # Then unlink the old name.
        os.link(
            source_path,
            destination_path,
            follow_symlinks=False,
        )

        try:
            source_path.unlink()
        except Exception:
            destination_path.unlink(missing_ok=True)
            raise

        return _result(
            True,
            source=_relative(source_path),
            destination=_relative(destination_path),
            moved=True,
        )

    except Exception as exc:
        return _error(exc)


# --------------------------------------------------
# 8. web_fetch
# --------------------------------------------------

def _validate_public_url(url: str) -> None:
    """Allow only HTTP(S) destinations resolving to public IPs."""
    parsed = urlsplit(url)

    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Only HTTP and HTTPS are supported")

    hostname = parsed.hostname

    if not hostname:
        raise ValueError("URL has no hostname")

    if hostname.lower() in {"localhost", "localhost.localdomain"}:
        raise PermissionError("Local addresses are forbidden")

    try:
        addresses = socket.getaddrinfo(
            hostname,
            parsed.port or (443 if parsed.scheme == "https" else 80),
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as exc:
        raise ValueError(f"DNS resolution failed: {exc}") from exc

    for address in addresses:
        ip = ipaddress.ip_address(address[4][0].split("%")[0])

        if not ip.is_global:
            raise PermissionError(
                "Private or reserved network destinations are forbidden"
            )


@tool("web_fetch")
def web_fetch(url: str) -> str:
    """Fetch a public HTML or text page with size and timeout limits."""
    try:
        original_url = url
        current_url = url

        timeout = httpx.Timeout(
            connect=5.0,
            read=15.0,
            write=5.0,
            pool=5.0,
        )

        with httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
            headers={"User-Agent": "ITMO-Agent-Lab/1.0"},
        ) as client:

            for redirect_count in range(MAX_REDIRECTS + 1):
                _validate_public_url(current_url)

                with client.stream("GET", current_url) as response:
                    status = response.status_code

                    if status in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location")

                        if not location:
                            raise ValueError(
                                "Redirect without Location header"
                            )

                        if redirect_count == MAX_REDIRECTS:
                            raise ValueError("Too many redirects")

                        current_url = urljoin(current_url, location)
                        continue

                    content_type = response.headers.get(
                        "content-type",
                        "",
                    ).lower()

                    if not (
                        content_type.startswith("text/")
                        or "application/json" in content_type
                        or "application/xml" in content_type
                    ):
                        raise ValueError(
                            f"Unsupported content type: {content_type}"
                        )

                    chunks = []
                    total = 0
                    truncated = False

                    for chunk in response.iter_bytes():
                        remaining = MAX_WEB_BYTES - total

                        if len(chunk) > remaining:
                            chunks.append(chunk[:remaining])
                            total += remaining
                            truncated = True
                            break

                        chunks.append(chunk)
                        total += len(chunk)

                    encoding = response.encoding or "utf-8"
                    text = b"".join(chunks).decode(
                        encoding,
                        errors="replace",
                    )

                    if "text/html" in content_type:
                        soup = BeautifulSoup(text, "html.parser")

                        for tag in soup(
                            ["script", "style", "noscript"]
                        ):
                            tag.decompose()

                        text = soup.get_text(
                            separator=" ",
                            strip=True,
                        )

                    output_truncated = len(text) > MAX_OUTPUT_CHARS

                    return _result(
                        status < 400,
                        original_url=original_url,
                        final_url=current_url,
                        http_status=status,
                        text=text[:MAX_OUTPUT_CHARS],
                        truncated=(
                            truncated or output_truncated
                        ),
                        error=(
                            None if status < 400
                            else f"HTTP {status}"
                        ),
                    )

        raise ValueError("Unable to fetch the page")

    except Exception as exc:
        return _error(exc)


# --------------------------------------------------
# Tool collection
# --------------------------------------------------

FILE_TOOLS = [
    cat,
    head,
    tail,
    grep,
    ls,
    write,
    move,
    web_fetch,
]
