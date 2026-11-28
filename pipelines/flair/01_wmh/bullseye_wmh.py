#!/usr/bin/env python3
"""FreeSurfer-based bullseye parcellation and native-FLAIR WMH statistics.

This is a maintained Python-3 implementation of the FreeSurfer-based bullseye
framework in gsanroma/bullseye_pipeline. It uses four normalized Euclidean
distance layers between the lateral ventricles and cortex and nine anatomical
zones (four lobes per hemisphere plus bilateral basal ganglia/thalamus).
It is not the GIF/Laplace implementation from the original Sudre paper.
"""

import argparse
import csv
import heapq
import os
import sys
from pathlib import Path

import nibabel as nib
import numpy as np
from nibabel.freesurfer.io import read_annot, read_geometry
from scipy import ndimage


FS_REQUIRED = {
    "image": ("mri/aseg.mgz", "mri/ribbon.mgz"),
    "annotation": ("label/lh.aparc.annot", "label/rh.aparc.annot"),
    "surface": ("surf/lh.white", "surf/rh.white", "surf/lh.pial", "surf/rh.pial"),
}

LOBE_NAMES = {
    5: "bgit",
    11: "lh-frontal", 12: "lh-occipital", 13: "lh-temporal", 14: "lh-parietal",
    21: "rh-frontal", 22: "rh-occipital", 23: "rh-temporal", 24: "rh-parietal",
}


def load_array(path, dtype=np.int32):
    image = nib.load(path)
    return image, np.rint(np.asanyarray(image.dataobj)).astype(dtype)


def preflight(fs_dir):
    fs_dir = Path(fs_dir)
    problems = []
    for kind, relatives in FS_REQUIRED.items():
        for relative in relatives:
            path = fs_dir / relative
            if not path.exists():
                problems.append(f"missing:{relative}")
                continue
            if path.stat().st_size == 0:
                problems.append(f"empty:{relative}")
                continue
            try:
                if kind == "image":
                    image = nib.load(path)
                    data = np.asanyarray(image.dataobj)
                    if data.ndim < 3 or any(n <= 0 for n in data.shape[:3]):
                        raise ValueError(f"invalid shape {data.shape}")
                elif kind == "annotation":
                    labels, ctab, names = read_annot(path, orig_ids=True)
                    if not labels.size or not ctab.size or not names:
                        raise ValueError("empty annotation")
                else:
                    vertices, faces = read_geometry(path)
                    if not vertices.size or not faces.size:
                        raise ValueError("empty surface")
            except Exception as exc:
                message = " ".join(str(exc).split())[:200]
                problems.append(f"unreadable:{relative}:{message}")
    if problems:
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        sys.exit(f"ERROR: incomplete FreeSurfer prerequisites under {fs_dir}")
    print(f"  Bullseye FreeSurfer preflight: PASS ({fs_dir})")


def propagate_lobes(raw, seeds, ndist, zooms):
    """Propagate lobe seeds cortex-to-ventricle through unsegmented WM.

    FreeSurfer occasionally leaves a few cerebral-WM voxels in components that
    are not 6-connected to the main WM field. After topology-preserving
    propagation, assign only those residual voxels to the physically nearest
    solved lobe in the same hemisphere. This keeps the cerebral-WM domain
    exhaustive without permitting labels to cross hemispheres.
    """
    output = seeds.copy()
    neighbors = ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))
    for target_ids, valid_lobes in (((3003, 5001), (11, 12, 13, 14)),
                                    ((4003, 5002), (21, 22, 23, 24))):
        target = np.isin(raw, target_ids) & (ndist > 0) & (ndist < 1)
        target_count = int(np.count_nonzero(target))
        solved = np.isin(output, valid_lobes)
        heap = []
        for axis in range(3):
            for shift in (-1, 1):
                adjacent = np.roll(solved, shift, axis=axis) & target
                # Prevent np.roll wrap-around.
                edge = [slice(None)] * 3
                edge[axis] = 0 if shift == 1 else -1
                adjacent[tuple(edge)] = False
                for index in np.argwhere(adjacent):
                    heapq.heappush(heap, (-float(ndist[tuple(index)]), tuple(int(x) for x in index)))
        queued = set(index for _, index in heap)
        shape = output.shape
        while heap:
            _, index = heapq.heappop(heap)
            if output[index] in valid_lobes:
                continue
            best_label = 0
            best_distance = -1.0
            for offset in neighbors:
                other = tuple(index[d] + offset[d] for d in range(3))
                if any(other[d] < 0 or other[d] >= shape[d] for d in range(3)):
                    continue
                if output[other] in valid_lobes and ndist[other] > best_distance:
                    best_label = int(output[other])
                    best_distance = float(ndist[other])
            if not best_label:
                continue
            output[index] = best_label
            for offset in neighbors:
                other = tuple(index[d] + offset[d] for d in range(3))
                if any(other[d] < 0 or other[d] >= shape[d] for d in range(3)):
                    continue
                if target[other] and output[other] == 0 and other not in queued:
                    heapq.heappush(heap, (-float(ndist[other]), other))
                    queued.add(other)
        unresolved = int(np.count_nonzero(target & (output == 0)))
        if unresolved:
            unresolved_mask = target & (output == 0)
            solved = np.isin(output, valid_lobes)
            if not solved.any():
                sys.exit("ERROR: no solved same-hemisphere lobe is available for residual WM filling")
            nearest = ndimage.distance_transform_edt(
                ~solved, sampling=zooms, return_distances=False, return_indices=True
            )
            nearest_labels = output[tuple(nearest[:, unresolved_mask])]
            if not np.all(np.isin(nearest_labels, valid_lobes)):
                sys.exit("ERROR: residual cerebral-WM nearest-lobe filling produced an invalid label")
            output[unresolved_mask] = nearest_labels
            residual_percent = 100.0 * unresolved / max(target_count, 1)
            print(
                f"  WARNING: assigned {unresolved} disconnected cerebral-WM voxels "
                f"({residual_percent:.6f}% of this hemisphere's eligible fill domain) "
                "to the nearest same-hemisphere lobe",
                file=sys.stderr,
            )
    return output


def build(args):
    raw_img, raw = load_array(args.lobes_aseg)
    zooms = raw_img.header.get_zooms()[:3]

    seeds = np.zeros(raw.shape, dtype=np.int16)
    mappings = {
        3001: 11, 3007: 11, 3004: 12, 3005: 13, 3006: 14,
        4001: 21, 4007: 21, 4004: 22, 4005: 23, 4006: 24,
    }
    for source, target in mappings.items():
        seeds[raw == source] = target
    missing_lobes = [LOBE_NAMES[code] for code in sorted(LOBE_NAMES) if code != 5 and not np.any(seeds == code)]
    if missing_lobes:
        present = ",".join(str(value) for value in np.unique(raw) if value > 0)
        sys.exit(
            "ERROR: generated lobes+aseg lacks expected FreeSurfer lobe labels for "
            f"{', '.join(missing_lobes)}; observed positive values: {present}"
        )

    ventricles = np.isin(raw, (4, 43))
    cortex = np.isin(raw, (1001, 2001, 1004, 2004, 1005, 2005, 1006, 2006))
    if not ventricles.any() or not cortex.any():
        sys.exit("ERROR: generated lobes+aseg lacks lateral-ventricle or lobar-cortex labels")
    dvent = ndimage.distance_transform_edt(~ventricles, sampling=zooms)
    dcortex = ndimage.distance_transform_edt(~cortex, sampling=zooms)
    denominator = dvent + dcortex
    ndist = np.divide(dvent, denominator, out=np.zeros_like(dvent), where=denominator > 0)

    lobes = propagate_lobes(raw, seeds, ndist, zooms)
    bgit_ids = (10, 49, 11, 12, 50, 51, 26, 58, 13, 52)
    lobes[np.isin(raw, bgit_ids)] = 5

    shells = np.zeros(raw.shape, dtype=np.int16)
    domain = lobes > 0
    for layer, lower in enumerate((0.0, 0.25, 0.5, 0.75), start=1):
        upper = lower + 0.25
        layer_mask = domain & (ndist >= lower) & ((ndist < upper) if layer < 4 else (ndist <= 1.0))
        shells[layer_mask] = layer
    if np.any(domain & (shells == 0)):
        sys.exit("ERROR: some bullseye-domain voxels did not receive a depth layer")

    bullseye = np.where(domain, lobes * 10 + shells, 0).astype(np.int16)
    header = raw_img.header.copy()
    header.set_data_dtype(np.int16)
    for path, data in ((args.out_lobes, lobes), (args.out_shells, shells), (args.out_bullseye, bullseye)):
        temporary = f"{path}.partial.nii.gz"
        nib.save(nib.Nifti1Image(data, raw_img.affine, header), temporary)
        os.replace(temporary, path)
    print(f"  Bullseye parcels created: {len(np.unique(bullseye[bullseye > 0]))}/36 present")


def count(args):
    label_img, labels = load_array(args.labels)
    wmh_img = nib.load(args.wmh)
    if labels.shape != wmh_img.shape[:3] or not np.allclose(label_img.affine, wmh_img.affine, atol=1e-3):
        sys.exit("ERROR: bullseye labels and WMH are not on the same native-FLAIR grid")
    wmh = np.asanyarray(wmh_img.dataobj) > 0.5
    voxel_mm3 = float(np.prod(wmh_img.header.get_zooms()[:3]))
    rows = []
    parcel_sum = 0
    for lobe, name in LOBE_NAMES.items():
        for layer in range(1, 5):
            n = int(np.count_nonzero(wmh & (labels == lobe * 10 + layer)))
            parcel_sum += n
            rows.append(("parcel", name, str(layer), n, n * voxel_mm3))
    for lobe, name in LOBE_NAMES.items():
        n = int(np.count_nonzero(wmh & (labels // 10 == lobe)))
        rows.append(("lobar-total", name, "all", n, n * voxel_mm3))
    for layer in range(1, 5):
        n = int(np.count_nonzero(wmh & (labels % 10 == layer) & (labels > 0)))
        rows.append(("layer-total", "all-regions", str(layer), n, n * voxel_mm3))
    outside = int(np.count_nonzero(wmh & (labels == 0)))
    total = int(np.count_nonzero(wmh))
    if parcel_sum + outside != total:
        sys.exit(f"ERROR: bullseye parcels + outside account for {parcel_sum + outside} of {total} WMH voxels")
    rows.extend((("outside", "outside-bullseye", "all", outside, outside * voxel_mm3),
                 ("total", "total", "all", total, total * voxel_mm3)))
    partial = f"{args.out_csv}.partial"
    with open(partial, "w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("kind", "region", "layer", "wmh_voxels", "wmh_mm3"))
        writer.writerows((kind, region, layer, n, f"{volume:.6f}") for kind, region, layer, n, volume in rows)
    os.replace(partial, args.out_csv)
    percent = 100.0 * outside / max(total, 1)
    print(f"  Bullseye WMH: {total} voxels; outside domain: {outside} ({percent:.1f}%)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    check = subparsers.add_parser("preflight")
    check.add_argument("--fs-dir", required=True)
    make = subparsers.add_parser("build")
    make.add_argument("--lobes-aseg", required=True)
    make.add_argument("--out-lobes", required=True)
    make.add_argument("--out-shells", required=True)
    make.add_argument("--out-bullseye", required=True)
    measure = subparsers.add_parser("count")
    measure.add_argument("--labels", required=True)
    measure.add_argument("--wmh", required=True)
    measure.add_argument("--out-csv", required=True)
    args = parser.parse_args()
    if args.command == "preflight":
        preflight(args.fs_dir)
    elif args.command == "build":
        build(args)
    else:
        count(args)


if __name__ == "__main__":
    main()
