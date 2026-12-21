#!/usr/bin/env python3
"""Descarga directa del Excel general MITECO y acepta solo archivos con datos válidos."""
from pathlib import Path
import argparse, subprocess, sys, time
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
import requests

BASE = "https://geoportalgasolineras.es/geoportal/resources/files/preciosEESS_es.xls"

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--attempts", type=int, default=4)
    ap.add_argument("--wait-seconds", type=int, default=120)
    a=ap.parse_args()
    a.output_dir.mkdir(parents=True, exist_ok=True)
    session=requests.Session()
    session.headers.update({
        "User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
        "Accept":"application/vnd.ms-excel,application/octet-stream,*/*",
        "Cache-Control":"no-cache, no-store, max-age=0",
        "Pragma":"no-cache",
        "Referer":"https://geoportalgasolineras.es/geoportal-instalaciones/DescargarFicheros",
    })
    for attempt in range(1,a.attempts+1):
        stamp=str(int(time.time()))+"-"+str(attempt)
        parts=urlsplit(BASE)
        url=urlunsplit((parts.scheme,parts.netloc,parts.path,urlencode(parse_qsl(parts.query)+[("nocache",stamp)]),parts.fragment))
        target=a.output_dir/f"preciosEESS-intento-{attempt}.xls"
        try:
            print(f"Intento {attempt}/{a.attempts}: descarga directa...",flush=True)
            response=session.get(url,timeout=(30,120))
            print(f"HTTP {response.status_code}; content-type={response.headers.get('Content-Type')}; bytes={len(response.content)}",flush=True)
            response.raise_for_status()
            target.write_bytes(response.content)
            if len(response.content)<100000:
                raise RuntimeError(f"Excel demasiado pequeño ({len(response.content)} bytes), probablemente solo cabeceras")
            # Validación real: el conversor comprueba filas, coordenadas y precios de los tres combustibles.
            preview=a.output_dir/f"fuel-prices-preview-{attempt}.json"
            check=subprocess.run(
                [sys.executable,"scripts/build_fuel_json.py","--source",str(target),"--output",str(preview)],
                text=True,capture_output=True
            )
            if check.returncode:
                raise RuntimeError(check.stderr.strip() or check.stdout.strip() or "Falló la validación del contenido")
            print(check.stdout,flush=True)
            print(f"EXCEL COMPLETO Y VALIDADO: {target}",flush=True)
            return
        except Exception as exc:
            print(f"Intento {attempt} rechazado: {exc}",flush=True)
            if attempt<a.attempts:
                time.sleep(a.wait_seconds)
    raise SystemExit("No se obtuvo un Excel general completo y válido. No se publica ni se reemplazan datos anteriores.")

if __name__=="__main__":
    main()
