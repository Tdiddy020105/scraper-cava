"""Adressen zoeken op logies of kamerverhuur in een gekozen regio.

Eerst het Omgevingsloket (DSO) als DSO_API_KEY gezet is. Anders, of als
aanvulling, de open bestemmingsplankaart van PDOK. Adressen komen uit de BAG.
"""

from __future__ import annotations

import gzip
import json
import math
import re
import time
import xml.etree.ElementTree as ET
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import loket as loketbron
import ruimte as ruimtebron

USER_AGENT = "Scraper/0.3 (bestemming, omgevingsloket en BAG)"
WMS = "https://service.pdok.nl/kadaster/plu/wms/v1_0"
TILES = "https://service.pdok.nl/omgevingswet/ruimtelijkeplannen/api/v1_0/plannen"
LOCATIE = "https://api.pdok.nl/bzk/locatieserver/search/v3_1/free"
BAG = "https://api.pdok.nl/kadaster/bag/ogc/v2/collections/adres/items"
BAG_VBO = "https://api.pdok.nl/kadaster/bag/ogc/v2/collections/verblijfsobject/items"
GRENZEN = "https://api.pdok.nl/kadaster/bestuurlijkegebieden/ogc/v1/collections/gemeentegebied/items"
PROVINCIES_GRENZEN = "https://api.pdok.nl/kadaster/bestuurlijkegebieden/ogc/v1/collections/provinciegebied/items"
PROVINCIES = {
    "Drenthe", "Flevoland", "Fryslân", "Gelderland", "Groningen", "Limburg",
    "Noord-Brabant", "Noord-Holland", "Overijssel", "Utrecht", "Zeeland", "Zuid-Holland",
}
# Eigen lijsten: dit zijn geen officiële regio's.
REGIOS = {
    "Zuid-Gelderland": ("Gelderland", {
        "Arnhem", "Beuningen", "Berg en Dal", "Buren", "Culemborg", "Doesburg", "Duiven",
        "Heumen", "Lingewaard", "Maasdriel", "Montferland", "Neder-Betuwe", "Nijmegen",
        "Overbetuwe", "Renkum", "Rheden", "Rozendaal", "Tiel", "West Betuwe",
        "West Maas en Waal", "Westervoort", "Wijchen", "Zaltbommel", "Zevenaar",
    }),
    "Zuid-Utrecht": ("Utrecht", {
        "Bunnik", "Houten", "IJsselstein", "Lopik", "Montfoort", "Nieuwegein", "Oudewater",
        "Rhenen", "Utrechtse Heuvelrug", "Vijfheerenlanden", "Wijk bij Duurstede", "Zeist",
    }),
}
SRU_URL = "https://repository.overheid.nl/sru"
VOLGORDES = {"adres", "adres-desc", "woonplaats", "bestemming", "oppervlakte"}
VOORGANGER = {
    "0014": ["0040"],
    "0361": ["0365"],
    "0484": ["0499"],
    "0575": ["0576"],
    "1901": ["0497"],
    "1940": ["0055"],
    "1945": ["0282"],
    "1949": ["0063", "0070", "1908"],
    "1950": ["0048"],
    "1952": ["0040", "1987"],
    "1959": ["0000"],
    "1960": ["0236", "0733"],
    "1961": ["0545", "0707"],
    "1963": ["0584", "0585"],
    "1966": ["1651"],
    "1970": ["0058", "1722"],
    "1979": ["0003", "0010"],
    "1980": ["0416"],
    "1982": ["0756", "0815", "1702"],
    "1992": ["0501", "0614"],
}
_provincie_cache: dict[str, list[dict]] = {}
PAGE_SIZE = 50
MAX_MATCHES = 2000
ORIGIN_X = -285401.92
ORIGIN_Y = 903401.92
TERMS = loketbron.TERMS
PLAN_TYPES = {"bestemmingsplan", "wijzigingsplan", "uitwerkingsplan", "beheersverordening", "inpassingsplan"}
PLAN_ID = re.compile(r"NL\.IMRO\.\d{4}\.[A-Za-z0-9]+-[A-Za-z0-9]+")
_cache: dict[str, tuple[float, dict]] = {}
_INDEX: dict[str, dict[str, list[str]]] = json.loads(
    (Path(__file__).parent / "netlify" / "functions" / "plannen-index.json").read_text(encoding="utf-8")
)


def plannen_uit_index(code: str, gekozen: list[str]) -> list[str]:
    codes = [code] + VOORGANGER.get(code or "", [])
    buckets = loketbron.index_termen(gekozen)
    ids: list[str] = []
    for gemeente in codes:
        for term in buckets:
            for plan_id in (_INDEX.get(gemeente) or {}).get(term) or []:
                if plan_id not in ids:
                    ids.append(plan_id)
    return ids


def fetch(url: str, accept: str = "*/*", timeout: int = 25) -> tuple[int, bytes]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def locatie(query: str, soort: str) -> dict | None:
    url = LOCATIE + "?" + urllib.parse.urlencode(
        {"q": query, "fq": f"type:{soort}", "rows": "1", "fl": "weergavenaam,centroide_ll,centroide_rd,gemeentenaam,gemeentecode,woonplaatsnaam"}
    )
    status, raw = fetch(url, "application/json")
    if status != 200:
        return None
    docs = json.loads(raw.decode("utf-8")).get("response", {}).get("docs") or []
    return docs[0] if docs else None


def wgs_naar_rd(lat: float, lon: float) -> tuple[float, float]:
    phi = 0.36 * (lat - 52.15517440)
    lam = 0.36 * (lon - 5.38720621)
    x = 155000.0
    y = 463000.0
    for power_phi, power_lam, coefficient in (
        (0, 1, 190094.945), (1, 1, -11832.228), (2, 1, -114.221), (0, 3, -32.391),
        (1, 0, -0.705), (3, 1, -2.340), (1, 3, -0.008), (2, 3, 0.0), (0, 2, -0.608), (2, 0, 0.148),
    ):
        x += coefficient * phi ** power_phi * lam ** power_lam
    for power_phi, power_lam, coefficient in (
        (1, 0, 309056.544), (0, 2, 3638.893), (2, 0, 73.077), (1, 2, -157.984),
        (3, 0, 59.788), (0, 1, 0.433), (2, 2, -6.439), (1, 1, -0.032), (0, 4, 0.092), (3, 2, -0.054),
    ):
        y += coefficient * phi ** power_phi * lam ** power_lam
    return x, y


def rd_naar_wgs(x: float, y: float) -> tuple[float, float]:
    dx = (x - 155000) * 1e-5
    dy = (y - 463000) * 1e-5
    lat = 52.15517440
    lon = 5.38720621
    for power_x, power_y, coefficient in (
        (0, 1, 3235.65389), (2, 0, -32.58297), (0, 2, -0.24750), (2, 1, -0.84978),
        (0, 3, -0.06550), (2, 2, -0.01709), (1, 0, -0.00738), (4, 0, 0.00530),
        (2, 3, -0.00039), (4, 1, 0.00033), (1, 1, -0.00012),
    ):
        lat += (coefficient * dx ** power_x * dy ** power_y) / 3600
    for power_x, power_y, coefficient in (
        (1, 0, 5260.52916), (1, 1, 105.94684), (1, 2, 2.45656), (3, 0, -0.81885),
        (1, 3, 0.05594), (3, 1, -0.05607), (0, 1, 0.01199), (3, 2, -0.00256),
        (1, 4, 0.00128), (0, 2, 0.00022), (2, 0, -0.00022), (5, 0, 0.00026),
    ):
        lon += (coefficient * dx ** power_x * dy ** power_y) / 3600
    return lat, lon


def punt(value: str) -> tuple[float, float] | None:
    match = re.search(r"POINT\(([0-9.]+)\s+([0-9.]+)\)", value or "")
    if not match:
        return None
    return float(match.group(1)), float(match.group(2))


def gebied(params: dict) -> tuple[dict | None, str | None]:
    plaats = re.sub(r"\s+", " ", params.get("plaats") or "").strip()[:60]
    gemeente = re.sub(r"\s+", " ", params.get("gemeente") or "").strip()[:60]
    try:
        straal = float(params.get("straal") or 0)
    except ValueError:
        straal = 0
    if plaats:
        doc = locatie(plaats, "woonplaats") or locatie(plaats, "gemeente")
        if not doc:
            return None, "Die plaats is niet gevonden."
        lon, lat = punt(doc.get("centroide_ll", "")) or (None, None)
        if lat is None:
            return None, "Die plaats heeft geen kaartpunt."
        kilometers = straal if straal > 0 else 2
        if kilometers < 1:
            kilometers = 1
        if kilometers > 25:
            kilometers = 25
        x, y = wgs_naar_rd(lat, lon)
        meters = kilometers * 1000
        return {
            "minx": x - meters, "miny": y - meters, "maxx": x + meters, "maxy": y + meters,
            "cx": x, "cy": y, "straal": meters,
            "label": f"{doc.get('woonplaatsnaam') or doc.get('weergavenaam')} · {kilometers:g} km",
        }, None
    if gemeente:
        vak, fout = gemeente_vak(gemeente)
        if fout:
            return None, fout
        return vak, None
    provincie = (params.get("provincie") or "").strip()
    if provincie in REGIOS:
        return regio_vak(provincie)
    if provincie:
        return provincie_vak(provincie)
    return None, "Kies een plaats, een gemeente of een provincie."


def uitersten(coordinates) -> tuple[list[float], list[float]]:
    xs: list[float] = []
    ys: list[float] = []

    def loop(node) -> None:
        if isinstance(node, list) and node and isinstance(node[0], (int, float)):
            xs.append(float(node[0]))
            ys.append(float(node[1]))
        elif isinstance(node, list):
            for item in node:
                loop(item)

    loop(coordinates)
    return xs, ys


def gemeente_vak(naam: str) -> tuple[dict | None, str | None]:
    doc = locatie(naam, "gemeente")
    if not doc:
        return None, "Die gemeente is niet gevonden."
    officieel = re.sub(r"^Gemeente\s+", "", doc.get("weergavenaam") or naam).strip()
    url = GRENZEN + "?" + urllib.parse.urlencode({
        "f": "json",
        "limit": "1",
        "filter-lang": "cql2-text",
        "filter": f"naam = '{officieel.replace(chr(39), '')}'",
    })
    status, raw = fetch(url, "application/json", 30)
    feature = None
    if status == 200:
        features = json.loads(raw.decode("utf-8")).get("features") or []
        feature = features[0] if features else None
    if feature and (feature.get("geometry") or {}).get("coordinates"):
        xs, ys = uitersten(feature["geometry"]["coordinates"])
        if xs:
            hoeken = [wgs_naar_rd(lat, lon) for lon in (min(xs), max(xs)) for lat in (min(ys), max(ys))]
            vak = {
                "minx": min(punt_[0] for punt_ in hoeken),
                "miny": min(punt_[1] for punt_ in hoeken),
                "maxx": max(punt_[0] for punt_ in hoeken),
                "maxy": max(punt_[1] for punt_ in hoeken),
                "cx": None, "cy": None, "straal": None,
                "label": officieel,
                "gemeente": officieel,
                "code": doc.get("gemeentecode") or "",
            }
            return vak, None
    lon, lat = punt(doc.get("centroide_ll", "")) or (None, None)
    if lat is None:
        return None, "Die gemeente heeft geen kaartpunt."
    x, y = wgs_naar_rd(lat, lon)
    return {
        "minx": x - 8000, "miny": y - 8000, "maxx": x + 8000, "maxy": y + 8000,
        "cx": None, "cy": None, "straal": None, "label": officieel, "gemeente": officieel,
        "code": doc.get("gemeentecode") or "",
    }, None


def gemeenten_van_provincie(naam: str) -> list[dict]:
    if naam in _provincie_cache:
        return _provincie_cache[naam]
    url = LOCATIE + "?" + urllib.parse.urlencode(
        [
            ("q", "*"),
            ("fq", "type:gemeente"),
            ("fq", f"provincienaam:{naam}"),
            ("rows", "100"),
            ("fl", "gemeentecode,gemeentenaam,centroide_rd"),
            ("sort", "gemeentenaam asc"),
        ]
    )
    status, raw = fetch(url, "application/json", 30)
    if status != 200:
        return []
    gemeenten = []
    for doc in json.loads(raw.decode("utf-8")).get("response", {}).get("docs") or []:
        code = str(doc.get("gemeentecode") or "")
        gemeentenaam = (doc.get("gemeentenaam") or "").strip()
        if code and gemeentenaam:
            gemeenten.append({"code": code, "naam": gemeentenaam, "rd": doc.get("centroide_rd") or ""})
    _provincie_cache[naam] = gemeenten
    return gemeenten


def rd_omvang(coordinates) -> tuple[float, float, float, float] | None:
    xs: list[float] = []
    ys: list[float] = []

    def loop(node) -> None:
        if isinstance(node, list) and len(node) >= 2 and isinstance(node[0], (int, float)):
            x, y = wgs_naar_rd(float(node[1]), float(node[0]))
            xs.append(x)
            ys.append(y)
        elif isinstance(node, list):
            for item in node:
                loop(item)

    loop(coordinates)
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def regio_vak(naam: str) -> tuple[dict | None, str | None]:
    provincie, gekozen = REGIOS[naam]
    alle = gemeenten_van_provincie(provincie)
    namen = {item.casefold() for item in gekozen}
    gemeenten = [item for item in alle if item["naam"].casefold() in namen]
    if not gemeenten:
        return None, "Voor dat gebied zijn geen gemeenten gevonden."
    punten = [rd for item in gemeenten if (rd := punt(item["rd"]))]
    if not punten:
        return None, "Dat gebied heeft geen kaartvlak."
    return {
        "minx": min(item[0] for item in punten) - 12000,
        "miny": min(item[1] for item in punten) - 12000,
        "maxx": max(item[0] for item in punten) + 12000,
        "maxy": max(item[1] for item in punten) + 12000,
        "cx": None, "cy": None, "straal": None,
        "label": naam, "gemeente": "", "code": "", "provincie": naam,
        "codes": [item["code"] for item in gemeenten],
        "gemeenten": [item["naam"] for item in gemeenten],
    }, None


def provincie_vak(naam: str) -> tuple[dict | None, str | None]:
    if naam not in PROVINCIES:
        return None, "Kies een provincie uit de lijst."
    gemeenten = gemeenten_van_provincie(naam)
    if not gemeenten:
        return None, "Voor die provincie zijn geen gemeenten gevonden."
    url = PROVINCIES_GRENZEN + "?" + urllib.parse.urlencode({
        "f": "json",
        "limit": "1",
        "filter-lang": "cql2-text",
        "filter": f"naam = '{naam.replace(chr(39), '')}'",
    })
    status, raw = fetch(url, "application/json", 30)
    omvang = None
    if status == 200:
        features = json.loads(raw.decode("utf-8")).get("features") or []
        if features:
            omvang = rd_omvang((features[0].get("geometry") or {}).get("coordinates"))
    if not omvang:
        punten = []
        for gemeente in gemeenten:
            rd = punt(gemeente["rd"])
            if rd:
                punten.append(rd)
        if not punten:
            return None, "Die provincie heeft geen kaartvlak."
        omvang = (
            min(item[0] for item in punten) - 12000,
            min(item[1] for item in punten) - 12000,
            max(item[0] for item in punten) + 12000,
            max(item[1] for item in punten) + 12000,
        )
    minx, miny, maxx, maxy = omvang
    return {
        "minx": minx - 2000, "miny": miny - 2000, "maxx": maxx + 2000, "maxy": maxy + 2000,
        "cx": None, "cy": None, "straal": None,
        "label": naam, "gemeente": "", "code": "", "provincie": naam,
        "codes": [gemeente["code"] for gemeente in gemeenten],
        "gemeenten": [gemeente["naam"] for gemeente in gemeenten],
    }, None


def plannen_van_provincie(codes: list[str], gekozen: list[str], limiet: int) -> tuple[list[str], bool]:
    emmers = [plannen_uit_index(code, gekozen) for code in codes]
    emmers = [emmer for emmer in emmers if emmer]
    gekozen_ids: list[str] = []
    gezien: set[str] = set()
    while len(gekozen_ids) < limiet and any(emmers):
        for emmer in emmers:
            if not emmer or len(gekozen_ids) >= limiet:
                continue
            plan_id = emmer.pop(0)
            if plan_id not in gezien:
                gezien.add(plan_id)
                gekozen_ids.append(plan_id)
    return gekozen_ids, any(emmers)


def codes_met_voorganger(codes: list[str]) -> set[str]:
    toegestaan = set(codes)
    for code in codes:
        toegestaan.update(VOORGANGER.get(code, []))
    return toegestaan


def plan_hoort(plan_id: str, codes: set[str]) -> bool:
    delen = plan_id.split(".")
    if len(delen) < 3:
        return False
    return delen[2] in codes or delen[2].startswith("99")


def geen_vlak(vak: dict, gekozen: list[str]) -> bool:
    kamer = {
        "kamerverhuur-longstay", "kamerverhuur", "kamerbewoning", "kamergewijze-bewoning",
        "onzelfstandige-bewoning", "onzelfstandige-woonruimte",
        "huisvesting-meerdere-huishoudens", "huisvesting-arbeidsmigranten",
        "huisvesting-internationale-werknemers",
    }
    if not all(term in kamer for term in gekozen):
        return False
    if vak.get("provincie"):
        return not any(plannen_uit_index(code, gekozen) for code in vak.get("codes") or [])
    return bool(vak.get("code")) and not plannen_uit_index(vak.get("code") or "", gekozen)


def termen(params: dict) -> list[str]:
    ruw = params.get("bestemming") or ""
    gekozen = []
    for deel in re.split(r"[,+]", ruw):
        woord = deel.strip().casefold()
        if woord in TERMS and woord not in gekozen:
            gekozen.append(woord)
    return gekozen


def past_bij(naam: str, gekozen: list[str]) -> bool:
    return loketbron.past_bij_naam(naam, [woord.casefold() for woord in loketbron.zoekwoorden(gekozen)])


def plannen(vak: dict, max_zijde: int | None = None) -> list[str]:
    breedte = max(vak["maxx"] - vak["minx"], 1)
    hoogte = max(vak["maxy"] - vak["miny"], 1)
    stap = 900 if max(breedte, hoogte) < 16000 else 2200
    kolommen = min(12, max(3, math.ceil(breedte / stap)))
    rijen = min(12, max(3, math.ceil(hoogte / stap)))
    if max_zijde:
        kolommen = min(kolommen, max_zijde)
        rijen = min(rijen, max_zijde)
    punten = []
    for kolom in range(kolommen):
        for rij in range(rijen):
            punten.append((
                vak["minx"] + (kolom + 0.5) * breedte / kolommen,
                vak["miny"] + (rij + 0.5) * hoogte / rijen,
            ))
    if vak.get("cx") is not None:
        punten.append((vak["cx"], vak["cy"]))
    gevonden: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        taken = [pool.submit(plan_info, x, y) for x, y in punten]
        for taak in as_completed(taken):
            for plan_id, soort in taak.result():
                if soort in PLAN_TYPES:
                    gevonden[plan_id] = soort
    return list(gevonden)


def plan_info(x: float, y: float) -> list[tuple[str, str]]:
    url = (
        f"{WMS}?service=WMS&version=1.3.0&request=GetFeatureInfo"
        "&layers=bestemmingsplangebied&query_layers=bestemmingsplangebied"
        "&info_format=text/plain&crs=EPSG:28992"
        f"&bbox={x - 15},{y - 15},{x + 15},{y + 15}&width=31&height=31&i=15&j=15&feature_count=40"
    )
    status, raw = fetch(url, "text/plain", 20)
    if status != 200:
        return []
    tekst = raw.decode("utf-8", "replace")
    resultaten = []
    for blok in tekst.split("Feature ")[1:]:
        identificatie = re.search(r"identificatie = '([^']+)'", blok)
        soort = re.search(r"typeplan = '([^']+)'", blok)
        historisch = re.search(r"historisch = '([^']*)'", blok)
        status_plan = re.search(r"planstatus = '([^']*)'", blok)
        if not identificatie or not PLAN_ID.fullmatch(identificatie.group(1)):
            continue
        if historisch and historisch.group(1) not in ("0", "nee", ""):
            continue
        if status_plan and status_plan.group(1).casefold() in ("ontwerp", "concept", "voorontwerp"):
            continue
        resultaten.append((identificatie.group(1), (soort.group(1) if soort else "").casefold()))
    return resultaten


def zoom_voor(vak: dict) -> int:
    breedte = max(vak["maxx"] - vak["minx"], vak["maxy"] - vak["miny"])
    for niveau in (11, 10, 9, 8):
        span = (3440.64 / (2 ** niveau)) * 256
        aantal = math.ceil(breedte / span + 1) ** 2
        if aantal <= 20 or niveau == 8:
            return niveau
    return 8


def tegel_bereik(vak: dict, zoom: int) -> list[tuple[int, int]]:
    span = (3440.64 / (2 ** zoom)) * 256
    x0 = math.floor((vak["minx"] - ORIGIN_X) / span)
    x1 = math.floor((vak["maxx"] - ORIGIN_X) / span)
    y0 = math.floor((ORIGIN_Y - vak["maxy"]) / span)
    y1 = math.floor((ORIGIN_Y - vak["miny"]) / span)
    return [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]


def lees_varint(buf: bytes, index: int) -> tuple[int, int]:
    shift = 0
    number = 0
    while True:
        byte = buf[index]
        index += 1
        number |= (byte & 0x7F) << shift
        if byte < 128:
            return number, index
        shift += 7


def velden(buf: bytes) -> list[tuple[int, int, object]]:
    index = 0
    found = []
    while index < len(buf):
        key, index = lees_varint(buf, index)
        field, wire = key >> 3, key & 7
        if wire == 0:
            value, index = lees_varint(buf, index)
            found.append((field, wire, value))
        elif wire == 2:
            length, index = lees_varint(buf, index)
            found.append((field, wire, buf[index:index + length]))
            index += length
        elif wire == 5:
            found.append((field, wire, buf[index:index + 4]))
            index += 4
        elif wire == 1:
            found.append((field, wire, buf[index:index + 8]))
            index += 8
        else:
            break
    return found


def zigzag(number: int) -> int:
    return (number >> 1) ^ -(number & 1)


def waarde(raw: bytes):
    for field, wire, value in velden(raw):
        if field == 1 and wire == 2:
            return value.decode()
        if field == 7:
            return bool(value)
        if field in (4, 5, 6) and wire == 0:
            number = zigzag(value) if field == 6 else value
            if number >= 2 ** 63:
                number -= 2 ** 64
            return number
        if field in (2, 3):
            return None
    return None


def packed(raw: bytes) -> list[int]:
    index = 0
    numbers = []
    while index < len(raw):
        number, index = lees_varint(raw, index)
        numbers.append(number)
    return numbers


def ringen(nums: list[int]) -> list[list[tuple[int, int]]]:
    index = 0
    cursor_x = cursor_y = 0
    rings: list[list[tuple[int, int]]] = []
    ring: list[tuple[int, int]] = []
    while index < len(nums):
        command = nums[index]
        index += 1
        kind = command & 7
        count = command >> 3
        if kind in (1, 2):
            if kind == 1 and ring:
                rings.append(ring)
                ring = []
            for _ in range(count):
                if index + 1 >= len(nums):
                    return rings
                cursor_x += zigzag(nums[index])
                cursor_y += zigzag(nums[index + 1])
                index += 2
                ring.append((cursor_x, cursor_y))
        elif kind == 7:
            if ring:
                rings.append(ring)
                ring = []
        else:
            break
    if ring:
        rings.append(ring)
    return rings


def naar_rd(zoom: int, tile_x: int, tile_y: int, rings: list[list[tuple[int, int]]], extent: int) -> list[list[tuple[float, float]]]:
    span = (3440.64 / (2 ** zoom)) * 256
    west = ORIGIN_X + tile_x * span
    north = ORIGIN_Y - tile_y * span
    omgezet = []
    for ring in rings:
        omgezet.append([
            (west + px / extent * span, north - py / extent * span)
            for px, py in ring
        ])
    return omgezet


def vlakken_uit_tegel(blob: bytes, zoom: int, tile_x: int, tile_y: int, gekozen: list[str]) -> list[dict]:
    if blob[:2] == b"\x1f\x8b":
        blob = gzip.decompress(blob)
    vlakken = []
    for field, wire, layer in velden(blob):
        if field != 3 or wire != 2:
            continue
        parts = velden(layer)
        if next((value.decode() for number, kind, value in parts if number == 1 and kind == 2), "") != "planobject_polygon":
            continue
        keys = [value.decode() for number, kind, value in parts if number == 3 and kind == 2]
        values = [waarde(value) for number, kind, value in parts if number == 4 and kind == 2]
        extent = next((value for number, kind, value in parts if number == 5 and kind == 0), 4096)
        for feature in (value for number, kind, value in parts if number == 2 and kind == 2):
            tags: list[int] = []
            geometry: list[int] = []
            for number, kind, value in velden(feature):
                if number == 2 and kind == 2:
                    tags = packed(value)
                elif number == 4 and kind == 2:
                    geometry = packed(value)
                elif number == 2 and kind == 0:
                    tags.append(value)
            props = {}
            for offset in range(0, len(tags) - 1, 2):
                key_index, value_index = tags[offset], tags[offset + 1]
                if key_index < len(keys) and value_index < len(values):
                    props[keys[key_index]] = values[value_index]
            naam = str(props.get("naam") or props.get("classificatie") or "")
            if not past_bij(naam, gekozen):
                continue
            rings = naar_rd(zoom, tile_x, tile_y, ringen(geometry), int(extent or 4096))
            if rings:
                vlakken.append({
                    "naam": naam,
                    "categorie": str(props.get("categorie") or props.get("type") or ""),
                    "plan": str(props.get("planid") or ""),
                    "ringen": rings,
                })
    return vlakken


def tegel(plan_id: str, zoom: int, tile_x: int, tile_y: int, gekozen: list[str]) -> list[dict]:
    url = f"{TILES}/{urllib.parse.quote(plan_id)}/tiles/{zoom}/{tile_x}/{tile_y}.mvt"
    status, raw = fetch(url, "application/vnd.mapbox-vector-tile", 20)
    if status != 200 or not raw:
        return []
    try:
        return vlakken_uit_tegel(raw, zoom, tile_x, tile_y, gekozen)
    except Exception:
        return []


def plan_vak(plan_id: str) -> dict | None:
    status, raw = fetch(f"{TILES}/{urllib.parse.quote(plan_id)}/", "application/json", 20)
    if status != 200:
        return None
    try:
        bounds = [float(deel) for deel in json.loads(raw.decode("utf-8")).get("bounds", "").split(",")]
    except ValueError:
        return None
    if len(bounds) != 4:
        return None
    xs, ys = [], []
    for lon in (bounds[0], bounds[2]):
        for lat in (bounds[1], bounds[3]):
            x, y = wgs_naar_rd(lat, lon)
            xs.append(x)
            ys.append(y)
    return {"minx": min(xs), "miny": min(ys), "maxx": max(xs), "maxy": max(ys)}


def doorsnede(links: dict, rechts: dict) -> dict | None:
    vak = {
        "minx": max(links["minx"], rechts["minx"]),
        "miny": max(links["miny"], rechts["miny"]),
        "maxx": min(links["maxx"], rechts["maxx"]),
        "maxy": min(links["maxy"], rechts["maxy"]),
    }
    if vak["minx"] >= vak["maxx"] or vak["miny"] >= vak["maxy"]:
        return None
    return vak


def spreid(tegels: list[tuple[int, int]], limiet: int) -> list[tuple[int, int]]:
    if len(tegels) <= limiet:
        return tegels
    xs = sorted({x for x, _ in tegels})
    ys = sorted({y for _, y in tegels})
    kolommen = max(1, round(math.sqrt(limiet * max(len(xs), 1) / max(len(ys), 1))))
    rijen = max(1, math.ceil(limiet / kolommen))
    gekozen = []
    gezien = set()
    for kolom in range(kolommen):
        for rij in range(rijen):
            x = xs[min(len(xs) - 1, int((kolom + 0.5) * len(xs) / kolommen))]
            y = ys[min(len(ys) - 1, int((rij + 0.5) * len(ys) / rijen))]
            if (x, y) not in gezien:
                gezien.add((x, y))
                gekozen.append((x, y))
    return gekozen[:limiet]


def zelfde_gemeente(plan_id: str, code: str) -> bool:
    delen = plan_id.split(".")
    if len(delen) < 3 or not code:
        return True
    return delen[2] == code or delen[2].startswith("99")


def vlakken(plan_ids: list[str], vak: dict, gekozen: list[str], volledig: set[str] | None = None) -> list[dict]:
    taken = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        grenzen = list(pool.map(plan_vak, plan_ids))
    code = vak.get("code") or ""
    for plan_id, grens in zip(plan_ids, grenzen):
        if not zelfde_gemeente(plan_id, code) and not (volledig and plan_id in volledig):
            continue
        stuk = doorsnede(vak, grens) if grens else None
        if not stuk:
            continue
        span = max(stuk["maxx"] - stuk["minx"], stuk["maxy"] - stuk["miny"])
        zoom = 11 if span <= 1800 else zoom_voor(stuk)
        tegels = tegel_bereik(stuk, zoom)
        if vak.get("provincie"):
            limiet = len(tegels) if len(tegels) <= 8 else 8
        elif volledig and plan_id in volledig:
            limiet = len(tegels) if len(tegels) <= 40 else 40
        else:
            limiet = len(tegels) if len(tegels) <= 40 else (16 if span > 8000 else 36)
        for x, y in spreid(tegels, limiet):
            taken.append((plan_id, zoom, x, y))
    gevonden = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        toekomst = [pool.submit(tegel, plan_id, zoom, x, y, gekozen) for plan_id, zoom, x, y in taken]
        for taak in as_completed(toekomst):
            gevonden.extend(taak.result())
    uniek = {}
    for vlak in gevonden:
        sleutel = (vlak["plan"], vlak["naam"], round(vlak["ringen"][0][0][0]), round(vlak["ringen"][0][0][1]))
        uniek[sleutel] = vlak
    return list(uniek.values())


def binnen(x: float, y: float, rings: list[list[tuple[float, float]]]) -> bool:
    geraakt = False
    for ring in rings:
        vorige = len(ring) - 1
        for index, (xi, yi) in enumerate(ring):
            xj, yj = ring[vorige]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi:
                geraakt = not geraakt
            vorige = index
    return geraakt


def overlapt(vlak: dict, vak: dict) -> bool:
    xs = [x for ring in vlak["ringen"] for x, _ in ring]
    ys = [y for ring in vlak["ringen"] for _, y in ring]
    if not xs:
        return False
    return not (max(xs) < vak["minx"] or min(xs) > vak["maxx"] or max(ys) < vak["miny"] or min(ys) > vak["maxy"])


def bag_gegevens(props: dict) -> dict:
    ruw = props.get("oppervlakte")
    try:
        oppervlakte = int(ruw) if ruw not in (None, "") else None
    except (TypeError, ValueError):
        oppervlakte = None
    return {
        "bagId": str(props.get("adresseerbaar_object_identificatie") or props.get("identificatie") or ""),
        "oppervlakte": oppervlakte,
        "gebruiksdoel": str(props.get("gebruiksdoel") or ""),
    }


def vul_bag(bestaand: dict, item: dict) -> None:
    for sleutel in ("bagId", "oppervlakte", "gebruiksdoel"):
        if item.get(sleutel) and not bestaand.get(sleutel):
            bestaand[sleutel] = item[sleutel]


def adres_tekst(props: dict) -> str:
    nummer = str(props.get("huisnummer") or "")
    letter = props.get("huisletter") or ""
    toevoeging = props.get("toevoeging") or ""
    extra = f"{letter}{('-' + toevoeging) if toevoeging else ''}"
    straat = props.get("openbare_ruimte_naam") or ""
    postcode = (props.get("postcode") or "").replace(" ", "")
    plaats = props.get("woonplaats_naam") or ""
    return re.sub(r"\s+", " ", f"{straat} {nummer}{extra}, {postcode} {plaats}").strip(" ,")


def afstand(x: float, y: float, rings: list[list[tuple[float, float]]]) -> float:
    best = 1e18
    for ring in rings:
        for index, (x1, y1) in enumerate(ring):
            x2, y2 = ring[(index + 1) % len(ring)]
            dx, dy = x2 - x1, y2 - y1
            lengte = dx * dx + dy * dy or 1.0
            t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / lengte))
            px, py = x1 + t * dx, y1 + t * dy
            best = min(best, (x - px) ** 2 + (y - py) ** 2)
    return math.sqrt(best)


def bag_in_vak(minx: float, miny: float, maxx: float, maxy: float, paginas: int) -> list[dict]:
    zuid, west = rd_naar_wgs(minx, miny)
    noord, oost = rd_naar_wgs(maxx, maxy)
    url = BAG + "?" + urllib.parse.urlencode(
        {"f": "json", "limit": "200", "bbox": f"{min(west, oost)},{min(zuid, noord)},{max(west, oost)},{max(zuid, noord)}"},
        safe=",",
    )
    features = []
    for _ in range(paginas):
        status, raw = fetch(url, "application/json", 30)
        if status != 200:
            break
        data = json.loads(raw.decode("utf-8"))
        batch = data.get("features") or []
        features.extend(batch)
        volgende = next((link.get("href") for link in data.get("links") or [] if link.get("rel") == "next"), "")
        if len(batch) < 200 or not volgende:
            break
        url = volgende
    return features


def adressen_van_vlak(vlak: dict, vak: dict) -> list[dict]:
    xs = [x for ring in vlak["ringen"] for x, _ in ring]
    ys = [y for ring in vlak["ringen"] for _, y in ring]
    if not xs:
        return []
    groot = max(xs) - min(xs) > 700 or max(ys) - min(ys) > 700
    marge = 0 if groot else 20
    minx = max(min(xs) - marge, vak["minx"] - marge)
    maxx = min(max(xs) + marge, vak["maxx"] + marge)
    miny = max(min(ys) - marge, vak["miny"] - marge)
    maxy = min(max(ys) + marge, vak["maxy"] + marge)
    if minx >= maxx or miny >= maxy:
        return []
    gevonden = []
    for feature in bag_in_vak(minx, miny, maxx, maxy, 6 if groot else 2):
        coords = (feature.get("geometry") or {}).get("coordinates") or []
        if len(coords) < 2:
            continue
        lon, lat = float(coords[0]), float(coords[1])
        x, y = wgs_naar_rd(lat, lon)
        if vak.get("straal") and vak.get("cx") is not None:
            if (x - vak["cx"]) ** 2 + (y - vak["cy"]) ** 2 > vak["straal"] ** 2:
                continue
        if not binnen(x, y, vlak["ringen"]) and (groot or afstand(x, y, vlak["ringen"]) > 12):
            continue
        props = feature.get("properties") or {}
        bron = (props.get("bronhouder_naam") or "").strip().casefold()
        if bron and vak.get("gemeente") and bron != vak["gemeente"].strip().casefold():
            continue
        if bron and vak.get("gemeenten") and bron not in {naam.strip().casefold() for naam in vak["gemeenten"]}:
            continue
        adres = adres_tekst(props)
        if not adres:
            continue
        gevonden.append({
            "adres": adres,
            "bestemming": vlak["naam"],
            "soort": vlak["categorie"],
            "plan": vlak["plan"],
            "lat": round(lat, 6),
            "lon": round(lon, 6),
            "gemeente": props.get("bronhouder_naam") or "",
            "woonplaats": props.get("woonplaats_naam") or "",
            **bag_gegevens(props),
        })
    return gevonden


def sorteer_adressen(matches: list[dict], volgorde: str) -> list[dict]:
    gekozen = (volgorde or "adres").strip().casefold()
    items = list(matches)
    if gekozen == "adres-desc":
        items.sort(key=lambda item: (item.get("adres") or "").casefold(), reverse=True)
    elif gekozen == "woonplaats":
        items.sort(key=lambda item: (
            (item.get("woonplaats") or item.get("gemeente") or "").casefold(),
            (item.get("adres") or "").casefold(),
        ))
    elif gekozen == "bestemming":
        items.sort(key=lambda item: (
            (item.get("bestemming") or "").casefold(),
            (item.get("adres") or "").casefold(),
        ))
    elif gekozen == "oppervlakte":
        items.sort(key=lambda item: (
            item.get("oppervlakte") is None,
            -(item.get("oppervlakte") or 0),
            (item.get("adres") or "").casefold(),
        ))
    else:
        items.sort(key=lambda item: (item.get("adres") or "").casefold())
    return items


def filter_oppervlakte(matches: list[dict], min_m2: int) -> list[dict]:
    if min_m2 <= 0:
        return matches
    return [
        item for item in matches
        if item.get("oppervlakte") is None or int(item.get("oppervlakte") or 0) >= min_m2
    ]


def wil_bag_logies(gekozen: list[str]) -> bool:
    buckets = set(loketbron.index_termen(gekozen))
    return bool(buckets & {"logies", "hotel"})


def _bag_vbo_item(props: dict, x: float, y: float) -> dict | None:
    adres = adres_tekst(props)
    if not adres:
        return None
    lat, lon = rd_naar_wgs(x, y)
    return {
        "adres": adres,
        "bestemming": "BAG logiesfunctie",
        "soort": "gebruiksdoel",
        "plan": "",
        "lat": round(lat, 6),
        "lon": round(lon, 6),
        "gemeente": props.get("bronhouder_naam") or "",
        "woonplaats": props.get("woonplaats_naam") or "",
        **bag_gegevens(props),
    }


def _bag_vbo_paginas(url: str, vak: dict, alleen_logies_tekst: bool) -> list[dict]:
    code = str(vak.get("code") or "")
    gemeenten = {naam.strip().casefold() for naam in (vak.get("gemeenten") or []) if naam}
    if vak.get("gemeente"):
        gemeenten.add(vak["gemeente"].strip().casefold())
    gevonden = []
    huidig = url
    for _ in range(12):
        status, raw = fetch(huidig, "application/geo+json", 35)
        if status != 200 or not raw:
            break
        data = json.loads(raw.decode("utf-8"))
        for feature in data.get("features") or []:
            props = feature.get("properties") or {}
            doel = str(props.get("gebruiksdoel") or "").casefold()
            if alleen_logies_tekst and "logies" not in doel:
                continue
            bron_code = str(props.get("bronhouder_identificatie") or "")
            bron_naam = (props.get("bronhouder_naam") or "").strip().casefold()
            if code and bron_code and bron_code != code:
                continue
            if gemeenten and bron_naam and bron_naam not in gemeenten:
                continue
            coords = (feature.get("geometry") or {}).get("coordinates") or []
            if len(coords) < 2:
                continue
            x, y = float(coords[0]), float(coords[1])
            if vak.get("straal") and vak.get("cx") is not None:
                if (x - vak["cx"]) ** 2 + (y - vak["cy"]) ** 2 > vak["straal"] ** 2:
                    continue
            if not (vak["minx"] <= x <= vak["maxx"] and vak["miny"] <= y <= vak["maxy"]):
                continue
            item = _bag_vbo_item(props, x, y)
            if item:
                gevonden.append(item)
        volgende = next((link.get("href") for link in data.get("links") or [] if link.get("rel") == "next"), "")
        if not volgende or len(data.get("features") or []) < 100:
            break
        huidig = volgende
    return gevonden


def bag_logies_adressen(vak: dict) -> list[dict]:
    """Adressen met BAG-gebruiksdoel logiesfunctie, ook bij gecombineerde functies."""
    basis = {
        "bbox-crs": "http://www.opengis.net/def/crs/EPSG/0/28992",
        "crs": "http://www.opengis.net/def/crs/EPSG/0/28992",
        "limit": "100",
    }
    # 1) Snelle exacte filter (alleen pure logiesfunctie).
    url_exact = BAG_VBO + "?" + urllib.parse.urlencode({
        **basis,
        "bbox": f"{vak['minx']},{vak['miny']},{vak['maxx']},{vak['maxy']}",
        "gebruiksdoel": "logiesfunctie",
    }, safe=",:")
    resultaten: dict[str, dict] = {}
    for item in _bag_vbo_paginas(url_exact, vak, alleen_logies_tekst=False):
        resultaten[item["adres"]] = item
    # 2) Rooster-scan vangt gecombineerde gebruiksdoelen zoals
    #    "bijeenkomstfunctie,kantoorfunctie,logiesfunctie".
    breedte = max(vak["maxx"] - vak["minx"], 1)
    hoogte = max(vak["maxy"] - vak["miny"], 1)
    stap = 1500 if max(breedte, hoogte) < 20000 else 2500
    kolommen = min(12, max(1, math.ceil(breedte / stap)))
    rijen = min(12, max(1, math.ceil(hoogte / stap)))
    for kolom in range(kolommen):
        for rij in range(rijen):
            minx = vak["minx"] + kolom * breedte / kolommen
            maxx = vak["minx"] + (kolom + 1) * breedte / kolommen
            miny = vak["miny"] + rij * hoogte / rijen
            maxy = vak["miny"] + (rij + 1) * hoogte / rijen
            url = BAG_VBO + "?" + urllib.parse.urlencode({
                **basis,
                "bbox": f"{minx},{miny},{maxx},{maxy}",
            }, safe=",:")
            for item in _bag_vbo_paginas(url, vak, alleen_logies_tekst=True):
                resultaten[item["adres"]] = item
    return list(resultaten.values())


def adressen(vlak_lijst: list[dict], vak: dict, gekozen: list[str]) -> tuple[list[dict], bool]:
    resultaten = {}
    afgekapt = False
    with ThreadPoolExecutor(max_workers=8) as pool:
        taken = [pool.submit(adressen_van_vlak, vlak, vak) for vlak in vlak_lijst[:250]]
        for taak in as_completed(taken):
            for item in taak.result():
                bestaand = resultaten.get(item["adres"])
                if bestaand:
                    if item["bestemming"] not in bestaand["bestemming"]:
                        bestaand["bestemming"] += ", " + item["bestemming"]
                    vul_bag(bestaand, item)
                    continue
                if len(resultaten) >= MAX_MATCHES:
                    afgekapt = True
                    continue
                resultaten[item["adres"]] = item
    if wil_bag_logies(gekozen):
        for item in bag_logies_adressen(vak):
            bestaand = resultaten.get(item["adres"])
            if bestaand:
                if item["bestemming"] not in bestaand["bestemming"]:
                    bestaand["bestemming"] += ", " + item["bestemming"]
                vul_bag(bestaand, item)
                continue
            if len(resultaten) >= MAX_MATCHES:
                afgekapt = True
                break
            resultaten[item["adres"]] = item
    return list(resultaten.values()), afgekapt


def _tekst_zonder_tags(ruw: str) -> str:
    tekst = re.sub(r"<[^>]+>", " ", ruw or "")
    return re.sub(r"\s+", " ", tekst).strip()


def _snippet(tekst: str, woorden: list[str]) -> tuple[int, str]:
    laag = tekst.casefold()
    score = 0
    plek = -1
    for woord in woorden:
        schoon = woord.casefold().strip()
        if len(schoon) < 5:
            continue
        gevonden = laag.find(schoon)
        if gevonden >= 0 and len(schoon) > score:
            score = len(schoon)
            plek = gevonden
    if plek < 0:
        return 0, ""
    start = max(0, plek - 90)
    return score, tekst[start:start + 420].strip()


def planregel(plan_id: str, woorden: list[str]) -> str:
    if not str(plan_id).startswith("NL.IMRO") or not ruimtebron.heeft_sleutel():
        return ""
    query = urllib.parse.urlencode({"page": "1", "pageSize": "30"})
    status, data = ruimtebron._call(
        f"{ruimtebron.BASE}/plannen/{urllib.parse.quote(plan_id)}/teksten?{query}",
        timeout=12,
    )
    if status != 200 or not isinstance(data, dict):
        return ""
    stukken = ruimtebron._embedded(data, "teksten") or data.get("teksten") or []
    beste_score = 0
    beste = ""
    begrip = ""
    for stuk in stukken:
        if not isinstance(stuk, dict):
            continue
        titel = str(stuk.get("titel") or stuk.get("naam") or "")
        inhoud = _tekst_zonder_tags(str(stuk.get("inhoud") or stuk.get("tekst") or stuk.get("xhtml") or ""))
        if not inhoud:
            continue
        score, snippet = _snippet(f"{titel}. {inhoud}", woorden)
        if score <= 0 or not snippet:
            continue
        if "begrippen" in titel.casefold():
            if not begrip:
                begrip = snippet
            continue
        if score > beste_score:
            beste_score = score
            beste = snippet
    return beste or begrip


def _adres_kern(adres: str) -> tuple[str, str]:
    hoofd = re.sub(r"\s+", " ", adres or "").strip().split(",")[0].strip()
    match = re.match(r"^(.*\D)\s+(\d+[A-Za-z]?)$", hoofd)
    if not match:
        return hoofd, ""
    return match.group(1).strip(), match.group(2)


def _hoort_bij_adres(titel: str, straat: str, nummer: str, adres: str) -> bool:
    laag = titel.casefold()
    if not straat or straat.casefold() not in laag:
        return False
    if nummer and re.search(rf"\b{re.escape(nummer.casefold())}\b", laag) is None:
        return False
    eigen = re.search(r"(\d{4})\s?[A-Za-z]{2}", adres or "")
    gevonden = re.findall(r"\d{4}\s?[A-Za-z]{2}", titel)
    if eigen and gevonden:
        return any(re.sub(r"\s+", "", code)[:4] == eigen.group(1) for code in gevonden)
    return True


def bekendmakingen_bij(adres: str) -> dict:
    leeg = {
        "besluiten": [],
        "besluitTekst": "Geen digitaal besluit gevonden. Archiefonderzoek nodig.",
    }
    straat, nummer = _adres_kern(adres)
    if len(straat) < 3:
        return leeg
    zin = f"{straat} {nummer}".strip().replace('"', "")
    query = f'c.product-area==officielepublicaties AND "{zin}" sortBy dt.available/sort.descending'
    url = SRU_URL + "?" + urllib.parse.urlencode({
        "query": query,
        "startRecord": "1",
        "maximumRecords": "5",
        "httpAccept": "application/xml",
    })
    try:
        status, raw = fetch(url, "application/xml", 8)
    except Exception:
        return leeg
    if status != 200 or not raw:
        return leeg
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return leeg
    besluiten = []
    for record in root.iter():
        if not str(record.tag).endswith("recordData"):
            continue
        titel = ""
        link = ""
        datum = ""
        kenmerk = ""
        for node in record.iter():
            naam = str(node.tag).rsplit("}", 1)[-1]
            if naam == "title" and node.text and not titel:
                titel = node.text.strip()
            elif naam == "preferredUrl" and node.text and not link:
                link = node.text.strip()
            elif naam == "identifier" and node.text and not kenmerk:
                kenmerk = node.text.strip()
            elif naam in {"available", "date"} and node.text and not datum:
                datum = node.text.strip()[:10]
        if not link and kenmerk:
            link = f"https://zoek.officielebekendmakingen.nl/{kenmerk}.html"
        if titel and _hoort_bij_adres(titel, straat, nummer, adres):
            besluiten.append({"titel": titel[:180], "url": link, "datum": datum})
        if len(besluiten) >= 2:
            break
    if not besluiten:
        return leeg
    titels = [item["titel"].casefold() for item in besluiten]
    geweigerd = any("geweigerd" in titel or "ingetrokken" in titel for titel in titels)
    verleend = any("verleend" in titel or "vastgesteld" in titel for titel in titels)
    besluit = any("besluit" in titel and "aanvraag" not in titel for titel in titels)
    if geweigerd and not verleend:
        tekst = "Besluit gevonden als geweigerd of ingetrokken. Of dat het hele recht raakt, is niet gecontroleerd."
    elif verleend or besluit:
        tekst = "Besluit gevonden. Of het nog geldig is, is niet gecontroleerd."
    elif any("aanvraag" in titel for titel in titels):
        tekst = "Aanvraag gevonden. Een aanvraag is geen bewijs dat het recht is verleend."
    else:
        tekst = "Publicatie gevonden. Of die een geldig recht is, is niet gecontroleerd."
    return {"besluiten": besluiten, "besluitTekst": tekst}


def verrijk_pagina(resultaten: list[dict], gekozen: list[str]) -> list[dict]:
    woorden = loketbron.zoekwoorden(gekozen)
    plan_ids: list[str] = []
    for item in resultaten[:12]:
        plan_id = str(item.get("plan") or "")
        if plan_id.startswith("NL.IMRO") and plan_id not in plan_ids:
            plan_ids.append(plan_id)
        if len(plan_ids) >= 4:
            break
    plannen: dict[str, str] = {}
    besluiten: list[dict] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        plan_taken = {pool.submit(planregel, plan_id, woorden): plan_id for plan_id in plan_ids}
        besluit_taken = [
            pool.submit(bekendmakingen_bij, str(item.get("adres") or ""))
            for item in resultaten[:12]
        ]
        for taak in as_completed(plan_taken):
            plannen[plan_taken[taak]] = taak.result() or ""
        besluiten = [taak.result() for taak in besluit_taken]
    verrijkt = []
    for index, item in enumerate(resultaten):
        kopie = dict(item)
        kopie["planregel"] = plannen.get(str(item.get("plan") or "")) or ""
        if index < len(besluiten):
            kopie["besluiten"] = besluiten[index]["besluiten"]
            kopie["besluitTekst"] = besluiten[index]["besluitTekst"]
        else:
            kopie["besluiten"] = []
            kopie["besluitTekst"] = "Bekendmakingen staan als link. Op deze pagina zijn de eerste 12 adressen nagezocht."
        verrijkt.append(kopie)
    return verrijkt


def zoek(params: dict) -> dict:
    gekozen = termen(params)
    if not gekozen:
        return {"fout": "Kies minstens één zoekterm."}
    try:
        page = max(1, int(params.get("page", "1")))
    except ValueError:
        page = 1
    try:
        page_size = int(params.get("perPagina") or PAGE_SIZE)
    except ValueError:
        page_size = PAGE_SIZE
    page_size = max(10, min(200, page_size))
    vak, fout = gebied(params)
    if fout:
        return {"fout": fout}
    sleutel = json.dumps(
        {
            "vak": {k: round(v, 1) if isinstance(v, float) else v for k, v in vak.items()},
            "termen": gekozen,
            "loket": loketbron.heeft_sleutel(),
            "rp": ruimtebron.heeft_sleutel(),
        },
        sort_keys=True,
    )
    nu = time.time()
    gecached = _cache.get(sleutel)
    if gecached and nu - gecached[0] < 600:
        bundel = gecached[1]
    else:
        try:
            loket_vlakken: list[dict] = []
            loket_meta: dict = {}
            if loketbron.heeft_sleutel() and not vak.get("provincie"):
                gevonden, loket_meta = loketbron.vlakken(vak, gekozen)
                if loket_meta.get("fout"):
                    return {"fout": loket_meta["fout"]}
                if gevonden is not None:
                    loket_vlakken = [vlak for vlak in gevonden if overlapt(vlak, vak)]
            rp_vlakken: list[dict] = []
            rp_meta: dict = {}
            if ruimtebron.heeft_sleutel() and not vak.get("provincie"):
                gevonden_rp, rp_meta = ruimtebron.vlakken(vak, gekozen)
                if gevonden_rp:
                    rp_vlakken = [vlak for vlak in gevonden_rp if overlapt(vlak, vak)]
            if vak.get("provincie"):
                uit_index, meer = plannen_van_provincie(vak["codes"], gekozen, 24)
                plan_ids = list(uit_index)
            else:
                uit_index = plannen_uit_index(vak.get("code") or "", gekozen)
                plan_ids = list(dict.fromkeys(uit_index + plannen(vak)))
                meer = False
            # Altijd V4 én PDOK-tegels mergen: tegels vangen plannen die buiten de V4-selectie vallen.
            imro_vlakken = list(rp_vlakken)
            tegels = [vlak for vlak in vlakken(plan_ids, vak, gekozen, set(uit_index)) if overlapt(vlak, vak)]
            gezien_rp = {(round(v["ringen"][0][0][0]), round(v["ringen"][0][0][1]), v["naam"]) for v in imro_vlakken if v.get("ringen")}
            for vlak in tegels:
                if not vlak.get("ringen"):
                    continue
                merk = (round(vlak["ringen"][0][0][0]), round(vlak["ringen"][0][0][1]), vlak["naam"])
                if merk in gezien_rp:
                    continue
                gezien_rp.add(merk)
                imro_vlakken.append(vlak)
            # Loket eerst; IMRO/RP vult aan.
            gezien = {(round(vlak["ringen"][0][0][0]), round(vlak["ringen"][0][0][1]), vlak["naam"]) for vlak in loket_vlakken if vlak.get("ringen")}
            vlak_lijst = list(loket_vlakken)
            for vlak in imro_vlakken:
                if not vlak.get("ringen"):
                    continue
                merk = (round(vlak["ringen"][0][0][0]), round(vlak["ringen"][0][0][1]), vlak["naam"])
                if merk in gezien:
                    continue
                gezien.add(merk)
                vlak_lijst.append(vlak)
            matches, afgekapt = (
                adressen(vlak_lijst, vak, gekozen)
                if (vlak_lijst or wil_bag_logies(gekozen))
                else ([], False)
            )
            afgekapt = afgekapt or len(vlak_lijst) > 250 or meer or bool(loket_meta.get("afgekapt"))
        except (urllib.error.URLError, json.JSONDecodeError, TimeoutError):
            return {"fout": "De bestemmingskaart of de BAG antwoordt niet."}
        bronnen = []
        if loket_vlakken:
            bronnen.append("Omgevingsloket (DSO)")
        if rp_vlakken:
            bronnen.append("Ruimtelijke plannen V4")
        if imro_vlakken and (not rp_vlakken or len(imro_vlakken) > len(rp_vlakken)):
            bronnen.append("bestemmingsplan PDOK")
        if wil_bag_logies(gekozen):
            bronnen.append("BAG logiesfunctie")
        bron = (" + ".join(bronnen) if bronnen else "Omgevingsloket of bestemmingsplan") + ". Adressen uit de BAG."
        bundel = {
            "matches": matches,
            "afgekapt": afgekapt,
            "plannen": rp_meta.get("plannen") if rp_vlakken else len(plan_ids),
            "vlakken": len(vlak_lijst),
            "bron": bron,
            "loket": loket_meta,
            "rp": rp_meta,
            "geenVlak": (not vlak_lijst) and (geen_vlak(vak, gekozen) or bool(loket_meta.get("alleen_ambtsgebied"))),
        }
        if len(_cache) > 12:
            _cache.clear()
        _cache[sleutel] = (nu, bundel)
    volgorde = (params.get("volgorde") or "adres").strip()
    if volgorde not in VOLGORDES:
        volgorde = "adres"
    try:
        min_m2 = int(float(params.get("minM2") or 0))
    except ValueError:
        min_m2 = 0
    min_m2 = max(0, min(min_m2, 100000))
    matches = filter_oppervlakte(sorteer_adressen(bundel["matches"], volgorde), min_m2)
    start = (page - 1) * page_size
    return {
        "totaal": len(matches),
        "pagina": page,
        "perPagina": page_size,
        "afgekapt": bundel["afgekapt"],
        "gebied": vak["label"],
        "bestemming": gekozen,
        "volgorde": volgorde,
        "minM2": min_m2,
        "geenVlak": bundel.get("geenVlak", geen_vlak(vak, gekozen)),
        "bron": bundel.get("bron", "Vastgesteld bestemmingsplan via PDOK. Adressen uit de BAG."),
        "activiteiten": (bundel.get("loket") or {}).get("activiteiten") or [],
        "resultaten": (
            verrijk_pagina(matches[start:start + page_size], gekozen)
            if page_size <= PAGE_SIZE
            else [
                {**item, "planregel": "", "besluiten": [], "besluitTekst": ""}
                for item in matches[start:start + page_size]
            ]
        ),
    }
