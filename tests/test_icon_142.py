"""Aquaticy News 1.4.2: Das App-Symbol sagt „NEWS“ -- nicht mehr zu verwechseln mit Aquaticy-Ai.

Auf dem Startbildschirm sah Aquaticy News genau wie Aquaticy-Ai aus. Jetzt steht unter dem Logo
„NEWS“ (Symbol für Apple und 192 Pixel für Android), und der Name ist „Aquaticy News“.
"""

from __future__ import annotations

import io
import re
from pathlib import Path

import pytest

from aquaticy import web

STATIC = Path(web.STATIC_DIR)


def _bild(name: str):
    from PIL import Image

    return Image.open(io.BytesIO((STATIC / name).read_bytes())).convert("RGB")


@pytest.mark.parametrize("name,groesse", [("apple-touch-icon.png", 180), ("icon-192.png", 192)])
def test_the_home_screen_icons_say_news_under_the_logo(name: str, groesse: int) -> None:
    pytest.importorskip("PIL")
    bild = _bild(name)
    assert bild.size == (groesse, groesse)
    # Weisser Grund: kein schwarzer Rahmen auf iOS, gut lesbar auf hellem Android-Hintergrund.
    assert bild.getpixel((2, 2)) == (255, 255, 255)
    # Unten (unter dem Logo) steht schwarze Schrift: viele schwarze Pixel im unteren Drittel.
    unten = bild.crop((0, int(groesse * 0.66), groesse, int(groesse * 0.92)))
    schwarz = sum(1 for r, g, b in unten.getdata() if max(r, g, b) < 40)
    assert schwarz > groesse * 2, (name, schwarz)
    # Das Logo bleibt oben.
    oben = bild.crop((0, 0, groesse, int(groesse * 0.6)))
    assert sum(1 for r, g, b in oben.getdata() if b > 200 and r < 120) > groesse * 4


def test_the_news_icon_is_not_the_old_aquaticy_icon() -> None:
    assert (STATIC / "apple-touch-icon.png").read_bytes() != (STATIC / "logo.png").read_bytes()
    pytest.importorskip("PIL")
    assert _bild("apple-touch-icon.png").getpixel((2, 2)) != (0, 0, 0)


def test_the_page_names_the_app_and_links_the_icons() -> None:
    html = web.UI_FILE.read_text(encoding="utf-8")
    kopf = html.split("</head>", 1)[0]
    assert '<link rel="apple-touch-icon" href="/apple-touch-icon.png">' in kopf
    assert '<link rel="icon" type="image/png" sizes="192x192" href="/icon-192.png">' in kopf
    assert '<meta name="apple-mobile-web-app-title" content="Aquaticy News">' in kopf
    assert "<title>Aquaticy News</title>" in kopf


def test_the_new_icon_is_served_as_a_fixed_file_only() -> None:
    assert web.STATIC_FILES["/icon-192.png"] == "icon-192.png"
    assert all(re.fullmatch(r"[a-z0-9-]+\.png", n) for n in web.STATIC_FILES.values())


def test_the_worker_serves_the_same_images_as_the_server() -> None:
    quelle = (Path(__file__).resolve().parents[1] / "worker" / "src" / "server.js").read_text(
        encoding="utf-8")
    block = quelle.split("const BILDER = {", 1)[1].split("};", 1)[0]
    routen = set(re.findall(r'"(/[a-z0-9.-]+)"', block))
    assert routen == set(web.STATIC_FILES)
