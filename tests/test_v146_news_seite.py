"""1.4.6: Die Nachrichten auf der Startseite -- im echten Browser, ohne Server und ohne Netz."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from tests.seite import browser, seite


def meldung(titel: str, minuten: int = 0) -> dict[str, Any]:
    datum = datetime.now(UTC) + timedelta(minutes=minuten)
    return {"titel": titel, "anriss": "Kurz.", "link": "https://www.tagesschau.de/a",
            "quelle_name": "tagesschau", "datum": datum.isoformat()}


def test_a_language_switch_during_loading_shows_news_in_the_new_language() -> None:
    """Vorher blieben die deutschen Meldungen auf der englischen Seite stehen."""
    with browser() as offen, seite(offen, {"/api/news": {"meldungen": [meldung("Alt")]}}) as pg:
        pg.wait_for_selector(".news-card")
        offene: list[Any] = []
        pg.route("**/api/news**", lambda route: offene.append(route))
        with pg.expect_request("**/api/news?lang=de"):
            pg.evaluate("() => { newsLaden({ immer: true }); setSprache('en'); }")
        with pg.expect_request("**/api/news?lang=en"):
            offene[0].fulfill(json={"meldungen": [meldung("Deutsche Meldung")]})
        assert pg.inner_text(".news-titel") == "Alt", "die alte Sprache kommt nicht mehr"
        offene[1].fulfill(json={"meldungen": [meldung("English story")]})
        pg.wait_for_function(
            "document.querySelector('.news-titel').textContent === 'English story'")
        assert len(offene) == 2


def test_a_story_is_never_from_the_future() -> None:
    """Vorher: "tagesschau · in 5 Minuten"."""
    meldungen = [meldung("Eins", 5), meldung("Zwei", -30), meldung("Drei", 90)]
    with browser() as offen, seite(offen, {"/api/news": {"meldungen": meldungen}}) as pg:
        pg.wait_for_selector(".news-card")
        zeiten = [text.split(" · ")[1] for text in pg.locator(".news-quelle").all_inner_texts()]
    assert not any(re.match(r"in \d", text) for text in zeiten), zeiten
    assert zeiten[0] == zeiten[2] and "30 Minuten" in zeiten[1], zeiten
