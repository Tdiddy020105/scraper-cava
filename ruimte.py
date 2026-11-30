"""Bestemmingsvlakken via Ruimtelijke plannen API v4 (IMRO)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

import loket as loketbron

BASE = "https://ruimte.omgevingswet.overheid.nl/ruimtelijke-plannen/api/opvragen/v4"
USER_AGENT = "Scraper/0.3 (ruimtelijke-plannen-v4)"
CRS = "epsg:28992"
MAX_PLANNEN = 48
MAX_PAGINAS = 10
PAGE_SIZE = 100
PLAN_TYPES = {"bestemmingsplan", "wijzigingsplan", "uitwerkingsplan", "beheersverordening", "inpassingsplan"}
PRIORITEIT = ("buitengebied", "paraplu", "bpbg", "centrum", "kom", "woongebied", "bedrijventerrein")


def env(name: str) -> str:
    loketbron.load_env()
    return (os.environ.get(name) or "").strip()


def heeft_sleutel() -> bool:
    return bool(env("RP_API_KEY"))


def _call(url: str, method: str = "GET", payload=None, timeout: int = 40) -> tuple[int, object]:
    key = env("RP_API_KEY")
    if not key:
        return 401, {"title": "Geen RP_API_KEY"}
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {
        "x-api-key": key,
        "Accept": "application/hal+json",
        "Accept-Crs": CRS,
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


def _bbox_poly(vak: dict) -> dict:
    minx, miny, maxx, maxy = vak["minx"], vak["miny"], vak["maxx"], vak["maxy"]
    return {
        "type": "Polygon",
        "coordinates": [[
            [minx, miny], [maxx, miny], [maxx, maxy], [minx, maxy], [minx, miny],
        ]],
    }


def _geo_body(vak: dict) -> dict:
    return {"_geo": {"intersects": _bbox_poly(vak)}}


def _embedded(data: dict, *names: str) -> list:
    if not isinstance(data, dict):
        return []
    emb = data.get("_embedded") or {}
    for name in names:
        items = emb.get(name)
        if isinstance(items, list):
            return items
        items = data.get(name)
        if isinstance(items, list):
            return items
    return []


def _ringen(geometry: dict | None) -> list[list[tuple[float, float]]]:
    if not geometry or not isinstance(geometry, dict):
        return []
    soort = geometry.get("type")
    coords = geometry.get("coordinates") or []
    rings: list[list[tuple[float, float]]] = []
    if soort == "Polygon":
        for ring in coords:
            rings.append([(float(pt[0]), float(pt[1])) for pt in ring if len(pt) >= 2])
    elif soort == "MultiPolygon":
        for poly in coords:
            for ring in poly:
                rings.append([(float(pt[0]), float(pt[1])) for pt in ring if len(pt) >= 2])
    return [ring for ring in rings if len(ring) >= 3]


def _naam(item: dict) -> str:
    for key in ("naam", "label", "omschrijving"):
        waarde = item.get(key)
        if waarde:
            return str(waarde)
    bestemming = item.get("bestemming")
    if isinstance(bestemming, dict) and bestemming.get("naam"):
        return str(bestemming["naam"])
    return ""


def _geometrie(item: dict) -> dict | None:
    geo = item.get("geometrie")
    if isinstance(geo, dict) and geo.get("type"):
        return geo
    if isinstance(geo, dict) and isinstance(geo.get("geometry"), dict):
        return geo["geometry"]
    emb = item.get("_embedded") or {}
    nested = emb.get("geometrie")
    if isinstance(nested, dict) and nested.get("type"):
        return nested
    if isinstance(nested, dict) and isinstance(nested.get("geometry"), dict):
        return nested["geometry"]
    return None


def _plan_score(plan_id: str, code: str) -> int:
    low = plan_id.casefold()
    score = 0
    if code and f".{code}." in plan_id:
        score += 100
    # TAM/ontwerp lager, maar niet weg: soms juist hotel/logies-transformaties.
    if "tamop" in low or ".tam" in low:
        score -= 20
    if low.endswith(("-on01", "-ontw", "-oh01")) or "ontwerp" in low:
        score -= 25
    if any(woord in low for woord in PRIORITEIT):
        score += 50
    if any(low.endswith(suffix) for suffix in ("-vg01", "-vg02", "-vg03", "-vast", "-va01", "-va02", "-vas1", "-vas2")):
        score += 15
    if any(woord in low for woord in ("hotel", "logies", "recreat", "shortstay", "pension")):
        score += 40
    return score


def plannen_in_vak(vak: dict) -> list[str]:
    ids: list[str] = []
    for page in range(1, 9):
        query = urllib.parse.urlencode({"page": str(page), "pageSize": "50"})
        status, data = _call(f"{BASE}/plannen/_zoek?{query}", method="POST", payload=_geo_body(vak), timeout=45)
        if status != 200 or not isinstance(data, dict):
            break
        batch = _embedded(data, "plannen")
        if not batch:
            break
        for plan in batch:
            plan_id = str(plan.get("id") or plan.get("identificatie") or "")
            soort = str(plan.get("type") or plan.get("planType") or plan.get("plantype") or "").casefold()
            if not plan_id.startswith("NL.IMRO."):
                continue
            if soort and soort not in PLAN_TYPES and "bestemmingsplan" not in soort and "bestemmings" not in soort:
                if soort in {"structuurvisie", "provinciale verordening", "amvb"}:
                    continue
            if plan_id not in ids:
                ids.append(plan_id)
        if len(batch) < 50:
            break
    code = str(vak.get("code") or "")
    ids.sort(key=lambda plan_id: (-_plan_score(plan_id, code), plan_id))
    # Eerst alle hoog scorende plannen van deze gemeente, daarna de rest.
    kern = [plan_id for plan_id in ids if _plan_score(plan_id, code) >= 140]
    rest = [plan_id for plan_id in ids if plan_id not in kern]
    return (kern + rest)[:MAX_PLANNEN]


def _objecten(plan_id: str, collectie: str, vak: dict) -> list[dict]:
    items: list[dict] = []
    for page in range(1, MAX_PAGINAS + 1):
        query = urllib.parse.urlencode({
            "page": str(page),
            "pageSize": str(PAGE_SIZE),
            "expand": "geometrie",
        })
        url = f"{BASE}/plannen/{urllib.parse.quote(plan_id)}/{collectie}/_zoek?{query}"
        status, data = _call(url, method="POST", payload=_geo_body(vak), timeout=45)
        if status != 200 or not isinstance(data, dict):
            break
        batch = _embedded(data, collectie, collectie.rstrip("en") + "en")
        if not batch and collectie == "functieaanduidingen":
            batch = _embedded(data, "functieaanduidingen", "functieaanduiding")
        if not batch:
            break
        items.extend(batch)
        if len(batch) < PAGE_SIZE:
            break
    return items


def vlakken_van_plan(plan_id: str, vak: dict, woorden: list[str]) -> list[dict]:
    gevonden: list[dict] = []
    for collectie, categorie in (
        ("bestemmingsvlakken", "bestemming"),
        ("functieaanduidingen", "functieaanduiding"),
    ):
        for item in _objecten(plan_id, collectie, vak):
            naam = _naam(item)
            if not loketbron.past_bij_naam(naam, woorden):
                continue
            rings = _ringen(_geometrie(item))
            if not rings:
                continue
            gevonden.append({
                "naam": naam,
                "categorie": categorie,
                "plan": plan_id,
                "ringen": rings,
            })
    return gevonden


def vlakken(vak: dict, gekozen: list[str]) -> tuple[list[dict] | None, dict]:
    if not heeft_sleutel():
        return None, {"fout": "Geen RP_API_KEY"}
    if vak.get("provincie"):
        return None, {"reden": "provincie"}
    woorden = [woord.casefold() for woord in loketbron.zoekwoorden(gekozen)]
    plan_ids = plannen_in_vak(vak)
    meta = {"plannen": len(plan_ids), "bron": "Ruimtelijke plannen V4"}
    if not plan_ids:
        return [], {**meta, "reden": "geen_plannen"}
    vlak_lijst: list[dict] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        taken = {pool.submit(vlakken_van_plan, plan_id, vak, woorden): plan_id for plan_id in plan_ids}
        for taak in as_completed(taken):
            try:
                vlak_lijst.extend(taak.result())
            except Exception:
                continue
    meta["vlakken"] = len(vlak_lijst)
    return vlak_lijst, meta
