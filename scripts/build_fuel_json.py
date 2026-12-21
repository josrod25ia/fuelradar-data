#!/usr/bin/env python3
"""Convierte el Excel general del Geoportal en un JSON normalizado para FuelRadar.

Las estaciones con coordenadas ausentes, (0, 0) o fuera de la envolvente
geográfica de España se conservan, pero se exportan con latitude/longitude=null.
Sus precios y demás datos no se eliminan.
"""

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

# Envolvente deliberadamente amplia que incluye Península, Baleares,
# Canarias, Ceuta y Melilla. No es un polígono administrativo exacto.
SPAIN_BOUNDS = {
    "min_latitude": 27.0,
    "max_latitude": 44.5,
    "min_longitude": -19.5,
    "max_longitude": 5.5,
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
    normalized = value.replace(" ", "")\n    if "," in normalized and "." in normalized:\n        # En formatos mixtos, el último separador se interpreta como decimal.\n        if normalized.rfind(",") > normalized.rfind("."):\n            normalized = normalized.replace(".", "").replace(",", ".")\n        else:\n            normalized = normalized.replace(",", "")\n    elif "," in normalized:\n        normalized = normalized.replace(",", ".")
    try:
        return float(normalized)
    except ValueError as exc:
        raise ValueError(f"Valor numérico no válido en {field}: {value!r}") from exc


def station_id(station: dict) -> str:
    identity = "|".join(
        clean(station.get(key, "")).upper()
        for key in (
            "province", "municipality", "locality", "postal_code",
            "address", "name", "latitude", "longitude", "margin",
        )
    )
    identity = unicodedata.normalize("NFKC", identity)
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]


def parse_generated_at(source: Path) -> str | None:
    engine = "openpyxl" if source.suffix.lower() == ".xlsx" else "xlrd"
    raw = pd.read_excel(
        source, sheet_name=0, header=None, engine=engine, nrows=1, dtype=str
    )
    if raw.shape[1] > 1:
        text = clean(raw.iat[0, 1])
        # El Excel no especifica zona horaria: conservar la fecha literal
        # para no etiquetar erróneamente la hora local como UTC.
        return text or None
    return None


def coordinate_status(latitude, longitude) -> str | None:
    """Devuelve el motivo de no disponer de coordenadas, o None si son válidas."""
    if latitude is None or longitude is None:
        return "missing"
    if latitude == 0 and longitude == 0:
        return "zero_zero"

    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return "out_of_range"

    if not (
        SPAIN_BOUNDS["min_latitude"] <= latitude <= SPAIN_BOUNDS["max_latitude"]
        and SPAIN_BOUNDS["min_longitude"] <= longitude <= SPAIN_BOUNDS["max_longitude"]
    ):
        return "outside_spain_bounds"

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
    if len(frame) < 8000:
        raise ValueError(f"Número de estaciones inesperado: {len(frame)}")

    stations = []
    ids = set()
    counts = {key: 0 for key in FUEL_COLUMNS}
    coordinate_issues = {
        "missing": 0,
        "zero_zero": 0,
        "out_of_range": 0,
        "outside_spain_bounds": 0,
    }
    coordinate_issue_samples = []

    for row_number, (_, source_row) in enumerate(frame.iterrows(), start=1):
        row = {key: clean(source_row.get(key, "")) for key in REQUIRED}

        # Si una coordenada está vacía o no se puede interpretar, se conserva
        # la estación sin ubicación en vez de descartar todo el Excel.
        try:
            latitude_original = number(row["Latitud"], "Latitud", allow_empty=True)
        except ValueError:
            latitude_original = None

        try:
            longitude_original = number(row["Longitud"], "Longitud", allow_empty=True)
        except ValueError:
            longitude_original = None

        fuels = {}
        for key, column in FUEL_COLUMNS.items():
            price = number(source_row.get(column, ""), column)
            if price is not None:
                if not (0.1 <= price <= 10):
                    raise ValueError(
                        f"Precio fuera de rango en fila {row_number}: {column}={price}"
                    )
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
            "latitude": latitude_original,
            "longitude": longitude_original,
            "price_timestamp": row["Toma de datos"],
            "prices_eur_litre": fuels,
            "opening_hours": clean(source_row.get("Horario", "")),
            "service_type": clean(source_row.get("Tipo servicio", "")),
        }

        # Calcular el ID con los valores originales para no cambiar los
        # identificadores de estaciones ya procesadas por el conversor anterior.
        station["id"] = station_id(station)
        if station["id"] in ids:
            raise ValueError(
                f"Identificador duplicado detectado ({station['id']}); "
                f"revisar estación de la fila {row_number}. No se genera el JSON."
            )
        ids.add(station["id"])

        issue = coordinate_status(latitude_original, longitude_original)
        if issue:
            coordinate_issues[issue] += 1
            if len(coordinate_issue_samples) < 20:
                coordinate_issue_samples.append({
                    "row": row_number,
                    "id": station["id"],
                    "name": station["name"],
                    "province": station["province"],
                    "municipality": station["municipality"],
                    "reason": issue,
                    "original_latitude": latitude_original,
                    "original_longitude": longitude_original,
                })
            station["latitude"] = None
            station["longitude"] = None

        stations.append(station)

    if len(stations) != len(frame):
        raise ValueError(
            f"Se han perdido filas: origen={len(frame)}, salida={len(stations)}"
        )
    if any(counts[key] == 0 for key in counts):
        raise ValueError(
            f"No hay precios de uno o más combustibles principales: {counts}"
        )

    document = {
        "schema_version": 1,
        "source": "Geoportal de Gasolineras - MITECO",
        "generated_at": parse_generated_at(source),
        "converted_at_utc": datetime.now(timezone.utc).isoformat(
            timespec="seconds"
        ).replace("+00:00", "Z"),
        "station_count": len(stations),
        "fuel_price_counts": counts,
        "coordinate_validation": {
            "method": "broad_spain_geographic_bounds",
            "bounds": SPAIN_BOUNDS,
            "stations_without_location": sum(coordinate_issues.values()),
            "issues_by_reason": coordinate_issues,
            "sample_issues": coordinate_issue_samples,
        },
        "stations": stations,
    }

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(
        json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )

    # Validación estructural posterior a la escritura.
    reloaded = json.loads(temporary.read_text(encoding="utf-8"))
    if reloaded["station_count"] != len(reloaded["stations"]):
        raise ValueError("El JSON generado no conserva el número de estaciones.")
    if len({item["id"] for item in reloaded["stations"]}) != len(reloaded["stations"]):
        raise ValueError("El JSON generado contiene identificadores duplicados.")

    for item in reloaded["stations"]:
        lat = item["latitude"]
        lon = item["longitude"]
        if (lat is None) != (lon is None):
            raise ValueError(
                f"Coordenadas incompletas en estación {item['id']}: "
                "latitud y longitud deben ser ambas null o ambas numéricas."
            )

    temporary.replace(destination)

    return {
        "station_count": len(stations),
        "fuel_price_counts": counts,
        "coordinate_validation": document["coordinate_validation"],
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
