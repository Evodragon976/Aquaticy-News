"""18.0.0 (Aquaticy-Server): Das Repo heisst jetzt Aquaticy-Server. Hinter der Versionsnummer
steht im Browser und im Terminal immer "Server" -- nur hier, nicht in Aquaticy-Ai."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import aquaticy
from aquaticy import startup
from tests.test_version import NUMMER
from tests.test_web import client, session, web_settings  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
SEITE = (ROOT / "aquaticy" / "webui.html").read_text(encoding="utf-8")


def test_the_version_says_server() -> None:
    # 1.0.0 (Aquaticy News): ohne Namen.
    assert NUMMER == aquaticy.VERSION_LABEL
    assert aquaticy.__version__ == NUMMER, "die Paketversion bleibt eine reine Nummer"
    assert not aquaticy.INTERNAL


def test_the_terminal_shows_server() -> None:
    programm = ("import sys; from aquaticy import cli; sys.argv = ['aquaticy', '--version']; "
                "cli.main()")
    aus = subprocess.run([sys.executable, "-c", programm], cwd=ROOT, capture_output=True,
                         text=True, timeout=120)
    # 1.0.0 (Aquaticy News): ohne Namen, nur die Nummer.
    assert f"aquaticy {NUMMER}\n" in aus.stdout, (aus.stdout, aus.stderr)


def test_the_browser_shows_server(client, session) -> None:  # noqa: F811
    status, roh = client("GET", "/")
    body = roh.decode("utf-8") if isinstance(roh, bytes) else roh
    assert status == 200
    assert f'window.__AQUATICY_VERSION__ = "{NUMMER}";' in body
    assert f'window.__AQUATICY_VERSION__ || "{NUMMER}"' in SEITE


def test_the_test_badge_is_gone() -> None:
    assert 'id="test-ver"' not in SEITE and ".test-ver{" not in SEITE
    assert '"Test Version"' not in SEITE


def test_links_point_to_aquaticy_server() -> None:
    # 19.2.4: Der Server lag in server/ von Aquaticy-Ai. 1.0.0: Aquaticy News hat ein eigenes
    # Repo und liegt dort im Hauptordner.
    assert startup.REPOSITORY == "https://github.com/Evodragon976/Aquaticy-News.git"
    assert startup.UNTERORDNER == ""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert readme.startswith(f"# Aquaticy News {NUMMER}\n")
    assert "Aquaticy-Test" not in readme
    assert "Evodragon976/Aquaticy-News" in readme and "/install.sh" in readme
    assert "install-server.sh" not in readme and "Aquaticy-Server.git" not in readme
