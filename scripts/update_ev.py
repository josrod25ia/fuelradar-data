#!/usr/bin/env python3
"""Publica puntos de recarga desde el feed XML DATEX II de la DGT."""
from __future__ import annotations
import csv, gzip, hashlib, json, re, time, unicodedata, urllib.request, xml.etree.ElementTree as ET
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
        if not val:
            for child in list(el):
                nested = next(((d.text or "").strip() for d in child.iter() if (d.text or "").strip()), "")
                if nested:
                    val = nested
                    break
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
    site_count = 0
    refill_count = 0

    # Recorrer cada instalación una sola vez; el XML contiene decenas de miles
    # de puntos y no debe volver a recorrerse entero por cada conector.
    for site in root.iter():
        if "ENERGYINFRASTRUCTURESITE" not in norm(local(site.tag)):
            continue
        site_count += 1
        sv = values(site)
        site_id = site.attrib.get("id", "")
        site_name = pick(sv, "name", "commonName", "siteName", "brand")
        operator = ""
        for node in site.iter():
            if norm(local(node.tag)) in ("OPERATOR", "OWNER"):
                ov = values(node)
                operator = pick(ov, "name", "organisationName", "operatorName")
                if operator:
                    break

        # Las coordenadas y la dirección suelen estar en la ubicación del sitio.
        lat = number(pick(sv, "latitude", "latitudeValue", "latitudeDecimal"))
        lon = number(pick(sv, "longitude", "longitudeValue", "longitudeDecimal"))
        street = pick(sv, "streetName", "street")
        house = pick(sv, "houseNumber", "streetNumber")
        postcode = pick(sv, "postcode", "postalCode")
        address = pick(sv, "addressLine", "address") or " ".join(x for x in (street, house, postcode) if x)
        municipality = pick(sv, "city", "municipality", "town", "townName")
        province = pick(sv, "province", "region", "administrativeArea")

        for rp in site.iter():
            if "REFILLPOINT" not in norm(local(rp.tag)):
                continue
            refill_count += 1
            rv = values(rp)
            merged = dict(sv)
            merged.update(rv)
            rpid = rp.attrib.get("id", "") or pick(rv, "externalIdentifier", "refillPointIndex")
            point_id = rpid or site_id or (f"DGT-{lat:.6f}-{lon:.6f}" if lat is not None and lon is not None else "")

            # Si no se localizaron coordenadas a nivel de sitio, buscar solo
            # dentro de esta instalación, nunca en todo el documento.
            rlat = lat if lat is not None else number(pick(rv, "latitude", "latitudeValue", "latitudeDecimal"))
            rlon = lon if lon is not None else number(pick(rv, "longitude", "longitudeValue", "longitudeDecimal"))
            if rlat is None or rlon is None:
                for coord in site.iter():
                    tag = norm(local(coord.tag))
                    val = number((coord.text or "").strip())
                    if val is None:
                        continue
                    if rlat is None and tag in ("LATITUDE", "LATITUDEVALUE", "LATITUDEDECIMAL"):
                        rlat = val
                    elif rlon is None and tag in ("LONGITUDE", "LONGITUDEVALUE", "LONGITUDEDECIMAL"):
                        rlon = val
            if rlat is None or rlon is None or not (-90 <= rlat <= 90 and -180 <= rlon <= 180):
                continue

            connector_nodes = [x for x in rp.iter() if "CONNECTOR" in norm(local(x.tag))]
            connectors = []
            for cn in connector_nodes:
                cv = values(cn)
                ctype = pick(cv, "connectorType", "otherConnector")
                mode = pick(cv, "chargingMode")
                fmt = pick(cv, "connectorFormat")
                watts = number(pick(cv, "maxPowerAtSocket", "availableChargingPower", "ratedPower"))
                kw = (watts / 1000.0) if watts and watts > 1000 else (watts or 0.0)
                if ctype or mode or fmt or kw:
                    connectors.append((ctype, mode, fmt, kw))
            if not connectors:
                ctype = pick(rv, "connectorType", "otherConnector")
                mode = pick(rv, "chargingMode")
                fmt = pick(rv, "connectorFormat")
                watts = number(pick(rv, "maxPowerAtSocket", "availableChargingPower", "ratedPower"))
                connectors = [(ctype, mode, fmt, (watts / 1000.0 if watts and watts > 1000 else watts or 0.0))]

            for ctype, mode, fmt, kw in connectors:
                key = (point_id, ctype, mode, fmt, kw)
                if key in seen:
                    continue
                seen.add(key)
                rows.append({
                    "ID. PUNTO DE RECARGA": point_id,
                    "NOMBRE OPERADOR": operator or site_name,
                    "DIRECCION": address,
                    "MUNICIPIO": municipality,
                    "PROVINCIA": province,
                    "LATITUD": f"{rlat:.7f}",
                    "LONGITUD": f"{rlon:.7f}",
                    "POTENCIA MAXIMA": f"{kw:.2f}",
                    "TIPO CONECTOR": ctype,
                    "TIPO DE CARGA": mode,
                    "FORMATO": fmt,
                })

    print(f"Instalaciones DGT: {site_count:,}; puntos de recarga: {refill_count:,}; filas exportables: {len(rows):,}", flush=True)
    if len(rows) < 1000:
        counts = {}
        for x in root.iter():
            tag = local(x.tag)
            if any(t in norm(tag) for t in ("CHARG", "CONNECT", "REFILL", "ENERGY", "SITE", "STATION", "POINT")):
                counts[tag] = counts.get(tag, 0) + 1
        print("ETIQUETAS DATEX:", sorted(counts.items(), key=lambda item: -item[1])[:80], flush=True)
        raise RuntimeError(f"El XML se descargó ({len(payload):,} bytes), pero solo se extrajeron {len(rows):,} filas válidas; no se publica.")
    target = DATA / "ev-charging.csv"
    temp = DATA / ".ev-charging.csv.tmp"
    with temp.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), delimiter=";", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    temp.replace(target)

    print(f"CSV DGT generado: {len(rows):,} conectores, {target.stat().st_size:,} bytes", flush=True)
    compressed = DATA / "ev-charging.csv.gz"
    with compressed.open("wb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=9, mtime=0) as gz:
            gz.write(target.read_bytes())
    print(f"CSV comprimido: {compressed.stat().st_size:,} bytes", flush=True)

if __name__ == "__main__":
    main()
