#!/usr/bin/env python3
"""Download and validate the official MITECO datasets used by FuelRadar."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)

FUEL_URL = "https://sedeaplicaciones.minetur.gob.es/ServiciosRESTCarburantes/PreciosCarburantes/EstacionesTerrestres/"
EV_URL = "https://energia.serviciosmin.gob.es/Ripree/ExportarInstalaciones/GenerarExcel"
HEADERS = {
    "User-Agent": "FuelRadar-data-updater/1.1 (+https://github.com/josrod25ia/fuelradar-data)"
}
TIMEOUT = (20, 180)


def create_session() -> requests.Session:
    """Retry temporary server/network errors, including MITECO HTTP 503."""
    retry = Retry(
        total=5,
        connect=5,
        read=5,
        status=5,
        backoff_factor=3,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(("GET", "POST")),
        respect_retry_after_header=True,
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session = requests.Session()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def get_fuel(session: requests.Session) -> bytes:
    response = session.get(FUEL_URL, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    payload = response.content
    if len(payload) < 1000:
        raise ValueError(f"Respuesta de carburantes demasiado pequeña: {len(payload)} bytes")
    obj = response.json()
    stations = obj.get("ListaEESSPrecio") if isinstance(obj, dict) else None
    if not isinstance(stations, list) or not stations:
        raise ValueError("El JSON de carburantes no contiene una ListaEESSPrecio válida y no vacía")
    return payload


def get_ev(session: requests.Session) -> bytes:
    response = session.post(
        EV_URL,
        json={"model": None, "soloConsolidado": True},
        headers={**HEADERS, "Accept": "text/csv,application/octet-stream,*/*"},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    payload = response.content
    if len(payload) < 1000:
        raise ValueError(f"Respuesta RIPREE demasiado pequeña: {len(payload)} bytes")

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
    session = create_session()
    print("Descargando precios de carburantes (con reintentos automáticos si MITECO no responde)...", flush=True)
    fuel = get_fuel(session)
    print(f"Carburantes validados: {len(fuel):,} bytes", flush=True)

    print("Descargando censo de recarga eléctrica...", flush=True)
    ev = get_ev(session)
    print(f"Recarga eléctrica validada: {len(ev):,} bytes", flush=True)

    # Do not replace either published file unless both downloads passed validation.
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    files = {"fuel-prices.json": fuel, "ev-charging.csv": ev}
    metadata = {"updated_at_utc": now, "sources": {}}
    for name, content in files.items():
        metadata["sources"][name] = {
            "bytes": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        }

    staged: dict[str, Path] = {}
    meta_tmp = DATA / ".metadata.json.tmp"
    try:
        for name, content in files.items():
            fd, temp_name = tempfile.mkstemp(prefix=f".{name}.", dir=DATA)
            with os.fdopen(fd, "wb") as file:
                file.write(content)
            staged[name] = Path(temp_name)
        meta_tmp.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for name, temp_path in staged.items():
            os.replace(temp_path, DATA / name)
        os.replace(meta_tmp, DATA / "metadata.json")
    finally:
        for path in staged.values():
            path.unlink(missing_ok=True)
        meta_tmp.unlink(missing_ok=True)

    print("Los dos ficheros se han actualizado correctamente.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
