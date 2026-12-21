#!/usr/bin/env python3
from pathlib import Path
import argparse, time
from playwright.sync_api import sync_playwright

URL = "https://view.officeapps.live.com/op/view.aspx?src=https%3A%2F%2Fgeoportalgasolineras.es%2Fgeoportal%2Fresources%2Ffiles%2FpreciosEESS_es.xls&wdOrigin=BROWSELINK"

def valid_excel(path):
    if not path.exists() or path.stat().st_size < 100000:
        return False
    with path.open("rb") as f:
        sig = f.read(8)
    return sig.startswith(b"PK\\x03\\x04") or sig.startswith(bytes.fromhex("D0CF11E0A1B11AE1"))

def once(outdir, n):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(accept_downloads=True, locale="es-ES")
        page = context.new_page()
        page.set_default_timeout(45000)
        print("Abriendo Excel Online...", flush=True)
        page.goto(URL, wait_until="domcontentloaded", timeout=120000)
        page.wait_for_timeout(25000)
        btn = page.get_by_role("button", name="Descargar archivo")
        if btn.count() == 0:
            btn = page.get_by_text("Descargar archivo", exact=True)
        if btn.count() == 0:
            page.screenshot(path=str(outdir / ("visor-error-" + str(n) + ".png")), full_page=True)
            raise RuntimeError("No aparece Descargar archivo en Excel Online")
        with page.expect_download(timeout=120000) as info:
            btn.first.click()
        dl = info.value
        target = outdir / ("intento-" + str(n) + "-" + (dl.suggested_filename or "preciosEESS_es.xlsx"))
        dl.save_as(target)
        browser.close()
        print("Descargado: " + str(target) + " bytes=" + str(target.stat().st_size), flush=True)
        return target

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--attempts", type=int, default=4)
    ap.add_argument("--wait-seconds", type=int, default=90)
    a = ap.parse_args()
    a.output_dir.mkdir(parents=True, exist_ok=True)
    for n in range(1, a.attempts + 1):
        try:
            f = once(a.output_dir, n)
            if not valid_excel(f):
                raise RuntimeError("Archivo pequeño o firma Excel no válida")
            print("Excel completo aceptado", flush=True)
            return
        except Exception as e:
            print("Intento " + str(n) + " fallido: " + repr(e), flush=True)
            if n < a.attempts:
                time.sleep(a.wait_seconds)
    raise SystemExit("No se obtuvo un Excel válido tras los reintentos")

if __name__ == "__main__":
    main()
