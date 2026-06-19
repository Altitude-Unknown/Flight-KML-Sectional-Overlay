# Flight KML Sectional Overlay

Small desktop/command-line helper for making FAA submission maps:

1. Load a balloon prediction KML file.
2. Load an FAA VFR sectional GeoTIFF.
3. Render the KML track on top of the sectional.
4. Export a PNG and/or PDF.

The intended chart source is the FAA VFR Raster Charts page:

https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/vfr/

Use the **GEO-TIFF** download for the sectional that covers your flight area.

## Install

```bash
cd "Flight-KML-Sectional-Overlay"
python3 -m pip install -r requirements.txt
```

## Run The GUI

```bash
python3 sectional_overlay_app.py
```

## Command-Line Export

```bash
python3 sectional_overlay.py \
  --chart "/path/to/sectional.tif" \
  --kml "/path/to/prediction.kml" \
  --out prediction_overlay.png
```

PDF export works by choosing a `.pdf` output path:

```bash
python3 sectional_overlay.py \
  --chart "/path/to/sectional.tif" \
  --kml "/path/to/prediction.kml" \
  --out prediction_overlay.pdf
```

## Notes

- The chart must be a georeferenced raster file, preferably FAA GeoTIFF.
- The KML should contain `LineString` coordinates. Multiple lines are supported.
- The exported map crops to the KML path with padding by default.
- This is a planning/submission helper, not an aviation-certified navigation tool.
