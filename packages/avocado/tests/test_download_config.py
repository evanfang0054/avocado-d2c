
"""Opt-in image download: default off (no disk writes), config/CLI/env switch."""
from __future__ import annotations

from pathlib import Path

import avocado.paths as paths
from avocado.api.figma import FigmaClient, FigmaNodeRef


def _resp(content: bytes = b"img-bytes"):
    return type(
        "R",
        (),
        {
            "raise_for_status": lambda self: None,
            "content": content,
        },
    )()


# ── config resolution ────────────────────────────────────────────────────────


def test_resolve_download_images_default_false(monkeypatch) -> None:
    monkeypatch.delenv("AVOCADO_DOWNLOAD_IMAGES", raising=False)
    monkeypatch.setattr(paths, "load_user_config", lambda: {})
    assert paths.resolve_download_images() is False


def test_resolve_download_images_cli_flag_wins(monkeypatch) -> None:
    monkeypatch.setenv("AVOCADO_DOWNLOAD_IMAGES", "0")
    monkeypatch.setattr(paths, "load_user_config", lambda: {"download_images": False})
    assert paths.resolve_download_images(True) is True
    assert paths.resolve_download_images(False) is False


def test_resolve_download_images_env_over_config(monkeypatch) -> None:
    monkeypatch.setattr(paths, "load_user_config", lambda: {"download_images": False})
    monkeypatch.setenv("AVOCADO_DOWNLOAD_IMAGES", "1")
    assert paths.resolve_download_images() is True
    monkeypatch.setenv("AVOCADO_DOWNLOAD_IMAGES", "off")
    assert paths.resolve_download_images() is False


def test_resolve_download_images_from_config(monkeypatch) -> None:
    monkeypatch.delenv("AVOCADO_DOWNLOAD_IMAGES", raising=False)
    monkeypatch.setattr(paths, "load_user_config", lambda: {"download_images": True})
    assert paths.resolve_download_images() is True


def test_resolve_images_dir_cli_and_config(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(paths, "load_user_config", lambda: {"images_dir": str(tmp_path / "cfg")})
    assert paths.resolve_images_dir() == tmp_path / "cfg"
    assert paths.resolve_images_dir(tmp_path / "cli") == tmp_path / "cli"


# ── client behaviour ─────────────────────────────────────────────────────────


def _client(tmp_path: Path, *, download_images: bool) -> tuple[FigmaClient, list[str]]:
    client = FigmaClient(
        token="dummy",
        download_images=download_images,
        images_dir=tmp_path / "images",
    )
    downloads: list[str] = []

    def fake_get(url, **kw):
        downloads.append(url)
        return _resp()

    client._session.get = fake_get  # type: ignore[assignment]
    return client, downloads


def test_get_image_default_returns_url_without_download(tmp_path: Path) -> None:
    client, downloads = _client(tmp_path, download_images=False)
    ref = FigmaNodeRef(file_key="FILE1", node_id="1:1")
    client._get = lambda path, **kw: {"images": {"1:1": "https://cdn.example/x.svg"}}  # type: ignore[assignment]

    url = client.get_image(ref, format="svg")

    assert url == "https://cdn.example/x.svg"
    assert downloads == []
    assert not (tmp_path / "images").exists()


def test_get_image_downloads_when_enabled(tmp_path: Path) -> None:
    client, downloads = _client(tmp_path, download_images=True)
    ref = FigmaNodeRef(file_key="FILE1", node_id="1:1")
    client._get = lambda path, **kw: {"images": {"1:1": "https://cdn.example/x.svg"}}  # type: ignore[assignment]

    url = client.get_image(ref, format="svg")

    assert url.startswith(str(tmp_path / "images"))
    assert Path(url).exists()
    assert downloads == ["https://cdn.example/x.svg"]


def test_get_image_fills_default_returns_urls(tmp_path: Path) -> None:
    client, downloads = _client(tmp_path, download_images=False)
    client._get = lambda path, **kw: {"meta": {"images": {"ref1": "https://cdn.example/a.png"}}}  # type: ignore[assignment]

    fills = client.get_image_fills("FILE1")

    assert fills == {"ref1": "https://cdn.example/a.png"}
    assert downloads == []
    assert not (tmp_path / "images").exists()


def test_get_image_fills_downloads_when_enabled(tmp_path: Path) -> None:
    client, downloads = _client(tmp_path, download_images=True)
    client._get = lambda path, **kw: {"meta": {"images": {"ref1": "https://cdn.example/a.png"}}}  # type: ignore[assignment]

    fills = client.get_image_fills("FILE1")

    assert Path(fills["ref1"]).exists()
    assert downloads == ["https://cdn.example/a.png"]


def test_image_batch_default_returns_urls(tmp_path: Path) -> None:
    client, downloads = _client(tmp_path, download_images=False)
    client._get = lambda path, **kw: {"images": {"2:2": "https://cdn.example/b.png"}}  # type: ignore[assignment]

    result = client.get_image_batch("FILE1", ["2:2"], format="png")

    assert result == {"2:2": "https://cdn.example/b.png"}
    assert downloads == []


def test_image_batch_downloads_when_enabled(tmp_path: Path) -> None:
    client, downloads = _client(tmp_path, download_images=True)
    client._get = lambda path, **kw: {"images": {"2:2": "https://cdn.example/b.png"}}  # type: ignore[assignment]

    result = client.get_image_batch("FILE1", ["2:2"], format="png")

    assert Path(result["2:2"]).exists()
    assert downloads == ["https://cdn.example/b.png"]



def test_fills_download_honours_needed_refs(tmp_path: Path) -> None:
    """Only fills referenced by the page are persisted; others keep the URL."""
    client, downloads = _client(tmp_path, download_images=True)
    client._get = lambda path, **kw: {  # type: ignore[assignment]
        "meta": {
            "images": {
                "used": "https://cdn.example/used.png",
                "unused": "https://cdn.example/unused.png",
            }
        }
    }
    client.set_needed_image_fill_refs({"used"})

    fills = client.get_image_fills("FILE1")

    assert Path(fills["used"]).exists()
    assert fills["unused"] == "https://cdn.example/unused.png"
    assert downloads == ["https://cdn.example/used.png"]
