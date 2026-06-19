#!/usr/bin/env python3
"""
Render a KML flight prediction over an FAA VFR sectional GeoTIFF.

This module intentionally keeps the input side simple:
- FAA chart: GeoTIFF with real georeferencing.
- Prediction: KML with one or more LineString coordinate lists.

The output is a static PNG/PDF suitable for printing or attaching to a packet.
"""

from __future__ import annotations

import argparse
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import rasterio
from pyproj import Geod, Transformer
from rasterio.plot import reshape_as_image
from rasterio.windows import Window, bounds as window_bounds


@dataclass(frozen=True)
class Track:
    name: str
    lon_lat_alt: list[tuple[float, float, float | None]]


NM_TO_M = 1852.0
GEOD = Geod(ellps="WGS84")


def _strip_namespace(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _node_text(node: ET.Element | None) -> str:
    return "" if node is None or node.text is None else node.text.strip()


def parse_kml_tracks(kml_path: Path) -> list[Track]:
    """Extract every LineString track from a KML file."""
    root = ET.parse(kml_path).getroot()
    tracks: list[Track] = []

    placemark_index = 0
    for placemark in root.iter():
      if _strip_namespace(placemark.tag) != "Placemark":
          continue

      placemark_index += 1
      name = f"Track {placemark_index}"
      for child in placemark:
          if _strip_namespace(child.tag) == "name":
              text = _node_text(child)
              if text:
                  name = text
              break

      for node in placemark.iter():
          if _strip_namespace(node.tag) != "coordinates":
              continue

          coords = []
          for raw_tuple in _node_text(node).replace("\n", " ").split():
              parts = raw_tuple.split(",")
              if len(parts) < 2:
                  continue
              lon = float(parts[0])
              lat = float(parts[1])
              alt = float(parts[2]) if len(parts) >= 3 and parts[2] else None
              coords.append((lon, lat, alt))

          if len(coords) >= 2:
              tracks.append(Track(name=name, lon_lat_alt=coords))

    if not tracks:
        raise ValueError(f"No KML LineString coordinates found in {kml_path}")

    return tracks


def lonlat_to_chart_xy(dataset: rasterio.io.DatasetReader, tracks: list[Track]) -> list[np.ndarray]:
    """Project KML lon/lat coordinates into the chart CRS."""
    if dataset.crs is None:
        raise ValueError("Chart has no CRS/georeferencing. Use an FAA GeoTIFF, not a plain image/PDF.")

    transformer = Transformer.from_crs("EPSG:4326", dataset.crs, always_xy=True)
    projected_tracks: list[np.ndarray] = []

    for track in tracks:
        lon = [pt[0] for pt in track.lon_lat_alt]
        lat = [pt[1] for pt in track.lon_lat_alt]
        x, y = transformer.transform(lon, lat)
        projected_tracks.append(np.column_stack([x, y]))

    return projected_tracks


def projection_units_per_meter(dataset: rasterio.io.DatasetReader) -> float:
    """Return projected CRS units per meter. FAA sectionals are normally meters."""
    if dataset.crs is None:
        return 1.0

    try:
        # Rasterio exposes this as (unit_name, units_to_meters), for example
        # ("metre", 1.0) or ("US survey foot", 0.3048006096).
        unit_to_meter = dataset.crs.linear_units_factor[1]
    except Exception:
        unit_to_meter = 1.0

    return 1.0 / unit_to_meter


def landing_circle_xy(dataset: rasterio.io.DatasetReader, track: Track, radius_nm: float) -> np.ndarray:
    """Create a geodesic circle around the final KML point and project it to chart XY."""
    landing_lon, landing_lat, _ = track.lon_lat_alt[-1]
    bearings = np.linspace(0.0, 360.0, 181)
    lons, lats, _ = GEOD.fwd(
        np.full_like(bearings, landing_lon, dtype=float),
        np.full_like(bearings, landing_lat, dtype=float),
        bearings,
        np.full_like(bearings, radius_nm * NM_TO_M, dtype=float),
    )
    transformer = Transformer.from_crs("EPSG:4326", dataset.crs, always_xy=True)
    x, y = transformer.transform(lons, lats)
    return np.column_stack([x, y])


def padded_bounds(projected_tracks: list[np.ndarray], pad_fraction: float) -> tuple[float, float, float, float]:
    return padded_bounds_for_points(projected_tracks, pad_fraction)


def padded_bounds_for_points(point_groups: list[np.ndarray], pad_fraction: float) -> tuple[float, float, float, float]:
    all_points = np.vstack(point_groups)
    min_x = float(np.min(all_points[:, 0]))
    max_x = float(np.max(all_points[:, 0]))
    min_y = float(np.min(all_points[:, 1]))
    max_y = float(np.max(all_points[:, 1]))

    width = max(max_x - min_x, 1.0)
    height = max(max_y - min_y, 1.0)
    pad = max(width, height) * pad_fraction

    return min_x - pad, min_y - pad, max_x + pad, max_y + pad


def enforce_minimum_size(bounds: tuple[float, float, float, float], minimum_width_nm: float, units_per_meter: float) -> tuple[float, float, float, float]:
    """Back the chart view out enough to include nearby aviation references such as VORs."""
    min_x, min_y, max_x, max_y = bounds
    min_size = minimum_width_nm * NM_TO_M * units_per_meter
    width = max_x - min_x
    height = max_y - min_y

    if width < min_size:
        extra = (min_size - width) / 2.0
        min_x -= extra
        max_x += extra

    if height < min_size:
        extra = (min_size - height) / 2.0
        min_y -= extra
        max_y += extra

    return min_x, min_y, max_x, max_y


def bounds_to_window(dataset: rasterio.io.DatasetReader, bounds: tuple[float, float, float, float]) -> Window:
    min_x, min_y, max_x, max_y = bounds
    row_top, col_left = dataset.index(min_x, max_y)
    row_bottom, col_right = dataset.index(max_x, min_y)

    row_min = max(min(row_top, row_bottom), 0)
    row_max = min(max(row_top, row_bottom), dataset.height - 1)
    col_min = max(min(col_left, col_right), 0)
    col_max = min(max(col_left, col_right), dataset.width - 1)

    if row_max <= row_min or col_max <= col_min:
        raise ValueError("KML path does not overlap the selected chart.")

    return Window.from_slices((row_min, row_max + 1), (col_min, col_max + 1))


def read_window_rgb(dataset: rasterio.io.DatasetReader, window: Window, max_pixels: int) -> tuple[np.ndarray, tuple[float, float, float, float]]:
    """Read a chart window and downsample if needed for responsive plotting."""
    scale = math.sqrt((window.width * window.height) / max_pixels)
    out_height = int(window.height / scale) if scale > 1 else int(window.height)
    out_width = int(window.width / scale) if scale > 1 else int(window.width)
    out_height = max(out_height, 1)
    out_width = max(out_width, 1)

    if dataset.count == 1:
        band = dataset.read(1, window=window, out_shape=(out_height, out_width))
        try:
            color_map = dataset.colormap(1)
        except ValueError:
            color_map = None

        if color_map:
            palette = np.zeros((256, 3), dtype=np.uint8)
            for index, rgba in color_map.items():
                if 0 <= index < len(palette):
                    palette[index] = rgba[:3]
            image = palette[band]
        else:
            image = np.repeat(band[:, :, np.newaxis], 3, axis=2)
    else:
        data = dataset.read(indexes=[1, 2, 3], window=window, out_shape=(3, out_height, out_width))
        image = reshape_as_image(data)

    left, bottom, right, top = window_bounds(window, dataset.transform)
    extent = (left, right, bottom, top)

    return image, extent


def render_overlay(
    chart_path: Path,
    kml_path: Path,
    out_path: Path,
    title: str | None = None,
    crop_to_track: bool = True,
    pad_fraction: float = 0.50,
    minimum_width_nm: float = 120.0,
    landing_radius_nm: float = 10.0,
    max_pixels: int = 18_000_000,
) -> None:
    tracks = parse_kml_tracks(kml_path)

    with rasterio.open(chart_path) as dataset:
        projected_tracks = lonlat_to_chart_xy(dataset, tracks)
        landing_circle = landing_circle_xy(dataset, tracks[-1], landing_radius_nm)

        if crop_to_track:
            bounds = padded_bounds_for_points(projected_tracks + [landing_circle], pad_fraction)
            bounds = enforce_minimum_size(bounds, minimum_width_nm, projection_units_per_meter(dataset))
            window = bounds_to_window(dataset, bounds)
        else:
            window = Window(0, 0, dataset.width, dataset.height)

        image, extent = read_window_rgb(dataset, window, max_pixels=max_pixels)

        fig, ax = plt.subplots(figsize=(11, 8.5), dpi=200)
        ax.imshow(image, extent=extent)

        for track, xy in zip(tracks, projected_tracks):
            altitude_values = [pt[2] for pt in track.lon_lat_alt]
            if all(alt is not None for alt in altitude_values):
                peak_index = int(np.argmax(np.array(altitude_values, dtype=float)))
                if peak_index >= 1:
                    ax.plot(xy[: peak_index + 1, 0], xy[: peak_index + 1, 1], color="black", linewidth=2.8, label="Ascent")
                if peak_index < len(xy) - 1:
                    ax.plot(xy[peak_index:, 0], xy[peak_index:, 1], color="#d40000", linewidth=2.8, label="Descent")
            else:
                ax.plot(xy[:, 0], xy[:, 1], color="black", linewidth=2.8, label=track.name)
            ax.scatter(xy[0, 0], xy[0, 1], s=40, color="#00a651", edgecolor="white", linewidth=0.7, zorder=5)
            ax.scatter(xy[-1, 0], xy[-1, 1], s=40, color="#1f5fff", edgecolor="white", linewidth=0.7, zorder=5)

        ax.plot(
            landing_circle[:, 0],
            landing_circle[:, 1],
            color="#005bbb",
            linestyle="--",
            linewidth=2.0,
            label=f"{landing_radius_nm:g} NM landing area",
        )

        ax.set_title(title or f"{kml_path.stem} over {chart_path.stem}")
        ax.set_xlabel("Chart X")
        ax.set_ylabel("Chart Y")
        ax.legend(loc="upper right")
        ax.grid(color="white", alpha=0.35, linewidth=0.5)
        ax.set_aspect("equal", adjustable="box")
        fig.tight_layout()

        out_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(out_path)
        plt.close(fig)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Overlay a KML prediction path onto an FAA sectional GeoTIFF.")
    parser.add_argument("--chart", required=True, type=Path, help="FAA VFR sectional GeoTIFF path")
    parser.add_argument("--kml", required=True, type=Path, help="Prediction KML path")
    parser.add_argument("--out", required=True, type=Path, help="Output PNG or PDF path")
    parser.add_argument("--title", default=None, help="Optional map title")
    parser.add_argument("--full-chart", action="store_true", help="Render the whole chart instead of cropping to the KML")
    parser.add_argument("--pad", type=float, default=0.50, help="Crop padding as a fraction of track size")
    parser.add_argument("--min-width-nm", type=float, default=120.0, help="Minimum cropped map width/height in nautical miles")
    parser.add_argument("--landing-radius-nm", type=float, default=10.0, help="Landing area circle radius in nautical miles")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    render_overlay(
        chart_path=args.chart,
        kml_path=args.kml,
        out_path=args.out,
        title=args.title,
        crop_to_track=not args.full_chart,
        pad_fraction=args.pad,
        minimum_width_nm=args.min_width_nm,
        landing_radius_nm=args.landing_radius_nm,
    )
    print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
