#!/usr/bin/env python3
"""Publica puntos de recarga desde el feed XML DATEX II de la DGT."""
from __future__ import annotations
import csv, hashlib, json, re, time, unicodedata, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
URL = "https://nap.dgt.es/datex2/v3/miterd/EnergyInfrastructureTablePublication/electrolineras.xml"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; FuelRadar/1.0; +https://github.com/josrod25ia/fuelradar-data)",
    "Accept": "application/xml,text/xml,*/*",
}

def local(tag):
    return tag.rsplit("}", 1)[-1].split(":")[-1]

def norm(s):
    s = unicodedata.normalize("NFD", str(s or "").upper())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^A-Z0-9]", "", s)

def descendants(node):
    return list(node.iter())

def values(node):
    out = {}
    for el in descendants(node):
        name = norm(local(el.tag))
        val = (el.text or "").strip()
        if val and name not in out:
            out[name] = val
    return out

def pick(v, *names):
    for name in names:
        key = norm(name)
        if v.get(key):
            return v[key]
    return ""

def number(s):
    if not s: return None
    m = re.search(r"-?\d+(?:[.,]\d+)?", s)
    if not m: return None
    try: return float(m.group(0).replace(",", "."))
    except ValueError: return None

def main():
    req = urllib.request.Request(URL, headers=HEADERS)
    last = None
    payload = None
    for attempt in range(1, 6):
        try:
            with urllib.request.urlopen(req, timeout=180) as response:
                payload = response.read()
            if len(payload) < 100_000 or b"<" not in payload[:500]:
                raise ValueError(f"XML DGT demasiado pequeño o inválido: {len(payload)} bytes")
            root = ET.fromstring(payload)
            break
        except Exception as exc:
            last = exc
            print(f"Descarga DGT intento {attempt}/5: {exc}", flush=True)
            if attempt < 5: time.sleep(30 * attempt)
    else:
        raise RuntimeError(f"No se pudo descargar el XML de DGT: {last}")

    rows = []
    seen = set()
    # DATEX II organiza la información en Site > Station > RefillPoint > ElectricChargingPoint.
    for el in root.iter():
        if "REFILLPOINT" not in norm(local(el.tag)):
            continue
        v = values(el)
        # Complementa atributos heredados del sitio/estación, porque DATEX permite
        # declarar dirección, operador y coordenadas en niveles superiores.
        ancestors = []
        # ElementTree no expone parent pointers; el contexto se recupera mediante
        # búsqueda del elemento dentro de cada site.
        for site in root.iter():
            if "ENERGYINFRASTRUCTURESITE" not in norm(local(site.tag)):
                continue
            if any(child is el for child in site.iter()):
                sv = values(site)
                for k, val in sv.items():
                    v.setdefault(k, val)
                break

        lat = number(pick(v, "latitude", "latitudevalue"))
        lon = number(pick(v, "longitude", "longitudevalue"))
        if lat is None or lon is None:
            # En DATEX II las coordenadas suelen estar en PointByCoordinates.
            for site in root.iter():
                if "ENERGYINFRASTRUCTURESITE" in norm(local(site.tag)) and any(child is el for child in site.iter()):
                    for coord in site.iter():
                        tag = norm(local(coord.tag))
                        val = number((coord.text or "").strip())
                        if val is None: continue
                        if tag in ("LATITUDE", "LATITUDEVALUE"): lat = val
                        elif tag in ("LONGITUDE", "LONGITUDEVALUE"): lon = val
                    break
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue

        point_id = pick(v, "externalIdentifier", "id", "versionedIdentifiableId", "refillPointIndex")
        if not point_id:
            point_id = f"DGT-{lat:.6f}-{lon:.6f}"
        connector_nodes = [x for x in el.iter() if "CONNECTOR" in norm(local(x.tag))]
        connectors = []
        for cn in connector_nodes:
            cv = values(cn)
            ctype = pick(cv, "connectorType", "otherConnector")
            mode = pick(cv, "chargingMode")
            fmt = pick(cv, "connectorFormat")
            watts = number(pick(cv, "maxPowerAtSocket", "availableChargingPower", "ratedPower"))
            kw = (watts / 1000.0) if watts and watts > 1000 else (watts or 0.0)
            connectors.append((ctype, mode, fmt, kw))
        if not connectors:
            connectors = [("", "", "", number(pick(v, "maxPowerAtSocket", "availableChargingPower")) or 0.0)]

        name = pick(v, "name", "commonName", "siteName")
        operator = pick(v, "nameOfOrganisation", "organisationName", "operatorName", "name")
        address = pick(v, "addressLine", "streetName", "street", "address")
        municipality = pick(v, "city", "municipality", "town")
        province = pick(v, "province", "region")
        for ctype, mode, fmt, kw in connectors:
            key = (point_id, ctype, mode, fmt, kw)
            if key in seen: continue
            seen.add(key)
            rows.append({
                "ID. PUNTO DE RECARGA": point_id,
                "NOMBRE OPERADOR": operator,
                "DIRECCION": address,
                "MUNICIPIO": municipality,
                "PROVINCIA": province,
                "LATITUD": f"{lat:.7f}",
                "LONGITUD": f"{lon:.7f}",
                "POTENCIA MAXIMA": f"{kw:.2f}",
                "TIPO CONECTOR": ctype,
                "TIPO DE CARGA": mode,
                "FORMATO": fmt,
            })

    if len(rows) < 1000:
        from collections import Counter
        counts = Counter(local(x.tag) for x in root.iter())
        interesting = [(k, n) for k, n in counts.most_common() if any(t in norm(k) for t in ("CHARG", "CONNECT", "REFILL", "ENERGY", "SITE", "STATION", "POINT"))]
        print("DIAGNOSTICO ETIQUETAS XML:", interesting[:100], flush=True)
        for x in root.iter():
            if any(t in norm(local(x.tag)) for t in ("CHARG", "CONNECT", "REFILL", "ENERGY", "SITE", "STATION")):
                print("EJEMPLO XML:", ET.tostring(x, encoding="unicode")[:2500], flush=True)
                break
        raise RuntimeError(f"El XML se descargó ({len(payload):,} bytes), pero solo se extrajeron {len(rows):,} conectores válidos; no se publica.")
    target = DATA / "ev-charging.csv"
    temp = DATA / ".ev-charging.csv.tmp"
    with temp.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), delimiter=";", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    temp.replace(target)

    metadata_path = DATA / "metadata.json"
    try: metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except Exception: metadata = {"sources": {}}
    metadata.setdefault("sources", {})["ev-charging.csv"] = {
        "bytes": target.stat().st_size,
        "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        "source": "DGT Punto de Acceso Nacional - DATEX II XML",
        "connector_rows": len(rows),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    metadata_temp = DATA / ".metadata.json.tmp"
    metadata_temp.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    metadata_temp.replace(metadata_path)
    print(f"CSV DGT generado: {len(rows):,} conectores, {target.stat().st_size:,} bytes", flush=True)

if __name__ == "__main__":
    main()
