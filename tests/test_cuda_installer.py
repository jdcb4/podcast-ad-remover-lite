import hashlib
import io
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Never

import httpx
import pytest

from app.core import cuda_runtime as cuda
from app.infra.database import init_db


@pytest.fixture
def installer(isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> cuda.Manifest:
    init_db()
    monkeypatch.setattr(cuda, "prerequisites", lambda: None)

    def ample_disk(path: Path) -> SimpleNamespace:
        return SimpleNamespace(free=10 * 1024**3)

    monkeypatch.setattr(cuda.shutil, "disk_usage", ample_disk)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("nvidia/cublas/lib/a.so", b"fixture")
        z.writestr("nvidia/cudnn/lib/b.so", b"fixture")
    data = archive.getvalue()
    manifest: cuda.Manifest = {
        "ctranslate2": "fixture",
        "id": "test-bundle",
        "packages": [
            {
                "name": "test",
                "version": "1.0",
                "url": "https://files.pythonhosted.org/test.whl",
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        ],
    }
    monkeypatch.setattr(cuda, "MANIFEST", manifest)
    original = httpx.Client

    def client(*, timeout: float, follow_redirects: bool) -> httpx.Client:
        return original(
            transport=httpx.MockTransport(lambda req: httpx.Response(200, content=data)),
            timeout=timeout,
            follow_redirects=follow_redirects,
        )

    monkeypatch.setattr(cuda.httpx, "Client", client)
    return manifest


def test_verified_install_reuse_and_environment(
    installer: cuda.Manifest, monkeypatch: pytest.MonkeyPatch
) -> None:
    cuda.install_bundle()
    assert cuda.installed()

    def unexpected(**kwargs: object) -> Never:
        pytest.fail("Unexpected repeat download")

    monkeypatch.setattr(cuda.httpx, "Client", unexpected)
    cuda.install_bundle()
    assert str(cuda.bundle() / "nvidia/cudnn/lib") in cuda.worker_environment()["LD_LIBRARY_PATH"]


def test_checksum_failure_never_activates(installer: cuda.Manifest) -> None:
    installer["packages"][0]["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="checksum"):
        cuda.install_bundle()
    assert not cuda.installed()
    assert not list(cuda.root().glob("staging-*"))


def test_disk_failure_does_not_download(
    installer: cuda.Manifest, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full_disk(path: Path) -> SimpleNamespace:
        return SimpleNamespace(free=0)

    monkeypatch.setattr(cuda.shutil, "disk_usage", full_disk)
    with pytest.raises(RuntimeError, match="6 GiB"):
        cuda.install_bundle()


def test_corruption_is_detected_before_reuse(installer: cuda.Manifest) -> None:
    cuda.install_bundle()
    (cuda.bundle() / "nvidia/cublas/lib/a.so").write_bytes(b"changed")
    assert not cuda.installed(verify=True)


def test_damaged_inventory_is_treated_as_uninstalled(installer: cuda.Manifest) -> None:
    cuda.install_bundle()
    (cuda.bundle() / "inventory.json").write_text('{"missing": {}}')
    assert not cuda.installed()


def test_archive_path_escape_is_rejected(tmp_path: Path) -> None:
    p = tmp_path / "bad.whl"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("../outside", "bad")
    with pytest.raises(ValueError, match="Unsafe"):
        cuda.extract_wheel(p, tmp_path / "destination")
    assert not (tmp_path / "outside").exists()


def test_cpu_platform_rejected_before_driver_access(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cuda.platform, "machine", lambda: "aarch64")
    with pytest.raises(RuntimeError, match="x86-64"):
        cuda.prerequisites()
