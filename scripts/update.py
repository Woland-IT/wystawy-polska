#!/usr/bin/env python3
"""Aktualizuje data/exhibitions.json i data/exhibitions.csv: wystawy w muzeach
i galeriach w największych polskich miastach.

Źródła (tylko publiczne strony, bez kluczy API, sama biblioteka standardowa):
  * bywa.my – wystawy w Warszawie (daty od–do, wstęp wolny jeśli podany),
  * kultour.pl – ogólnopolski kalendarz wystaw (wybrane większe instytucje),
  * strony muzeów: MNW (API WP), MNK, Zachęta, CSW Zamek Ujazdowski,
    BWA Wrocław, BWA Katowice, oraz w miarę dostępności MNWr, ECS, Łaźnia,
    Muzeum II Wojny Światowej, Arsenał w Poznaniu.

Jeśli któreś źródło zawiedzie, zostają jego poprzednie (aktualne lub przyszłe)
wystawy. Duplikaty między źródłami są scalane.
"""
from __future__ import annotations

import csv
import html
import json
from difflib import SequenceMatcher
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
JSON_PATH = os.path.join(DATA, "exhibitions.json")
CSV_PATH = os.path.join(DATA, "exhibitions.csv")

TZ = ZoneInfo("Europe/Warsaw")
DELAY = 1.0
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36 wystawy-polska "
    "(+https://github.com/Woland-IT/wystawy-polska)"
)
HORIZON_DAYS = 365  # nadchodzące wystawy do tylu dni w przód

GZM = [
    "Katowice", "Chorzów", "Bytom", "Sosnowiec", "Gliwice", "Zabrze",
    "Ruda Śląska", "Siemianowice Śląskie", "Świętochłowice", "Mysłowice",
    "Piekary Śląskie", "Dąbrowa Górnicza", "Będzin", "Tychy", "Czeladź",
]

CITIES = [
    {"id": "warszawa", "name": "Warszawa", "localities": ["Warszawa"]},
    {"id": "krakow", "name": "Kraków", "localities": ["Kraków"]},
    {"id": "wroclaw", "name": "Wrocław", "localities": ["Wrocław"]},
    {"id": "lodz", "name": "Łódź", "localities": ["Łódź"]},
    {"id": "poznan", "name": "Poznań", "localities": ["Poznań"]},
    {"id": "trojmiasto", "name": "Trójmiasto",
     "localities": ["Gdańsk", "Gdynia", "Sopot"]},
    {"id": "katowice", "name": "Katowice i okolice", "localities": GZM},
    {"id": "szczecin", "name": "Szczecin", "localities": ["Szczecin"]},
]

MONTHS_GEN = {
    "stycznia": 1, "lutego": 2, "marca": 3, "kwietnia": 4, "maja": 5,
    "czerwca": 6, "lipca": 7, "sierpnia": 8, "wrzesnia": 9, "września": 9,
    "pazdziernika": 10, "października": 10, "listopada": 11, "grudnia": 12,
}
MONTHS_NOM = {
    "styczen": 1, "styczeń": 1, "luty": 2, "marzec": 3, "kwiecien": 4,
    "kwiecień": 4, "maj": 5, "czerwiec": 6, "lipiec": 7, "sierpien": 8,
    "sierpień": 8, "wrzesien": 9, "wrzesień": 9, "pazdziernik": 10,
    "październik": 10, "listopad": 11, "grudzien": 12, "grudzień": 12,
}

SOURCE_RANK = {
    "Muzeum Narodowe w Warszawie": 5,
    "Muzeum Narodowe w Krakowie": 5,
    "Zachęta": 5,
    "CSW Zamek Ujazdowski": 5,
    "BWA Wrocław": 5,
    "BWA Katowice": 5,
    "Muzeum Narodowe we Wrocławiu": 5,
    "ECS": 5,
    "CSW Łaźnia": 5,
    "Muzeum II Wojny Światowej": 5,
    "Zamek Książąt Pomorskich": 5,
    "kultour.pl": 3,
    "bywa.my": 2,
}


def log(*a: Any) -> None:
    print(*a, file=sys.stderr, flush=True)


def today() -> date:
    return datetime.now(TZ).date()


def fold(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower().replace("ł", "l")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def strip_tags(text: str) -> str:
    text = re.sub(r"<script[\s\S]*?</script>", " ", text, flags=re.I)
    text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def abs_url(url: str, base: str) -> str:
    url = (url or "").strip()
    if not url or url.startswith("#"):
        return ""
    return urllib.parse.urljoin(base, url)


_last = [0.0]


def fetch(url: str, tries: int = 3, timeout: int = 40, headers: dict[str, str] | None = None) -> str:
    wait = DELAY - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    h = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.8",
        "Accept-Language": "pl-PL,pl;q=0.9,en;q=0.8",
    }
    if headers:
        h.update(headers)
    err: Exception | None = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                _last[0] = time.time()
                raw = resp.read()
                charset = resp.headers.get_content_charset() or "utf-8"
                return raw.decode(charset, errors="replace")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            err = exc
            _last[0] = time.time()
            code = getattr(exc, "code", None)
            log(f"Ostrzeżenie: {url} próba {i + 1}/{tries} nieudana ({exc})")
            if code in {401, 403, 404, 410}:
                raise
            if i + 1 < tries:
                time.sleep(2.5 * (i + 1))
    assert err is not None
    raise err


def fetch_json(url: str, tries: int = 3, timeout: int = 40) -> tuple[Any, dict[str, str]]:
    wait = DELAY - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    h = {
        "User-Agent": UA,
        "Accept": "application/json",
        "Accept-Language": "pl-PL,pl;q=0.9,en;q=0.8",
    }
    err: Exception | None = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                _last[0] = time.time()
                headers = {k.lower(): v for k, v in resp.headers.items()}
                raw = resp.read()
                charset = resp.headers.get_content_charset() or "utf-8"
                return json.loads(raw.decode(charset, errors="replace")), headers
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            err = exc
            _last[0] = time.time()
            code = getattr(exc, "code", None)
            log(f"Ostrzeżenie: {url} próba {i + 1}/{tries} nieudana ({exc})")
            if code in {401, 403, 404, 410}:
                raise
            if i + 1 < tries:
                time.sleep(2.5 * (i + 1))
    assert err is not None
    raise err


# ---------------------------------------------------------------------------
# Daty
# ---------------------------------------------------------------------------

def _parse_ymd(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_one_date(text: str | None, default_year: int | None = None) -> date | None:
    if not text:
        return None
    raw = html.unescape(str(text)).strip()
    if not raw:
        return None
    if re.fullmatch(r"\d{8}", raw):
        return _parse_ymd(int(raw[:4]), int(raw[4:6]), int(raw[6:8]))
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", raw)
    if m:
        return _parse_ymd(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b", raw)
    if m:
        return _parse_ymd(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    m = re.search(
        r"(\d{1,2})\s+([A-Za-zżźćńółęąśŻŹĆŃÓŁĘĄŚ]+)\s+(\d{4})",
        raw,
    )
    if m:
        mon = MONTHS_GEN.get(m.group(2).lower()) or MONTHS_NOM.get(m.group(2).lower())
        if mon:
            return _parse_ymd(int(m.group(3)), mon, int(m.group(1)))
    m = re.search(
        r"(\d{1,2})\s+([A-Za-zżźćńółęąśŻŹĆŃÓŁĘĄŚ]+)\b",
        raw,
    )
    if m and default_year:
        mon = MONTHS_GEN.get(m.group(2).lower()) or MONTHS_NOM.get(m.group(2).lower())
        if mon:
            return _parse_ymd(default_year, mon, int(m.group(1)))
    m = re.search(r"\b(\d{1,2})[./](\d{1,2})\b", raw)
    if m and default_year:
        return _parse_ymd(default_year, int(m.group(2)), int(m.group(1)))
    return None


def parse_range(text: str | None) -> tuple[date | None, date | None]:
    if not text:
        return None, None
    raw = html.unescape(str(text))
    raw = raw.replace("&#8212;", "–").replace("&ndash;", "–").replace("&mdash;", "–")
    raw = raw.replace("—", "–").replace("−", "–")
    raw = re.sub(r"\s+", " ", raw).strip()
    isos = re.findall(r"\d{4}-\d{2}-\d{2}", raw)
    if len(isos) >= 2:
        return parse_one_date(isos[0]), parse_one_date(isos[1])
    if len(isos) == 1:
        return parse_one_date(isos[0]), parse_one_date(raw.replace(isos[0], " ", 1))
    # DD-MM-YYYY najpierw do kropek, żeby myślnik w dacie nie dzielił zakresu
    raw = re.sub(r"\b(\d{1,2})-(\d{1,2})-(\d{4})\b", r"\1.\2.\3", raw)
    slashy = re.sub(r"\s*/\s*", ".", raw)
    parts = re.split(r"\s*[–\-]\s*", slashy, maxsplit=1)
    if len(parts) == 2:
        end = parse_one_date(parts[1])
        year = end.year if end else None
        start = parse_one_date(parts[0], default_year=year)
        return start, end
    one = parse_one_date(slashy)
    return one, None


# ---------------------------------------------------------------------------
# Miasta
# ---------------------------------------------------------------------------

def city_id_for(locality: str | None) -> str | None:
    if not locality:
        return None
    key = fold(locality)
    for city in CITIES:
        for loc in city["localities"]:
            if fold(loc) == key:
                return city["id"]
    return None


def city_from_text(*parts: str) -> tuple[str | None, str]:
    blob = " ".join(p for p in parts if p)
    # najpierw dokładne miejscowości, dłuższe nazwy przed krótszymi
    candidates: list[tuple[int, str, str]] = []
    for city in CITIES:
        for loc in city["localities"]:
            if re.search(r"(?<![A-Za-zżźćńółęąśŻŹĆŃÓŁĘĄŚ])" + re.escape(loc) + r"(?![A-Za-zżźćńółęąśŻŹĆŃÓŁĘĄŚ])", blob, re.I):
                candidates.append((len(loc), city["id"], loc))
    if candidates:
        candidates.sort(reverse=True)
        return candidates[0][1], candidates[0][2]
    folded = fold(blob)
    for city in CITIES:
        for loc in city["localities"]:
            if fold(loc) and fold(loc) in folded.split():
                return city["id"], loc
    return None, ""


def venue_city_name(city_id: str, explicit: str = "") -> str:
    if explicit:
        return explicit
    for city in CITIES:
        if city["id"] == city_id:
            return city["localities"][0]
    return ""


# ---------------------------------------------------------------------------
# Rekord wystawy
# ---------------------------------------------------------------------------

def make_exhibition(
    *,
    title: str,
    venue: str,
    city_id: str,
    city: str = "",
    date_start: date | None,
    date_end: date | None,
    typ: str = "czasowa",
    free: bool | None = None,
    url: str = "",
    source: str,
) -> dict[str, Any] | None:
    title = re.sub(r"\s+", " ", (title or "").strip())
    venue = re.sub(r"\s+", " ", (venue or "").strip())
    if not title:
        return None
    typ = "stala" if typ == "stala" else "czasowa"
    start, end = date_start, date_end
    if start and end and end < start:
        start, end = end, start
    return {
        "title": title,
        "venue": venue,
        "city": city or venue_city_name(city_id),
        "city_id": city_id,
        "date_start": start.isoformat() if start else "",
        "date_end": end.isoformat() if end else "",
        "type": typ,
        "free": free,
        "url": url,
        "source": source,
    }


def in_window(item: dict[str, Any], start: date, end: date) -> bool:
    ds = parse_one_date(item.get("date_start"))
    de = parse_one_date(item.get("date_end"))
    typ = item.get("type") or "czasowa"
    if typ == "stala":
        # stałe pokazujemy, o ile nie zakończono ich wcześniej
        if de and de < start:
            return False
        return True
    if de and de < start:
        return False
    if ds and ds > end:
        return False
    if not ds and not de:
        return False
    # sam początek bez końca, sprzed ponad dwóch miesięcy — raczej archiwum
    if ds and not de and (start - ds).days > 60:
        return False
    return True


# ---------------------------------------------------------------------------
# Źródło: bywa.my (Warszawa)
# ---------------------------------------------------------------------------

def parse_bywa_dane(page_html: str) -> dict[str, Any]:
    marker = "const DANE = "
    pos = page_html.find(marker)
    if pos < 0:
        raise RuntimeError("bywa.my: nie znaleziono obiektu DANE")
    data, _end = json.JSONDecoder().raw_decode(page_html, pos + len(marker))
    if not isinstance(data, dict) or "wystawy" not in data:
        raise RuntimeError("bywa.my: nieoczekiwany kształt danych")
    return data


def source_bywamy(start: date, end: date) -> list[dict[str, Any]]:
    page = fetch("https://bywa.my/")
    data = parse_bywa_dane(page)
    wystawy = data.get("wystawy") or []
    log(f"bywa.my: wygenerowano {data.get('wygenerowano')}, {len(wystawy)} wystaw")
    events: list[dict[str, Any]] = []
    for item in wystawy:
        title = (item.get("tytul") or "").strip()
        venue = (item.get("miejsce") or "").strip()
        if not title:
            continue
        try:
            od = date.fromisoformat(item["od"]) if item.get("od") else None
        except ValueError:
            od = None
        try:
            do = date.fromisoformat(item["do"]) if item.get("do") else None
        except ValueError:
            do = None
        rec = make_exhibition(
            title=title,
            venue=venue,
            city_id="warszawa",
            city="Warszawa",
            date_start=od,
            date_end=do,
            typ="czasowa",
            free=bool(item.get("wolny")) if "wolny" in item else None,
            url=(item.get("url") or "").strip(),
            source="bywa.my",
        )
        if rec and in_window(rec, start, end):
            events.append(rec)
    if not events:
        raise RuntimeError("bywa.my: brak wystaw w wybranym okresie")
    log(f"bywa.my: {len(events)} wystaw w oknie")
    return events


# ---------------------------------------------------------------------------
# Źródło: kultour.pl
# ---------------------------------------------------------------------------

def source_kultour(start: date, end: date) -> list[dict[str, Any]]:
    page = fetch("https://kultour.pl/kalendarz/")
    cards = re.findall(r"<article\b([^>]*)>(.*?)</article>", page, re.S | re.I)
    events: list[dict[str, Any]] = []
    skipped_city = 0
    for attrs, body in cards:
        meta = dict(re.findall(r'([\w:-]+)="([^"]*)"', attrs))
        if (meta.get("data-rodzaj") or "").lower() != "wystawa":
            continue
        title_m = re.search(r"<h3>(.*?)</h3>", body, re.S)
        title = strip_tags(title_m.group(1) if title_m else "")
        place_m = re.search(r'class="event-place">(.*?)</p>', body, re.S)
        place_txt = strip_tags(place_m.group(1) if place_m else "")
        # "Muzeum …, adres · Kraków"
        venue = place_txt
        city_name = (meta.get("data-miasto") or "").strip()
        if "·" in place_txt:
            left, right = place_txt.rsplit("·", 1)
            venue = left.strip().rstrip(",").strip()
            city_name = city_name or right.strip()
        city_id, loc = city_from_text(city_name, place_txt, venue)
        if not city_id:
            skipped_city += 1
            continue
        if not city_name:
            city_name = loc
        start_d = parse_one_date(meta.get("data-start"))
        end_d = parse_one_date(meta.get("data-end"))
        link_m = re.search(
            r'href="(https?://[^"]+)"[^>]*>Strona organizatora',
            body,
        )
        wstep = (meta.get("data-wstep") or "").strip().lower()
        free: bool | None = None
        if wstep in {"wolny", "darmowy", "bezplatny", "bezpłatny", "free", "1", "true"}:
            free = True
        elif wstep in {"platny", "płatny", "0", "false"}:
            free = False
        rec = make_exhibition(
            title=title,
            venue=venue,
            city_id=city_id,
            city=loc or city_name,
            date_start=start_d,
            date_end=end_d,
            typ="czasowa",
            free=free,
            url=link_m.group(1) if link_m else "https://kultour.pl/kalendarz/",
            source="kultour.pl",
        )
        if rec and in_window(rec, start, end):
            events.append(rec)
    log(f"kultour.pl: {len(events)} wystaw w miastach docelowych (pominięto {skipped_city} spoza listy)")
    if not events:
        raise RuntimeError("kultour.pl: brak wystaw w wybranych miastach")
    return events


# ---------------------------------------------------------------------------
# Źródło: Muzeum Narodowe w Warszawie (WP REST)
# ---------------------------------------------------------------------------

def source_mnw(start: date, end: date) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    page = 1
    total_pages = 1
    while page <= total_pages:
        url = (
            "https://mnw.pl/wp-json/wp/v2/exhibition"
            f"?per_page=100&page={page}&lang=pl&status=publish"
        )
        data, headers = fetch_json(url)
        try:
            total_pages = max(1, int(headers.get("x-wp-totalpages") or 1))
        except ValueError:
            total_pages = 1
        if not isinstance(data, list):
            raise RuntimeError("MNW: nieoczekiwana odpowiedź API")
        for item in data:
            title = strip_tags((item.get("title") or {}).get("rendered") or "")
            meta = item.get("meta") or {}
            if meta.get("_mnw_archived"):
                continue
            ds = parse_one_date(meta.get("exhibition_date_start"))
            de = parse_one_date(meta.get("exhibition_date_end"))
            is_perm = bool(meta.get("exhibition_is_permanent"))
            rec = make_exhibition(
                title=title,
                venue="Muzeum Narodowe w Warszawie",
                city_id="warszawa",
                city="Warszawa",
                date_start=ds,
                date_end=de,
                typ="stala" if is_perm else "czasowa",
                url=item.get("link") or "https://mnw.pl/pl/wystawy-czasowe/",
                source="Muzeum Narodowe w Warszawie",
            )
            if rec and in_window(rec, start, end):
                events.append(rec)
        page += 1
    log(f"MNW: {len(events)} wystaw w oknie")
    if not events:
        raise RuntimeError("MNW: brak wystaw w wybranym okresie")
    return events


# ---------------------------------------------------------------------------
# Źródło: Muzeum Narodowe w Krakowie (listing HTML)
# ---------------------------------------------------------------------------

def source_mnk(start: date, end: date) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    seen: set[str] = set()
    page_no = 1
    while page_no <= 6:
        url = "https://mnk.pl/wszystkie-wystawy/"
        if page_no > 1:
            url = f"https://mnk.pl/wszystkie-wystawy/page/{page_no}/"
        try:
            page = fetch(url)
        except Exception as exc:  # noqa: BLE001
            if page_no == 1:
                raise
            log(f"MNK: koniec paginacji na stronie {page_no} ({exc})")
            break
        cards = re.findall(
            r'<div class="article-card article-card--wystawy">(.*?)</div>\s*</div>\s*</div>',
            page,
            re.S,
        )
        if not cards:
            # luźniejszy podział
            cards = re.findall(
                r'class="article-card article-card--wystawy">(.*?)(?=class="article-card article-card--wystawy"|id="post-wystawy-results"|$)',
                page,
                re.S,
            )
        new = 0
        for body in cards:
            href_m = re.search(r'href="([^"]+)"', body)
            title_m = re.search(r"<h3>(.*?)</h3>", body, re.S)
            date_m = re.search(r'class="date-sec">(.*?)</div>', body, re.S)
            cat_m = re.search(r"Kategoria:\s*</span>(.*?)</span>", body, re.S)
            loc_m = re.search(r"Lokalizacja:\s*</span>(.*?)</span>", body, re.S)
            title = strip_tags(title_m.group(1) if title_m else "")
            href = abs_url(href_m.group(1) if href_m else "", url)
            if not title or href in seen:
                continue
            seen.add(href)
            ds, de = parse_range(strip_tags(date_m.group(1) if date_m else ""))
            cat = strip_tags(cat_m.group(1) if cat_m else "").lower()
            typ = "stala" if "stał" in cat else "czasowa"
            loc = strip_tags(loc_m.group(1) if loc_m else "")
            venue = "Muzeum Narodowe w Krakowie"
            if loc:
                venue = f"{venue} – {loc}"
            rec = make_exhibition(
                title=title,
                venue=venue,
                city_id="krakow",
                city="Kraków",
                date_start=ds,
                date_end=de,
                typ=typ,
                url=href or "https://mnk.pl/wszystkie-wystawy/",
                source="Muzeum Narodowe w Krakowie",
            )
            if rec and in_window(rec, start, end):
                events.append(rec)
                new += 1
        log(f"MNK: strona {page_no}, nowych {new}")
        if new == 0 and page_no > 1:
            break
        if 'data-mnk-page="' not in page and page_no == 1 and new:
            # jedna strona wystarcza
            if not re.search(r"/page/2|/wszystkie-wystawy/page/", page):
                break
        page_no += 1
    log(f"MNK: {len(events)} wystaw w oknie")
    if not events:
        raise RuntimeError("MNK: brak wystaw w wybranym okresie")
    return events


# ---------------------------------------------------------------------------
# Źródło: Zachęta
# ---------------------------------------------------------------------------

def source_zacheta(start: date, end: date) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    urls = [
        "https://zacheta.art.pl/pl/wystawy",
        "https://zacheta.art.pl/pl/wystawy/nadchodzace",
        "https://zacheta.art.pl/pl/wystawy/upcoming",
    ]
    seen: set[str] = set()
    fetched_any = False
    for url in urls:
        try:
            page = fetch(url)
        except Exception as exc:  # noqa: BLE001
            log(f"Zachęta: pominięto {url} ({exc})")
            continue
        fetched_any = True
        items = re.findall(
            r'<li class="list-item is-exhibition[^"]*">(.*?)</li>',
            page,
            re.S,
        )
        for body in items:
            href_m = re.search(r'href="([^"]+)"', body)
            title_m = re.search(r'class="list-item-maintitle">(.*?)</div>', body, re.S)
            date_m = re.search(r'class="list-item-date">(.*?)</div>', body, re.S)
            venue_m = re.search(r'class="list-item-venue">(.*?)</div>', body, re.S)
            title = strip_tags(title_m.group(1) if title_m else "")
            href = abs_url(href_m.group(1) if href_m else "", url)
            if not title or href in seen:
                continue
            seen.add(href)
            ds, de = parse_range(strip_tags(date_m.group(1) if date_m else ""))
            venue = strip_tags(venue_m.group(1) if venue_m else "")
            if venue.endswith(" Zachęta") and "Narodowa Galeria" in venue:
                venue = venue[: -len(" Zachęta")].strip()
            if not venue or venue.lower() == "zachęta":
                venue = "Zachęta – Narodowa Galeria Sztuki"
            rec = make_exhibition(
                title=title,
                venue=venue,
                city_id="warszawa",
                city="Warszawa",
                date_start=ds,
                date_end=de,
                typ="czasowa",
                url=href or url,
                source="Zachęta",
            )
            if rec and in_window(rec, start, end):
                events.append(rec)
    log(f"Zachęta: {len(events)} wystaw w oknie")
    if not fetched_any:
        raise RuntimeError("Zachęta: nie udało się pobrać strony")
    if not events:
        raise RuntimeError("Zachęta: brak wystaw w wybranym okresie")
    return events


# ---------------------------------------------------------------------------
# Źródło: CSW Zamek Ujazdowski
# ---------------------------------------------------------------------------

def source_csw(start: date, end: date) -> list[dict[str, Any]]:
    url = "https://u-jazdowski.pl/program/wystawy"
    page = fetch(url)
    blocks = re.findall(
        r'<div class="item-box event-box[^"]*">(.*?)(?=<div class="item-box event-box|$)',
        page,
        re.S,
    )
    events: list[dict[str, Any]] = []
    for body in blocks:
        href_m = re.search(r'href="([^"]+)"', body)
        title_m = re.search(r'class="title fs-30[^"]*">(.*?)</(?:div|h2|h3|p)>', body, re.S)
        if not title_m:
            title_m = re.search(r'class="title[^"]*">(.*?)</(?:div|h2|h3|p)>', body, re.S)
        date_m = re.search(r'class="event-box-meta-top[^"]*">(.*?)</div>', body, re.S)
        title = strip_tags(title_m.group(1) if title_m else "")
        href = abs_url(href_m.group(1) if href_m else "", url)
        ds, de = parse_range(strip_tags(date_m.group(1) if date_m else ""))
        rec = make_exhibition(
            title=title,
            venue="CSW Zamek Ujazdowski",
            city_id="warszawa",
            city="Warszawa",
            date_start=ds,
            date_end=de,
            typ="czasowa",
            url=href or url,
            source="CSW Zamek Ujazdowski",
        )
        if rec and in_window(rec, start, end):
            events.append(rec)
    log(f"CSW Zamek Ujazdowski: {len(events)} wystaw w oknie")
    if not events:
        raise RuntimeError("CSW: brak wystaw w wybranym okresie")
    return events


# ---------------------------------------------------------------------------
# Źródło: BWA Wrocław
# ---------------------------------------------------------------------------

def source_bwa_wroclaw(start: date, end: date) -> list[dict[str, Any]]:
    url = "https://bwa.wroc.pl/rodzaj-wydarzenia/wystawa/"
    page = fetch(url)
    cards = re.findall(r'<li class="c-card">(.*?)</li>', page, re.S)
    events: list[dict[str, Any]] = []
    for body in cards:
        href_m = re.search(r'href="([^"]+)"', body)
        title_m = re.search(r'class="c-card__title">(.*?)</h2>', body, re.S)
        date_m = re.search(r'class="c-card__dates">(.*?)</p>', body, re.S)
        title = strip_tags(title_m.group(1) if title_m else "")
        href = abs_url(href_m.group(1) if href_m else "", url)
        ds, de = parse_range(strip_tags(date_m.group(1) if date_m else ""))
        rec = make_exhibition(
            title=title,
            venue="BWA Wrocław",
            city_id="wroclaw",
            city="Wrocław",
            date_start=ds,
            date_end=de,
            typ="czasowa",
            url=href or url,
            source="BWA Wrocław",
        )
        if rec and in_window(rec, start, end):
            events.append(rec)
    log(f"BWA Wrocław: {len(events)} wystaw w oknie")
    if not events:
        raise RuntimeError("BWA Wrocław: brak wystaw w wybranym okresie")
    return events


# ---------------------------------------------------------------------------
# Źródło: BWA Katowice
# ---------------------------------------------------------------------------

def source_bwa_katowice(start: date, end: date) -> list[dict[str, Any]]:
    url = "https://bwa.katowice.pl/wystawy/"
    page = fetch(url)
    tiles = re.findall(r'<div class="m-tile\b[^"]*"(.*?)</div>\s*</div>', page, re.S)
    events: list[dict[str, Any]] = []
    seen: set[str] = set()
    for body in tiles:
        href_m = re.search(r'href="([^"]+)"', body)
        title_m = re.search(r'class="m-tile__title">(.*?)</h3>', body, re.S)
        date_m = re.search(r'class="m-tile__date">(.*?)</span>', body, re.S)
        title = strip_tags(title_m.group(1) if title_m else "")
        href = abs_url(href_m.group(1) if href_m else "", url)
        if not title or href in seen:
            continue
        seen.add(href)
        ds, de = parse_range(strip_tags(date_m.group(1) if date_m else ""))
        rec = make_exhibition(
            title=title,
            venue="BWA Katowice",
            city_id="katowice",
            city="Katowice",
            date_start=ds,
            date_end=de,
            typ="czasowa",
            url=href or url,
            source="BWA Katowice",
        )
        if rec and in_window(rec, start, end):
            events.append(rec)
    log(f"BWA Katowice: {len(events)} wystaw w oknie")
    if not events:
        raise RuntimeError("BWA Katowice: brak wystaw w wybranym okresie")
    return events


# ---------------------------------------------------------------------------
# Źródła dodatkowe (best-effort)
# ---------------------------------------------------------------------------

def source_mnwr(start: date, end: date) -> list[dict[str, Any]]:
    urls = [
        "https://mnwr.pl/wystawy-czasowe/",
        "https://mnwr.pl/category/wystawy-czasowe/",
        "https://mnwr.pl/category/wystawy/wystawy-czasowe/",
        "https://mnwr.pl/category/wystawy/",
    ]
    page = ""
    used = ""
    for url in urls:
        try:
            page = fetch(url)
            used = url
            if "404" in (re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S) or [""])[0].lower():
                continue
            break
        except Exception as exc:  # noqa: BLE001
            log(f"MNWr: pominięto {url} ({exc})")
    if not page:
        raise RuntimeError("MNWr: nie udało się pobrać listy wystaw")
    teasers = re.findall(
        r'<article\b[^>]*>(.*?)</article>|<div class="post-teaser[^"]*">(.*?)</div>\s*</div>',
        page,
        re.S,
    )
    events: list[dict[str, Any]] = []
    seen: set[str] = set()
    chunks = [a or b for a, b in teasers] if teasers and isinstance(teasers[0], tuple) else teasers
    if not chunks:
        # tytuły teaserów
        for m in re.finditer(
            r'class="post-teaser__title">\s*<a href="([^"]+)"[^>]*>(.*?)</a>',
            page,
            re.S,
        ):
            chunks.append(f'<a href="{m.group(1)}">{m.group(2)}</a>')
    for body in chunks:
        href_m = re.search(r'href="([^"]+)"', body)
        title = strip_tags(
            (re.search(r'post-teaser__title[^>]*>(.*?)</', body, re.S) or re.search(r"<h[123][^>]*>(.*?)</h[123]>", body, re.S) or type("X", (), {"group": lambda _s, i: ""})()).group(1)
            if True else ""
        )
        # simpler:
        title_m = re.search(r'post-teaser__title[^>]*>(.*?)</(?:h1|h2|h3|div|p)>', body, re.S)
        if not title_m:
            title_m = re.search(r"<h[123][^>]*>(.*?)</h[123]>", body, re.S)
        if not title_m:
            title_m = re.search(r"<a [^>]+>(.*?)</a>", body, re.S)
        title = strip_tags(title_m.group(1) if title_m else "")
        href = abs_url(href_m.group(1) if href_m else "", used)
        if not title or not href or href in seen:
            continue
        if "mnwr.pl" not in href:
            continue
        seen.add(href)
        date_m = re.search(
            r'(?:datetime="([^"]+)"|class="[^"]*date[^"]*"[^>]*>(.*?)</)',
            body,
            re.S,
        )
        blob = " ".join(g for g in (date_m.groups() if date_m else ()) if g) or strip_tags(body)
        ds, de = parse_range(blob)
        # bez dat z listy – spróbuj strony wystawy tylko gdy wygląda na wystawę
        if not ds and not de and href.startswith("https://mnwr.pl/"):
            try:
                detail = fetch(href)
            except Exception:  # noqa: BLE001
                detail = ""
            if detail:
                ds, de = parse_range_from_page(detail)
        rec = make_exhibition(
            title=title,
            venue="Muzeum Narodowe we Wrocławiu",
            city_id="wroclaw",
            city="Wrocław",
            date_start=ds,
            date_end=de,
            typ="czasowa",
            url=href,
            source="Muzeum Narodowe we Wrocławiu",
        )
        if rec and in_window(rec, start, end):
            events.append(rec)
    log(f"MNWr: {len(events)} wystaw w oknie (źródło {used})")
    if not events:
        raise RuntimeError("MNWr: brak wystaw z datami w wybranym okresie")
    return events


def parse_range_from_page(page: str) -> tuple[date | None, date | None]:
    # JSON-LD first
    for block in re.findall(
        r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        page,
        re.I | re.S,
    ):
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        items = data if isinstance(data, list) else [data]
        if isinstance(data, dict) and "@graph" in data:
            items = data["@graph"]
        for obj in items:
            if not isinstance(obj, dict):
                continue
            types = obj.get("@type")
            types_l = [types] if isinstance(types, str) else (types or [])
            if any("Event" in t or "Exhibition" in t for t in types_l if isinstance(t, str)):
                ds = parse_one_date((obj.get("startDate") or "")[:10])
                de = parse_one_date((obj.get("endDate") or "")[:10])
                if ds or de:
                    return ds, de
    # typowe polskie sformułowania
    m = re.search(
        r"(?:czynna|trwa|wystawa|termin)[^.<]{0,40}?"
        r"(\d{1,2}[./]\d{1,2}[./]\d{4}|\d{1,2}\s+[a-ząćęłńóśźż]+(?:\s+\d{4})?)"
        r"\s*[–\-do]+\s*"
        r"(\d{1,2}[./]\d{1,2}[./]\d{4}|\d{1,2}\s+[a-ząćęłńóśźż]+\s+\d{4})",
        page,
        re.I,
    )
    if m:
        return parse_range(m.group(1) + " – " + m.group(2))
    dates = re.findall(r"\d{1,2}[./]\d{1,2}[./]\d{4}", strip_tags(page)[:4000])
    if len(dates) >= 2:
        return parse_one_date(dates[0]), parse_one_date(dates[1])
    return None, None


def source_ecs(start: date, end: date) -> list[dict[str, Any]]:
    url = "https://ecs.gda.pl/aktywnosci/wystawy-czasowe/"
    page = fetch(url)
    events: list[dict[str, Any]] = []
    # karty wydarzeń
    items = re.findall(r'<a[^>]+href="(https://ecs\.gda\.pl/[^"]+)"[^>]*>(.*?)</a>', page, re.S)
    seen: set[str] = set()
    for href, inner in items:
        if href.rstrip("/") == url.rstrip("/") or href in seen:
            continue
        if "/wystaw" not in href and "/aktywnosci/" not in href:
            continue
        title = strip_tags(inner)
        if not title or len(title) < 4:
            continue
        seen.add(href)
        # daty często obok w rodzicu – wyszukaj otoczenie
        idx = page.find(href)
        blob = page[max(0, idx - 200): idx + 800]
        ds, de = parse_range(strip_tags(blob))
        if not ds and not de:
            try:
                detail = fetch(href)
                ds, de = parse_range_from_page(detail)
            except Exception:  # noqa: BLE001
                pass
        rec = make_exhibition(
            title=title,
            venue="Europejskie Centrum Solidarności",
            city_id="trojmiasto",
            city="Gdańsk",
            date_start=ds,
            date_end=de,
            typ="czasowa",
            url=href,
            source="ECS",
        )
        if rec and in_window(rec, start, end):
            events.append(rec)
    # dedupe by url
    uniq: dict[str, dict[str, Any]] = {}
    for e in events:
        uniq[e["url"]] = e
    events = list(uniq.values())
    log(f"ECS: {len(events)} wystaw w oknie")
    if not events:
        raise RuntimeError("ECS: brak wystaw w wybranym okresie")
    return events


def source_laznia(start: date, end: date) -> list[dict[str, Any]]:
    url = "https://www.laznia.pl/wystawy/"
    page = fetch(url)
    events: list[dict[str, Any]] = []
    # strona bywa oszczędna; szukaj odnośników do wystaw
    for href, inner in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', page, re.S):
        full = abs_url(href, url)
        if "laznia.pl" not in full:
            continue
        if not re.search(r"/wystaw|/exhibition", full, re.I):
            continue
        if full.rstrip("/") == url.rstrip("/"):
            continue
        title = strip_tags(inner)
        if not title or len(title) < 3:
            continue
        idx = page.find(href)
        blob = page[max(0, idx - 150): idx + 700]
        ds, de = parse_range(strip_tags(blob))
        rec = make_exhibition(
            title=title,
            venue="CSW Łaźnia",
            city_id="trojmiasto",
            city="Gdańsk",
            date_start=ds,
            date_end=de,
            typ="czasowa",
            url=full,
            source="CSW Łaźnia",
        )
        if rec and in_window(rec, start, end):
            events.append(rec)
    # unikalne po URL, dłuższy tytuł wygrywa
    best: dict[str, dict[str, Any]] = {}
    for e in events:
        prev = best.get(e["url"])
        if not prev or len(e["title"]) > len(prev["title"]):
            best[e["url"]] = e
    events = list(best.values())
    log(f"CSW Łaźnia: {len(events)} wystaw w oknie")
    if not events:
        raise RuntimeError("Łaźnia: brak wystaw w wybranym okresie")
    return events


def source_muzeum1939(start: date, end: date) -> list[dict[str, Any]]:
    url = "https://www.muzeum1939.pl/wystawy"
    page = fetch(url)
    events: list[dict[str, Any]] = []
    cards = re.findall(r'<div class="mws-card[^"]*">(.*?)</div>\s*</div>', page, re.S)
    if not cards:
        cards = re.findall(r'class="mws-card[^"]*"(.*?)(?=class="mws-card|$)', page, re.S)
    for body in cards:
        href_m = re.search(r'href="([^"]+)"', body)
        title_m = re.search(r"<h[123][^>]*>(.*?)</h[123]>", body, re.S)
        title = strip_tags(title_m.group(1) if title_m else "")
        if not title:
            title = strip_tags(re.search(r'alt="([^"]+)"', body).group(1) if re.search(r'alt="([^"]+)"', body) else "")
        href = abs_url(href_m.group(1) if href_m else "", url)
        ds, de = parse_range(strip_tags(body))
        if not title or fold(title) in {"wystawa", "wystawy", "wystawy czasowe"}:
            continue
        rec = make_exhibition(
            title=title,
            venue="Muzeum II Wojny Światowej",
            city_id="trojmiasto",
            city="Gdańsk",
            date_start=ds,
            date_end=de,
            typ="czasowa",
            url=href or url,
            source="Muzeum II Wojny Światowej",
        )
        if rec and in_window(rec, start, end):
            events.append(rec)
    log(f"Muzeum II Wojny: {len(events)} wystaw w oknie")
    if not events:
        raise RuntimeError("Muzeum II Wojny: brak wystaw w wybranym okresie")
    return events


def source_zamek_szczecin(start: date, end: date) -> list[dict[str, Any]]:
    url = "https://zamek.szczecin.pl/wydarzenia/wystawy/"
    page = fetch(url)
    items = re.findall(r'<div class="event-details">(.*?)</div>', page, re.S)
    events: list[dict[str, Any]] = []
    seen: set[str] = set()
    for body in items:
        href_m = re.search(r'href="(https://zamek\.szczecin\.pl/wydarzenie/wystawy/[^"]+)"', body)
        if not href_m:
            href_m = re.search(r'href="(/wydarzenie/wystawy/[^"]+)"', body)
        title_m = re.search(r'class="title">(.*?)</p>', body, re.S)
        date_m = re.search(r'class="date">(.*?)</p>', body, re.S)
        title = strip_tags(title_m.group(1) if title_m else "")
        href = abs_url(href_m.group(1) if href_m else "", url)
        if not title or not href or href in seen:
            continue
        if re.search(r"^katalog wystawy|^newsletter$", title, re.I):
            continue
        typ = "stala" if re.search(r"wystawa stała|wystawy stałe", title, re.I) else "czasowa"
        title_clean = re.sub(r"\s*\|\s*WYSTAWA\s+(STAŁA|PLENEROWA)\s*$", "", title, flags=re.I).strip()
        ds, de = parse_range(strip_tags(date_m.group(1) if date_m else ""))
        # archiwum na dole strony: pojedyncza stara data otwarcia
        if typ != "stala" and ds and not de and ds < start:
            break
        rec = make_exhibition(
            title=title_clean or title,
            venue="Zamek Książąt Pomorskich w Szczecinie",
            city_id="szczecin",
            city="Szczecin",
            date_start=ds,
            date_end=de,
            typ=typ,
            url=href,
            source="Zamek Książąt Pomorskich",
        )
        if rec and typ == "stala":
            events.append(rec)
            seen.add(href)
        elif rec and in_window(rec, start, end):
            events.append(rec)
            seen.add(href)
        elif rec and typ == "czasowa" and not ds and not de:
            # trwająca wystawa plenerowa bez podanego terminu
            events.append(rec)
            seen.add(href)
    log(f"Zamek Szczecin: {len(events)} wystaw w oknie")
    if not events:
        raise RuntimeError("Zamek Szczecin: brak wystaw w wybranym okresie")
    return events


# ---------------------------------------------------------------------------
# Scalanie i zapis
# ---------------------------------------------------------------------------

TITLE_STOP = {
    "wystawa", "wystawy", "wystawe", "czasowa", "czasowe", "czasowy",
    "galeria", "muzeum", "pokaz", "zapowiedz", "kolekcja", "odslona",
}

def similar(left: str, right: str) -> bool:
    a, b = fold(left), fold(right)
    if not a or not b:
        return False
    if a == b:
        return True
    if a in b or b in a:
        return abs(len(a) - len(b)) <= 24 or min(len(a), len(b)) >= 16
    if SequenceMatcher(None, a, b).ratio() >= 0.8:
        return True
    wa, wb = set(a.split()), set(b.split())
    if not wa or not wb:
        return False
    inter = len(wa & wb)
    return inter >= 3 and inter / min(len(wa), len(wb)) >= 0.7


def distinctive_tokens(title: str) -> set[str]:
    return {t for t in fold(title).split() if len(t) >= 4 and t not in TITLE_STOP}


def same_dates(a: dict[str, Any], b: dict[str, Any]) -> bool:
    # puste daty (np. dwie różne wystawy stałe) nie liczą się jako „ten sam termin”
    ds_a, de_a = a.get("date_start") or "", a.get("date_end") or ""
    ds_b, de_b = b.get("date_start") or "", b.get("date_end") or ""
    if not ds_a or not ds_b:
        return False
    return ds_a == ds_b and de_a == de_b


def compact(value: str) -> str:
    """fold bez spacji, żeby „U-jazdowski” i „Ujazdowski” się zgadzały."""
    return fold(value).replace(" ", "")


def venue_close(left: str, right: str) -> bool:
    va, vb = fold(left), fold(right)
    if not va or not vb or va in vb or vb in va or similar(left, right):
        return True
    ca, cb = compact(left), compact(right)
    if not ca or not cb:
        return True
    if ca == cb or (len(ca) >= 8 and ca in cb) or (len(cb) >= 8 and cb in ca):
        return True
    return False


def dates_overlap(a: dict[str, Any], b: dict[str, Any]) -> bool:
    a_s = parse_one_date(a.get("date_start"))
    a_e = parse_one_date(a.get("date_end")) or a_s
    b_s = parse_one_date(b.get("date_start"))
    b_e = parse_one_date(b.get("date_end")) or b_s
    if not (a_s and b_s and a_e and b_e):
        # jeśli brak dat, porównuj tylko tytuł+miasto
        return True
    return not (a_e < b_s or b_e < a_s)


def is_duplicate(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a.get("city_id") != b.get("city_id"):
        return False
    title_a, title_b = a.get("title") or "", b.get("title") or ""
    if similar(title_a, title_b):
        title_ok = True
    elif same_dates(a, b) and len(distinctive_tokens(title_a) & distinctive_tokens(title_b)) >= 2:
        title_ok = True
    else:
        title_ok = False
    if not title_ok:
        return False
    return venue_close(a.get("venue") or "", b.get("venue") or "") and dates_overlap(a, b)


def url_quality(url: str, venue: str = "") -> int:
    """Wyżej ocenia stronę wystawy w instytucji, niżej ogólny kalendarz albo artykuł."""
    url = (url or "").strip()
    if not url:
        return 0
    parsed = urllib.parse.urlparse(url)
    host = (parsed.netloc or "").lower().removeprefix("www.")
    path = (parsed.path or "").lower()
    full = (host + path)
    score = 1
    if any(s in full for s in ("/news/", "/kalendarz", "/events", "gazeta.pl/")):
        score -= 3
    if path.rstrip("/") in ("", "/wystawy", "/wystawy/home", "/pl/pl-wystawy"):
        score -= 1
    if any(s in path for s in ("/wystaw", "/program/", "/wydarzenie/", "/wydarzenia/")):
        score += 2
    ven, ho = compact(venue), compact(host.split(".")[0] if host else "")
    if ho and len(ho) >= 5 and ven and (ho in ven or ven[:8] in ho or ven in compact(host)):
        score += 3
    return score


def better(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    ra = SOURCE_RANK.get(a.get("source") or "", 1)
    rb = SOURCE_RANK.get(b.get("source") or "", 1)
    winner, loser = (a, b) if ra >= rb else (b, a)
    # uzupełnij braki z drugiego rekordu
    out = dict(winner)
    for key in ("venue", "date_start", "date_end"):
        if not out.get(key) and loser.get(key):
            out[key] = loser[key]
    # dłuższy opis miejsca (z adresem) jest przydatniejszy
    if len(loser.get("venue") or "") > len(out.get("venue") or "") + 8:
        out["venue"] = loser["venue"]
    qa, qb = url_quality(out.get("url") or "", out.get("venue") or ""), url_quality(loser.get("url") or "", out.get("venue") or "")
    if not out.get("url") or qb > qa:
        if loser.get("url"):
            out["url"] = loser["url"]
    if out.get("free") is None and loser.get("free") is not None:
        out["free"] = loser["free"]
    if len(loser.get("title") or "") > len(out.get("title") or "") + 8:
        # nie nadpisuj lepszego źródła krótszym tytułem, ale dłuższy z agregatora bywa pełniejszy
        if rb >= ra:
            out["title"] = loser["title"]
    return out


def merge_events(groups: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for group in groups:
        for item in group:
            found = None
            for i, existing in enumerate(merged):
                if is_duplicate(existing, item):
                    found = i
                    break
            if found is None:
                merged.append(item)
            else:
                merged[found] = better(merged[found], item)
    def sort_key(e: dict[str, Any]) -> tuple:
        ds = e.get("date_start") or "9999-99-99"
        de = e.get("date_end") or "9999-99-99"
        return (ds, de, e.get("city_id") or "", fold(e.get("title") or ""))
    merged.sort(key=sort_key)
    return merged


def previous_by_source(payload: Any) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(payload, dict):
        return {}
    out: dict[str, list[dict[str, Any]]] = {}
    for ev in payload.get("events") or []:
        if not isinstance(ev, dict):
            continue
        src = ev.get("source") or ""
        out.setdefault(src, []).append(ev)
    return out


def keep_future(events: list[dict[str, Any]], start: date, end: date) -> list[dict[str, Any]]:
    return [e for e in events if in_window(e, start, end)]


def fetch_or_previous(
    name: str,
    loader,
    previous: list[dict[str, Any]],
    start: date,
    end: date,
    stale: list[str],
) -> list[dict[str, Any]]:
    try:
        events = loader()
        log(f"OK  {name}: {len(events)}")
        return events
    except Exception as exc:  # noqa: BLE001
        kept = keep_future(previous, start, end)
        log(f"BŁĄD {name}: {exc}. Zostawiam {len(kept)} wcześniejszych rekordów.")
        if kept:
            stale.append(name)
        return kept


def write_csv(events: list[dict[str, Any]]) -> None:
    os.makedirs(DATA, exist_ok=True)
    fields = ["title", "venue", "city", "city_id", "date_start", "date_end", "type", "free", "url", "source"]
    with open(CSV_PATH, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for e in events:
            row = {k: e.get(k, "") for k in fields}
            if row["free"] is True:
                row["free"] = "1"
            elif row["free"] is False:
                row["free"] = "0"
            else:
                row["free"] = ""
            w.writerow(row)


def main() -> int:
    os.makedirs(DATA, exist_ok=True)
    start = today()
    end = start + timedelta(days=HORIZON_DAYS)
    previous = previous_by_source(json.loads(open(JSON_PATH, encoding="utf-8").read()) if os.path.exists(JSON_PATH) else {})
    stale: list[str] = []

    sources = [
        ("bywa.my", lambda: source_bywamy(start, end)),
        ("kultour.pl", lambda: source_kultour(start, end)),
        ("Muzeum Narodowe w Warszawie", lambda: source_mnw(start, end)),
        ("Muzeum Narodowe w Krakowie", lambda: source_mnk(start, end)),
        ("Zachęta", lambda: source_zacheta(start, end)),
        ("CSW Zamek Ujazdowski", lambda: source_csw(start, end)),
        ("BWA Wrocław", lambda: source_bwa_wroclaw(start, end)),
        ("BWA Katowice", lambda: source_bwa_katowice(start, end)),
        ("Muzeum Narodowe we Wrocławiu", lambda: source_mnwr(start, end)),
        ("ECS", lambda: source_ecs(start, end)),
        ("CSW Łaźnia", lambda: source_laznia(start, end)),
        ("Muzeum II Wojny Światowej", lambda: source_muzeum1939(start, end)),
        ("Zamek Książąt Pomorskich", lambda: source_zamek_szczecin(start, end)),
    ]

    groups: list[list[dict[str, Any]]] = []
    ok: list[str] = []
    failed: list[str] = []
    for name, loader in sources:
        evs = fetch_or_previous(name, loader, previous.get(name) or [], start, end, stale)
        if evs and name not in stale:
            ok.append(name)
        elif name in stale:
            failed.append(name)
        elif not evs:
            failed.append(name)
        groups.append(evs)

    events = merge_events(groups)
    now = datetime.now(TZ).isoformat(timespec="seconds")
    # data_to: najdalszy koniec albo horyzont
    farthest = end
    for e in events:
        de = parse_one_date(e.get("date_end"))
        ds = parse_one_date(e.get("date_start"))
        if de and de > farthest:
            farthest = de
        elif ds and ds > farthest:
            farthest = ds

    payload = {
        "updated_at": now,
        "date_from": start.isoformat(),
        "date_to": farthest.isoformat(),
        "cities": [{"id": c["id"], "name": c["name"]} for c in CITIES],
        "events": events,
        "sources_ok": ok,
        "sources_failed": failed,
        "stale_sources": stale,
    }
    with open(JSON_PATH, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    write_csv(events)

    counts: dict[str, int] = {c["id"]: 0 for c in CITIES}
    now_c = upc = 0
    for e in events:
        counts[e["city_id"]] = counts.get(e["city_id"], 0) + 1
        ds = parse_one_date(e.get("date_start"))
        de = parse_one_date(e.get("date_end"))
        if ds and ds > start:
            upc += 1
        elif de is None or de >= start:
            now_c += 1
    log(
        f"Zapisano {len(events)} wystaw "
        f"(trwają {now_c}, wkrótce {upc}) do {farthest.isoformat()}."
    )
    for c in CITIES:
        log(f"  {c['name']}: {counts[c['id']]}")
    if failed:
        log("Źródła, które tym razem nie dały nowych danych:", ", ".join(failed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
