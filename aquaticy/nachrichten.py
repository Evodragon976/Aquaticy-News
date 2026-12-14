"""Die neuesten Nachrichten mit Bild -- nur feste, offizielle Quellen (Aquaticy News).

Deutsch (1.1.0 mehr Quellen): tagesschau (offizielle API, nur privat und nicht kommerziell),
ZDFheute, Deutschlandfunk, NDR, Bundesregierung, DW, SRF und Euronews. Englisch: BBC World, DW,
UN News, NPR, France 24, Euronews und Al Jazeera. Alle Formate wurden am 14.12.2026 live
geprueft (Adressen ohne Weiterleitung -- netguard folgt keiner).

Sicherheit:
* Jeder Abruf laeuft ueber netguard (nur oeffentliche Ziele, Groessengrenze, keine Weiterleitung).
* Bilder und Links nur per https und nur auf den Hosts ihrer Quelle. Ein Feed kann den Browser
  also nicht auf fremde Seiten oder Bilder lenken.
* RSS liest defusedxml: keine externen Entitaeten, kein "Billion Laughs". Ein Feed mit DOCTYPE
  oder ENTITY wird ganz abgelehnt.
* Titel und Anriss sind reiner Text (ohne HTML) und hoechstens so lang wie noetig. Die
  Oberflaeche setzt sie nur als Text ein.

Kein Hintergrund-Thread: Die Liste wird beim Abruf geholt und zehn Minuten im Speicher gehalten.
Fuer alle Quellen zusammen gilt eine Zeitgrenze; was danach noch fehlt, kommt beim naechsten Mal.
"""

from __future__ import annotations

import hashlib
import html
import re
import threading
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
from defusedxml import DefusedXmlException
from defusedxml.ElementTree import ParseError, fromstring

from aquaticy import netguard

# 1.1.0: ohne Schraegstrich am Ende -- mit antwortet tagesschau.de mit 308 (Weiterleitung), und
# netguard folgt keiner. In 1.0.0 kam deshalb keine tagesschau-Meldung an.
TAGESSCHAU = "https://www.tagesschau.de/api2u/news"
BBC_WORLD = "https://feeds.bbci.co.uk/news/world/rss.xml"
DW = {"de": "https://rss.dw.com/xml/rss-de-top", "en": "https://rss.dw.com/xml/rss-en-top"}
EURONEWS = {"de": "https://de.euronews.com/rss?format=mrss&level=theme&name=news",
            "en": "https://www.euronews.com/rss?format=mrss&level=theme&name=news"}
#: (Quelle, Adresse) je Sprache der Oberflaeche -- feste Liste, nie eine Adresse von aussen.
QUELLEN = {
    "de": (("tagesschau", TAGESSCHAU),
           ("zdf", "https://www.zdfheute.de/rss/zdf/nachrichten"),
           ("dlf", "https://www.deutschlandfunk.de/nachrichten-100.rss"),
           ("ndr", "https://www.ndr.de/nachrichten/info/index~rdf.xml"),
           ("bundesregierung",
            "https://www.bundesregierung.de/service/rss/breg-de/1151242/feed.xml"),
           ("dw", DW["de"]),
           ("srf", "https://www.srf.ch/news/bnf/rss/1646"),
           ("euronews", EURONEWS["de"])),
    "en": (("bbc", BBC_WORLD),
           ("dw", DW["en"]),
           ("un", "https://news.un.org/feed/subscribe/en/news/all/rss.xml"),
           ("npr", "https://feeds.npr.org/1001/rss.xml"),
           ("france24", "https://www.france24.com/en/rss"),
           ("euronews", EURONEWS["en"]),
           ("aljazeera", "https://www.aljazeera.com/xml/rss/all.xml")),
}

AGENT = "Aquaticy News (+https://github.com/Evodragon976/Aquaticy-News)"
MAX_BYTES = 2 * 1024 * 1024
TTL = 600.0
MAX_JE_QUELLE = 15
MAX_GESAMT = 90
#: Sekunden je Quelle und fuer alle zusammen -- eine langsame Quelle haelt die Seite nicht auf.
ZEIT_JE_QUELLE = 6.0
ZEIT_GESAMT = 15.0
MAX_TITEL = 200
MAX_ANRISS = 400

# Hosts, von denen Links und Bilder einer Quelle kommen duerfen.
LINK_HOSTS = {
    "tagesschau": ("www.tagesschau.de",),
    "bbc": ("www.bbc.com", "www.bbc.co.uk"),
    "dw": ("www.dw.com",),
    "zdf": ("www.zdfheute.de", "www.zdf.de"),
    "dlf": ("www.deutschlandfunk.de",),
    "ndr": ("www.ndr.de",),
    "bundesregierung": ("www.bundesregierung.de",),
    "srf": ("www.srf.ch",),
    "euronews": ("www.euronews.com", "de.euronews.com"),
    "un": ("news.un.org",),
    "npr": ("www.npr.org",),
    "france24": ("www.france24.com",),
    "aljazeera": ("www.aljazeera.com",),
}
BILD_HOSTS = {
    "tagesschau": ("images.tagesschau.de",),
    "bbc": ("ichef.bbci.co.uk",),
    "dw": ("static.dw.com",),
    "zdf": ("www.zdfheute.de",),
    "dlf": ("bilder.deutschlandfunk.de",),
    "ndr": ("images.ndr.de",),
    "bundesregierung": ("www.bundesregierung.de",),
    "srf": ("www.srf.ch",),
    "euronews": ("images.euronews.com", "static.euronews.com"),
    "un": ("global.unitednations.entermediadb.net",),
    "npr": ("media.npr.org",),
    "france24": ("s.france24.com",),
    "aljazeera": ("www.aljazeera.com",),
}
NAMEN = {"tagesschau": "tagesschau", "bbc": "BBC World", "dw": "DW", "zdf": "ZDFheute",
         "dlf": "Deutschlandfunk", "ndr": "NDR", "bundesregierung": "Bundesregierung",
         "srf": "SRF", "euronews": "Euronews", "un": "UN News", "npr": "NPR",
         "france24": "France 24", "aljazeera": "Al Jazeera"}
CREDITS = {
    "tagesschau": "tagesschau.de (ARD-aktuell) – nur privater, nicht kommerzieller Gebrauch",
    "bbc": "BBC News",
    "dw": "Deutsche Welle",
    "zdf": "ZDFheute",
    "dlf": "Deutschlandfunk",
    "ndr": "NDR",
    "bundesregierung": "Presse- und Informationsamt der Bundesregierung",
    "srf": "SRF",
    "euronews": "Euronews",
    "un": "UN News",
    "npr": "NPR",
    "france24": "France 24",
    "aljazeera": "Al Jazeera",
}

_MEDIA = "{http://search.yahoo.com/mrss/}"
_TAGS = re.compile(r"<[^>]*>")
#: Ein Bild im HTML der Beschreibung (Deutschlandfunk, NDR, SRF): <img ... src="...">.
_IMG = re.compile(r"""<img\b[^>]*?\ssrc\s*=\s*["']([^"'<>\s]+)["']""", re.IGNORECASE)


class NachrichtenFehler(Exception):
    """Eine Quelle laesst sich gerade nicht lesen."""


@dataclass(frozen=True)
class Meldung:
    """Eine Nachricht, fertig fuer die Oberflaeche."""

    id: str
    quelle: str
    quelle_name: str
    titel: str
    anriss: str
    link: str
    bild: str
    bild_alt: str
    datum: str
    credit: str
    sprache: str


def _text(wert: Any, grenze: int) -> str:
    """Reiner Text: ohne HTML-Marken, Entitaeten aufgeloest, Leerraum zusammengefasst."""
    roh = html.unescape(_TAGS.sub(" ", str(wert or "")))
    text = " ".join(roh.split())
    return text if len(text) <= grenze else text[: grenze - 1].rstrip() + "…"


def _https_auf(url: Any, hosts: tuple[str, ...]) -> str:
    """Die Adresse, wenn sie https ist und auf einem erlaubten Host liegt -- sonst leer."""
    text = str(url or "").strip()
    if not text or len(text) > 2048 or any(z in text for z in "\"'<> \t\r\n\\"):
        return ""
    try:
        teile = urlsplit(text)
    except ValueError:
        return ""
    if teile.scheme != "https" or teile.username or teile.password or teile.port not in (None,
                                                                                        443):
        return ""
    return text if (teile.hostname or "").lower() in hosts else ""


def _datum(text: Any) -> str:
    """ISO-Zeitpunkt in UTC aus ISO 8601 oder RFC 822 -- leer, wenn er sich nicht lesen laesst."""
    roh = str(text or "").strip()
    if not roh:
        return ""
    zeitpunkt: datetime | None = None
    try:
        zeitpunkt = datetime.fromisoformat(roh.replace("Z", "+00:00"))
    except ValueError:
        try:
            zeitpunkt = parsedate_to_datetime(roh)
        except (TypeError, ValueError, IndexError):
            return ""
    if zeitpunkt.tzinfo is None:
        zeitpunkt = zeitpunkt.replace(tzinfo=UTC)
    return zeitpunkt.astimezone(UTC).isoformat(timespec="seconds")


def _kennung(quelle: str, link: str) -> str:
    return quelle + "-" + hashlib.sha256(link.encode("utf-8")).hexdigest()[:16]


def _meldung(quelle: str, sprache: str, titel: Any, anriss: Any, link: Any, bild: Any,
             bild_alt: Any, datum: Any) -> Meldung | None:
    sauber_link = _https_auf(link, LINK_HOSTS[quelle])
    sauber_titel = _text(titel, MAX_TITEL)
    if not sauber_link or not sauber_titel:
        return None
    return Meldung(
        id=_kennung(quelle, sauber_link), quelle=quelle, quelle_name=NAMEN[quelle],
        titel=sauber_titel, anriss=_text(anriss, MAX_ANRISS), link=sauber_link,
        bild=_https_auf(bild, BILD_HOSTS[quelle]), bild_alt=_text(bild_alt, 200),
        datum=_datum(datum), credit=CREDITS[quelle], sprache=sprache)


# -- Quellen lesen ---------------------------------------------------------------------------

def _bild_tagesschau(eintrag: dict[str, Any]) -> tuple[str, str]:
    bild = eintrag.get("teaserImage")
    if not isinstance(bild, dict):
        return "", ""
    varianten = bild.get("imageVariants")
    if not isinstance(varianten, dict):
        return "", ""
    for name in ("16x9-960", "16x9-640", "16x9-512", "16x9-1280", "16x9-1920"):
        if isinstance(varianten.get(name), str):
            return varianten[name], str(bild.get("alttext") or bild.get("title") or "")
    return "", ""


def lies_tagesschau(daten: Any) -> list[Meldung]:
    """Die Antwort von ``/api2u/news/``."""
    eintraege = daten.get("news") if isinstance(daten, dict) else None
    meldungen: list[Meldung] = []
    for eintrag in eintraege if isinstance(eintraege, list) else []:
        if not isinstance(eintrag, dict) or eintrag.get("type") not in (None, "story"):
            continue
        bild, alt = _bild_tagesschau(eintrag)
        titel = eintrag.get("title")
        oberzeile = _text(eintrag.get("topline"), 80)
        meldung = _meldung("tagesschau", "de", f"{oberzeile}: {titel}" if oberzeile else titel,
                           eintrag.get("firstSentence"),
                           eintrag.get("shareURL") or eintrag.get("detailsweb"),
                           bild, alt, eintrag.get("date"))
        if meldung:
            meldungen.append(meldung)
    return meldungen[:MAX_JE_QUELLE]


def _rss_wurzel(text: str) -> Any:
    """Parst RSS mit defusedxml -- ohne DOCTYPE, ENTITY und externe Verweise."""
    try:
        return fromstring(text, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except DefusedXmlException as exc:
        raise NachrichtenFehler("Der Feed enthält eine DOCTYPE- oder ENTITY-Angabe.") from exc
    except ParseError as exc:
        raise NachrichtenFehler("Der Feed ist kein gültiges RSS.") from exc


def _rss_bild(item: Any) -> tuple[str, str]:
    """Das groesste Vorschaubild aus media:thumbnail, media:content oder enclosure."""
    kandidaten: list[tuple[int, str]] = []
    for tag in (f"{_MEDIA}thumbnail", f"{_MEDIA}content"):
        for knoten in item.iter(tag):
            url = knoten.get("url") or ""
            art = (knoten.get("medium") or knoten.get("type") or "image").lower()
            if url and ("image" in art or tag.endswith("thumbnail")):
                try:
                    breite = int(knoten.get("width") or 0)
                except ValueError:
                    breite = 0
                kandidaten.append((breite, url))
    for knoten in item.iter("enclosure"):
        if (knoten.get("type") or "").startswith("image/") and knoten.get("url"):
            kandidaten.append((0, str(knoten.get("url"))))
    if not kandidaten:
        # 1.1.0: Manche Quellen haben das Bild nur im HTML der Beschreibung.
        for knoten in item:
            if _lokal(knoten.tag) in ("description", "encoded") and knoten.text:
                treffer = _IMG.search(knoten.text)
                if treffer:
                    return html.unescape(treffer.group(1)), ""
        return "", ""
    url = max(kandidaten, key=lambda k: k[0])[1]
    return url, ""


def _bbc_groesser(url: str) -> str:
    """BBC liefert 240 px breite Vorschauen; dieselbe Adresse gibt es mit 480 px."""
    return re.sub(r"^(https://ichef\.bbci\.co\.uk/ace/standard/)240(/)", r"\g<1>480\2", url)


def _lokal(tag: Any) -> str:
    """Der Name ohne Namensraum: "{http://purl.org/rss/1.0/}item" -> "item"."""
    return str(tag).rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _feld(item: Any, *namen: str) -> str:
    """Der Text des ersten Kindes mit einem dieser Namen -- RSS 2.0 und RSS 1.0 (RDF, NDR)."""
    for name in namen:
        for kind in item:
            if _lokal(kind.tag) == name and kind.text:
                return str(kind.text)
    return ""


def lies_rss(text: str, quelle: str, sprache: str) -> list[Meldung]:
    """Ein RSS-Feed: RSS 2.0 (die meisten) oder RSS 1.0/RDF (NDR)."""
    wurzel = _rss_wurzel(text)
    meldungen: list[Meldung] = []
    for item in (k for k in wurzel.iter() if _lokal(k.tag) == "item"):
        bild, alt = _rss_bild(item)
        if quelle == "bbc":
            bild = _bbc_groesser(bild)
        titel = _feld(item, "title")
        meldung = _meldung(quelle, sprache, titel, _feld(item, "description"),
                           _feld(item, "link") or item.get(
                               "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about"),
                           bild, alt or titel, _feld(item, "pubDate", "date"))
        if meldung:
            meldungen.append(meldung)
        if len(meldungen) >= MAX_JE_QUELLE:
            break
    return meldungen


# -- Abruf mit Zwischenspeicher ----------------------------------------------------------------

def _holen(client: httpx.Client, url: str) -> httpx.Response:
    try:
        antwort = netguard.get(client, url, max_bytes=MAX_BYTES, follow_redirects=False,
                               headers={"Accept": "application/json, application/rss+xml, "
                                                  "application/xml;q=0.9, */*;q=0.5"})
    except netguard.BlockedTarget:
        raise NachrichtenFehler("Die Quelle ist nicht öffentlich erreichbar.") from None
    except netguard.TooLarge:
        raise NachrichtenFehler("Die Antwort der Quelle ist zu groß.") from None
    except httpx.HTTPError:
        raise NachrichtenFehler("Die Quelle ist gerade nicht erreichbar.") from None
    if antwort.status_code != 200:
        raise NachrichtenFehler(f"Die Quelle antwortet mit HTTP {antwort.status_code}.")
    return antwort


def quellen_fuer(sprache: str) -> list[tuple[str, str, str]]:
    """(Quelle, Sprache, Adresse) -- feste Liste je Sprache der Oberflaeche.

    1.1.0: auf Deutsch nur deutschsprachige Quellen, auf Englisch nur englische."""
    sprache = "en" if sprache == "en" else "de"
    return [(quelle, sprache, url) for quelle, url in QUELLEN[sprache]]


def _eine_quelle(client: httpx.Client, quelle: str, sprache: str, url: str) -> list[Meldung]:
    antwort = _holen(client, url)
    if quelle == "tagesschau":
        try:
            return lies_tagesschau(antwort.json())
        except ValueError:
            raise NachrichtenFehler("tagesschau liefert kein gültiges JSON.") from None
    return lies_rss(antwort.text, quelle, sprache)


_SPEICHER: dict[str, tuple[float, dict[str, Any]]] = {}
_SPERRE = threading.Lock()
_HOLT: dict[str, threading.Lock] = {}


def neueste(sprache: str = "de", *, client: httpx.Client | None = None,
            jetzt: float | None = None) -> dict[str, Any]:
    """Die neuesten Meldungen aller Quellen, die juengsten zuerst (zehn Minuten gemerkt)."""
    sprache = "en" if sprache == "en" else "de"
    jetzt = time.monotonic() if jetzt is None else jetzt
    with _SPERRE:
        gemerkt = _SPEICHER.get(sprache)
        if gemerkt and jetzt - gemerkt[0] < TTL:
            return gemerkt[1]
        sperre = _HOLT.setdefault(sprache, threading.Lock())
    # Nur ein Abruf je Sprache gleichzeitig -- die anderen warten und nehmen sein Ergebnis.
    with sperre:
        with _SPERRE:
            gemerkt = _SPEICHER.get(sprache)
            if gemerkt and jetzt - gemerkt[0] < TTL:
                return gemerkt[1]
        eigener = client is None
        arbeit = client or netguard.guarded_client(
            timeout=ZEIT_JE_QUELLE, follow_redirects=False,
            headers={"User-Agent": AGENT})
        meldungen: list[Meldung] = []
        fehler: list[str] = []
        start = time.monotonic()
        try:
            for quelle, quelle_sprache, url in quellen_fuer(sprache):
                if time.monotonic() - start > ZEIT_GESAMT:
                    fehler.append(f"{NAMEN[quelle]}: Diesmal keine Zeit mehr, gleich wieder.")
                    continue
                try:
                    meldungen.extend(_eine_quelle(arbeit, quelle, quelle_sprache, url))
                except NachrichtenFehler as exc:
                    fehler.append(f"{NAMEN[quelle]}: {exc}")
        finally:
            if eigener:
                arbeit.close()
        gesehen: set[str] = set()
        eindeutig = []
        for meldung in meldungen:
            if meldung.id not in gesehen:
                gesehen.add(meldung.id)
                eindeutig.append(meldung)
        eindeutig.sort(key=lambda m: m.datum, reverse=True)
        ergebnis: dict[str, Any] = {
            "meldungen": [asdict(m) for m in eindeutig[:MAX_GESAMT]],
            "stand": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        if fehler:
            ergebnis["fehler"] = fehler
        # Ganz leer (alle Quellen weg) nur eine Minute merken, damit es bald neu versucht.
        merken = jetzt if eindeutig else jetzt - TTL + 60
        with _SPERRE:
            _SPEICHER[sprache] = (merken, ergebnis)
        return ergebnis


def finden(kennung: str, sprache: str = "de") -> dict[str, Any] | None:
    """Eine Meldung aus dem Zwischenspeicher -- nie eine Adresse von aussen."""
    with _SPERRE:
        for _, (_, ergebnis) in list(_SPEICHER.items()):
            for meldung in ergebnis.get("meldungen", []):
                if meldung.get("id") == kennung:
                    return dict(meldung)
    return None
