#!/usr/bin/env python3
"""Convierte el Excel general del Geoportal en un JSON normalizado para FuelRadar."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd


REQUIRED = [
    "Provincia", "Municipio", "Localidad", "Código postal", "Dirección",
    "Longitud", "Latitud", "Toma de datos", "Precio gasolina 95 E5",
    "Precio gasolina 98 E5", "Precio gasóleo A", "Rótulo",
]
FUEL_COLUMNS = {
    "gasoline_95_e5": "Precio gasolina 95 E5",
    "gasoline_98_e5": "Precio gasolina 98 E5",
    "diesel_a": "Precio gasóleo A",
}


def clean(value) -> str:
    if pd.isna(value):
        return ""
    return str(value).strip()


def number(value, field: str, allow_empty: bool = True):
    value = clean(value)
    if not value:
        if allow_empty:
            return None
        raise ValueError(f"Campo obligatorio vacío: {field}")
    normalized = value.replace(".", "").replace(",", ".")
    try:
        return float(normalized)
    except ValueError as exc:
        raise ValueError(f"Valor numérico no válido en {field}: {value!r}") from exc


def station_id(station: dict) -> str:
    identity = "|".join(
        clean(station.get(key, "")).upper()
        for key in ("province", "municipality", "locality", "postal_code", "address", "name", "latitude", "longitude", "margin")
    )
    identity = unicodedata.normalize("NFKC", identity)
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]


def parse_generated_at(source: Path) -> str | None:
    engine = "openpyxl" if source.suffix.lower() == ".xlsx" else "xlrd"
    raw = pd.read_excel(source, sheet_name=0, header=None, engine=engine, nrows=1, dtype=str)
    if raw.shape[1] > 1:
        text = clean(raw.iat[0, 1])
        # El Excel no especifica zona horaria: conservar la fecha literal
        # para no etiquetar erróneamente la hora local como UTC.
        return text or None
    return None


def convert(source: Path, destination: Path) -> dict:
    engine = "openpyxl" if source.suffix.lower() == ".xlsx" else "xlrd"
    raw = pd.read_excel(source, sheet_name=0, header=None, engine=engine, dtype=str)
    header_row = None
    for index in range(min(20, len(raw))):
        values = [clean(value).lower() for value in raw.iloc[index].tolist()]
        if "provincia" in values and "latitud" in values and "longitud" in values:
            header_row = index
            break
    if header_row is None:
        raise ValueError("No se encuentra la fila de cabeceras del Excel.")

    frame = pd.read_excel(
        source, sheet_name=0, header=header_row, engine=engine, dtype=str
    ).dropna(how="all")
    frame.columns = [clean(column) for column in frame.columns]

    missing = [column for column in REQUIRED if column not in frame.columns]
    if missing:
        raise ValueError(f"Faltan columnas obligatorias: {missing}")
    if len(frame) < 10000:
        raise ValueError(f"Número de estaciones inesperado: {len(frame)}")

    stations = []
    ids = set()
    counts = {key: 0 for key in FUEL_COLUMNS}

    for row_number, (_, source_row) in enumerate(frame.iterrows(), start=1):
        row = {key: clean(source_row.get(key, "")) for key in REQUIRED}
        latitude = number(row["Latitud"], "Latitud", allow_empty=False)
        longitude = number(row["Longitud"], "Longitud", allow_empty=False)
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError(f"Coordenadas fuera de rango en fila {row_number}")

        fuels = {}
        for key, column in FUEL_COLUMNS.items():
            price = number(source_row.get(column, ""), column)
            if price is not None:
                if not (0.1 <= price <= 10):
                    raise ValueError(f"Precio fuera de rango en fila {row_number}: {column}={price}")
                fuels[key] = round(price, 3)
                counts[key] += 1

        station = {
            "id": "",
            "name": row["Rótulo"],
            "province": row["Provincia"],
            "municipality": row["Municipio"],
            "locality": row["Localidad"],
            "postal_code": row["Código postal"],
            "address": row["Dirección"],
            "margin": clean(source_row.get("Margen", "")),
            "latitude": latitude,
            "longitude": longitude,
            "price_timestamp": row["Toma de datos"],
            "prices_eur_litre": fuels,
            "opening_hours": clean(source_row.get("Horario", "")),
            "service_type": clean(source_row.get("Tipo servicio", "")),
        }
        station["id"] = station_id(station)
        if station["id"] in ids:
            raise ValueError(
                f"Identificador duplicado detectado ({station['id']}); "
                f"revisar estación de la fila {row_number}. No se genera el JSON."
            )
        ids.add(station["id"])
        stations.append(station)

    if len(stations) != len(frame):
        raise ValueError(f"Se han perdido filas: origen={len(frame)}, salida={len(stations)}")
    if any(counts[key] == 0 for key in counts):
        raise ValueError(f"No hay precios de uno o más combustibles principales: {counts}")

    document = {
        "schema_version": 1,
        "source": "Geoportal de Gasolineras - MITECO",
        "generated_at": parse_generated_at(source),
        "converted_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "station_count": len(stations),
        "fuel_price_counts": counts,
        "stations": stations,
    }

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(
        json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    json.loads(temporary.read_text(encoding="utf-8"))
    temporary.replace(destination)

    return {
        "station_count": len(stations),
        "fuel_price_counts": counts,
        "json_bytes": destination.stat().st_size,
        "generated_at": document["generated_at"],
        "sample": stations[0],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    summary = convert(args.source, args.output)
    print("JSON generado y validado (sin publicar):")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
