"""Check repository and release contracts independently of maintainer prose."""
import shutil
import subprocess
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
import yaml
from PIL import Image
from astrbot_plugin_friend_card.main import PLUGIN_NAME, PLUGIN_VERSION


ROOT = Path(__file__).resolve().parents[1]


def test_published_identity_version_and_attribution_agree():
    metadata = yaml.safe_load((ROOT / "metadata.yaml").read_text(encoding="utf-8"))
    assert metadata["name"] == PLUGIN_NAME
    assert metadata["version"] == PLUGIN_VERSION
    for name in ("README.md", "README.en.md"):
        readme = (ROOT / name).read_text(encoding="utf-8")
        assert f"**{PLUGIN_VERSION}**" in readme
        for asset in ("assets/intro.webp", "assets/friend-card-release.webp"):
            assert f"]({asset})" in readme and (ROOT / asset).is_file()
    assert f"# {PLUGIN_VERSION}" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()[0]
    assert "Copyright (c) 2026 Sham1k0" in (ROOT / "LICENSE").read_text(encoding="utf-8")


@pytest.mark.skipif(not (ROOT / ".git").exists() or not shutil.which("git"),
                    reason="release archive verification requires a Git checkout")
def test_git_release_archive_stays_installable():
    archive = subprocess.run(
        ["git", "archive", "--format=zip", f"--prefix={PLUGIN_NAME}/", "HEAD"],
        cwd=ROOT, check=True, capture_output=True,
    ).stdout
    assert len(archive) <= 16 * 1024**2
    with ZipFile(BytesIO(archive)) as package:
        assert package.testzip() is None
        paths = {p.removeprefix(f"{PLUGIN_NAME}/") for p in package.namelist()}
        assert {
            "main.py", "metadata.yaml", "_conf_schema.json", "requirements.txt",
            "logo.png", "LICENSE", "docs/user/rice-factory.md", "pages/dashboard/index.html",
            "templates/checkin_themes/default/banner.html",
            "templates/checkin_themes/default/fonts/NotoSansTC-banner.woff2",
            "assets/intro.webp", "assets/friend-card-release.webp",
        } <= paths
        assert not any(p.startswith(("Progress/", "data/")) for p in paths)
        assert not {
            "templates/checkin_themes/default/fonts/NotoSansTC-banner.ttf",
            "templates/checkin_themes/default/fonts/LXGWWenKaiLite-GB2312.woff2",
        } & paths
        assert not any(p.endswith(("/preview.png", "/preview.webp")) for p in paths)
        for source in ("assets/intro.png", "assets/friend-card-release.png",
                       "templates/checkin_themes/default/ocean-banner.png"):
            assert source not in paths and source.removesuffix(".png") + ".webp" in paths
        assert not any(
            p.startswith(("assets/card-backgrounds/", "assets/achievements/")) and p.endswith(".png")
            for p in paths
        )


def test_release_webp_assets_are_valid():
    for folder in ("assets/card-backgrounds", "assets/achievements", "templates/checkin_themes"):
        for release in (ROOT / folder).rglob("*.webp"):
            with Image.open(release) as exported:
                assert exported.format == "WEBP"
                if folder == "assets/card-backgrounds":
                    assert exported.size == (2172, 724)
                exported.verify()
