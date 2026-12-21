#!/usr/bin/env python3
"""Descarga y publica independientemente el censo de puntos de recarga RIPREE."""
from __future__ import annotations
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
URL = "https://energia.serviciosmin.gob.es/Ripree/ExportarInstalaciones/GenerarExcel"
HEADERS = {
    "User-Agent": "Mozilla/5.0 FuelRadar-EV-updater/1.0",
    "Accept": "text/csv,application/octet-stream,*/*",
    "Cache-Control": "no-cache",
}
TIMEOUT = (30, 180)

def download() -> bytes:
    last_error = None
    with requests.Session() as session:
        for attempt in range(1, 5):
            try:
                response = session.post(
                    URL,
                    json={"model": None, "soloConsolidado": True},
                    headers=HEADERS,
                    timeout=TIMEOUT,
                )
                response.raise_for_status()
                payload = response.content
                if len(payload) < 1000:
                    raise ValueError(f"Exportación demasiado pequeña: {len(payload)} bytes")
                decoded = None
                for encoding in ("utf-16", "utf-16-le", "utf-8-sig", "cp1252"):
                    try:
                        candidate = payload.decode(encoding)
                        if "\n" in candidate and (";" in candidate or "," in candidate):
                            decoded = candidate
                            break
                    except UnicodeDecodeError:
                        continue
                if not decoded or len(decoded.splitlines()) < 2:
                    raise ValueError("La respuesta no contiene un CSV con cabecera y registros")
                first = decoded.lstrip("\ufeff").splitlines()[0].lower()
                if "<html" in first or "<!doctype" in first:
                    raise ValueError("RIPREE devolvió HTML en lugar del censo")
                print(
                    f"Censo RIPREE validado: {len(payload):,} bytes; "
                    f"{len(decoded.splitlines()) - 1:,} filas",
                    flush=True,
                )
                return payload
            except Exception as exc:
                last_error = exc
                print(f"Intento {attempt}/4 fallido: {exc}", flush=True)
                if attempt < 4:
                    time.sleep(30 * attempt)
    raise RuntimeError(f"No se pudo obtener el censo RIPREE: {last_error}")

def main() -> None:
    payload = download()
    target = DATA / "ev-charging.csv"
    temp = DATA / ".ev-charging.csv.tmp"
    temp.write_bytes(payload)
    temp.replace(target)

    metadata_path = DATA / "metadata.json"
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        metadata = {"sources": {}}
    metadata.setdefault("sources", {})["ev-charging.csv"] = {
        "bytes": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
    }
    metadata["updated_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    metadata_temp = DATA / ".metadata.json.tmp"
    metadata_temp.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    metadata_temp.replace(metadata_path)
    print(f"Publicado localmente: {target}", flush=True)

if __name__ == "__main__":
    main()
