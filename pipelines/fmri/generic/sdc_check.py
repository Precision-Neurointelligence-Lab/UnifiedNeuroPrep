#!/usr/bin/env python3
"""Inspect fMRIPrep field-map coregistration figures for SDC alignment QC.

The edge score compares gradients in the field-map reference and registered
BOLD reference, averaged over cut panels. Judge a score relative to other runs
from the same study because image contrast and field-map type affect its scale.
An optional review image shows BOLD edges over the field-map reference.
"""
import base64
import io
import re
import sys

import numpy as np
from PIL import Image

PANEL = 220   # every cut panel is resampled to this size before the edges are computed


def _layers(svg, size=None):
    """(background images, foreground images) of an fMRIPrep reportlet SVG, as grayscale arrays."""
    j = svg.find('class="foreground-svg"')
    if j < 0:
        return [], []
    out = []
    for part in (svg[:j], svg[j:]):
        ims = re.findall(r'<image[^>]*?xlink:href="data:image/png;base64, ?([^"]+)"', part)
        layer = []
        for b in ims:
            im = Image.open(io.BytesIO(base64.b64decode(b))).convert("L")
            layer.append(im.resize((size, size)) if size else im)
        out.append(layer)
    return out[0], out[1]


def _grad(a):
    gy, gx = np.gradient(a)
    return np.hypot(gx, gy)


def edge_score(svg):
    """(edge score, number of cut panels used); (nan, 0) when the figure has no usable panels."""
    bgs, fgs = _layers(svg, PANEL)
    cs = []
    for k, (b, f) in enumerate(zip(bgs, fgs)):
        if k % 8 == 0:      # each orientation starts with a full-width strip; the 7 cuts follow
            continue
        b = np.asarray(b, dtype=float); f = np.asarray(f, dtype=float)
        m = b > np.percentile(b, 60)              # the head in the field map reference
        m = np.pad(m[4:-4, 4:-4], 4)              # ignore the panel border
        gb, gf = _grad(b)[m], _grad(f)[m]
        if gb.size and gb.std() > 0 and gf.std() > 0:
            cs.append(float(np.corrcoef(gb, gf)[0, 1]))
    return (float(np.mean(cs)), len(cs)) if cs else (float("nan"), 0)


def xfm_shift_rot(text):
    """(translation in mm, rotation in degrees) of an ITK affine text transform; (nan, nan) if unreadable."""
    m = re.search(r"^Parameters: (.*)$", text, re.M)
    if not m:
        return float("nan"), float("nan")
    p = np.array([float(v) for v in m.group(1).split()])
    if p.size < 12:
        return float("nan"), float("nan")
    a, t = p[:9].reshape(3, 3), p[9:12]
    ang = np.degrees(np.arccos(np.clip((np.trace(a) - 1) / 2, -1, 1)))
    return float(np.linalg.norm(t)), float(ang)


def _edges(a):
    g = _grad(a.astype(float))
    t = np.percentile(g[g > 0], 90) if (g > 0).any() else 1
    return g > t


def review_png(svg, out, width=230):
    """3 orientations x 3 cuts: field map reference in gray, edges of the registered BOLD reference in red."""
    bgs, fgs = _layers(svg)
    rows = []
    for o in range(3):
        tiles = []
        for i in (o * 8 + 2, o * 8 + 4, o * 8 + 6):
            if i >= len(bgs) or i >= len(fgs):
                continue
            h = int(bgs[i].size[1] * width / bgs[i].size[0])
            b = np.asarray(bgs[i].resize((width, h)), dtype=float)
            f = np.asarray(fgs[i].resize((width, h)))
            rgb = np.stack([b, b, b], -1)
            rgb[_edges(f)] = [255, 40, 40]
            tiles.append(rgb.astype(np.uint8))
        if tiles:
            hm = max(t.shape[0] for t in tiles)
            rows.append(np.concatenate([np.pad(t, ((0, hm - t.shape[0]), (0, 4), (0, 0))) for t in tiles], 1))
    if not rows:
        return False
    wm = max(r.shape[1] for r in rows)
    Image.fromarray(np.concatenate([np.pad(r, ((0, 4), (0, wm - r.shape[1]), (0, 0))) for r in rows], 0)).save(out)
    return True


def html_figures(html):
    """(figure id, SVG text) of every desc-fmapCoreg figure embedded in an fMRIPrep session report."""
    s = open(html, errors="replace").read()
    for m in re.finditer(r'<div id="([^"]*desc-fmapCoreg[^"]*)"', s):
        b = re.search(r'data="data:image/svg\+xml;base64,([^"]+)"', s[m.end(): m.end() + 30_000_000])
        if b:
            yield m.group(1), base64.b64decode(b.group(1)).decode("utf-8", "replace")


def main(argv):
    if len(argv) >= 3 and argv[0] == "html":
        with open(argv[1], "w") as fh:
            fh.write("report\tfigure\tedge_score\tn_panels\n")
            for h in argv[2:]:
                n = 0
                for fid, svg in html_figures(h):
                    e, k = edge_score(svg)
                    fh.write(f"{h}\t{fid}\t{e:.3f}\t{k}\n"); n += 1
                if not n:
                    fh.write(f"{h}\tnone\tno_sdc_figure\t0\n")
                fh.flush()
    elif len(argv) == 3 and argv[0] == "png":
        review_png(open(argv[1]).read(), argv[2])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
