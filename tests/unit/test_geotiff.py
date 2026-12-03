"""The GeoTIFF reader for Météo-France's WCS grids: layout as the server writes it, nearest grid point, refusals."""

from __future__ import annotations

import struct

import numpy as np
import pytest

from resilink.etl.geotiff import read_geotiff, write_geotiff


def test_a_grid_reads_back_with_its_pixel_centres_and_grib_keys():
    v = np.arange(35, dtype=float).reshape(5, 7)
    g = read_geotiff(write_geotiff(v, 5.0, 43.5, 0.01, {"GRIB_UNIT": "[C]", "GRIB_VALID_TIME": "1796295600"},
                                   rows_per_strip=2))
    assert np.array_equal(g.values, v) and (g.lon0, g.lat0, g.dlon, g.dlat) == (5.0, 43.5, 0.01, 0.01)
    assert g.metadata == {"GRIB_UNIT": "[C]", "GRIB_VALID_TIME": "1796295600"}
    # rows go south; the nearest centre wins; beyond half a cell outside the grid there is no value
    np.testing.assert_array_equal(g.sample([5.0, 5.06, 5.031, 5.064, 4.996], [43.5, 43.46, 43.479, 43.5, 43.5]),
                                  [0.0, 34.0, 17.0, 6.0, 0.0])
    assert np.isnan(g.sample(4.98, 43.5)) and np.isnan(g.sample(5.0, 43.52))


def test_pixel_is_area_moves_the_centres_half_a_cell():
    b = bytearray(write_geotiff(np.zeros((2, 2)), 5.0, 43.5, 0.01))
    i = b.find(struct.pack("<HHHH", 1025, 0, 1, 2))  # RasterPixelIsPoint -> RasterPixelIsArea
    b[i:i + 8] = struct.pack("<HHHH", 1025, 0, 1, 1)
    g = read_geotiff(bytes(b))
    assert (round(g.lon0, 6), round(g.lat0, 6)) == (5.005, 43.495)


def test_what_is_not_a_plain_float_grid_is_refused():
    with pytest.raises(ValueError, match="not a TIFF"):
        read_geotiff(b'<?xml version="1.0"?><ows:ExceptionReport/>')
    b = bytearray(write_geotiff(np.zeros((2, 2)), 5.0, 43.5, 0.01))
    i = b.find(struct.pack("<HHI", 259, 3, 1))  # compression 1 -> 5 (LZW)
    b[i + 8:i + 10] = struct.pack("<H", 5)
    with pytest.raises(ValueError, match="compressed"):
        read_geotiff(bytes(b))
