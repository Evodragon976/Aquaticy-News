"""Aquaticy News 1.0.0: Nachrichten oben, Chat unten in der Mitte, nur noch Design.

* aquaticy/nachrichten.py liest feste offizielle Quellen (1.1.0: acht deutsche, sieben
  englische) -- Links und Bilder nur per https auf den Hosts ihrer Quelle, Text ohne HTML, RSS
  mit defusedxml.
* /api/news liefert die Liste (nur angemeldet), zehn Minuten gemerkt, ohne Hintergrund-Thread.
* Ein Klick auf eine Meldung fragt Aquaticy nach einer Zusammenfassung -- als normale Frage, so
  gelten alle Regeln fuer fremde Inhalte. Ohne Schluessel (Aquaticy Standard) zeigt er den Anriss
  und den Weg zum Schluessel.
* Es gibt keine Einstellungen mehr: nur Design und Konto. API-Schluessel stehen in "Modelle und
  Schluessel"; das Add-on des Anbieters wird dabei mit installiert.

Alles ohne Netz: Die Quellen sind nachgestellt, auch mit feindlichen Eintraegen.
"""

from __future__ import annotations

import json
import re
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from aquaticy import nachrichten as n

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "aquaticy" / "webui.html").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def _leer() -> None:
    n._SPEICHER.clear()


TAGESSCHAU = {"news": [
    {"type": "story", "title": "Haushalt beschlossen", "topline": "Bundestag",
     "firstSentence": "Der Bundestag hat <b>den Haushalt</b> &amp; mehr beschlossen.",
     "date": "2026-12-12T11:00:00.000+01:00",
     "shareURL": "https://www.tagesschau.de/inland/haushalt-100.html",
     "teaserImage": {"alttext": "Reichstag", "imageVariants": {
         "16x9-960": "https://images.tagesschau.de/image/abc/16x9-960.jpg"}}},
    {"type": "video", "title": "Nur Video", "shareURL": "https://www.tagesschau.de/v.html"},
    {"type": "story", "title": "Fremder Link", "shareURL": "https://evil.example/x.html"},
    {"type": "story", "title": "Bild von woanders",
     "shareURL": "https://www.tagesschau.de/b.html",
     "teaserImage": {"imageVariants": {"16x9-960": "https://evil.example/x.jpg"}}},
    "Unsinn",
]}

BBC = """<?xml version="1.0" encoding="UTF-8"?>
<rss xmlns:media="http://search.yahoo.com/mrss/" version="2.0"><channel>
<item><title><![CDATA[Ceasefire talks resume]]></title>
<description><![CDATA[Leaders <b>meet</b> again.]]></description>
<link>https://www.bbc.com/news/articles/c123?at_medium=RSS</link>
<pubDate>Sat, 12 Dec 2026 10:30:00 GMT</pubDate>
<media:thumbnail width="240" height="135"
  url="https://ichef.bbci.co.uk/ace/standard/240/cpsprodpb/abc.jpg"/></item>
<item><title>Skript</title><link>javascript:alert(1)</link></item>
<item><title>Klartext</title><link>http://www.bbc.com/news/x</link></item>
<item><title>Bild per http</title><link>https://www.bbc.co.uk/news/y</link>
<media:thumbnail url="http://ichef.bbci.co.uk/y.jpg"/></item>
</channel></rss>"""

DW = """<?xml version="1.0" encoding="UTF-8"?>
<rss xmlns:media="http://search.yahoo.com/mrss/" version="2.0"><channel>
<item><title>Klimagipfel endet</title><description>Einigung in letzter Minute</description>
<link>https://www.dw.com/de/klimagipfel/a-123</link>
<pubDate>Sat, 12 Dec 2026 09:00:00 GMT</pubDate>
<enclosure url="https://static.dw.com/image/123_6.jpg" type="image/jpeg" length="1"/></item>
</channel></rss>"""


def _quellen(monkeypatch: pytest.MonkeyPatch, *, kaputt: str = "") -> list[str]:
    geholt: list[str] = []

    def eine(client: Any, quelle: str, sprache: str, url: str) -> list[n.Meldung]:
        geholt.append(url)
        if quelle == kaputt:
            raise n.NachrichtenFehler("Die Quelle ist gerade nicht erreichbar.")
        if quelle == "tagesschau":
            return n.lies_tagesschau(TAGESSCHAU)
        if quelle in ("bbc", "dw"):
            return n.lies_rss(BBC if quelle == "bbc" else DW, quelle, sprache)
        return []

    monkeypatch.setattr(n, "_eine_quelle", eine)
    return geholt


# -- Quellen lesen -------------------------------------------------------------------------

def test_tagesschau_stories_keep_only_safe_links_and_pictures() -> None:
    meldungen = n.lies_tagesschau(TAGESSCHAU)
    assert [m.titel for m in meldungen] == ["Bundestag: Haushalt beschlossen", "Bild von woanders"]
    erste = meldungen[0]
    assert erste.anriss == "Der Bundestag hat den Haushalt & mehr beschlossen."
    assert erste.bild == "https://images.tagesschau.de/image/abc/16x9-960.jpg"
    assert erste.datum == "2026-12-12T10:00:00+00:00"
    assert meldungen[1].bild == "", "ein Bild von einem fremden Host faellt weg"
    assert "nicht kommerziell" in erste.credit


def test_rss_keeps_only_https_links_on_the_source_and_bigger_bbc_pictures() -> None:
    meldungen = n.lies_rss(BBC, "bbc", "en")
    assert [m.titel for m in meldungen] == ["Ceasefire talks resume", "Bild per http"]
    assert meldungen[0].bild == "https://ichef.bbci.co.uk/ace/standard/480/cpsprodpb/abc.jpg"
    assert meldungen[0].anriss == "Leaders meet again."
    assert meldungen[1].bild == ""
    dw = n.lies_rss(DW, "dw", "de")
    assert dw[0].bild == "https://static.dw.com/image/123_6.jpg" and dw[0].sprache == "de"


@pytest.mark.parametrize("boese", [
    '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa">]><rss><channel><item>'
    "<title>&a;</title><link>https://www.dw.com/x</link></item></channel></rss>",
    '<?xml version="1.0"?><!DOCTYPE r SYSTEM "file:///etc/passwd"><rss></rss>',
    "<rss><channel><item><title>kaputt",
])
def test_hostile_or_broken_feeds_are_refused(boese: str) -> None:
    with pytest.raises(n.NachrichtenFehler):
        n.lies_rss(boese, "dw", "de")


@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "http://www.tagesschau.de/x", "https://user:pw@www.tagesschau.de/x",
    "https://www.tagesschau.de:8443/x", "https://www.tagesschau.de.evil.example/x",
    'https://www.tagesschau.de/x"onerror="y', "https://www.tagesschau.de/x y", "",
])
def test_only_clean_https_links_on_the_source_host_pass(url: str) -> None:
    assert n._https_auf(url, n.LINK_HOSTS["tagesschau"]) == ""


def test_text_never_contains_html_and_stays_short() -> None:
    text = n._text("<script>alert(1)</script>" + "x" * 900, 400)
    assert "<" not in text and len(text) <= 400


# -- Liste, Zwischenspeicher -----------------------------------------------------------------

def test_the_newest_come_first_and_are_kept_for_ten_minutes(monkeypatch) -> None:
    geholt = _quellen(monkeypatch)
    ergebnis = n.neueste("de", client=object(), jetzt=1000.0)  # type: ignore[arg-type]
    titel = [m["titel"] for m in ergebnis["meldungen"]]
    assert titel[:2] == ["Bundestag: Haushalt beschlossen", "Klimagipfel endet"]
    # 1.1.0: acht deutschsprachige Quellen, die tagesschau zuerst; auf Englisch sieben.
    de = [url for _, _, url in n.quellen_fuer("de")]
    assert geholt == de and len(de) == 8 and de[0] == n.TAGESSCHAU
    n.neueste("de", client=object(), jetzt=1000.0 + n.TTL - 1)  # type: ignore[arg-type]
    assert len(geholt) == 8, "zehn Minuten aus dem Speicher"
    englisch = n.neueste("en", client=object(), jetzt=1000.0)  # type: ignore[arg-type]
    assert geholt[8:] == [url for _, _, url in n.quellen_fuer("en")]
    assert n.DW["en"] in geholt and n.BBC_WORLD in geholt and n.TAGESSCHAU not in geholt[8:]
    assert englisch["meldungen"][0]["titel"] == "Ceasefire talks resume"
    n.neueste("de", client=object(), jetzt=1000.0 + n.TTL + 1)  # type: ignore[arg-type]
    assert len(geholt) == 8 + 7 + 8


def test_one_broken_source_does_not_hide_the_others(monkeypatch) -> None:
    _quellen(monkeypatch, kaputt="dw")
    ergebnis = n.neueste("de", client=object(), jetzt=5.0)  # type: ignore[arg-type]
    assert {m["quelle"] for m in ergebnis["meldungen"]} == {"tagesschau"}
    assert ergebnis["fehler"] == ["DW: Die Quelle ist gerade nicht erreichbar."]


def test_no_background_thread_and_only_fixed_sources() -> None:
    quelle = (ROOT / "aquaticy" / "nachrichten.py").read_text(encoding="utf-8")
    assert "Thread(" not in quelle and "daemon" not in quelle
    assert "xml.etree" not in quelle, "RSS nur mit defusedxml"
    for quelle, _, url in n.quellen_fuer("de") + n.quellen_fuer("en"):
        # 1.1.0: Euronews braucht eine feste Abfrage (?format=mrss...) -- sie steht als Text im
        # Modul, nichts darin kommt von aussen. Jede Adresse liegt auf einem eigenen Feed-Host.
        assert url.startswith("https://") and f'"{url}"' in quelle_text(url)
        assert quelle in n.NAMEN and quelle in n.LINK_HOSTS and quelle in n.BILD_HOSTS
    assert not n.TAGESSCHAU.endswith("/"), "mit Schraegstrich leitet tagesschau.de weiter (308)"


def quelle_text(url: str) -> str:
    return (ROOT / "aquaticy" / "nachrichten.py").read_text(encoding="utf-8")


# 1.1.0: die Formate der neuen Quellen, nachgebaut nach dem Stand vom 14.12.2026.
NDR_RDF = """<?xml version="1.0" encoding="UTF-8"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
 xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/"
 xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel rdf:about="https://www.ndr.de/"><title>NDR</title></channel>
<item rdf:about="https://www.ndr.de/nachrichten/schule100.html">
<title>Viele Lehrkr&#228;fte krank</title><link>https://www.ndr.de/nachrichten/schule100.html</link>
<description>An einigen Schulen ist jede vierte Lehrkraft erkrankt.</description>
<content:encoded>&lt;img src="https://images.ndr.de/image/schule.jpg" alt=""&gt;</content:encoded>
<dc:date>2026-12-14T06:00:33+01:00</dc:date></item>
</rdf:RDF>"""

DLF = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>
<item><title>Mieten steigen</title><link>https://www.deutschlandfunk.de/mieten-100.html</link>
<description><![CDATA[<img src="https://bilder.deutschlandfunk.de/41/miete-1920x1920.jpg"
 alt="Altbau"><br/><p>Die Mieten in Gro&szlig;st&auml;dten steigen weiter.</p>]]></description>
<pubDate>Mon, 14 Dec 2026 11:30:17 +0100</pubDate></item>
<item><title>Fremdes Bild</title><link>https://www.deutschlandfunk.de/x.html</link>
<description><![CDATA[<img src="https://evil.example/x.jpg">Text]]></description></item>
</channel></rss>"""

SRF = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>
<item><title>Spitzensport</title><link>https://www.srf.ch/news/sport-1</link>
<description>&lt;img src="https://www.srf.ch/static/cms/images/320ws/0b2379.webp" hspace="5"
 align="left" &gt;F&#252;r den Erfolg braucht es die richtigen Leute.</description>
<pubDate>Mon, 14 Dec 2026 10:00:00 +0100</pubDate></item></channel></rss>"""

EURONEWS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/"><channel>
<item><title>EU-Gipfel</title><link>https://de.euronews.com/2026/12/14/eu-gipfel</link>
<description>Die Staats- und Regierungschefs treffen sich.</description>
<media:content url="https://images.euronews.com/articles/1/1024x576_cmsv2.jpg"
 type="image/jpeg" medium="image" width="1024" height="576"/>
<pubDate>Mon, 14 Dec 2026 11:42:22 +0100</pubDate></item></channel></rss>"""


def test_rdf_feeds_and_pictures_in_the_description_are_read() -> None:
    ndr = n.lies_rss(NDR_RDF, "ndr", "de")
    assert [m.titel for m in ndr] == ["Viele Lehrkräfte krank"]
    assert ndr[0].bild == "https://images.ndr.de/image/schule.jpg"
    assert ndr[0].datum == "2026-12-14T05:00:33+00:00"
    dlf = n.lies_rss(DLF, "dlf", "de")
    assert dlf[0].bild == "https://bilder.deutschlandfunk.de/41/miete-1920x1920.jpg"
    assert dlf[0].anriss == "Die Mieten in Großstädten steigen weiter."
    assert dlf[1].bild == "", "ein Bild von einem fremden Host faellt weg"
    srf = n.lies_rss(SRF, "srf", "de")
    assert srf[0].bild.startswith("https://www.srf.ch/static/") and "<" not in srf[0].anriss
    euro = n.lies_rss(EURONEWS, "euronews", "de")
    assert euro[0].bild == "https://images.euronews.com/articles/1/1024x576_cmsv2.jpg"
    assert euro[0].quelle_name == "Euronews"


def test_a_slow_round_stops_at_the_time_limit(monkeypatch) -> None:
    _quellen(monkeypatch)
    uhr = iter([0.0] + [0.0] * 3 + [n.ZEIT_GESAMT + 1] * 20)
    monkeypatch.setattr(n.time, "monotonic", lambda: next(uhr))
    ergebnis = n.neueste("de", client=object(), jetzt=1.0)  # type: ignore[arg-type]
    assert any("keine Zeit mehr" in f for f in ergebnis["fehler"])


def test_finden_takes_only_ids_from_the_list(monkeypatch) -> None:
    _quellen(monkeypatch)
    ergebnis = n.neueste("de", client=object(), jetzt=1.0)  # type: ignore[arg-type]
    erste = ergebnis["meldungen"][0]
    assert n.finden(erste["id"])["link"] == erste["link"]
    assert n.finden("https://evil.example/") is None


# -- Web -----------------------------------------------------------------------------------

@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from aquaticy import web
    from aquaticy.config import Settings

    sitzung = web.ChatSession()
    sitzung._settings = Settings(model="mistral/mistral-large-latest",
                                 data_dir=tmp_path / "data", env_path=tmp_path / ".env")
    monkeypatch.setattr(web, "SESSION", sitzung)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    faden = threading.Thread(target=httpd.serve_forever, daemon=True)
    faden.start()

    def holen(pfad: str) -> tuple[int, Any]:
        verbindung = HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
        verbindung.request("GET", pfad)
        antwort = verbindung.getresponse()
        daten = antwort.read()
        verbindung.close()
        return antwort.status, json.loads(daten or b"null")

    try:
        yield holen
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_api_news_lists_the_stories(monkeypatch, server) -> None:
    _quellen(monkeypatch)
    status, daten = server("/api/news?lang=de")
    assert status == 200
    assert daten["meldungen"][0]["titel"] == "Bundestag: Haushalt beschlossen"
    assert set(daten["meldungen"][0]) >= {"id", "quelle_name", "titel", "anriss", "link", "bild",
                                          "datum", "credit"}


def test_api_news_needs_a_login_when_there_are_accounts() -> None:
    # Mit Konten (AUTH) beantwortet der Server jede /api/-Route ausser den oeffentlichen nur
    # angemeldet -- /api/news gehoert nicht zu den oeffentlichen.
    quelle = (ROOT / "aquaticy" / "web.py").read_text(encoding="utf-8")
    oeffentlich = quelle[quelle.index("        public = route in {"):]
    oeffentlich = oeffentlich[:oeffentlich.index("}")]
    assert "/api/news" not in oeffentlich
    assert ('if AUTH is not None and route.startswith("/api/") and not public and account is '
            "None:") in quelle


def test_a_key_in_the_model_window_installs_its_addon(tmp_path, monkeypatch) -> None:
    from aquaticy import addons, linked, web

    from .test_linked import MISTRAL_KEY, _settings, _sitzung

    gespeichert: dict[str, str] = {}
    _sitzung(tmp_path, gespeichert, monkeypatch)

    def abgelehnt(provider: str, key: str) -> dict[str, Any]:
        raise linked.LinkError("Mistral lehnt den Schlüssel ab. Prüf ihn.")

    monkeypatch.setattr(linked, "inspect", abgelehnt)
    antwort, status = web.linked_action({"action": "link", "provider": "mistral",
                                         "key": MISTRAL_KEY})
    assert status == 400 and not gespeichert
    # erst nach dem Ja des Anbieters
    assert not addons.installed(_settings(tmp_path, {}), "mistral")
    monkeypatch.setattr(linked, "inspect", lambda provider, key: {
        "models": [{"id": "mistral/mistral-large-latest", "label": "Large"}], "tier": ""})
    antwort, status = web.linked_action({"action": "link", "provider": "mistral",
                                         "key": MISTRAL_KEY})
    assert status == 200 and gespeichert == {"MISTRAL_API_KEY": MISTRAL_KEY}
    assert addons.installed(_settings(tmp_path, {}), "mistral")
    assert MISTRAL_KEY not in str(antwort)


# -- Oberflaeche ---------------------------------------------------------------------------

def test_news_stand_above_the_chat_and_are_drawn_as_text_only() -> None:
    hauptteil = HTML[HTML.index('<main id="main">'):HTML.index("</main>")]
    assert hauptteil.index('id="news-list"') < hauptteil.index('id="thread"')
    js = HTML[HTML.index("function zeigeNews(){"):HTML.index("async function newsLaden(")]
    assert "innerHTML" not in js and "textContent = m.titel" in js
    assert 'bild.referrerPolicy = "no-referrer"' in js and 'bild.loading = "lazy"' in js
    assert "/api/news?lang=" in HTML


def test_a_click_asks_aquaticy_for_a_summary_or_shows_the_way_to_a_key() -> None:
    js = HTML[HTML.index("async function newsOeffnen(m){"):]
    js = js[:js.index("\n}\n")]
    assert "if (nurStandard)" in js and "openModelSettings()" in js
    assert "await ask(sp(`Fasse diese Nachricht kurz zusammen und nenne die Quelle" in js
    assert "nurStandard = kopf.key_hint === true;" in HTML


def test_the_chat_bar_at_the_bottom_has_mic_and_model_picker() -> None:
    fuss = HTML[HTML.index("<footer>"):HTML.index("</footer>")]
    for teil in ('id="input"', 'id="mic"', 'id="btn-model"', 'id="send"'):
        assert teil in fuss, teil
    assert "footer .composer{max-width:40rem" in HTML
    assert "#clip,#btn-fast{display:none !important}" in HTML


def test_there_are_no_settings_only_design_and_account() -> None:
    seite = HTML[HTML.index("<aside>"):HTML.index("</aside>")]
    assert ">Einstellungen<" not in HTML.split("<script>")[0]
    assert 'id="btn-settings">Konto<' in seite and 'id="btn-theme">◐ Design<' in seite
    konto = HTML[HTML.index('<form id="settings">'):HTML.index("</form>",
                                                              HTML.index('<form id="settings">'))]
    legenden = re.findall(r"<legend>([^<]+)</legend>", konto)
    assert legenden == ["Konto", "Nutzung", "Speicher"]
    assert 'id="account-delete"' in konto and 'id="account-logout"' in konto
    seite_html = HTML.split("<script>")[0]
    for weg in ("Gmail", "Dev settings", "Ort &amp; Sprache", 'id="btn-addons"',
                "Weitere Einstellungen", "Secure Pro</legend>"):
        assert weg not in seite_html, weg
    # Websuche, Denken & Co. gehoeren zum Chat: Sie bleiben in der Modellauswahl, sonst bliebe
    # eine einmal abgeschaltete Websuche fuer immer aus.
    menue = seite_html[seite_html.index('id="picker-models"'):]
    assert 'id="btn-weitere"' in menue and "<b>Suche und Denken</b>" in menue
    assert '$("#btn-weitere").addEventListener("click"' in HTML


def test_api_keys_live_in_models_and_keys() -> None:
    fenster = HTML[HTML.index('id="modelbox"'):HTML.index('id="voicebox"')]
    assert "<h2 id=\"model-title\">Modelle und Schlüssel</h2>" in fenster
    assert 'id="model-keys"' in fenster and 'id="addon-note"' in fenster
    js = HTML[HTML.index("async function schluesselZeigen(){"):]
    js = js[:js.index("\n}\n")]
    assert 'a.login_kind === "apikey"' in js and "addonKonto(a)" in js
    assert "schluesselZeigen();\n    openOverlay(modelOverlay);" in HTML


def test_every_new_text_has_an_english_version() -> None:
    en = HTML[HTML.index("const EN = {"):]
    for text in ("Die neuesten Nachrichten. Tipp auf eine Meldung, und Aquaticy fasst sie "
                 "zusammen. Danach kannst du Fragen stellen.", "Modelle und Schlüssel",
                 "API-Schlüssel", "Füg hier deine API-Schlüssel ein. Danach wählst du das "
                 "Modell unten im Chat."):
        assert json.dumps(text, ensure_ascii=False) + ":" in en, text
    assert "bitte" not in HTML[HTML.index('id="hello"'):HTML.index("</section>")].lower()
