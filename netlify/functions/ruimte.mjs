import { pastBijNaam, zoekwoorden } from "./loket.mjs";

const BASE = "https://ruimte.omgevingswet.overheid.nl/ruimtelijke-plannen/api/opvragen/v4";
const USER_AGENT = "Scraper/0.3 (ruimtelijke-plannen-v4)";
const CRS = "epsg:28992";
const MAX_PLANNEN = 28;
const MAX_PAGINAS = 6;
const PAGE_SIZE = 100;
const PLAN_TYPES = new Set(["bestemmingsplan", "wijzigingsplan", "uitwerkingsplan", "beheersverordening", "inpassingsplan"]);
const PRIORITEIT = ["buitengebied", "paraplu", "bpbg", "centrum", "kom", "woongebied", "bedrijventerrein"];

export function heeftSleutel() {
  return Boolean((process.env.RP_API_KEY || "").trim());
}

async function call(url, { method = "GET", payload = null, timeout = 8000 } = {}) {
  const key = (process.env.RP_API_KEY || "").trim();
  if (!key) return [401, { title: "Geen RP_API_KEY" }];
  const headers = {
    "x-api-key": key,
    Accept: "application/hal+json",
    "Accept-Crs": CRS,
    "User-Agent": USER_AGENT,
  };
  const init = { method, headers, signal: AbortSignal.timeout(timeout) };
  if (payload != null) {
    headers["Content-Type"] = "application/json";
    headers["Content-Crs"] = CRS;
    init.body = JSON.stringify(payload);
  }
  try {
    const response = await fetch(url, init);
    const text = await response.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = { detail: text.slice(0, 400) }; }
    return [response.status, data];
  } catch {
    return [0, { detail: "timeout" }];
  }
}

function bboxPoly(vak) {
  const { minx, miny, maxx, maxy } = vak;
  return {
    type: "Polygon",
    coordinates: [[[minx, miny], [maxx, miny], [maxx, maxy], [minx, maxy], [minx, miny]]],
  };
}

function geoBody(vak) {
  return { _geo: { intersects: bboxPoly(vak) } };
}

function embedded(data, ...names) {
  if (!data || typeof data !== "object") return [];
  const emb = data._embedded || {};
  for (const name of names) {
    if (Array.isArray(emb[name])) return emb[name];
    if (Array.isArray(data[name])) return data[name];
  }
  return [];
}

function ringen(geometry) {
  if (!geometry || typeof geometry !== "object") return [];
  const coords = geometry.coordinates || [];
  const rings = [];
  if (geometry.type === "Polygon") {
    for (const ring of coords) rings.push(ring.map((pt) => [Number(pt[0]), Number(pt[1])]));
  } else if (geometry.type === "MultiPolygon") {
    for (const poly of coords) {
      for (const ring of poly) rings.push(ring.map((pt) => [Number(pt[0]), Number(pt[1])]));
    }
  }
  return rings.filter((ring) => ring.length >= 3);
}

function naam(item) {
  for (const key of ["naam", "label", "omschrijving"]) {
    if (item[key]) return String(item[key]);
  }
  if (item.bestemming?.naam) return String(item.bestemming.naam);
  return "";
}

function geometrie(item) {
  const geo = item.geometrie;
  if (geo?.type) return geo;
  if (geo?.geometry?.type) return geo.geometry;
  const nested = item._embedded?.geometrie;
  if (nested?.type) return nested;
  if (nested?.geometry?.type) return nested.geometry;
  return null;
}

function planScore(planId, code) {
  const low = planId.toLowerCase();
  let score = 0;
  if (code && planId.includes(`.${code}.`)) score += 100;
  if (low.includes("tamop") || low.includes(".tam")) score -= 20;
  if (low.endsWith("-on01") || low.endsWith("-ontw") || low.endsWith("-oh01") || low.includes("ontwerp")) score -= 25;
  if (PRIORITEIT.some((woord) => low.includes(woord))) score += 50;
  if (["-vg01", "-vg02", "-vg03", "-vast", "-va01", "-va02", "-vas1", "-vas2"].some((suffix) => low.endsWith(suffix))) score += 15;
  if (["hotel", "logies", "recreat", "shortstay", "pension"].some((woord) => low.includes(woord))) score += 40;
  return score;
}

async function plannenInVak(vak) {
  const ids = [];
  const paginas = vak.licht ? 1 : 6;
  for (let page = 1; page <= paginas; page += 1) {
    const query = new URLSearchParams({ page: String(page), pageSize: "50" });
    const [status, data] = await call(`${BASE}/plannen/_zoek?${query}`, { method: "POST", payload: geoBody(vak), timeout: vak.licht ? 6000 : 10000 });
    if (status !== 200) break;
    const batch = embedded(data, "plannen");
    if (!batch.length) break;
    for (const plan of batch) {
      const planId = String(plan.id || plan.identificatie || "");
      const soort = String(plan.type || plan.planType || plan.plantype || "").toLowerCase();
      if (!planId.startsWith("NL.IMRO.")) continue;
      if (soort && !PLAN_TYPES.has(soort) && !soort.includes("bestemmings") && ["structuurvisie", "provinciale verordening", "amvb"].includes(soort)) continue;
      if (!ids.includes(planId)) ids.push(planId);
    }
    if (batch.length < 50) break;
  }
  const code = String(vak.code || "");
  ids.sort((a, b) => planScore(b, code) - planScore(a, code) || a.localeCompare(b));
  const kern = ids.filter((planId) => planScore(planId, code) >= 140);
  const rest = ids.filter((planId) => !kern.includes(planId));
  return [...kern, ...rest].slice(0, vak.licht ? 8 : MAX_PLANNEN);
}

async function objecten(planId, collectie, vak) {
  const items = [];
  const paginas = vak.licht ? 2 : MAX_PAGINAS;
  for (let page = 1; page <= paginas; page += 1) {
    const query = new URLSearchParams({ page: String(page), pageSize: String(PAGE_SIZE), expand: "geometrie" });
    const url = `${BASE}/plannen/${encodeURIComponent(planId)}/${collectie}/_zoek?${query}`;
    const [status, data] = await call(url, { method: "POST", payload: geoBody(vak), timeout: vak.licht ? 6000 : 10000 });
    if (status !== 200) break;
    const batch = embedded(data, collectie, "functieaanduidingen", "functieaanduiding");
    if (!batch.length) break;
    items.push(...batch);
    if (batch.length < PAGE_SIZE) break;
  }
  return items;
}

async function vlakkenVanPlan(planId, vak, woorden) {
  const gevonden = [];
  for (const [collectie, categorie] of [["bestemmingsvlakken", "bestemming"], ["functieaanduidingen", "functieaanduiding"]]) {
    for (const item of await objecten(planId, collectie, vak)) {
      const label = naam(item);
      if (!pastBijNaam(label, woorden)) continue;
      const rings = ringen(geometrie(item));
      if (!rings.length) continue;
      gevonden.push({ naam: label, categorie, plan: planId, ringen: rings });
    }
  }
  return gevonden;
}

export async function vlakken(vak, gekozen) {
  if (!heeftSleutel()) return [null, { fout: "Geen RP_API_KEY" }];
  if (vak.provincie) return [null, { reden: "provincie" }];
  const woorden = zoekwoorden(gekozen).map((woord) => woord.toLowerCase());
  const planIds = await plannenInVak(vak);
  const meta = { plannen: planIds.length, bron: "Ruimtelijke plannen V4" };
  if (!planIds.length) return [[], { ...meta, reden: "geen_plannen" }];
  const resultaten = await Promise.all(planIds.map((planId) => vlakkenVanPlan(planId, vak, woorden).catch(() => [])));
  const lijst = resultaten.flat();
  meta.vlakken = lijst.length;
  return [lijst, meta];
}
