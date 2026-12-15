
import json

import pytest

from src.tools.filesystem import (
    cat,
    head,
    tail,
    grep,
    ls,
    write,
    move,
)

import httpx

from src.tools import filesystem
from src.tools.filesystem import web_fetch


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    root = tmp_path / "workspace"

    (root / "input").mkdir(parents=True)
    (root / "data").mkdir()

    monkeypatch.setenv("WORKSPACE_DIR", str(root))

    return root


def result(tool, **kwargs):
    return json.loads(tool.invoke(kwargs))


def test_cat_head_tail(workspace):
    file = workspace / "input" / "note.md"
    file.write_text(
        "first\nsecond\nthird\n",
        encoding="utf-8",
    )

    r = result(cat, path="input/note.md")
    assert r["ok"]
    assert "second" in r["content"]

    r = result(head, path="input/note.md", n=2)
    assert r["lines"] == ["first", "second"]

    r = result(tail, path="input/note.md", n=2)
    assert r["lines"] == ["second", "third"]


def test_grep(workspace):
    file = workspace / "input" / "note.md"
    file.write_text(
        "alpha\nbeta\nalpha again\n",
        encoding="utf-8",
    )

    r = result(
        grep,
        pattern="alpha",
        path="input",
        recursive=True,
        max_matches=1,
    )

    assert r["ok"]
    assert len(r["matches"]) == 1
    assert r["matches"][0]["line"] == 1
    assert r["has_more"] is True


def test_ls(workspace):
    (workspace / "input" / "note.txt").write_text(
        "Hello",
        encoding="utf-8",
    )

    r = result(ls, path="input")

    assert r["ok"]
    assert r["count"] == 1
    assert r["items"][0]["name"] == "note.txt"
    assert r["items"][0]["type"] == "file"


def test_write(workspace):
    r = result(
        write,
        path="data/catalog.json",
        content='{"documents": []}',
        mode="overwrite",
    )
    assert r["ok"]

    r = result(
        write,
        path="data/catalog.json",
        content="\n",
        mode="append",
    )
    assert r["ok"]

    content = (
        workspace / "data" / "catalog.json"
    ).read_text(encoding="utf-8")

    assert content.endswith("\n")


def test_move_and_conflict(workspace):
    source = workspace / "input" / "note.md"
    source.write_text("Original content", encoding="utf-8")

    r = result(
        move,
        source="input/note.md",
        destination="data/course/note.md",
    )

    assert r["ok"]
    assert not source.exists()

    destination = workspace / "data" / "course" / "note.md"

    assert destination.exists()
    assert destination.read_text(encoding="utf-8") == (
        "Original content"
    )

    # A second file with the same destination must not overwrite.
    second = workspace / "input" / "note.md"
    second.write_text("New content", encoding="utf-8")

    r = result(
        move,
        source="input/note.md",
        destination="data/course/note.md",
    )

    assert not r["ok"]
    assert r["error"] == "CONFLICT"

    assert second.exists()
    assert destination.read_text(encoding="utf-8") == (
        "Original content"
    )


def test_path_traversal_is_blocked(workspace, tmp_path):
    outside = tmp_path / "secret.txt"
    outside.write_text("secret", encoding="utf-8")

    r = result(cat, path="../secret.txt")

    assert not r["ok"]
    assert r["error"] == "ACCESS_DENIED"


def test_external_symlink_is_blocked(workspace, tmp_path):
    outside = tmp_path / "external.txt"
    outside.write_text("secret", encoding="utf-8")

    link = workspace / "input" / "external.txt"
    link.symlink_to(outside)

    r = result(cat, path="input/external.txt")

    assert not r["ok"]
    assert r["error"] == "ACCESS_DENIED"

def install_mock_web_client(monkeypatch, handler):
    real_client = httpx.Client
    transport = httpx.MockTransport(handler)

    # Разрешаем тестовые URL: сетевые запросы всё равно
    # перехватываются MockTransport и не уходят в интернет.
    monkeypatch.setattr(
        filesystem,
        "_validate_public_url",
        lambda url: None,
    )

    monkeypatch.setattr(
        filesystem.httpx,
        "Client",
        lambda **kwargs: real_client(
            transport=transport,
            **kwargs,
        ),
    )

    def test_web_fetch_html(workspace, monkeypatch):
        def handler(request):
            return httpx.Response(
                200,
                headers={
                    "content-type": "text/html; charset=utf-8",
                },
                content=(
                    b"<html><body>"
                    b"<h1>Hello</h1>"
                    b"<p>Visible text</p>"
                    b"<script>secret()</script>"
                    b"</body></html>"
                ),
            )

        install_mock_web_client(monkeypatch, handler)

        r = result(
            web_fetch,
            url="https://example.com/page",
        )

        assert r["ok"]
        assert r["http_status"] == 200
        assert "Hello" in r["text"]
        assert "Visible text" in r["text"]
        assert "secret" not in r["text"]
        assert r["truncated"] is False


def test_web_fetch_http_error(workspace, monkeypatch):
    def handler(request):
        return httpx.Response(
            404,
            headers={
                "content-type": "text/plain; charset=utf-8",
            },
            content=b"Page not found",
        )

    install_mock_web_client(monkeypatch, handler)

    r = result(
        web_fetch,
        url="https://example.com/missing",
    )

    assert not r["ok"]
    assert r["http_status"] == 404
    assert r["error"] == "HTTP 404"


def test_web_fetch_timeout(workspace, monkeypatch):
    def handler(request):
        raise httpx.ReadTimeout(
            "Simulated timeout",
            request=request,
        )

    install_mock_web_client(monkeypatch, handler)

    r = result(
        web_fetch,
        url="https://example.com/slow",
    )

    assert not r["ok"]
    assert "timeout" in json.dumps(r).lower()


def test_web_fetch_success(workspace, monkeypatch):
    def handler(request):
        return httpx.Response(
            200,
            headers={
                "content-type": "text/html; charset=utf-8",
            },
            content=(
                b"<html><body>"
                b"<h1>Hello</h1>"
                b"<p>Visible text</p>"
                b"<script>secret()</script>"
                b"</body></html>"
            ),
        )

    install_mock_web_client(monkeypatch, handler)

    r = result(
        web_fetch,
        url="https://example.com/page",
    )

    assert r["ok"] is True
    assert r["http_status"] == 200
    assert "Hello" in r["text"]
    assert "Visible text" in r["text"]
    assert "secret" not in r["text"]
    assert r["truncated"] is False


def test_write_cannot_modify_catalog(workspace):
    catalog = workspace / "catalog.json"
    original = '{"documents": []}'

    catalog.write_text(original, encoding="utf-8")

    r = result(
        write,
        path="catalog.json",
        content='{"documents": [{"fake": true}]}',
        mode="overwrite",
    )

    assert not r["ok"]
    assert r["error"] == "ACCESS_DENIED"

    assert catalog.read_text(encoding="utf-8") == original