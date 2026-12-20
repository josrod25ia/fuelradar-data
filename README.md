# FuelRadar Data

Repositorio público de datos para FuelRadar. Los ficheros se actualizan automáticamente una vez al día mediante GitHub Actions.

## Ficheros publicados

- `data/fuel-prices.json`: respuesta JSON del servicio REST público de precios de carburantes.
- `data/ev-charging.csv`: exportación consolidada CSV del censo público RIPREE.
- `data/metadata.json`: fecha UTC de descarga, tamaño y SHA-256 de cada fichero.

## URLs públicas para la app

- `https://raw.githubusercontent.com/josrod25ia/fuelradar-data/main/data/fuel-prices.json`
- `https://raw.githubusercontent.com/josrod25ia/fuelradar-data/main/data/ev-charging.csv`
- `https://raw.githubusercontent.com/josrod25ia/fuelradar-data/main/data/metadata.json`

## Automatización

El workflow `.github/workflows/update-data.yml` se ejecuta diariamente y también puede lanzarse manualmente desde **Actions**. Descarga y valida ambos conjuntos antes de reemplazar los ficheros publicados. Si una descarga falla o no supera la validación, el proceso termina sin publicar datos nuevos y conserva la versión anterior.

El horario programado es 03:20 UTC (04:20 en Madrid en invierno y 05:20 en verano). GitHub Actions usa UTC para esta programación.

## Fuentes

- Precios de carburantes: servicio REST público del Geoportal de Gasolineras, Ministerio para la Transición Ecológica y el Reto Demográfico.
- Recarga eléctrica: exportación pública de instalaciones RIPREE, MITECO.

Los precios de carburantes se actualizan en origen con mayor frecuencia que una vez al día. Este repositorio los copia una vez al día; por tanto, el dato publicado puede tener hasta aproximadamente 24 horas de antigüedad. La fecha de descarga figura en `data/metadata.json`.
