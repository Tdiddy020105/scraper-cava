const PRESENT = "https://service.omgevingswet.overheid.nl/publiek/omgevingsdocumenten/api/presenteren/v8";
const ONTSLUIT = "https://service.omgevingswet.overheid.nl/publiek/omgevingsinformatie/api/ontsluiten/v2";
const GEO = "https://service.omgevingswet.overheid.nl/publiek/omgevingsdocumenten/api/geometrieopvragen/v1";
const CRS = "http://www.opengis.net/def/crs/EPSG/0/28992";
const USER_AGENT = "Scraper/0.3 (omgevingsloket en BAG)";
const MAX_GEOS = 48;

export const TERMEN = [
  { value: "kamerverhuur-longstay", label: "Kamerverhuur – longstay", match: ["longstay", "long stay", "kamerverhuur – longstay", "kamerverhuur-longstay"], index: ["kamerverhuur", "kamerbewoning"] },
  { value: "kamerverhuur", label: "Kamerverhuur", match: ["kamerverhuur", "kamerverhuurbedrijf", "kamerverhuurpand", "kamergewijze verhuur", "woningomzetting", "groepsbewoning"], index: ["kamerverhuur"] },
  { value: "kamerbewoning", label: "Kamerbewoning", match: ["kamerbewoning"], index: ["kamerbewoning"] },
  { value: "kamergewijze-bewoning", label: "Kamergewijze bewoning", match: ["kamergewijze bewoning", "kamergewijze verhuur", "kamergewijze"], index: ["kamerbewoning", "kamerverhuur"] },
  { value: "onzelfstandige-bewoning", label: "Onzelfstandige bewoning", match: ["onzelfstandige bewoning", "onzelfstandig"], index: ["kamerbewoning", "kamerverhuur"] },
  { value: "onzelfstandige-woonruimte", label: "Onzelfstandige woonruimte", match: ["onzelfstandige woonruimte", "onzelfstandig"], index: ["kamerbewoning", "kamerverhuur"] },
  { value: "huisvesting-meerdere-huishoudens", label: "Huisvesting van meerdere huishoudens", match: ["meerdere huishoudens", "woningsplitsing", "woningomzetting", "groepsbewoning"], index: ["kamerbewoning", "kamerverhuur"] },
  { value: "studentenhuisvesting", label: "Studentenhuisvesting", match: ["studentenhuisvesting", "studentenwoning", "studentenhuis"], index: ["kamerverhuur", "kamerbewoning"] },
  { value: "logies-shortstay", label: "Logies – shortstay", match: ["logies – shortstay", "logies-shortstay", "shortstay", "short stay", "midstay", "mid stay", "overnachting", "hostel", "bed & breakfast", "bed and breakfast", "b&b"], index: ["logies", "hotel"] },
  { value: "logies", label: "Logies", match: ["logies", "logiesfunctie", "logiesgebouw", "logiesaccommodatie", "logiesverstrekking", "nachtlogies", "tijdelijk verblijf", "overnachting", "hostel", "herberg", "aparthotel", "nachtverblijf", "verblijfsrecreatie", "camping", "kampeer", "midstay", "mid stay", "bed & breakfast", "bed and breakfast", "b&b", "toeristisch"], index: ["logies"] },
  { value: "vakantieverblijf", label: "Vakantieverblijf", match: ["vakantieverblijf", "vakantiewoning", "recreatief nachtverblijf", "groepsaccommodatie"], index: ["logies", "hotel"] },
  { value: "logiesverstrekkend-bedrijf", label: "Logiesverstrekkend bedrijf", match: ["logiesverstrekkend", "overnachting", "logies"], index: ["logies"] },
  { value: "bedrijfsmatig-nachtverblijf", label: "Bedrijfsmatig nachtverblijf", match: ["bedrijfsmatig nachtverblijf", "nachtverblijf", "overnachting"], index: ["logies", "hotel"] },
  { value: "zakelijk-nachtverblijf", label: "Zakelijk nachtverblijf", match: ["zakelijk nachtverblijf", "nachtverblijf", "overnachting"], index: ["logies", "hotel"] },
  { value: "hotel", label: "Hotel", match: ["hotel", "herberg", "aparthotel", "slaapplaats", "hostel", "overnachting", "midstay", "mid stay", "bed & breakfast", "bed and breakfast"], index: ["hotel"] },
  { value: "pension", label: "Pension", match: ["pension", "overnachting", "bed & breakfast", "bed and breakfast"], index: ["logies", "hotel"] },
  { value: "shortstay", label: "Shortstay", match: ["shortstay", "short stay", "midstay", "mid stay", "overnachting", "hostel", "bed & breakfast", "bed and breakfast"], index: ["logies", "hotel"] },
  { value: "huisvesting-arbeidsmigranten", label: "Huisvesting arbeidsmigranten", match: ["arbeidsmigrant", "huisvesting arbeidsmigranten", "arbeidsmigrantenhuisvesting", "buitenlandse werknemer", "tijdelijke werknemer", "seizoensarbeider", "seizoenarbeider", "expathuisvesting", "arbeidskrachten"], index: ["kamerverhuur", "kamerbewoning", "logies"] },
  { value: "huisvesting-internationale-werknemers", label: "Huisvesting internationale werknemers", match: ["internationale werknemer", "internationale werknemers", "huisvesting internationale", "buitenlandse werknemer", "expathuisvesting"], index: ["kamerverhuur", "kamerbewoning", "logies"] },
  { value: "personeelsverblijf", label: "Personeelsverblijf", match: ["personeelsverblijf", "personeelshuisvesting", "seizoensarbeider", "seizoenarbeider"], index: ["logies", "kamerverhuur"] },
  { value: "maatschappelijke-opvang", label: "Maatschappelijke opvang", match: ["maatschappelijke opvang", "opvanglocatie", "asielzoekerscentrum", "vluchtelingenopvang"], index: ["kamerverhuur"] },
  { value: "beschermd-wonen", label: "Beschermd wonen", match: ["beschermd wonen", "begeleid wonen", "woonzorg", "zorginstelling", "verzorgingshuis", "verpleegtehuis", "sociaal pension"], index: ["kamerverhuur", "logies"] },
];

export const TERMS = TERMEN.map((item) => item.value);
const TERM_MAP = Object.fromEntries(TERMEN.map((item) => [item.value, item]));
const VERBOD = ["verbod", "uitgesloten", "niet toegestaan", "uit te sluiten"];
const LOGIES_EXACT = new Set([
  "verblijfsrecreatie",
  "recreatie - verblijfsrecreatie",
  "recreatie-verblijfsrecreatie",
  "recreatie - verblijfsrecreatie 1",
  "recreatie - verblijfsrecreatie 2",
]);
const LOGIES_WOORDEN = new Set([
  "logies", "overnachting", "hostel", "nachtverblijf", "verblijfsrecreatie",
  "hotel", "slaapplaats", "shortstay", "short stay", "pension", "logiesverstrekkend",
  "camping", "kampeer", "bed & breakfast", "bed and breakfast", "b&b", "toeristisch",
  "midstay", "mid stay", "herberg", "aparthotel", "vakantieverblijf", "logiesgebouw",
  "recreatief nachtverblijf", "groepsaccommodatie",
]);
const NEGEER = [
  "hondenpension", "pensionstalling", "dierenpension", "dieren pension", "dierpension",
  "dierenkliniek/ - pension", "dierenkliniek/- pension", "dierenkliniek",
  "hondenoefenterrein", "natuurtheater", "kattenpension", "paardenpension",
];

export function heeftSleutel() {
  return Boolean((process.env.DSO_API_KEY || "").trim());
}

export function zoekwoorden(gekozen) {
  const woorden = [];
  for (const term of gekozen) {
    const bron = TERM_MAP[term]?.match || [term.replaceAll("-", " ")];
    for (const woord of bron) {
      if (!woorden.includes(woord)) woorden.push(woord);
    }
  }
  return woorden;
}

export function indexTermen(gekozen) {
  const ids = [];
  for (const term of gekozen) {
    for (const bucket of TERM_MAP[term]?.index || [term]) {
      if (!ids.includes(bucket)) ids.push(bucket);
    }
  }
  return ids.length ? ids : [...gekozen];
}

export function pastBijNaam(naam, woorden) {
  const tekst = String(naam || "").toLowerCase().trim();
  if (!tekst) return false;
  if (VERBOD.some((woord) => tekst.includes(woord))) return false;
  if (NEGEER.some((stuk) => tekst.includes(stuk))) return false;
  if (tekst === "recreatie") return false;
  if (tekst.includes("pension") && ["dieren", "honden", "katten", "paarden"].some((woord) => tekst.includes(woord))) return false;
  if (woorden.some((woord) => tekst.includes(woord))) return true;
  if (LOGIES_EXACT.has(tekst) && woorden.some((woord) => LOGIES_WOORDEN.has(woord))) return true;
  return false;
}

async function call(url, { method = "GET", payload = null, accept = "application/hal+json", timeout = 8000 } = {}) {
  const key = (process.env.DSO_API_KEY || "").trim();
  if (!key) return [401, { title: "Geen DSO_API_KEY" }];
  const headers = { "x-api-key": key, Accept: accept, "User-Agent": USER_AGENT };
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

async function planUri(vak) {
  const label = String(vak.gemeente || vak.label || "").split("·")[0].trim();
  if (!label) return null;
  const query = new URLSearchParams({ _find: `Omgevingsplan ${label}`, limiet: "8" });
  const [status, data] = await call(`${ONTSLUIT}/documenten/_suggereer?${query}`);
  if (status !== 200 || !data || typeof data !== "object") {
    const code = vak.code || "";
    return /^\d{4}$/.test(code) ? `_akn_nl_act_gm${code}_2020_omgevingsplan` : null;
  }
  for (const item of data._embedded?.suggesties || []) {
    if (String(item.type || "").toLowerCase() !== "omgevingsplan") continue;
    if (item.isOntwerp) continue;
    if (item.uriIdentificatie) return item.uriIdentificatie;
  }
  return null;
}

function isAmbtsgebied(loc) {
  const soort = String(loc.locatieType || "").toLowerCase();
  const noemer = String(loc.noemer || "").toLowerCase();
  return soort.includes("ambtsgebied") || noemer.includes("ambtsgebied");
}

function bladGeometrieen(locId, locs, gezien = new Set()) {
  if (gezien.has(locId)) return [];
  gezien.add(locId);
  const loc = locs.get(locId) || {};
  if (isAmbtsgebied(loc)) return [];
  if (loc.geometrieIdentificatie) return [String(loc.geometrieIdentificatie)];
  const gevonden = [];
  for (const ref of loc.locatieRefs || []) {
    for (const gid of bladGeometrieen(String(ref), locs, gezien)) {
      if (!gevonden.includes(gid)) gevonden.push(gid);
    }
  }
  return gevonden;
}

function spreidIds(ids, limiet) {
  if (ids.length <= limiet) return ids;
  const stap = ids.length / limiet;
  return Array.from({ length: limiet }, (_, index) => ids[Math.min(ids.length - 1, Math.floor((index + 0.5) * stap))]);
}

function ringenUitGeo(geometry) {
  if (!geometry) return [];
  const soort = geometry.type;
  const coords = geometry.coordinates || [];
  const rings = [];
  if (soort === "Polygon") {
    for (const ring of coords) rings.push(ring.map(([x, y]) => [Number(x), Number(y)]));
  } else if (soort === "MultiPolygon") {
    for (const poly of coords) {
      for (const ring of poly) rings.push(ring.map(([x, y]) => [Number(x), Number(y)]));
    }
  }
  return rings.filter((ring) => ring.length >= 3);
}

async function haalGeometrie(gid) {
  const url = `${GEO}/geometrieen/${encodeURIComponent(gid)}?crs=${encodeURIComponent(CRS)}`;
  const [status, data] = await call(url, { accept: "application/geo+json", timeout: 8000 });
  if (status !== 200 || !data || typeof data !== "object") return [];
  if (data.type === "Polygon" || data.type === "MultiPolygon") return ringenUitGeo(data);
  return ringenUitGeo(data.geometry || {});
}

async function vlakkenUitAnnotaties(data, woorden, planUriId, limiet = MAX_GEOS) {
  const acts = data.activiteiten || [];
  const gebieden = data.gebiedsaanwijzingen || [];
  const regels = data.regelsVoorIedereen || [];
  const locs = new Map((data.locaties || []).filter((loc) => loc.identificatie).map((loc) => [String(loc.identificatie), loc]));
  const matchedActs = acts.filter((act) => pastBijNaam(act.naam || "", woorden));
  const matchedIds = new Set(matchedActs.map((act) => String(act.identificatie)).filter(Boolean));
  const meta = {
    plan: planUriId,
    activiteiten: matchedActs.map((act) => String(act.naam || "")),
    alleen_ambtsgebied: false,
    plan_gevonden: true,
  };
  const geoNamen = new Map();
  let ambts = 0;
  for (const regel of regels) {
    for (const aand of regel.activiteitLocatieaanduidingen || []) {
      if (!matchedIds.has(String(aand.activiteitRef || ""))) continue;
      const kwal = String(aand.activiteitregelkwalificatie?.waarde || "").toLowerCase();
      if (VERBOD.some((woord) => kwal.includes(woord))) continue;
      const actNaam = matchedActs.find((act) => String(act.identificatie) === String(aand.activiteitRef))?.naam || "activiteit";
      for (const ref of aand.locatieRefs || []) {
        const loc = locs.get(String(ref)) || {};
        if (isAmbtsgebied(loc)) {
          ambts += 1;
          continue;
        }
        for (const gid of bladGeometrieen(String(ref), locs)) {
          if (!geoNamen.has(gid)) geoNamen.set(gid, actNaam);
        }
      }
    }
  }
  for (const gebied of gebieden) {
    if (!pastBijNaam(gebied.naam || "", woorden)) continue;
    const naam = gebied.naam || "gebied";
    for (const ref of gebied.locatieRefs || []) {
      const loc = locs.get(String(ref)) || {};
      if (isAmbtsgebied(loc)) {
        ambts += 1;
        continue;
      }
      for (const gid of bladGeometrieen(String(ref), locs)) {
        if (!geoNamen.has(gid)) geoNamen.set(gid, naam);
      }
    }
  }
  meta.alleen_ambtsgebied = Boolean(ambts) && geoNamen.size === 0;
  const ids = [...geoNamen.keys()];
  const afgekapt = ids.length > limiet;
  const gekozenIds = spreidIds(ids, limiet);
  const resultaten = await Promise.all(gekozenIds.map(async (gid) => {
    const rings = await haalGeometrie(gid);
    if (!rings.length) return null;
    return { naam: geoNamen.get(gid), categorie: "omgevingsplan", plan: planUriId, ringen: rings };
  }));
  meta.afgekapt = afgekapt;
  meta.geometrieen = ids.length;
  return [resultaten.filter(Boolean), meta];
}

export async function vlakken(vak, gekozen) {
  if (!heeftSleutel()) return [null, { fout: "Geen DSO_API_KEY" }];
  if (vak.provincie) return [null, { reden: "provincie" }];
  const uri = await planUri(vak);
  if (!uri) return [null, { reden: "geen_plan" }];
  const [status, data] = await call(`${PRESENT}/regelingen/${uri}/regeltekstannotaties`, { timeout: vak.licht ? 6000 : 9000 });
  if (status === 401 || status === 403) return [null, { fout: "De DSO-sleutel wordt geweigerd." }];
  if (status !== 200 || !data || typeof data !== "object") return [null, { reden: "annotaties", status }];
  const woorden = zoekwoorden(gekozen).map((woord) => woord.toLowerCase());
  return vlakkenUitAnnotaties(data, woorden, uri, vak.licht ? 12 : MAX_GEOS);
}
