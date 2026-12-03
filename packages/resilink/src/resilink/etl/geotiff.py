"""Reading the single-band GeoTIFF grids that Météo-France's WCS serves (AROME, verified 2026-12-03), with NumPy only.

The server (GDAL behind the API portal) writes a classic little-endian TIFF: one band of 64-bit floats, uncompressed
strips, a geographic grid given by ModelPixelScale and ModelTiepoint with RasterPixelIsPoint (the tie point is the
centre of the first pixel), and GDAL's metadata (tag 42112) carrying the GRIB keys: the unit after GDAL's conversion
(temperature comes as [C] although DescribeCoverage says K), the reference and valid times. The model's grid is
latitude/longitude on a sphere (radius 6,371,229 m); its coordinates are used as WGS84 longitudes and latitudes, as
Météo-France's own products do. Anything else (compression, tiles, several bands, a model transformation) is refused
rather than guessed.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from xml.etree import ElementTree

import numpy as np

_TYPES = {1: ("B", 1), 2: ("s", 1), 3: ("H", 2), 4: ("I", 4), 11: ("f", 4), 12: ("d", 8), 16: ("Q", 8)}
_PIXEL_IS_POINT = 2


@dataclass(frozen=True)
class Grid:
    """A regular longitude/latitude grid: ``values[row, col]`` at (lon0 + col dlon, lat0 - row dlat), pixel centres."""

    values: np.ndarray
    lon0: float
    lat0: float
    dlon: float
    dlat: float
    metadata: dict[str, str] = field(default_factory=dict)

    def sample(self, lon: np.ndarray | float, lat: np.ndarray | float) -> np.ndarray:
        """Value of the nearest grid point; NaN for a point more than half a cell outside the grid."""
        col = np.rint((np.asarray(lon, dtype=float) - self.lon0) / self.dlon).astype(int)
        row = np.rint((self.lat0 - np.asarray(lat, dtype=float)) / self.dlat).astype(int)
        rows, cols = self.values.shape
        ok = (row >= 0) & (row < rows) & (col >= 0) & (col < cols)
        out = np.full(np.shape(col), np.nan)
        out[ok] = self.values[row[ok], col[ok]]
        return out


def _tags(data: bytes) -> tuple[str, dict[int, tuple]]:
    if data[:2] not in (b"II", b"MM"):
        raise ValueError(f"not a TIFF file (starts with {data[:16]!r})")
    bo = "<" if data[:2] == b"II" else ">"
    if struct.unpack(bo + "H", data[2:4])[0] != 42:
        raise ValueError("only classic TIFF is supported (not BigTIFF)")
    off = struct.unpack(bo + "I", data[4:8])[0]
    n = struct.unpack(bo + "H", data[off:off + 2])[0]
    tags: dict[int, tuple] = {}
    for i in range(n):
        p = off + 2 + 12 * i
        tag, typ, count = struct.unpack(bo + "HHI", data[p:p + 8])
        if typ not in _TYPES:
            continue
        fmt, size = _TYPES[typ]
        raw = data[p + 8:p + 12] if size * count <= 4 else data[(v := struct.unpack(bo + "I", data[p + 8:p + 12])[0]):
                                                                   v + size * count]
        tags[tag] = (raw[:count],) if typ == 2 else struct.unpack(bo + fmt * count, raw[:size * count])
    return bo, tags


def _gdal_metadata(raw: bytes) -> dict[str, str]:
    text = raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError:
        return {}
    return {item.get("name", ""): (item.text or "") for item in root.iter("Item") if item.get("sample", "0") == "0"}


def read_geotiff(data: bytes) -> Grid:
    """The grid of a single-band, uncompressed, stripped GeoTIFF with a geographic pixel scale and tie point."""
    bo, t = _tags(data)
    width, height = t[256][0], t[257][0]
    if t.get(259, (1,))[0] != 1:
        raise ValueError(f"compressed TIFF (compression {t[259][0]}) is not supported")
    if t.get(277, (1,))[0] != 1:
        raise ValueError("only single-band grids are supported")
    if 322 in t or 273 not in t:
        raise ValueError("only stripped TIFF is supported (not tiled)")
    bits, fmt = t[258][0], t.get(339, (1,))[0]
    dtype = {(64, 3): "f8", (32, 3): "f4"}.get((bits, fmt))
    if dtype is None:
        raise ValueError(f"unsupported sample format {fmt} with {bits} bits (floats only)")
    if 34264 in t or 33550 not in t or 33922 not in t:
        raise ValueError("the grid must be given by ModelPixelScale and ModelTiepoint")
    keys = t.get(34735, ())
    geokeys = {keys[i]: keys[i + 3] for i in range(4, 4 + 4 * keys[3], 4)} if len(keys) >= 4 else {}
    if geokeys.get(1024) != 2:
        raise ValueError(f"not a geographic grid (GTModelType {geokeys.get(1024)})")
    strips = b"".join(data[o:o + n] for o, n in zip(t[273], t[279], strict=True))
    values = np.frombuffer(strips, dtype=bo + dtype, count=width * height).reshape(height, width).astype(float)
    if 42113 in t:  # GDAL_NODATA, as text
        nodata = float(t[42113][0].split(b"\x00", 1)[0])
        values = np.where(values == nodata, np.nan, values)
    sx, sy = t[33550][0], t[33550][1]
    i, j, _, x, y, _ = t[33922][:6]
    lon0, lat0 = x - i * sx, y + j * sy
    if geokeys.get(1025) != _PIXEL_IS_POINT:  # pixel is area: the tie point is the corner of the first pixel
        lon0, lat0 = lon0 + sx / 2, lat0 - sy / 2
    meta = _gdal_metadata(t[42112][0]) if 42112 in t else {}
    return Grid(values=values, lon0=float(lon0), lat0=float(lat0), dlon=float(sx), dlat=float(sy), metadata=meta)


def write_geotiff(values: np.ndarray, lon0: float, lat0: float, step: float, metadata: dict[str, str] | None = None,
                  rows_per_strip: int = 4) -> bytes:
    """A GeoTIFF laid out as Météo-France's WCS writes it (float64 strips, pixel is point, GDAL metadata). Used by
    the tests' mock portal; kept beside the reader so both agree on one layout."""
    values = np.asarray(values, dtype="<f8")
    height, width = values.shape
    strips = [values[r:r + rows_per_strip].tobytes() for r in range(0, height, rows_per_strip)]
    meta = ("<GDALMetadata>" + "".join(f'<Item name="{k}" sample="0">{v}</Item>' for k, v in (metadata or {}).items())
            + "</GDALMetadata>\x00").encode()
    geokeys = (1, 1, 0, 3, 1024, 0, 1, 2, 1025, 0, 1, _PIXEL_IS_POINT, 2048, 0, 1, 4326)
    spec: list[tuple[int, int, tuple | bytes]] = [
        (256, 3, (width,)), (257, 3, (height,)), (258, 3, (64,)), (259, 3, (1,)), (262, 3, (1,)),
        (273, 4, (0,) * len(strips)), (277, 3, (1,)), (278, 3, (rows_per_strip,)),
        (279, 4, tuple(len(s) for s in strips)), (284, 3, (1,)), (339, 3, (3,)), (33550, 12, (step, step, 0.0)),
        (33922, 12, (0.0, 0.0, 0.0, lon0, lat0, 0.0)), (34735, 3, geokeys), (42112, 2, meta)]

    def pack(typ: int, vals: tuple | bytes) -> bytes:
        return vals if isinstance(vals, bytes) else struct.pack("<" + _TYPES[typ][0] * len(vals), *vals)

    pos = 8 + 2 + 12 * len(spec) + 4  # header, then the one IFD, then out-of-line values, then the strips
    offsets: dict[int, int] = {}
    for tag, typ, vals in spec:
        size = len(pack(typ, vals))
        if size > 4:
            offsets[tag] = pos
            pos += size + size % 2
    starts = [pos + sum(len(s) for s in strips[:k]) for k in range(len(strips))]
    spec[5] = (273, 4, tuple(starts))
    ifd, extra = bytearray(struct.pack("<H", len(spec))), bytearray()
    for tag, typ, vals in spec:
        packed = pack(typ, vals)
        count = len(vals)
        if len(packed) > 4:
            ifd += struct.pack("<HHII", tag, typ, count, offsets[tag])
            extra += packed + b"\x00" * (len(packed) % 2)
        else:
            ifd += struct.pack("<HHI", tag, typ, count) + packed.ljust(4, b"\x00")
    ifd += struct.pack("<I", 0)
    return b"II" + struct.pack("<HI", 42, 8) + bytes(ifd) + bytes(extra) + b"".join(strips)
