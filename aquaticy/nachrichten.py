"""Die neuesten Nachrichten mit Bild -- tagesschau, BBC World und DW (Aquaticy News 1.0.0).

Nur feste offizielle Quellen, ohne Konto und ohne Schluessel:

* tagesschau (ARD-aktuell): die offizielle API ``/api2u/news/``. Nutzung nur privat und nicht
  kommerziell (Hinweis von tagesschau.de).
* BBC World: der RSS-Feed von BBC News, Vorschaubild per ``media:thumbnail``.
* DW (Deutsche Welle): der RSS-Feed der Top-Meldungen, auf Deutsch oder Englisch.

Sicherheit:
* Jeder Abruf laeuft ueber netguard (nur oeffentliche Ziele, Groessengrenze, keine Weiterleitung).
* Bilder und Links nur per https und nur auf den Hosts ihrer Quelle. Ein Feed kann den Browser
  also nicht auf fremde Seiten oder Bilder lenken.
* RSS liest defusedxml: keine externen Entitaeten, kein "Billion Laughs". Ein Feed mit DOCTYPE
  oder ENTITY wird ganz abgelehnt.
* Titel und Anriss sind reiner Text (ohne HTML) und hoechstens so lang wie noetig. Die
  Oberflaeche setzt sie nur als Text ein.

Kein Hintergrund-Thread: Die Liste wird beim Abruf geholt und zehn Minuten im Speicher gehalten.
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

TAGESSCHAU = "https://www.tagesschau.de/api2u/news/"
BBC_WORLD = "https://feeds.bbci.co.uk/news/world/rss.xml"
DW = {"de": "https://rss.dw.com/xml/rss-de-top", "en": "https://rss.dw.com/xml/rss-en-top"}

AGENT = "Aquaticy News (+https://github.com/Evodragon976/Aquaticy-News)"
MAX_BYTES = 2 * 1024 * 1024
TTL = 600.0
MAX_JE_QUELLE = 12
MAX_GESAMT = 30
MAX_TITEL = 200
MAX_ANRISS = 400

# Hosts, von denen Links und Bilder einer Quelle kommen duerfen.
LINK_HOSTS = {
    "tagesschau": ("www.tagesschau.de",),
    "bbc": ("www.bbc.com", "www.bbc.co.uk"),
    "dw": ("www.dw.com",),
}
BILD_HOSTS = {
    "tagesschau": ("images.tagesschau.de",),
    "bbc": ("ichef.bbci.co.uk",),
    "dw": ("static.dw.com",),
}
NAMEN = {"tagesschau": "tagesschau", "bbc": "BBC World", "dw": "DW"}
CREDITS = {
    "tagesschau": "tagesschau.de (ARD-aktuell) – nur privater, nicht kommerzieller Gebrauch",
    "bbc": "BBC News",
    "dw": "Deutsche Welle",
}

_MEDIA = "{http://search.yahoo.com/mrss/}"
_TAGS = re.compile(r"<[^>]*>")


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
        return "", ""
    url = max(kandidaten, key=lambda k: k[0])[1]
    return url, ""


def _bbc_groesser(url: str) -> str:
    """BBC liefert 240 px breite Vorschauen; dieselbe Adresse gibt es mit 480 px."""
    return re.sub(r"^(https://ichef\.bbci\.co\.uk/ace/standard/)240(/)", r"\g<1>480\2", url)


def lies_rss(text: str, quelle: str, sprache: str) -> list[Meldung]:
    """Ein RSS-2.0-Feed (BBC, DW)."""
    wurzel = _rss_wurzel(text)
    meldungen: list[Meldung] = []
    for item in wurzel.iter("item"):
        bild, alt = _rss_bild(item)
        if quelle == "bbc":
            bild = _bbc_groesser(bild)
        meldung = _meldung(quelle, sprache, item.findtext("title"), item.findtext("description"),
                           item.findtext("link"), bild, alt or item.findtext("title"),
                           item.findtext("pubDate"))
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
    """(Quelle, Sprache, Adresse) -- feste Liste je Sprache der Oberflaeche."""
    sprache = "en" if sprache == "en" else "de"
    return [("tagesschau", "de", TAGESSCHAU), ("bbc", "en", BBC_WORLD),
            ("dw", sprache, DW[sprache])]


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
            timeout=10.0, follow_redirects=False,
            headers={"User-Agent": AGENT})
        meldungen: list[Meldung] = []
        fehler: list[str] = []
        try:
            for quelle, quelle_sprache, url in quellen_fuer(sprache):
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
