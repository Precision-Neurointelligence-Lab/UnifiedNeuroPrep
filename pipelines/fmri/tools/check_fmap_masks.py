#!/usr/bin/env python3
"""Pre-flight warning: spin-echo EPI field maps whose sdcflows brain mask is likely to fail (docs/LESSONS.md
lesson 33). fMRIPrep masks the TOPUP-corrected field map reference with sdcflows' morphological heuristic; when that mask
is degenerate (1-2 voxels or the whole image) the boldref -> field map registration can be off by centimetres. The
corrected reference does not exist before fMRIPrep, so this check runs the same (unpatched) heuristic on a proxy: the
mean of the raw images of the two phase-encoding directions, clipped like sdcflows. Proxy mask / bright head voxels
(Otsu) < RISK_LOW or > RISK_HIGH = risk. Calibrated 2026-11-14 on 65 ExampleStudy pairs with known masks: 19 of 25 tiny and
9 of 10 whole-image masks flagged, 0 of 30 normal ones (normal ratios 1.54-4.35).

Information only, never a stop: the lab patch (config.sh, SDC_MASK_PATCH) replaces degenerate masks during fMRIPrep,
and step 6c flags runs whose field map was applied in the wrong place ("SDC registration"). Use the list to know where
to look first, and as the warning when the patch cannot be used (another fMRIPrep version).

Runs with the fMRIPrep container's Python (sdcflows, scikit-image):
  check_fmap_masks.py --bids BIDS --out part.tsv [--task-id i --n-tasks N] [--sessions list]
Output columns: subject_id session_id fmap_group pe_dirs proxy_mask_vox head_vox ratio risk
"""
import argparse
import glob
import json
import os
import re
import shutil
import sys
import tempfile
from collections import defaultdict

import nibabel as nb
import numpy as np

RISK_LOW, RISK_HIGH = 1.4, 8.0


def sessions_of(bids, only=None):
    out = []
    for d in sorted(glob.glob(os.path.join(bids, "sub-*", "ses-*"))):
        sub, ses = os.path.basename(os.path.dirname(d))[4:], os.path.basename(d)[4:]
        if only is not None and (sub, ses) not in only:
            continue
        if glob.glob(os.path.join(d, "fmap", "*_epi.nii*")):
            out.append((sub, ses, d))
    return out


def pepolar_groups(sesdir):
    """{group key (file name without dir- and suffix): {PhaseEncodingDirection: image}} with >= 2 directions."""
    groups = defaultdict(dict)
    for img in sorted(glob.glob(os.path.join(sesdir, "fmap", "*_epi.nii*"))):
        js = re.sub(r"\.nii(\.gz)?$", ".json", img)
        try:
            pe = json.load(open(js)).get("PhaseEncodingDirection")
        except Exception:
            pe = None
        if not pe:
            continue
        key = re.sub(r"_dir-[^_]+", "", re.sub(r"_epi\.nii(\.gz)?$", "", os.path.basename(img)))
        groups[key].setdefault(pe, img)
    return {k: v for k, v in groups.items() if len(v) >= 2}


def mean_image(path):
    img = nb.load(path)
    d = np.asarray(img.dataobj, dtype="float32")
    return (d.mean(-1) if d.ndim == 4 else d), img.affine


def proxy_ratio(images):
    from sdcflows.utils.tools import brain_masker      # the unpatched heuristic of the image (no lab patch bound)
    from skimage.filters import threshold_otsu
    means = [mean_image(p) for p in images]
    if len({m.shape for m, _ in means}) != 1:
        return None, None, None
    m = np.mean([x for x, _ in means], axis=0)
    pos = m[m > 0]
    if pos.size == 0:
        return None, None, None
    lo, hi = np.percentile(pos, [35, 99.98])               # niworkflows IntensityClip defaults
    c = np.clip(m, lo, hi)
    c = (c - c.min()) / max(float(c.max() - c.min()), 1e-6) * 255
    tmp = tempfile.mkdtemp()
    try:
        ref = os.path.join(tmp, "ref.nii.gz")
        nb.Nifti1Image(c.astype("float32"), means[0][1]).to_filename(ref)
        _, _, mk = brain_masker(ref, out_file=os.path.join(tmp, "ref_mask.nii.gz"))
        vox = int((np.asanyarray(nb.load(mk).dataobj) > 0).sum())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    head = int((c > threshold_otsu(c[c > 0])).sum())
    return vox, head, vox / max(head, 1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bids", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--task-id", type=int, default=0)
    ap.add_argument("--n-tasks", type=int, default=1)
    ap.add_argument("--sessions", help='file with "<sub> <ses>" lines (default: every session with EPI field maps)')
    a = ap.parse_args()
    only = None
    if a.sessions:
        only = {tuple(l.split()[:2]) for l in open(a.sessions) if len(l.split()) >= 2}
        only = {(s.replace("sub-", "", 1), e.replace("ses-", "", 1)) for s, e in only}
    todo = sessions_of(a.bids, only)[a.task_id::a.n_tasks]
    part = a.out + ".part"
    with open(part, "w") as fh:
        fh.write("subject_id\tsession_id\tfmap_group\tpe_dirs\tproxy_mask_vox\thead_vox\tratio\trisk\n")
        for sub, ses, d in todo:
            for key, by_pe in sorted(pepolar_groups(d).items()):
                try:
                    vox, head, ratio = proxy_ratio(list(by_pe.values())[:2])
                except Exception as e:      # one unreadable image must not stop the list
                    print(f"{sub} {ses} {key}: {e!r}"[:200], file=sys.stderr)
                    vox = head = ratio = None
                risk = "unreadable" if ratio is None else ("mask_likely_degenerate" if ratio < RISK_LOW or ratio > RISK_HIGH else "")
                fh.write(f"{sub}\t{ses}\t{key}\t{','.join(sorted(by_pe))}\t{vox if vox is not None else ''}\t"
                         f"{head if head is not None else ''}\t{'' if ratio is None else f'{ratio:.2f}'}\t{risk}\n")
                fh.flush()
    os.replace(part, a.out)        # a part file exists only when its task finished (requeue-safe)


if __name__ == "__main__":
    main()
