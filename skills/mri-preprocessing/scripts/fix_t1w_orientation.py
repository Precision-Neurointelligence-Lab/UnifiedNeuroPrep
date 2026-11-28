#!/usr/bin/env python3
"""Find the true orientation of a T1w whose header does not match the image, using a T1w of the SAME subject with a
correct header (references/operational-notes.md, "Wrong orientation"). Voxel data are never changed; only the affine is
rewritten (qform = sform, code 1).

Step 1 (fast, numpy): all 48 signed axis permutations (24 rotations x left-right mirror) of the moving image, centre
of mass aligned to the reference, Pearson r at 4 mm inside the reference head -> the best candidate fixes which voxel
axis is A-P and which is S-I.
Step 2 (ANTs rigid registration, mutual information): the best N step-1 candidates and their left-right mirrors are each
registered to the reference. Same-handedness candidates differ only by a rotation and reach the same fit, so the
left-right decision compares the best r with the best OPPOSITE-handedness r (the brain is not left-right symmetric);
among same-handedness ties the candidate needing the smallest rotation is the true header.

Usage (as a batch job, 4 CPUs, ~20 min with --top 4):
  python3 scripts/fix_t1w_orientation.py <moving_T1w> <reference_T1w> <work_dir> <out_fixed_T1w> --top 4 [--image sif]
antsRegistration is taken from PATH; with --image it runs inside that Apptainer/Singularity image (any image that
ships ANTs, e.g. the fMRIPrep image).
Needs: nibabel, numpy, scipy; ANTs.
Writes <out_fixed_T1w> only when r >= --min-r and the left-right gap >= 0.05; prints all scores. Put the fixed copy
into the BIDS view (never over raw), record a known issue with the r values, clean + rerun the session.
"""
import argparse
import itertools
import os
import shutil
import subprocess
import sys

import nibabel as nib
import numpy as np
from scipy import ndimage


def signed_perms():
    out = []
    for p in itertools.permutations(range(3)):
        for s in itertools.product((1, -1), repeat=3):
            m = np.zeros((3, 3))
            for i in range(3):
                m[p[i], i] = s[i]          # voxel axis i -> world axis p[i] with sign s[i]
            out.append(m)
    return out


def candidate_affine(img, m):
    """Affine with voxel axes along m (columns), the voxel sizes of img, image centre at the original centre."""
    z = np.array(img.header.get_zooms()[:3])
    a = np.eye(4)
    a[:3, :3] = m * z
    centre_vox = (np.array(img.shape[:3]) - 1) / 2
    centre_world = img.affine[:3, :3] @ centre_vox + img.affine[:3, 3]
    a[:3, 3] = centre_world - a[:3, :3] @ centre_vox
    return a


def com_world(d, aff):
    w = np.where(d > np.percentile(d[d > 0], 50), d, 0)
    return aff[:3, :3] @ np.array(ndimage.center_of_mass(w)) + aff[:3, 3]


def rotation_deg(mat):
    """Rotation angle (degrees) of an ANTs rigid transform file (ITK .mat)."""
    from scipy.io import loadmat
    m = loadmat(mat)
    p = m[[k for k in m if k.startswith("AffineTransform")][0]].ravel()
    r = p[:9].reshape(3, 3)
    return float(np.degrees(np.arccos(np.clip((np.trace(r) - 1) / 2, -1, 1))))


MIN_GAP = 0.05   # best r minus the best r of the opposite handedness (left-right decision)


def decide(res):
    """res: key -> (r, file, affine, handedness +1/-1, rotation degrees). Returns (winner, left-right gap, best mirror r).

    Candidates of the same handedness differ by a rigid rotation, so registration brings them to the same fit (ties);
    only the opposite handedness (left-right mirror) is a real alternative. Among same-handedness candidates within
    0.005 of the best r, the one that needs the smallest rotation is the true header."""
    rbest = max(v[0] for v in res.values())
    hand = res[max(res, key=lambda k: res[k][0])][3]
    near = [k for k, v in res.items() if v[3] == hand and v[0] >= rbest - 0.005]
    win = min(near, key=lambda k: res[k][4])
    opp = [v[0] for v in res.values() if v[3] != hand]
    best_mirror = max(opp) if opp else float("nan")
    gap = rbest - best_mirror if opp else 0.0
    return win, gap, best_mirror


def corr(a, b, mask):
    a, b = a[mask], b[mask]
    return float(np.corrcoef(a, b)[0, 1]) if a.std() > 0 and b.std() > 0 else -1.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("moving")
    ap.add_argument("reference")
    ap.add_argument("work")
    ap.add_argument("out")
    ap.add_argument("--image", default="", help="Apptainer/Singularity image with ANTs (default: antsRegistration on PATH)")
    ap.add_argument("--top", type=int, default=4, help="register the best N step-1 candidates and their mirrors")
    ap.add_argument("--min-r", type=float, default=0.9, help="winner must reach this r after registration")
    ap.add_argument("--reuse", action="store_true", help="reuse registrations already in work_dir")
    a = ap.parse_args()
    os.makedirs(a.work, exist_ok=True)
    mov, ref = nib.load(a.moving), nib.load(a.reference)
    md = np.asarray(mov.dataobj, dtype=np.float32)
    rd = np.asarray(ref.dataobj, dtype=np.float32)[::4, ::4, ::4]
    raff = ref.affine.copy()
    raff[:3, :3] *= 4
    rmask = rd > np.percentile(rd, 70)
    ijk = np.array(np.nonzero(rmask)).T
    rworld = (raff[:3, :3] @ ijk.T).T + raff[:3, 3]
    rc = com_world(rd, raff)
    rval = rd[rmask]
    md4 = md[::4, ::4, ::4]

    # step 1
    scores = []
    for m in signed_perms():
        caff = candidate_affine(mov, m)
        caff4 = caff.copy()
        caff4[:3, :3] *= 4
        c = com_world(md4, caff4)
        v = (np.linalg.inv(caff4)[:3, :3] @ (rworld - rc + c).T).T + np.linalg.inv(caff4)[:3, 3]
        s = ndimage.map_coordinates(md4, v.T, order=1, cval=0)
        r = float(np.corrcoef(s, rval)[0, 1]) if s.std() > 0 else -1.0
        scores.append((r, m, caff))
    scores.sort(key=lambda x: -x[0])
    cur = "".join(nib.aff2axcodes(mov.affine))
    print("current header", cur)
    for r, m, caff in scores[:6]:
        print(f"step1 r={r:.3f} {''.join(nib.aff2axcodes(caff))}")
    flip = np.diag([-1, 1, 1])
    cands, seen = [], set()
    for r1, m, caff in scores:
        for mm in (m, flip @ m):
            key = "".join(nib.aff2axcodes(candidate_affine(mov, mm)))
            if key not in seen:
                seen.add(key)
                cands.append((key, mm))
        if len(cands) >= 2 * a.top:
            break
    full = ref.get_fdata()
    fmask = full > np.percentile(full, 30)
    if a.image:
        runner = shutil.which("apptainer") or shutil.which("singularity")
        if not runner:
            sys.exit("--image given but neither apptainer nor singularity is on PATH")
        # bind the folders of the reference and the work dir (inputs and outputs of antsRegistration)
        binds = ",".join(sorted({os.path.dirname(os.path.realpath(a.reference)), os.path.realpath(a.work)}))
        prefix = [runner, "exec", "--cleanenv", "-B", binds, a.image]
    elif shutil.which("antsRegistration"):
        prefix = []
    else:
        sys.exit("antsRegistration not on PATH: install ANTs or pass --image <image with ANTs>")
    res = {}
    for key, m in cands:
        caff = candidate_affine(mov, m)
        cf = os.path.join(a.work, f"cand_{key}.nii.gz")
        out = nib.Nifti1Image(np.asanyarray(mov.dataobj), caff, mov.header.copy())
        out.set_qform(caff, code=1)
        out.set_sform(caff, code=1)
        nib.save(out, cf)
        o = os.path.join(a.work, f"{key}_")
        if not (a.reuse and os.path.exists(f"{o}Warped.nii.gz")):
            subprocess.run(prefix + ["antsRegistration", "-d", "3",
                            "-o", f"[{o},{o}Warped.nii.gz]", "-r", f"[{a.reference},{cf},1]",
                            "-m", f"MI[{a.reference},{cf},1,32,Regular,0.25]", "-t", "Rigid[0.1]",
                            "-c", "[1000x500x250x50,1e-7,10]", "-f", "8x4x2x1", "-s", "3x2x1x0vox", "-n", "Linear"],
                           check=True, stdout=subprocess.DEVNULL)
        res[key] = (corr(full, nib.load(f"{o}Warped.nii.gz").get_fdata(), fmask), cf, caff,
                    int(np.sign(np.linalg.det(m))), rotation_deg(f"{o}0GenericAffine.mat"))
        print(f"step2 {key}: r after rigid registration = {res[key][0]:.4f}, rotation {res[key][4]:.0f} deg", flush=True)
    win, gap, best_mirror = decide(res)
    print(f"decision: {win} r={res[win][0]:.4f} rotation {res[win][4]:.0f} deg; best mirror r={best_mirror:.4f}; "
          f"left-right gap {gap:.4f}")
    if gap < MIN_GAP or res[win][0] < a.min_r:
        print(f"NOT DECIDED (left-right gap < {MIN_GAP} or r < {a.min_r}): no file written")
        return 1
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    shutil.copyfile(res[win][1], a.out)
    print("wrote", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
