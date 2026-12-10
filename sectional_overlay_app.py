#!/usr/bin/env python3
"""Tiny Tkinter front end for the KML sectional overlay tool."""

from __future__ import annotations

import threading
import tkinter as tk
import subprocess
import sys
import zipfile
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from sectional_overlay import render_overlay


BUILT_IN_CHARTS = {
    "Great Falls Sectional - FAA May 14 2026": "https://aeronav.faa.gov/visual/05-14-2026/sectional-files/Great_Falls.zip",
    "Billings Sectional - FAA May 14 2026": "https://aeronav.faa.gov/visual/05-14-2026/sectional-files/Billings.zip",
}


def safe_chart_dir_name(label: str) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in label).strip("_")


def user_chart_cache_root() -> Path:
    """Return a user-writable folder for downloaded FAA chart files."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Flight KML Sectional Overlay" / "charts"
    if sys.platform == "win32":
        local_app_data = Path.home() / "AppData" / "Local"
        return local_app_data / "Flight KML Sectional Overlay" / "charts"
    return Path.home() / ".flight-kml-sectional-overlay" / "charts"


def download_and_find_geotiff(label: str, url: str) -> Path:
    return download_and_find_geotiff_with_progress(label, url)


def download_and_find_geotiff_with_progress(label: str, url: str, progress_callback=None) -> Path:
    cache_dir = user_chart_cache_root() / safe_chart_dir_name(label)
    cache_dir.mkdir(parents=True, exist_ok=True)

    existing = sorted(cache_dir.glob("*.tif")) + sorted(cache_dir.glob("*.tiff"))
    if existing:
        return existing[0]

    zip_path = cache_dir / "chart.zip"
    tmp_path = cache_dir / "chart.zip.part"

    download_with_curl(url, tmp_path, progress_callback)
    tmp_path.replace(zip_path)

    with zipfile.ZipFile(zip_path) as archive:
        archive.extractall(cache_dir)

    geotiffs = sorted(cache_dir.rglob("*.tif")) + sorted(cache_dir.rglob("*.tiff"))
    if not geotiffs:
        raise FileNotFoundError(f"Downloaded {label}, but no GeoTIFF was found in the ZIP.")

    return geotiffs[0]


def download_with_curl(url: str, out_path: Path, progress_callback=None) -> None:
    """Use macOS/system curl because Python.org SSL certs are sometimes stale."""
    cmd = [
        "curl",
        "--location",
        "--fail",
        "--show-error",
        "--progress-bar",
        "--output",
        str(out_path),
        url,
    ]

    process = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )

    last_size = -1
    while process.poll() is None:
        try:
            size = out_path.stat().st_size
        except FileNotFoundError:
            size = 0
        if progress_callback and size != last_size:
            progress_callback(size, 0)
            last_size = size
        process.wait(timeout=0.5) if process.poll() is not None else None

    stderr = process.stderr.read() if process.stderr else ""
    if process.returncode != 0:
        raise RuntimeError(stderr.strip() or f"curl failed with exit code {process.returncode}")

    if progress_callback:
        progress_callback(out_path.stat().st_size, 0)


class SectionalOverlayApp(tk.Tk):
    def _install_app_icon(self):
        # Window and taskbar icon; the packaged app's file icon is set at build time.
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        try:
            self._app_icon = tk.PhotoImage(file=str(base / "assets" / "icons" / "app_icon.png"))
            self.iconphoto(True, self._app_icon)
        except Exception:
            pass  # an icon is nice to have; never stop the app over it

    def __init__(self) -> None:
        super().__init__()
        self.title("Flight KML Sectional Overlay")
        self._install_app_icon()
        self.geometry("780x430")

        self.chart_var = tk.StringVar()
        self.built_in_chart_var = tk.StringVar(value=next(iter(BUILT_IN_CHARTS)))
        self.kml_var = tk.StringVar()
        self.out_var = tk.StringVar()
        self.title_var = tk.StringVar()
        self.min_width_var = tk.StringVar(value="120")
        self.landing_radius_var = tk.StringVar(value="10")
        self.status_var = tk.StringVar(value="Choose a built-in Montana sectional or browse for a GeoTIFF.")

        self._build_ui()

    def _build_ui(self) -> None:
        root = ttk.Frame(self, padding=16)
        root.pack(fill="both", expand=True)

        ttk.Label(root, text="Built-In Sectional").grid(row=0, column=0, sticky="w", pady=6)
        ttk.Combobox(
            root,
            textvariable=self.built_in_chart_var,
            values=list(BUILT_IN_CHARTS),
            state="readonly",
        ).grid(row=0, column=1, sticky="ew", padx=(12, 8), pady=6)
        ttk.Button(root, text="Use", command=self._use_built_in_chart).grid(row=0, column=2, sticky="e", pady=6)

        self._file_row(root, 1, "Sectional GeoTIFF", self.chart_var, self._choose_chart)
        self._file_row(root, 2, "Prediction KML", self.kml_var, self._choose_kml)
        self._file_row(root, 3, "Output PNG/PDF", self.out_var, self._choose_output)

        ttk.Label(root, text="Map Title").grid(row=4, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(root, textvariable=self.title_var).grid(row=4, column=1, columnspan=2, sticky="ew", pady=(8, 0))

        options = ttk.Frame(root)
        options.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(12, 0))
        ttk.Label(options, text="Minimum View NM").pack(side="left")
        ttk.Entry(options, textvariable=self.min_width_var, width=8).pack(side="left", padx=(8, 18))
        ttk.Label(options, text="Landing Circle NM").pack(side="left")
        ttk.Entry(options, textvariable=self.landing_radius_var, width=8).pack(side="left", padx=(8, 0))

        ttk.Button(root, text="Render Overlay", command=self._render).grid(row=6, column=2, sticky="e", pady=(18, 0))
        ttk.Label(root, textvariable=self.status_var).grid(row=7, column=0, columnspan=3, sticky="w", pady=(18, 0))

        root.columnconfigure(1, weight=1)

    def _file_row(self, parent: ttk.Frame, row: int, label: str, var: tk.StringVar, command) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=6)
        ttk.Entry(parent, textvariable=var).grid(row=row, column=1, sticky="ew", padx=(12, 8), pady=6)
        ttk.Button(parent, text="Browse", command=command).grid(row=row, column=2, sticky="e", pady=6)

    def _choose_chart(self) -> None:
        path = filedialog.askopenfilename(
            title="Choose FAA sectional GeoTIFF",
            filetypes=[("GeoTIFF", "*.tif *.tiff"), ("All files", "*.*")],
        )
        if path:
            self.chart_var.set(path)

    def _choose_kml(self) -> None:
        path = filedialog.askopenfilename(
            title="Choose prediction KML",
            filetypes=[("KML files", "*.kml"), ("All files", "*.*")],
        )
        if path:
            self.kml_var.set(path)
            if not self.out_var.get():
                self.out_var.set(str(Path(path).with_suffix(".overlay.png")))

    def _choose_output(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Save overlay as",
            defaultextension=".png",
            filetypes=[("PNG image", "*.png"), ("PDF document", "*.pdf")],
        )
        if path:
            self.out_var.set(path)

    def _use_built_in_chart(self) -> None:
        label = self.built_in_chart_var.get()
        url = BUILT_IN_CHARTS[label]
        self.status_var.set(f"Downloading/checking {label}...")
        threading.Thread(target=self._download_chart_worker, args=(label, url), daemon=True).start()

    def _download_chart_worker(self, label: str, url: str) -> None:
        try:
            def progress(downloaded: int, total: int) -> None:
                if total:
                    message = f"Downloading {label}: {downloaded / 1_000_000:.1f} / {total / 1_000_000:.1f} MB"
                else:
                    message = f"Downloading {label}: {downloaded / 1_000_000:.1f} MB"
                self.after(0, lambda msg=message: self.status_var.set(msg))

            tif_path = download_and_find_geotiff_with_progress(label, url, progress)
        except Exception as exc:
            error_message = str(exc)
            self.after(0, lambda: self._download_failed(error_message))
            return
        self.after(0, lambda: self._download_done(label, tif_path))

    def _download_failed(self, error_message: str) -> None:
        self.status_var.set("Chart download failed.")
        messagebox.showerror("Chart download failed", error_message)

    def _download_done(self, label: str, tif_path: Path) -> None:
        self.chart_var.set(str(tif_path))
        self.status_var.set(f"Using {label}: {tif_path}")

    def _render(self) -> None:
        chart_text = self.chart_var.get().strip()
        kml_text = self.kml_var.get().strip()
        out_text = self.out_var.get().strip()

        if not chart_text:
            self._use_built_in_chart()
            messagebox.showinfo(
                "Downloading chart",
                "I started downloading the selected built-in sectional. After the GeoTIFF path fills in, click Render Overlay again.",
            )
            return

        chart = Path(chart_text)
        kml = Path(kml_text)
        out = Path(out_text)

        if not chart.is_file():
            messagebox.showerror("Missing chart", "Choose a valid FAA sectional GeoTIFF file, or click Use for a built-in sectional.")
            return
        if not kml_text or not kml.is_file():
            messagebox.showerror("Missing KML", "Choose a valid prediction KML file.")
            return
        if not out_text:
            messagebox.showerror("Missing output", "Choose an output PNG or PDF path.")
            return
        try:
            minimum_width_nm = float(self.min_width_var.get())
            landing_radius_nm = float(self.landing_radius_var.get())
        except ValueError:
            messagebox.showerror("Bad map options", "Minimum View NM and Landing Circle NM must be numbers.")
            return

        self.status_var.set("Rendering...")
        thread = threading.Thread(target=self._render_worker, args=(chart, kml, out, minimum_width_nm, landing_radius_nm), daemon=True)
        thread.start()

    def _render_worker(self, chart: Path, kml: Path, out: Path, minimum_width_nm: float, landing_radius_nm: float) -> None:
        try:
            render_overlay(
                chart,
                kml,
                out,
                title=self.title_var.get().strip() or None,
                minimum_width_nm=minimum_width_nm,
                landing_radius_nm=landing_radius_nm,
            )
        except Exception as exc:
            error_message = str(exc)
            self.after(0, lambda: self._render_failed(error_message))
            return
        self.after(0, lambda: self._render_done(out))

    def _render_failed(self, error_message: str) -> None:
        self.status_var.set("Render failed.")
        messagebox.showerror("Render failed", error_message)

    def _render_done(self, out: Path) -> None:
        self.status_var.set(f"Wrote {out}")
        messagebox.showinfo("Render complete", f"Wrote:\n{out}")


if __name__ == "__main__":
    app = SectionalOverlayApp()
    app.mainloop()
