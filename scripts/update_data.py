#!/usr/bin/env python3
"""Download and validate the official MITECO datasets used by FuelRadar."""
from __future__ import annotations
import hashlib, json, os, sys, tempfile
from datetime import datetime, timezone
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
FUEL_URL = "https://sedeaplicaciones.minetur.gob.es/ServiciosRESTCarburantes/PreciosCarburantes/EstacionesTerrestres/"
EV_URL = "https://energia.serviciosmin.gob.es/Ripree/ExportarInstalaciones/GenerarExcel"
HEADERS = {"User-Agent": "FuelRadar-data-updater/1.0 (+https://github.com/josrod25ia/fuelradar-data)"}
TIMEOUT = (20, 180)


def get_fuel(session: requests.Session) -> bytes:
    r = session.get(FUEL_URL, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    payload = r.content
    if len(payload) < 1000:
        raise ValueError(f"Respuesta de carburantes demasiado pequeña: {len(payload)} bytes")
    obj = r.json()
    stations = obj.get("ListaEESSPrecio") if isinstance(obj, dict) else None
    if not isinstance(stations, list) or not stations:
        raise ValueError("El JSON de carburantes no contiene una ListaEESSPrecio válida y no vacía")
    return payload


def get_ev(session: requests.Session) -> bytes:
    # The public RIPREE export form generates the consolidated installations CSV.
    r = session.post(EV_URL, json={"model": None, "soloConsolidado": True},
                     headers={**HEADERS, "Accept": "text/csv,application/octet-stream,*/*"}, timeout=TIMEOUT)
    r.raise_for_status()
    payload = r.content
    if len(payload) < 1000:
        raise ValueError(f"Respuesta RIPREE demasiado pequeña: {len(payload)} bytes")
    # RIPREE CSV is commonly UTF-16LE with semicolon separators. Decode defensively.
    decoded = None
    for encoding in ("utf-16", "utf-16-le", "utf-8-sig", "cp1252"):
        try:
            decoded = payload.decode(encoding)
            if "\n" in decoded and (";" in decoded or "," in decoded):
                break
        except UnicodeDecodeError:
            continue
    if not decoded or "\n" not in decoded or not any(x in decoded for x in (";", ",")):
        raise ValueError("La respuesta RIPREE no parece un CSV válido")
    first_line = decoded.splitlines()[0].strip()
    if len(first_line) < 10 or "<html" in first_line.lower() or "<!doctype" in first_line.lower():
        raise ValueError("La respuesta RIPREE parece una página web, no el CSV esperado")
    return payload


def main() -> None:
    session = requests.Session()
    print("Descargando precios de carburantes...")
    fuel = get_fuel(session)
    print(f"Carburantes validados: {len(fuel):,} bytes")
    print("Descargando censo de recarga eléctrica...")
    ev = get_ev(session)
    print(f"Recarga eléctrica validada: {len(ev):,} bytes")

    # Do not replace either published file unless both downloads passed validation.
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    files = {"fuel-prices.json": fuel, "ev-charging.csv": ev}
    metadata = {"updated_at_utc": now, "sources": {}}
    for name, content in files.items():
        metadata["sources"][name] = {"bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}

    staged = {}
    try:
        for name, content in files.items():
            fd, temp_name = tempfile.mkstemp(prefix=f".{name}.", dir=DATA)
            with os.fdopen(fd, "wb") as f:
                f.write(content)
            staged[name] = Path(temp_name)
        meta_tmp = DATA / ".metadata.json.tmp"
        meta_tmp.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for name, temp_path in staged.items():
            os.replace(temp_path, DATA / name)
        os.replace(meta_tmp, DATA / "metadata.json")
    finally:
        for path in staged.values():
            path.unlink(missing_ok=True)
    print("Los dos ficheros se han actualizado correctamente.")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
