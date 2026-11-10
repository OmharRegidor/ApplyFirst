"""Fetch the Geist files every Agad page serves, and write their licence file.

Run by hand, only when Geist is upgraded. Nothing runs this on deploy.

    .venv/Scripts/python.exe tools/fonts/build_geist.py                 # downloads the pinned files

Geist (OFL, The Geist Project Authors) comes from the Fontsource package
@fontsource-variable/geist, pinned to one version, and each file to one sha256, so a moved or
edited upstream file fails loudly instead of quietly changing what we serve. The files are
copied byte for byte (no subsetting): Fontsource already splits Geist by script, and Agad serves
two of its subsets, latin and latin-ext (latin-ext holds the peso sign, U+20B1). The script:

1. downloads each pinned file and checks its sha256,
2. writes it under static/fonts with the package version in its name (journey.css loads it
   without ?v, so a new Geist arrives under a new file name),
3. writes licenses/OFL-geist.txt, the upstream licence under a note of where the files came from,
4. prints the descriptors journey.css must give "Geist Agad Fallback" for this Geist.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import sys
import urllib.request
from pathlib import Path

from fontTools.ttLib import TTFont

PACKAGE = "@fontsource-variable/geist"
VERSION = "5.3.0"
BASE_URL = f"https://cdn.jsdelivr.net/npm/{PACKAGE}@{VERSION}/"
# subset: (upstream path, sha256, the unicode-range Fontsource gives it)
FILES = {
    "latin": ("files/geist-latin-wght-normal.woff2",
              "19f9c92546aa300c312235e3125af1b81394d8db9a4bc4a425cd5b641d2d54e1",
              "U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,"
              "U+0329,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD"),
    "latin-ext": ("files/geist-latin-ext-wght-normal.woff2",
                  "824f485b5d26e2f2da3c2b236132ece1bc8e4e43373452950bb0e40548b4313f",
                  "U+0100-02BA,U+02BD-02C5,U+02C7-02CC,U+02CE-02D7,U+02DD-02FF,U+0304,U+0308,"
                  "U+0329,U+1D00-1DBF,U+1E00-1E9F,U+1EF2-1EFF,U+2020,U+20A0-20AB,U+20AD-20C0,"
                  "U+2113,U+2C60-2C7F,U+A720-A7FF"),
}
LICENCE_PATH = "LICENSE"
LICENCE_SHA256 = "71609cbb5c78b5870d712eab73a31d76622635c6ed034ab5cee3b9ecbda8685f"
MAX_BYTES = 50_000                     # per file

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "applyfirst" / "saas" / "static"

# Average-width method for the fallback face (Capsize's xWidthAvg weighting): the advance of each
# of a-z and the space, weighted by English letter frequency, in em. Segoe UI 5.62 and Roboto 3.015
# measured with fontTools (the same numbers the Inter build used).
FREQ = {
    " ": 22.22, "a": 8.2, "b": 1.5, "c": 2.8, "d": 4.3, "e": 12.7, "f": 2.2, "g": 2.0, "h": 6.1,
    "i": 7.0, "j": 0.15, "k": 0.77, "l": 4.0, "m": 2.4, "n": 6.7, "o": 7.5, "p": 1.9, "q": 0.095,
    "r": 6.0, "s": 6.3, "t": 9.1, "u": 2.8, "v": 0.98, "w": 2.4, "x": 0.15, "y": 2.0, "z": 0.074,
}
FALLBACK_AVG_EM = {"Segoe UI": 0.44251, "Roboto": 0.44247}

LICENCE_NOTE = """\
Geist (variable, wght 100-900), served by Agad as applyfirst/saas/static/fonts/{names}.
Source: the npm package {package}@{version} (Fontsource), files copied unchanged.
The licence below covers these files.

"""


def font_name(subset: str) -> str:
    return f"geist-{VERSION}-{subset}-wght.woff2"


def avg_em(font: TTFont) -> float:
    cmap, hmtx = font.getBestCmap(), font["hmtx"]
    total = sum(FREQ.values())
    return sum(hmtx[cmap[ord(c)]][0] * w for c, w in FREQ.items()) / total / font["head"].unitsPerEm


def _pct(x: float) -> str:
    return f"{round(x * 10000) / 100:.2f}".rstrip("0").rstrip(".") + "%"


def fallback_descriptors(font: TTFont) -> dict[str, str]:
    """What "Geist Agad Fallback" needs so Segoe UI or Roboto takes Geist's width and line box:
    size-adjust matches the average width, then Geist's own ascent, descent and line gap divided
    by that scale (browsers apply size-adjust to the overrides too)."""
    upm, hhea = font["head"].unitsPerEm, font["hhea"]
    fallback = sum(FALLBACK_AVG_EM.values()) / len(FALLBACK_AVG_EM)
    size = round(avg_em(font) / fallback * 10000) / 10000
    return {
        "size-adjust": _pct(size),
        "ascent-override": _pct(hhea.ascent / upm / size),
        "descent-override": _pct(-hhea.descent / upm / size),
        "line-gap-override": _pct(hhea.lineGap / upm / size),
    }


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as r:
        return r.read()


def pinned(path: str, sha: str) -> bytes:
    data = fetch(BASE_URL + path)
    digest = hashlib.sha256(data).hexdigest()
    if digest != sha:
        sys.exit(f"{path}: sha256 {digest} is not the pinned {sha}")
    return data


def main() -> None:
    ap = argparse.ArgumentParser(description="Fetch the pinned Geist files and their licence.")
    ap.add_argument("--static", type=Path, default=STATIC, help="the static folder to write into")
    a = ap.parse_args()

    fonts = a.static / "fonts"
    fonts.mkdir(parents=True, exist_ok=True)
    for subset, (path, sha, urange) in FILES.items():
        data = pinned(path, sha)
        if len(data) > MAX_BYTES:
            sys.exit(f"{path} is {len(data)} bytes, over the {MAX_BYTES} cap")
        (fonts / font_name(subset)).write_bytes(data)
        print(f"{font_name(subset)}: {len(data)} bytes\n  unicode-range:{urange}")

    licence = pinned(LICENCE_PATH, LICENCE_SHA256)
    note = LICENCE_NOTE.format(names=" and ".join(font_name(s) for s in FILES),
                               package=PACKAGE, version=VERSION)
    lic = a.static / "licenses" / "OFL-geist.txt"
    lic.write_bytes(note.encode("ascii") + licence.replace(b"\r\n", b"\n"))

    latin = TTFont(io.BytesIO((fonts / font_name("latin")).read_bytes()))
    print("fallback:" + ";".join(f"{k}:{v}" for k, v in fallback_descriptors(latin).items()))


if __name__ == "__main__":
    main()
