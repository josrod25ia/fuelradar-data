#!/usr/bin/env python3
"""Actualiza ambos conjuntos desde las exportaciones oficiales y publica solo datos validados."""
from __future__ import annotations
import hashlib, json, os, subprocess, sys, tempfile, time
from datetime import datetime, timezone
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
EXCEL_URLS = [
    "https://geoportalgasolineras.es/resources/files/preciosEESS_es.xls",
    "https://geoportalgasolineras.es/geoportal/resources/files/preciosEESS_es.xls",
]
EV_URL = "https://energia.serviciosmin.gob.es/Ripree/ExportarInstalaciones/GenerarExcel"
HEADERS = {"User-Agent": "Mozilla/5.0 FuelRadar-data-updater/1.0", "Cache-Control": "no-cache"}
TIMEOUT = (30, 180)

def get_excel(session: requests.Session) -> Path:
    """Descarga el XLS desde el Geoportal y rechaza respuestas HTML/error."""
    last_error = None
    for base_url in EXCEL_URLS:
        for attempt in range(1, 3):
            try:
                url = f"{base_url}?nocache={int(time.time())}-{attempt}"
                response = session.get(
                    url,
                    headers={**HEADERS, "Accept": "application/vnd.ms-excel,application/octet-stream,*/*"},
                    timeout=TIMEOUT,
                )
                response.raise_for_status()
                payload = response.content
                # Firma binaria del formato XLS clásico (OLE Compound File).
                if len(payload) < 4_096 or not payload.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
                    preview = payload[:100].decode("utf-8", errors="replace").replace("\\n", " ")
                    raise ValueError(
                        f"La URL no devolvió un XLS válido o está incompleto ({len(payload)} bytes; "
                        f"content-type={response.headers.get('Content-Type')}; inicio={preview!r})"
                    )
                fd, name = tempfile.mkstemp(prefix="geoportal-", suffix=".xls", dir=ROOT)
                with os.fdopen(fd, "wb") as file:
                    file.write(payload)
                print(f"XLS del Geoportal descargado y validado: {base_url} ({len(payload):,} bytes)", flush=True)
                return Path(name)
            except Exception as exc:
                last_error = exc
                print(f"Descarga Geoportal {base_url}, intento {attempt}/2: {exc}", flush=True)
                if attempt < 2:
                    time.sleep(15 * attempt)
    raise RuntimeError(f"No se pudo descargar un XLS válido desde el Geoportal: {last_error}")

def build_fuel(session: requests.Session) -> bytes:
    source = get_excel(session)
    output = DATA / "fuel-prices.json"
    try:
        run = subprocess.run([sys.executable, str(ROOT / "scripts/build_fuel_json.py"), "--source", str(source), "--output", str(output)], cwd=ROOT, text=True, capture_output=True)
        if run.returncode:
            raise RuntimeError(run.stderr or run.stdout or "Falló el conversor de carburantes")
        print(run.stdout, flush=True)
        payload = output.read_bytes()
        parsed = json.loads(payload)
        if parsed.get("station_count", 0) < 8000 or len(parsed.get("stations", [])) != parsed.get("station_count"):
            raise ValueError("El JSON normalizado de carburantes no supera la validación")
        return payload
    finally:
        source.unlink(missing_ok=True)

def get_ev(session: requests.Session) -> bytes:
    response = session.post(EV_URL, json={"model": None, "soloConsolidado": True},
        headers={**HEADERS, "Accept": "text/csv,application/octet-stream,*/*"},
        timeout=TIMEOUT)
    response.raise_for_status()
    payload = response.content
    if len(payload) < 1000:
        raise ValueError(f"Exportación RIPREE demasiado pequeña ({len(payload)} bytes)")
    decoded = None
    for encoding in ("utf-16", "utf-16-le", "utf-8-sig", "cp1252"):
        try:
            candidate = payload.decode(encoding)
            if "\n" in candidate and (";" in candidate or "," in candidate):
                decoded = candidate
                break
        except UnicodeDecodeError:
            pass
    if not decoded or len(decoded.splitlines()) < 2:
        raise ValueError("La exportación RIPREE no parece un CSV completo")
    first = decoded.splitlines()[0].lower()
    if "<html" in first or "<!doctype" in first:
        raise ValueError("RIPREE devolvió HTML en lugar del CSV")
    print(f"CSV eléctrico validado: {len(payload):,} bytes; {len(decoded.splitlines())-1:,} filas", flush=True)
    return payload

def publish(fuel: bytes, ev: bytes) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    files = {"fuel-prices.json": fuel, "ev-charging.csv": ev}
    metadata = {"updated_at_utc": now, "sources": {}}
    for name, content in files.items():
        metadata["sources"][name] = {"bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}
    staged = {}
    meta_tmp = None
    try:
        for name, content in files.items():
            fd, temp_name = tempfile.mkstemp(prefix=f".{name}.", dir=DATA)
            with os.fdopen(fd, "wb") as file:
                file.write(content)
            staged[name] = Path(temp_name)
        fd, temp_name = tempfile.mkstemp(prefix=".metadata.", suffix=".tmp", dir=DATA)
        meta_tmp = Path(temp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(metadata, file, ensure_ascii=False, indent=2)
            file.write("\n")
        for name, temp_path in staged.items():
            os.replace(temp_path, DATA / name)
        os.replace(meta_tmp, DATA / "metadata.json")
    finally:
        for path in staged.values():
            path.unlink(missing_ok=True)
        if meta_tmp:
            meta_tmp.unlink(missing_ok=True)
    print("Los dos ficheros y sus metadatos se han publicado localmente tras validar ambas fuentes.")

def main():
    session = requests.Session()
    print("Descargando Excel general de carburantes...")
    fuel = build_fuel(session)
    print(f"JSON de carburantes validado: {len(fuel):,} bytes")
    print("Descargando censo de recarga eléctrica...")
    ev = get_ev(session)
    publish(fuel, ev)

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
