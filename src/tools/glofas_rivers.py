"""The GloFAS river network round Cambodia, shared by the hydro tools.

    from glofas_rivers import RiverNetwork, Discharge
    network = RiverNetwork()
    cell = network.snap(13.55, 106.25)          # a plant, put on the river
    path, ending = network.trace(cell)          # where its water goes
    catchment = network.catchment(cell)         # every cell that drains to it
    flow = Discharge().daily(2013, network.position(cell))     # m3/s, one value a day

Everything is read from fixed_data/raw/glofas/ (written by extract_fixed_data.py and
download_glofas_cambodia.py), so the tools need nothing outside this repository.

Rivers: GloFAS v4 gives every 0.05 degree cell its drain direction (where its water goes next) and
its upstream area. Every cell is given a river: at each confluence the branch with the larger
upstream area keeps its river, and the smaller branch's river ends there.
"""

from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

ROOT = Path(__file__).resolve().parents[2]
GLOFAS = ROOT / "fixed_data" / "raw" / "glofas"
LDD = GLOFAS / "ldd_glofas_v4_0_mekong_box.nc"
UPAREA = GLOFAS / "uparea_glofas_v4_0_mekong_box.nc"
DISCHARGE = GLOFAS / "discharge"

MEKONG_KM2 = 400_000          # a cell with more upstream area than this is the Mekong main stem
SNAP_CELLS = 1                # a plant is put on the largest river within this many cells (~5 km)
CELL_DEGREES = 0.05

# PCRaster drain directions, as on a number keypad: 8 is north, 6 is east, 5 is a pit (an outlet)
DIRECTIONS = {
    1: (-1, -1), 2: (-1, 0), 3: (-1, 1),
    4: (0, -1), 6: (0, 1),
    7: (1, -1), 8: (1, 0), 9: (1, 1),
}


class RiverNetwork:
    """GloFAS drain directions and upstream areas, with a river number for every cell.

    Rows run from south to north (row 0 is the southern edge), columns from west to east.
    """

    def __init__(self):
        with xr.open_dataset(LDD) as data:
            ldd = data["ldd"].sortby("lat").load()
        with xr.open_dataset(UPAREA) as data:
            area = data["uparea"].sortby("latitude").load()

        self.lats = ldd["lat"].values
        self.lons = ldd["lon"].values
        self.ldd = np.nan_to_num(ldd.values, nan=0).astype(int)
        self.area_km2 = np.nan_to_num(area.values, nan=0) / 1e6
        if self.ldd.shape != self.area_km2.shape:
            raise RuntimeError("the drain-direction and upstream-area grids do not match")
        self.upstream = self._upstream_lists()
        self.river = self._assign_rivers()

    # ---- positions ----------------------------------------------------------------------------
    def cell_of(self, lat, lon):
        row = int(np.abs(self.lats - lat).argmin())
        column = int(np.abs(self.lons - lon).argmin())
        return row, column

    def position(self, cell):
        """(latitude, longitude) of a cell's centre."""
        return float(self.lats[cell[0]]), float(self.lons[cell[1]])

    def inside(self, cell):
        return 0 <= cell[0] < self.ldd.shape[0] and 0 <= cell[1] < self.ldd.shape[1]

    # ---- the network --------------------------------------------------------------------------
    def downstream(self, cell):
        """The next cell the water goes to, or None at an outlet or the edge of the area."""
        step = DIRECTIONS.get(self.ldd[cell])
        if step is None:
            return None
        below = (cell[0] + step[0], cell[1] + step[1])
        return below if self.inside(below) else None

    def _upstream_lists(self):
        upstream = {}
        rows, columns = self.ldd.shape
        for row in range(rows):
            for column in range(columns):
                below = self.downstream((row, column))
                if below is not None:
                    upstream.setdefault(below, []).append((row, column))
        return upstream

    def _assign_rivers(self):
        """The larger branch at a confluence keeps its river number.

        Cells are visited from the smallest upstream area to the largest, so every cell's upstream
        cells already have their river when the cell itself is reached.
        """
        rows, columns = self.ldd.shape
        river = np.full((rows, columns), -1, dtype=int)
        next_number = 0
        for flat in np.argsort(self.area_km2, axis=None):
            cell = (int(flat // columns), int(flat % columns))
            inflows = self.upstream.get(cell, [])
            if inflows:
                largest = max(inflows, key=lambda up: self.area_km2[up])
                river[cell] = river[largest]
            else:
                river[cell] = next_number
                next_number += 1
        return river

    def snap(self, lat, lon):
        """The largest river cell within SNAP_CELLS of a point.

        Plant coordinates are often a few km off the main channel, so the largest nearby river is
        the safer guess for dams on big rivers. It can move a small dam beside a big river onto the
        big river; the upstream area it gets shows when that has happened.
        """
        row, column = self.cell_of(lat, lon)
        best = (row, column)
        for d_row in range(-SNAP_CELLS, SNAP_CELLS + 1):
            for d_column in range(-SNAP_CELLS, SNAP_CELLS + 1):
                cell = (row + d_row, column + d_column)
                if self.inside(cell) and self.area_km2[cell] > self.area_km2[best]:
                    best = cell
        return best

    def trace(self, start):
        """Follow the water down from a cell, to the Mekong main stem or an outlet.

        Returns the cells passed (start included, the main-stem cell not), and (ending, end cell)
        with ending one of "mekong", "outlet" (the sea or a pit) or "edge".
        """
        path = []
        cell = start
        while cell is not None and len(path) < 5000:
            if self.area_km2[cell] >= MEKONG_KM2:
                return path, ("mekong", cell)
            path.append(cell)
            below = self.downstream(cell)
            if below is None:
                return path, ("outlet", cell)
            cell = below
        return path, ("edge", path[-1] if path else start)

    def catchment(self, cell):
        """Every cell whose water passes through this cell (the cell included)."""
        cells = [cell]
        index = 0
        while index < len(cells):
            cells.extend(self.upstream.get(cells[index], []))
            index += 1
        return cells

    def catchment_outline(self, cells):
        """The catchment as one shapely polygon: the union of its cells' squares."""
        from shapely.geometry import box
        from shapely.ops import unary_union
        # each square a hair larger than its cell, so neighbours overlap and merge into one shape
        half = CELL_DEGREES / 2 * 1.001
        squares = []
        for cell in cells:
            lat, lon = self.position(cell)
            squares.append(box(lon - half, lat - half, lon + half, lat + half))
        return unary_union(squares).simplify(0.01)

    def segments(self, cells):
        """Lines from each cell to the next one down: [[[lat, lon], [lat, lon]], ...]."""
        lines = []
        for cell in cells:
            below = self.downstream(cell)
            if below is not None:
                lines.append([list(self.position(cell)), list(self.position(below))])
        return lines

    def cells_over(self, minimum_km2):
        return [(int(row), int(column)) for row, column in np.argwhere(self.area_km2 >= minimum_km2)]


class Discharge:
    """GloFAS v4 daily discharge, one file a year (download_glofas_cambodia.py)."""

    def __init__(self):
        self.cache = {}

    def years(self):
        found = []
        for path in DISCHARGE.glob("glofas_dis24_*.nc"):
            found.append(int(path.stem.rsplit("_", 1)[1]))
        return sorted(found)

    def year_data(self, year):
        if year not in self.cache:
            with xr.open_dataset(DISCHARGE / f"glofas_dis24_{year}.nc") as data:
                variable = list(data.data_vars)[0]
                values = data[variable].load()
            time_name = [name for name in values.dims if "time" in name][0]
            # GloFAS stamps each day's mean at the end of the day: 2 January 00:00 is 1 January
            values = values.assign_coords({time_name: pd.to_datetime(values[time_name].values)
                                           - pd.Timedelta(days=1)})
            self.cache[year] = values.rename({time_name: "day"}).sortby("latitude")
        return self.cache[year]

    def daily(self, year, position):
        """Daily discharge at a cell centre, m3/s, as a series indexed by day."""
        values = self.year_data(year)
        lat, lon = position
        point = values.sel(latitude=lat, longitude=lon, method="nearest")
        series = point.to_series()
        series.index = pd.to_datetime(series.index)
        return series[series.index.year == year]
