"""Minimal ESRI Shapefile writer (stdlib only), written from the ESRI Shapefile Technical Description (July 1998)
and the dBASE III file layout. Point layers only: every HARMONY export layer is points (no polygon layer exists).

Input is a GeoJSON FeatureCollection dict from export.py, so the Shapefile carries the same features and properties
as the GeoJSON. Output is one .zip with <stem>.shp/.shx/.dbf/.prj/.cpg and fields.txt (field name mapping).

DBF conventions: UTF-8 text (.cpg = UTF-8), field names <= 10 ASCII chars (map below, then truncate + _N on clash),
null = blank field (GDAL/QGIS read blank numeric as NULL, never 0), text over 254 bytes is cut at a char boundary.
"""
import io
import math
import struct
import zipfile
from datetime import date

PRJ = ('GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",SPHEROID["WGS_1984",6378137.0,298.257223563]],'
       'PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]]')
# readable short names for the long property names in export.py / unrecovered.py; the rest is generic
SHORT = {"description_ru": "descr_ru", "landcover_before": "lc_before", "landcover_now": "lc_now",
         "ndvi_deficit_last": "ndvi_def_l"}
POINT = 1


def field_names(keys):
    """Deterministic {property: dbf name}: SHORT map, else first 10 chars; clashes get _1, _2 ... (case-blind)."""
    out, used = {}, set()
    for k in keys:
        n = SHORT.get(k, k)[:10]
        i = 0
        while n.upper() in used:
            i += 1
            n = SHORT.get(k, k)[:10 - len(str(i)) - 1] + f"_{i}"
        used.add(n.upper())
        out[k] = n
    return out


def _cut(s, nbytes=254):
    return s.encode("utf-8")[:nbytes].decode("utf-8", "ignore").encode("utf-8")


def _num_text(v, dec):
    return (f"{v:.{dec}f}" if dec else str(int(v))).encode("ascii")


def _fields(features, keys):
    """[(key, type, width, decimals)]: L for bool, N for int (0 dec) / float (8 dec), else C with str()."""
    spec = []
    for k in keys:
        vals = [_clean(f["properties"].get(k)) for f in features]
        vals = [v for v in vals if v is not None]
        if vals and all(isinstance(v, bool) for v in vals):
            spec.append((k, "L", 1, 0))
        elif vals and all(isinstance(v, int) and not isinstance(v, bool) for v in vals):
            spec.append((k, "N", max(len(_num_text(v, 0)) for v in vals), 0))
        elif vals and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
            spec.append((k, "N", max(len(_num_text(v, 8)) for v in vals), 8))
        else:
            spec.append((k, "C", max([len(_cut(str(v))) for v in vals] + [1]), 0))
    return spec


def _clean(v):
    return None if isinstance(v, float) and not math.isfinite(v) else v   # NaN / inf -> NULL, not "nan"


def _value(v, typ, width, dec):
    v = _clean(v)
    if v is None:
        return b"?" if typ == "L" else b" " * width
    if typ == "L":
        return b"T" if v else b"F"
    if typ == "N":
        return _num_text(v, dec).rjust(width)
    return _cut(str(v)).ljust(width)


def dbf_bytes(features, keys, names):
    spec = _fields(features, keys)
    today = date.today()
    rec_len = 1 + sum(w for _, _, w, _ in spec)
    out = [struct.pack("<BBBBIHH20x", 3, today.year - 1900, today.month, today.day, len(features),
                       32 + 32 * len(spec) + 1, rec_len)]
    for k, typ, w, dec in spec:
        out.append(struct.pack("<11sc4xBB14x", names[k].encode("ascii"), typ.encode("ascii"), w, dec))
    out.append(b"\r")
    for f in features:
        out.append(b" " + b"".join(_value(f["properties"].get(k), t, w, d) for k, t, w, d in spec))
    out.append(b"\x1a")
    return b"".join(out)


def _header(length_bytes, bbox):
    # big-endian: file code 9994, 5 unused, length in 16-bit words; little-endian: version, shape type, bbox, Z, M
    return struct.pack(">7i", 9994, 0, 0, 0, 0, 0, length_bytes // 2) + struct.pack("<2i8d", 1000, POINT, *bbox,
                                                                                    0, 0, 0, 0)


def shp_shx_bytes(features):
    xy = [f["geometry"]["coordinates"][:2] for f in features]
    if any(f["geometry"]["type"] != "Point" for f in features):
        raise ValueError("only Point features are written")
    if not all(math.isfinite(c) for p in xy for c in p):
        raise ValueError("non-finite coordinate")
    bbox = (min(x for x, _ in xy), min(y for _, y in xy), max(x for x, _ in xy), max(y for _, y in xy)) if xy \
        else (0.0, 0.0, 0.0, 0.0)
    recs, idx, offset = [], [], 100
    for i, (x, y) in enumerate(xy, 1):
        recs.append(struct.pack(">2i", i, 10) + struct.pack("<i2d", POINT, x, y))   # content 20 bytes = 10 words
        idx.append(struct.pack(">2i", offset // 2, 10))
        offset += 28
    shp = _header(100 + 28 * len(xy), bbox) + b"".join(recs)
    shx = _header(100 + 8 * len(xy), bbox) + b"".join(idx)
    return shp, shx


def fields_txt(names, stem):
    lines = [f"{stem}: поля DBF (не длиннее 10 символов) и свойства GeoJSON", ""]
    lines += [f"{n:<10} = {k}" for k, n in names.items()]
    lines += ["", "Пустое поле = нет значения (NULL), не 0. Текст UTF-8 (.cpg). Координаты WGS84 (.prj).",
              "Текст длиннее 254 байт (~127 русских букв) в DBF обрезан; полный текст — в GeoJSON."]
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def zip_bytes(fc, stem):
    """One .zip with the Shapefile set for a GeoJSON FeatureCollection dict of Point features."""
    feats = fc["features"]
    keys = list(dict.fromkeys(k for f in feats for k in f["properties"])) or ["id"]   # DBF needs >= 1 field
    names = field_names(keys)
    shp, shx = shp_shx_bytes(feats)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for ext, data in (("shp", shp), ("shx", shx), ("dbf", dbf_bytes(feats, keys, names)),
                          ("prj", PRJ.encode("ascii")), ("cpg", b"UTF-8")):
            z.writestr(f"{stem}.{ext}", data)
        z.writestr("fields.txt", fields_txt(names, stem))
    return buf.getvalue()
