"""Adressen zoeken via het Omgevingsloket (DSO Presenteren + geometrie)."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

PRESENT = "https://service.omgevingswet.overheid.nl/publiek/omgevingsdocumenten/api/presenteren/v8"
ONTSLUIT = "https://service.omgevingswet.overheid.nl/publiek/omgevingsinformatie/api/ontsluiten/v2"
GEO = "https://service.omgevingswet.overheid.nl/publiek/omgevingsdocumenten/api/geometrieopvragen/v1"
CRS = "http://www.opengis.net/def/crs/EPSG/0/28992"
USER_AGENT = "Scraper/0.3 (omgevingsloket en BAG)"
MAX_GEOS = 160

# Alle zoektermen van de klant. value = API-waarde, label = UI-tekst, match = plan-tekst.
TERMEN = (
    {"value": "kamerverhuur-longstay", "label": "Kamerverhuur – longstay", "match": ("longstay", "long stay", "kamerverhuur – longstay", "kamerverhuur-longstay"), "index": ("kamerverhuur", "kamerbewoning")},
    {"value": "kamerverhuur", "label": "Kamerverhuur", "match": ("kamerverhuur", "kamerverhuurbedrijf", "kamerverhuurpand", "kamergewijze verhuur", "woningomzetting", "groepsbewoning"), "index": ("kamerverhuur",)},
    {"value": "kamerbewoning", "label": "Kamerbewoning", "match": ("kamerbewoning",), "index": ("kamerbewoning",)},
    {"value": "kamergewijze-bewoning", "label": "Kamergewijze bewoning", "match": ("kamergewijze bewoning", "kamergewijze verhuur", "kamergewijze"), "index": ("kamerbewoning", "kamerverhuur")},
    {"value": "onzelfstandige-bewoning", "label": "Onzelfstandige bewoning", "match": ("onzelfstandige bewoning", "onzelfstandig"), "index": ("kamerbewoning", "kamerverhuur")},
    {"value": "onzelfstandige-woonruimte", "label": "Onzelfstandige woonruimte", "match": ("onzelfstandige woonruimte", "onzelfstandig"), "index": ("kamerbewoning", "kamerverhuur")},
    {"value": "huisvesting-meerdere-huishoudens", "label": "Huisvesting van meerdere huishoudens", "match": ("meerdere huishoudens", "woningsplitsing", "woningomzetting", "groepsbewoning"), "index": ("kamerbewoning", "kamerverhuur")},
    {"value": "studentenhuisvesting", "label": "Studentenhuisvesting", "match": ("studentenhuisvesting", "studentenwoning", "studentenhuis"), "index": ("kamerverhuur", "kamerbewoning")},
    {"value": "logies-shortstay", "label": "Logies – shortstay", "match": ("logies – shortstay", "logies-shortstay", "shortstay", "short stay", "midstay", "mid stay", "overnachting", "hostel", "bed & breakfast", "bed and breakfast", "b&b"), "index": ("logies", "hotel")},
    {"value": "logies", "label": "Logies", "match": ("logies", "logiesfunctie", "logiesgebouw", "logiesaccommodatie", "logiesverstrekking", "nachtlogies", "tijdelijk verblijf", "overnachting", "hostel", "herberg", "aparthotel", "nachtverblijf", "verblijfsrecreatie", "camping", "kampeer", "midstay", "mid stay", "bed & breakfast", "bed and breakfast", "b&b", "toeristisch"), "index": ("logies",)},
    {"value": "vakantieverblijf", "label": "Vakantieverblijf", "match": ("vakantieverblijf", "vakantiewoning", "recreatief nachtverblijf", "groepsaccommodatie"), "index": ("logies", "hotel")},
    {"value": "logiesverstrekkend-bedrijf", "label": "Logiesverstrekkend bedrijf", "match": ("logiesverstrekkend", "overnachting", "logies"), "index": ("logies",)},
    {"value": "bedrijfsmatig-nachtverblijf", "label": "Bedrijfsmatig nachtverblijf", "match": ("bedrijfsmatig nachtverblijf", "nachtverblijf", "overnachting"), "index": ("logies", "hotel")},
    {"value": "zakelijk-nachtverblijf", "label": "Zakelijk nachtverblijf", "match": ("zakelijk nachtverblijf", "nachtverblijf", "overnachting"), "index": ("logies", "hotel")},
    {"value": "hotel", "label": "Hotel", "match": ("hotel", "herberg", "aparthotel", "slaapplaats", "hostel", "overnachting", "midstay", "mid stay", "bed & breakfast", "bed and breakfast"), "index": ("hotel",)},
    {"value": "pension", "label": "Pension", "match": ("pension", "overnachting", "bed & breakfast", "bed and breakfast"), "index": ("logies", "hotel")},
    {"value": "shortstay", "label": "Shortstay", "match": ("shortstay", "short stay", "midstay", "mid stay", "overnachting", "hostel", "bed & breakfast", "bed and breakfast"), "index": ("logies", "hotel")},
    {"value": "huisvesting-arbeidsmigranten", "label": "Huisvesting arbeidsmigranten", "match": ("arbeidsmigrant", "huisvesting arbeidsmigranten", "arbeidsmigrantenhuisvesting", "buitenlandse werknemer", "tijdelijke werknemer", "seizoensarbeider", "seizoenarbeider", "expathuisvesting", "arbeidskrachten"), "index": ("kamerverhuur", "kamerbewoning", "logies")},
    {"value": "huisvesting-internationale-werknemers", "label": "Huisvesting internationale werknemers", "match": ("internationale werknemer", "internationale werknemers", "huisvesting internationale", "buitenlandse werknemer", "expathuisvesting"), "index": ("kamerverhuur", "kamerbewoning", "logies")},
    {"value": "personeelsverblijf", "label": "Personeelsverblijf", "match": ("personeelsverblijf", "personeelshuisvesting", "seizoensarbeider", "seizoenarbeider"), "index": ("logies", "kamerverhuur")},
    {"value": "maatschappelijke-opvang", "label": "Maatschappelijke opvang", "match": ("maatschappelijke opvang", "opvanglocatie", "asielzoekerscentrum", "vluchtelingenopvang"), "index": ("kamerverhuur",)},
    {"value": "beschermd-wonen", "label": "Beschermd wonen", "match": ("beschermd wonen", "begeleid wonen", "woonzorg", "zorginstelling", "verzorgingshuis", "verpleegtehuis", "sociaal pension"), "index": ("kamerverhuur", "logies")},
)

TERMS = tuple(item["value"] for item in TERMEN)
_TERM_MAP = {item["value"]: item for item in TERMEN}
VERBOD = ("verbod", "uitgesloten", "niet toegestaan", "uit te sluiten")
# Alleen specifieke verblijfsrecreatie, niet de kale hoofdbestemming "Recreatie".
LOGIES_EXACT = frozenset({
    "verblijfsrecreatie",
    "recreatie - verblijfsrecreatie",
    "recreatie-verblijfsrecreatie",
    "recreatie - verblijfsrecreatie 1",
    "recreatie - verblijfsrecreatie 2",
})
LOGIES_WOORDEN = frozenset({
    "logies", "overnachting", "hostel", "nachtverblijf", "verblijfsrecreatie",
    "hotel", "slaapplaats", "shortstay", "short stay", "pension", "logiesverstrekkend",
    "camping", "kampeer", "bed & breakfast", "bed and breakfast", "b&b", "toeristisch",
    "midstay", "mid stay", "herberg", "aparthotel", "vakantieverblijf", "logiesgebouw",
    "recreatief nachtverblijf", "groepsaccommodatie",
})
# Geen dierenpensions / irrelevante recreatie-aanduidingen.
NEGEER = (
    "hondenpension", "pensionstalling", "dierenpension", "dieren pension", "dierpension",
    "dierenkliniek/ - pension", "dierenkliniek/- pension", "dierenkliniek",
    "hondenoefenterrein", "natuurtheater", "kattenpension", "paardenpension",
)
_ENV_LOADED = False


def load_env() -> None:
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    _ENV_LOADED = True
    path = Path(__file__).resolve().parent / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def env(name: str) -> str:
    load_env()
    return (os.environ.get(name) or "").strip()


def heeft_sleutel() -> bool:
    return bool(env("DSO_API_KEY"))


def zoekwoorden(gekozen: list[str]) -> list[str]:
    woorden: list[str] = []
    for term in gekozen:
        item = _TERM_MAP.get(term)
        bron = item["match"] if item else (term.replace("-", " "),)
        for woord in bron:
            if woord not in woorden:
                woorden.append(woord)
    return woorden


def index_termen(gekozen: list[str]) -> list[str]:
    ids: list[str] = []
    for term in gekozen:
        item = _TERM_MAP.get(term)
        for bucket in (item["index"] if item else (term,)):
            if bucket not in ids:
                ids.append(bucket)
    return ids or list(gekozen)


def past_bij_naam(naam: str, woorden: list[str]) -> bool:
    tekst = (naam or "").casefold().strip()
    if not tekst:
        return False
    if any(woord in tekst for woord in VERBOD):
        return False
    if any(stuk in tekst for stuk in NEGEER):
        return False
    # Kale bestemming "Recreatie" (zonder verblijf/logies) weglaten.
    if tekst == "recreatie":
        return False
    if "pension" in tekst and any(woord in tekst for woord in ("dieren", "honden", "katten", "paarden")):
        return False
    if any(woord in tekst for woord in woorden):
        return True
    if tekst in LOGIES_EXACT and any(woord in LOGIES_WOORDEN for woord in woorden):
        return True
    return False


def _call(url: str, method: str = "GET", payload=None, accept: str = "application/hal+json", timeout: int = 45) -> tuple[int, object]:
    key = env("DSO_API_KEY")
    if not key:
        return 401, {"title": "Geen DSO_API_KEY"}
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {
        "x-api-key": key,
        "Accept": accept,
        "User-Agent": USER_AGENT,
    }
    if payload is not None:
        headers["Content-Type"] = "application/json"
        headers["Content-Crs"] = CRS
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            return response.status, json.loads(raw.decode("utf-8")) if raw else {}
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        try:
            return error.code, json.loads(body)
        except json.JSONDecodeError:
            return error.code, {"detail": body[:400]}
    except (urllib.error.URLError, TimeoutError):
        return 0, {"detail": "timeout"}


def plan_uri(vak: dict) -> str | None:
    label = (vak.get("gemeente") or vak.get("label") or "").split("·")[0].strip()
    if not label:
        return None
    query = urllib.parse.urlencode({"_find": f"Omgevingsplan {label}", "limiet": "8"})
    status, data = _call(f"{ONTSLUIT}/documenten/_suggereer?{query}")
    if status != 200 or not isinstance(data, dict):
        code = vak.get("code") or ""
        if re.fullmatch(r"\d{4}", code or ""):
            return f"_akn_nl_act_gm{code}_2020_omgevingsplan"
        return None
    for item in ((data.get("_embedded") or {}).get("suggesties") or []):
        if str(item.get("type") or "").casefold() != "omgevingsplan":
            continue
        if item.get("isOntwerp"):
            continue
        uri = item.get("uriIdentificatie") or ""
        if uri:
            return uri
    return None


def is_ambtsgebied(loc: dict) -> bool:
    soort = str(loc.get("locatieType") or "").casefold()
    noemer = str(loc.get("noemer") or "").casefold()
    return "ambtsgebied" in soort or "ambtsgebied" in noemer


def blad_geometrieen(loc_id: str, locs: dict[str, dict], gezien: set[str] | None = None) -> list[str]:
    gezien = gezien if gezien is not None else set()
    if loc_id in gezien:
        return []
    gezien.add(loc_id)
    loc = locs.get(loc_id) or {}
    if is_ambtsgebied(loc):
        return []
    gid = loc.get("geometrieIdentificatie")
    if gid:
        return [str(gid)]
    gevonden = []
    for ref in loc.get("locatieRefs") or []:
        for gid in blad_geometrieen(str(ref), locs, gezien):
            if gid not in gevonden:
                gevonden.append(gid)
    return gevonden


def spreid_ids(ids: list[str], limiet: int) -> list[str]:
    if len(ids) <= limiet:
        return ids
    stap = len(ids) / limiet
    return [ids[min(len(ids) - 1, int((index + 0.5) * stap))] for index in range(limiet)]


def ringen_uit_geo(geometry: dict) -> list[list[tuple[float, float]]]:
    if not geometry:
        return []
    soort = geometry.get("type")
    coords = geometry.get("coordinates") or []
    rings: list[list[tuple[float, float]]] = []
    if soort == "Polygon":
        for ring in coords:
            rings.append([(float(x), float(y)) for x, y in ring])
    elif soort == "MultiPolygon":
        for poly in coords:
            for ring in poly:
                rings.append([(float(x), float(y)) for x, y in ring])
    return [ring for ring in rings if len(ring) >= 3]


def haal_geometrie(gid: str) -> list[list[tuple[float, float]]]:
    url = f"{GEO}/geometrieen/{urllib.parse.quote(gid)}?crs={urllib.parse.quote(CRS, safe='')}"
    status, data = _call(url, accept="application/geo+json", timeout=30)
    if status != 200 or not isinstance(data, dict):
        return []
    if data.get("type") in ("Polygon", "MultiPolygon"):
        return ringen_uit_geo(data)
    return ringen_uit_geo(data.get("geometry") or {})


def vlakken_uit_annotaties(data: dict, woorden: list[str], plan_uri_id: str) -> tuple[list[dict], dict]:
    acts = data.get("activiteiten") or []
    gebieden = data.get("gebiedsaanwijzingen") or []
    regels = data.get("regelsVoorIedereen") or []
    locs = {str(loc.get("identificatie")): loc for loc in data.get("locaties") or [] if loc.get("identificatie")}
    matched_acts = [act for act in acts if past_bij_naam(str(act.get("naam") or ""), woorden)]
    matched_ids = {str(act.get("identificatie")) for act in matched_acts if act.get("identificatie")}
    meta = {
        "plan": plan_uri_id,
        "activiteiten": [str(act.get("naam") or "") for act in matched_acts],
        "alleen_ambtsgebied": False,
        "plan_gevonden": True,
    }
    geo_namen: dict[str, str] = {}
    ambts = 0
    for regel in regels:
        for aand in regel.get("activiteitLocatieaanduidingen") or []:
            if str(aand.get("activiteitRef") or "") not in matched_ids:
                continue
            kwal = str((aand.get("activiteitregelkwalificatie") or {}).get("waarde") or "").casefold()
            if any(woord in kwal for woord in VERBOD):
                continue
            act_naam = next(
                (str(act.get("naam") or "") for act in matched_acts if str(act.get("identificatie")) == str(aand.get("activiteitRef"))),
                "activiteit",
            )
            for ref in aand.get("locatieRefs") or []:
                loc = locs.get(str(ref)) or {}
                if is_ambtsgebied(loc):
                    ambts += 1
                    continue
                for gid in blad_geometrieen(str(ref), locs):
                    if gid not in geo_namen:
                        geo_namen[gid] = act_naam
    for gebied in gebieden:
        if not past_bij_naam(str(gebied.get("naam") or ""), woorden):
            continue
        naam = str(gebied.get("naam") or "gebied")
        for ref in gebied.get("locatieRefs") or []:
            loc = locs.get(str(ref)) or {}
            if is_ambtsgebied(loc):
                ambts += 1
                continue
            for gid in blad_geometrieen(str(ref), locs):
                if gid not in geo_namen:
                    geo_namen[gid] = naam
    meta["alleen_ambtsgebied"] = bool(ambts) and not geo_namen
    ids = list(geo_namen)
    afgekapt = len(ids) > MAX_GEOS
    gekozen_ids = spreid_ids(ids, MAX_GEOS)
    vlakken = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        taken = {pool.submit(haal_geometrie, gid): gid for gid in gekozen_ids}
        for taak in as_completed(taken):
            gid = taken[taak]
            rings = taak.result()
            if not rings:
                continue
            vlakken.append({
                "naam": geo_namen[gid],
                "categorie": "omgevingsplan",
                "plan": plan_uri_id,
                "ringen": rings,
            })
    meta["afgekapt"] = afgekapt or len(ids) > len(gekozen_ids)
    meta["geometrieen"] = len(ids)
    return vlakken, meta


def vlakken(vak: dict, gekozen: list[str]) -> tuple[list[dict] | None, dict]:
    if not heeft_sleutel():
        return None, {"fout": "Geen DSO_API_KEY"}
    if vak.get("provincie"):
        return None, {"reden": "provincie"}
    uri = plan_uri(vak)
    if not uri:
        return None, {"reden": "geen_plan"}
    status, data = _call(f"{PRESENT}/regelingen/{uri}/regeltekstannotaties", timeout=55)
    if status == 401 or status == 403:
        return None, {"fout": "De DSO-sleutel wordt geweigerd."}
    if status != 200 or not isinstance(data, dict):
        return None, {"reden": "annotaties", "status": status}
    woorden = [woord.casefold() for woord in zoekwoorden(gekozen)]
    return vlakken_uit_annotaties(data, woorden, uri)
