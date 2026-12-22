#!/usr/bin/env python3
"""Descarga la exportación CSV oficial RIPREE y publica el censo eléctrico."""
from __future__ import annotations

import hashlib
import json
import time
import csv
import io
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)

# Distribución CSV oficial publicada en datos.gob.es.
URLS = [
    "https://energia.serviciosmin.gob.es/Ripree/ExportarInstalaciones/Export",
]
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; FuelRadarDataUpdater/1.0)",
    "Accept": "text/csv,application/octet-stream,*/*",
    "Cache-Control": "no-cache",
}
TIMEOUT = (30, 240)

REQUIRED_HEADERS = {
    "IDPUNTORECARGA",
    "LATITUD",
    "LONGITUD",
    "POTENCIAMAXIMA",
    "TIPOCONECTOR",
    "TIPODECARGA",
    "FORMATO",
}

def norm(value: str) -> str:
    value = unicodedata.normalize("NFD", value.strip().upper())
    value = "".join(ch for ch in value if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^A-Z0-9]", "", value)

def parse_csv(payload: bytes):
    candidates = []
    for encoding in ("utf-16", "utf-16-le", "utf-8-sig", "cp1252"):
        try:
            text = payload.decode(encoding).lstrip("\ufeff")
        except UnicodeDecodeError:
            continue
        for delimiter in (";", "|", ",", "\t"):
            try:
                rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
            except csv.Error:
                continue
            if rows and len(rows[0]) > 3:
                headers = {norm(h) for h in rows[0]}
                score = len(headers & REQUIRED_HEADERS)
                candidates.append((score, len(rows), delimiter, rows, headers))
    if not candidates:
        raise ValueError("La respuesta no se puede interpretar como CSV")
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    score, row_count, delimiter, rows, headers = candidates[0]
    missing = REQUIRED_HEADERS - headers
    if missing:
        raise ValueError(
            "El CSV oficial no incluye todos los campos necesarios para filtrar "
            f"por conector/tipo de carga. Faltan: {', '.join(sorted(missing))}"
        )
    if row_count < 2:
        raise ValueError("El CSV oficial solo contiene cabeceras")
    return rows, delimiter

def download() -> bytes:
    last_error = None
    with requests.Session() as session:
        for url in URLS:
            for attempt in range(1, 6):
                try:
                    response = session.get(
                        f"{url}?nocache={time.time_ns()}",
                        headers=HEADERS,
                        timeout=TIMEOUT,
                    )
                    response.raise_for_status()
                    payload = response.content
                    if len(payload) < 10_000:
                        raise ValueError(f"Exportación demasiado pequeña: {len(payload):,} bytes")
                    rows, delimiter = parse_csv(payload)
                    print(
                        f"CSV RIPREE oficial validado: {len(payload):,} bytes; "
                        f"{len(rows)-1:,} filas; separador={delimiter!r}",
                        flush=True,
                    )
                    return payload
                except Exception as exc:
                    last_error = exc
                    print(f"Descarga RIPREE intento {attempt}/5 fallida: {exc}", flush=True)
                    if attempt < 5:
                        time.sleep(45 * attempt)
    raise RuntimeError(f"No se pudo obtener un CSV RIPREE completo: {last_error}")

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
        "source": "RIPREE official CSV export",
    }
    metadata["updated_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    metadata_temp = DATA / ".metadata.json.tmp"
    metadata_temp.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    metadata_temp.replace(metadata_path)
    print(f"Censo eléctrico oficial preparado: {target}", flush=True)

if __name__ == "__main__":
    main()
