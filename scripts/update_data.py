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
    """Hace una descarga por ciclo; la validación real la realiza el conversor."""
    last_error = None
    for base_url in EXCEL_URLS:
        try:
            url = f"{base_url}?nocache={int(time.time())}-{time.time_ns()}"
            response = session.get(
                url,
                headers={**HEADERS, "Accept": "application/vnd.ms-excel,application/octet-stream,*/*"},
                timeout=TIMEOUT,
            )
            response.raise_for_status()
            payload = response.content
            if len(payload) < 4_096 or not payload.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
                raise ValueError(
                    f"Respuesta no XLS válida ({len(payload)} bytes; "
                    f"content-type={response.headers.get('Content-Type')})"
                )
            fd, name = tempfile.mkstemp(prefix="geoportal-", suffix=".xls", dir=ROOT)
            with os.fdopen(fd, "wb") as file:
                file.write(payload)
            print(f"Descarga recibida: {base_url} ({len(payload):,} bytes)", flush=True)
            return Path(name)
        except Exception as exc:
            last_error = exc
            print(f"Fallo de descarga en {base_url}: {exc}", flush=True)
    raise RuntimeError(f"No se pudo descargar un XLS del Geoportal: {last_error}")


def build_fuel(session: requests.Session) -> bytes:
    """Reintenta también cuando el Geoportal entrega un XLS válido pero sin datos."""
    output = DATA / "fuel-prices.json"
    last_error = None
    for attempt in range(1, 7):
        source = None
        try:
            print(f"Validación de carburantes, intento {attempt}/6...", flush=True)
            source = get_excel(session)
            run = subprocess.run(
                [sys.executable, str(ROOT / "scripts/build_fuel_json.py"),
                 "--source", str(source), "--output", str(output)],
                cwd=ROOT, text=True, capture_output=True
            )
            if run.returncode:
                raise RuntimeError((run.stderr or run.stdout or "Falló el conversor").strip())
            print(run.stdout, flush=True)
            payload = output.read_bytes()
            parsed = json.loads(payload)
            count = parsed.get("station_count", 0)
            if count < 8000 or len(parsed.get("stations", [])) != count:
                raise ValueError(
                    f"Catálogo incompleto: {count} estaciones; se requieren al menos 8.000"
                )
            print(f"Catálogo completo validado: {count} estaciones.", flush=True)
            return payload
        except Exception as exc:
            last_error = exc
            print(f"Intento {attempt}/6 no válido: {exc}", flush=True)
            if attempt < 6:
                wait = 60
                print(f"Esperando {wait} segundos antes de volver a descargar...", flush=True)
                time.sleep(wait)
        finally:
            if source:
                source.unlink(missing_ok=True)
    raise RuntimeError(f"El Geoportal no entregó un catálogo completo tras 6 intentos: {last_error}")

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

    # Publicación independiente: un fallo en RIPREE o en la fuente eléctrica
    # nunca debe impedir que se publiquen los carburantes ya validados.
    target = DATA / "fuel-prices.json"
    temp = DATA / ".fuel-prices.json.tmp"
    temp.write_bytes(fuel)
    os.replace(temp, target)

    metadata_path = DATA / "metadata.json"
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except Exception:
        metadata = {"sources": {}}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    metadata["updated_at_utc"] = now
    metadata.setdefault("sources", {})["fuel-prices.json"] = {
        "bytes": len(fuel),
        "sha256": hashlib.sha256(fuel).hexdigest(),
        "source": "Geoportal de Gasolineras - MITECO",
        "generated_at_utc": now,
    }
    meta_temp = DATA / ".metadata.json.tmp"
    meta_temp.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
    os.replace(meta_temp, metadata_path)
    print(f"Carburantes publicados localmente: {json.loads(fuel)['station_count']} estaciones.")
    print("La actualización eléctrica se ejecuta en su workflow independiente.")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
