"""UI typography: two self-hosted families, heading and body rules, packaging."""
from pathlib import Path
import re
import zipfile

from fastapi.testclient import TestClient

import verireq
from verireq.app import app

ROOT = Path(__file__).resolve().parent.parent
HTML_PATH = ROOT / "verireq" / "static" / "index.html"
FONTS = ROOT / "verireq" / "static" / "fonts"
FONT_FILES = ("FunnelDisplay.woff2", "HostGrotesk.woff2")
FORBIDDEN_FAMILIES = (
    "Big Shoulders",
    "Hanken Grotesk",
    "Inter",
    "Geist",
    "Roboto",
    "Arial",
    "Space Grotesk",
    "Sora",
    "Instrument Serif",
    "Fraunces",
    "Bricolage Grotesque",
    "Newsreader",
    "system-ui",
    "Segoe UI",
    "ui-monospace",
    "monospace",
)


def _html() -> str:
    return HTML_PATH.read_text(encoding="utf-8")


def test_self_hosted_font_files_are_present():
    for name in FONT_FILES:
        path = FONTS / name
        assert path.is_file(), name
        assert path.stat().st_size > 10_000, name
        assert path.read_bytes()[:4] == b"wOF2", name
    assert (FONTS / "FunnelDisplay-OFL.txt").is_file()
    assert (FONTS / "HostGrotesk-OFL.txt").is_file()
    leftover = [p.name for p in FONTS.iterdir() if "BigShoulders" in p.name or "HankenGrotesk" in p.name]
    assert leftover == []


def test_css_declares_only_the_two_project_families():
    html = _html()
    assert "fonts.googleapis.com" not in html
    assert "fonts.gstatic.com" not in html
    assert "@font-face" in html
    assert 'font-family: "Funnel Display"' in html
    assert 'font-family: "Host Grotesk"' in html
    assert "--font-heading:" in html and "--font-body:" in html
    assert "var(--font-heading)" in html
    assert "var(--font-body)" in html
    assert "/fonts/FunnelDisplay.woff2" in html
    assert "/fonts/HostGrotesk.woff2" in html
    for family in FORBIDDEN_FAMILIES:
        assert family not in html, family


def test_heading_and_body_rules():
    html = _html()
    assert re.search(r"h1,\s*h2,\s*h3[^{]*\{[^}]*font-family:\s*var\(--font-heading\)", html)
    assert re.search(r"h1,\s*h2,\s*h3[^{]*\{[^}]*font-weight:\s*600", html)
    assert re.search(r"h1,\s*h2,\s*h3[^{]*\{[^}]*letter-spacing:\s*-0\.02em", html)
    assert re.search(r"h1[^{]*\{[^}]*font-size:\s*40px", html)
    assert re.search(r"h2[^{]*\{[^}]*font-size:\s*32px", html)
    assert re.search(r"h3[^{]*\{[^}]*font-size:\s*24px", html)
    assert "font-family: var(--font-body)" in html
    assert re.search(r"body\s*\{[^}]*font-weight:\s*400", html)
    assert re.search(r"body\s*\{[^}]*font-size:\s*17px", html)
    assert re.search(r"body\s*\{[^}]*line-height:\s*1\.5", html)
    assert "max-width: 75ch" in html
    assert "font-variant-numeric: tabular-nums" in html
    assert "font-style: italic" not in html
    # Wordmark tail may change colour, never family or style.
    assert ".word .tail" in html
    assert not re.search(r"\.word[^{]*\{[^}]*font-family:\s+(?!var\(--font-heading\))", html)
    assert ".word .tail { color: #7ecbff; font-family: var(--font-heading);" in html


def test_ui_avoids_kickers_numbering_dots_and_link_arrows():
    html = _html()
    assert 'class="kicker"' not in html
    assert "text-transform: uppercase" not in html
    assert "·" not in html
    visible = re.sub(r"<script>.*?</script>", "", html, flags=re.S)
    assert "→" not in visible and "↗" not in visible
    assert not re.search(r">\s*0[123]\s", visible)
    script = html.split("<script>", 1)[1]
    assert "·" not in script
    assert "→" not in script and "↗" not in script
    assert not re.search(r"""['"][^'"]*->\s*['"]""", script)


def test_font_routes_and_index_do_not_call_google_fonts():
    client = TestClient(app)
    page = client.get("/")
    assert page.status_code == 200
    assert "fonts.googleapis.com" not in page.text
    assert "Funnel Display" in page.text and "Host Grotesk" in page.text
    assert "Big Shoulders" not in page.text and "Hanken Grotesk" not in page.text
    for name in FONT_FILES:
        response = client.get(f"/fonts/{name}")
        assert response.status_code == 200, name
        assert response.headers["content-type"].startswith("font/woff2")
        assert response.content[:4] == b"wOF2"
    missing = client.get("/fonts/Inter.woff2")
    assert missing.status_code == 404
    old = client.get("/fonts/BigShoulders.woff2")
    assert old.status_code == 404
    traversal = client.get("/fonts/../index.html")
    assert traversal.status_code == 404


def test_package_data_lists_font_files():
    meta = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "static/fonts/*" in meta
    packaged = Path(verireq.__file__).resolve().parent / "static" / "fonts"
    for name in FONT_FILES:
        assert (packaged / name).is_file(), name


def test_built_wheel_contains_self_hosted_fonts(tmp_path):
    import subprocess
    import sys

    wheel_dir = tmp_path / "wheel"
    wheel_dir.mkdir()
    subprocess.check_call(
        [sys.executable, "-m", "pip", "wheel", ".", "-w", str(wheel_dir), "--no-deps"],
        cwd=ROOT,
    )
    wheels = list(wheel_dir.glob("verireq-*.whl"))
    assert len(wheels) == 1
    with zipfile.ZipFile(wheels[0]) as archive:
        names = archive.namelist()
    for name in FONT_FILES:
        assert f"verireq/static/fonts/{name}" in names, name
    assert "verireq/static/fonts/BigShoulders.woff2" not in names
    assert "verireq/static/fonts/HankenGrotesk.woff2" not in names
