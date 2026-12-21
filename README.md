# FuelRadar Data

Repositorio público de datos preparados para FuelRadar. GitHub Actions descarga, valida y publica los conjuntos de carburantes y recarga eléctrica.

## Ficheros publicados

- `data/fuel-prices.json`: JSON normalizado de estaciones de servicio y precios.
- `data/ev-charging.csv`: exportación consolidada CSV del censo público RIPREE.
- `data/metadata.json`: fecha UTC de actualización, tamaños y SHA-256 de los dos conjuntos.

## URLs consumidas por FuelRadar

- Carburantes: https://raw.githubusercontent.com/josrod25ia/fuelradar-data/main/data/fuel-prices.json
- Recarga eléctrica: https://raw.githubusercontent.com/josrod25ia/fuelradar-data/main/data/ev-charging.csv
- Metadatos: https://raw.githubusercontent.com/josrod25ia/fuelradar-data/main/data/metadata.json

## Automatización

El workflow `.github/workflows/update-data.yml`:
- Se ejecuta diariamente a las 03:20 UTC (04:20 en Madrid en invierno y 05:20 en verano).
- También se ejecuta al modificar el propio pipeline y permite ejecución manual desde GitHub Actions.
- Descarga el Excel general de carburantes, lo convierte mediante `scripts/build_fuel_json.py` y valida el resultado.
- Descarga la exportación consolidada RIPREE.
- Solo publica los ficheros cuando ambas fuentes superan sus validaciones. Si una descarga falla, no se hace commit y se mantienen los ficheros publicados anteriormente.

## Fuentes

- Carburantes: Excel general del Geoportal de Gasolineras del MITECO.
- Recarga eléctrica: exportación pública de instalaciones RIPREE del MITECO.

Los precios publicados pueden tener hasta aproximadamente 24 horas de antigüedad, según la hora de actualización del repositorio y la publicación de origen. La app conserva además una caché local independiente.
