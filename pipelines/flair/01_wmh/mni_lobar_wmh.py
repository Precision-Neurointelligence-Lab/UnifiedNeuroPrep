#!/usr/bin/env python3
"""
mni_lobar_wmh.py
Lobar WMH with the MNI structural atlas (used by 03_regional_stats.sh, part [3]).

The MNI structural atlas (Collins et al., 1995; Mazziotta et al., 2001; FSL
data/atlases/MNI) labels frontal, parietal, temporal, occipital and insula
including their underlying white matter, plus caudate, putamen, thalamus and
cerebellum. It has no hemisphere split, so `split` adds one at the MNI midline.

The atlas leaves the ventricles (and their immediate surroundings) unlabeled.
Periventricular WMH, especially with enlarged ventricles, lands there after
warping, so `split` also fills unlabeled voxels inside the MNI brain mask with
the nearest *lobe* label of the same hemisphere (frontal, parietal, temporal,
occipital, insula; not caudate/putamen/thalamus, so periventricular caps are
not called "caudate"), up to --fill-mm away. The brainstem (Harvard-Oxford
subcortical atlas) is never filled. Filled voxels keep a distinct value so the
share of WMH that depended on the fill is reported.

The split atlas is transformed to native FLAIR space by the calling script,
and `count` measures the untouched WMH mask per region there (overall,
periventricular, deep).

Subcommands:
    split  --atlas MNI-maxprob-thr0-1mm.nii.gz --xml MNI.xml
           --brain-mask MNI152_T1_1mm_brain_mask.nii.gz
           --brainstem-atlas HarvardOxford-sub-maxprob-thr0-1mm.nii.gz
           --brainstem-xml HarvardOxford-Subcortical.xml
           --out atlas_LR.nii.gz --out-names names.tsv [--fill-mm 20]
    count  --labels atlas_LR_in_FLAIR.nii.gz --names names.tsv --wmh wmh_FLAIR.nii.gz
           --pv-mask pv_mask.nii.gz --out-csv wmh_mni_lobar_stats.csv

Label values: left = atlas value v, right = v + RIGHT_OFFSET; voxels added by
the fill get + FILL_OFFSET on top. Every WMH voxel lands in exactly one
hemisphere-region row or `unlabeled` (outside the filled atlas); the script
exits non-zero if that reconciliation fails. After the fill, a large
`unlabeled` share means WMH outside the brain: a registration or segmentation
failure for that subject.
"""

import argparse
import csv
import os
import re
import sys
import xml.etree.ElementTree as ET

import numpy as np

try:
    import nibabel as nib
    from scipy import ndimage
except ImportError:
    print("ERROR: nibabel and scipy are required (FSL's bundled python provides both).")
    sys.exit(1)

RIGHT_OFFSET = 100
FILL_OFFSET = 50
LOBES = ('frontal', 'parietal', 'temporal', 'occipital', 'insula')


def atlas_labels(xml_path, atlas_values):
    """Map atlas image value -> short region name, verified against the image."""
    labels = ET.parse(xml_path).getroot().iter('label')
    by_index = {int(l.get('index')): l.text.strip() for l in labels}
    values = {int(v) for v in atlas_values if v > 0}
    # FSL label atlases store value = index + 1 (MNI) or value = index (when index 0 is
    # "Unclassified", e.g. JHU). Accept only an offset whose labels match the image exactly.
    fits = [o for o in (1, 0) if values == {i + o for i in by_index if i + o > 0}]
    if len(fits) != 1:
        sys.exit(f'ERROR: atlas values {sorted(values)} do not match {xml_path} indices {sorted(by_index)}')
    return {i + fits[0]: re.sub(r'[^a-z]+', '_', n.lower().replace(' lobe', '')).strip('_')
            for i, n in by_index.items() if i + fits[0] > 0}


def load_on_grid(path, ref_img, what):
    img = nib.load(path)
    if img.shape[:3] != ref_img.shape[:3] or not np.allclose(img.affine, ref_img.affine, atol=1e-3):
        sys.exit(f'ERROR: {what} ({path}) is not on the reference atlas grid')
    return np.rint(np.asanyarray(img.dataobj)).astype(np.int32)


def cmd_split(args):
    img = nib.load(args.atlas)
    data = np.rint(np.asanyarray(img.dataobj)).astype(np.int32)
    names = atlas_labels(args.xml, np.unique(data))
    zooms = img.header.get_zooms()[:3]
    i, j, k = np.indices(data.shape)
    x_mm = img.affine[0, 0] * i + img.affine[0, 1] * j + img.affine[0, 2] * k + img.affine[0, 3]
    right_side = x_mm >= 0

    out = data.copy()
    out[(data > 0) & right_side] += RIGHT_OFFSET

    if args.fill_mm > 0:
        brain = load_on_grid(args.brain_mask, img, 'brain mask') > 0
        ho = load_on_grid(args.brainstem_atlas, img, 'Harvard-Oxford subcortical atlas')
        ho_names = atlas_labels(args.brainstem_xml, np.unique(ho))
        stem_values = [v for v, n in ho_names.items() if n == 'brain_stem']
        if len(stem_values) != 1:
            sys.exit(f'ERROR: no unique Brain-Stem label in {args.brainstem_xml}')
        target = brain & (data == 0) & (ho != stem_values[0])
        lobe_values = [v for v, n in names.items() if n in LOBES]
        n_filled = 0
        for side_mask, offset in ((~right_side, 0), (right_side, RIGHT_OFFSET)):
            seeds = np.isin(data, lobe_values) & side_mask
            dist, nearest = ndimage.distance_transform_edt(~seeds, sampling=zooms, return_indices=True)
            fill = target & side_mask & (dist <= args.fill_mm)
            out[fill] = data[tuple(n[fill] for n in nearest)] + offset + FILL_OFFSET
            n_filled += int(fill.sum())
        left_unfilled = int((target & (out == 0)).sum())
        print(f'  gap fill: {n_filled} voxels assigned to the nearest lobe (<= {args.fill_mm} mm); '
              f'{left_unfilled} brain voxels left unlabeled')

    hdr = img.header.copy()
    hdr.set_data_dtype(np.int32)
    nib.save(nib.Nifti1Image(out, img.affine, hdr), args.out)
    with open(args.out_names, 'w') as f:
        for v, n in sorted(names.items()):
            f.write(f'{v}\t{n}\n')
            print(f'  value {v}: {n} (left = {v}, right = {v + RIGHT_OFFSET}; filled + {FILL_OFFSET})')


def read_names(path):
    with open(path) as f:
        return {int(v): n for v, n in (line.rstrip('\n').split('\t') for line in f if line.strip())}


def count_rows(labels, wmh, names, voxel_mm3, compartment):
    rows = []
    hemi_vox = {}
    for v, name in sorted(names.items(), key=lambda kv: kv[1]):
        for hemi, val in (('lh', v), ('rh', v + RIGHT_OFFSET)):
            region = (labels == val) | (labels == val + FILL_OFFSET)
            hemi_vox[(hemi, name)] = int(np.count_nonzero(wmh & region))
            rows.append((compartment, 'hemi', f'{hemi}-{name}', hemi_vox[(hemi, name)]))
    for name in sorted(names.values()):
        rows.append((compartment, 'bilateral', name, hemi_vox[('lh', name)] + hemi_vox[('rh', name)]))
    cerebral_lobar = sum(
        hemi_vox[(hemi, name)]
        for name in names.values() if name in LOBES
        for hemi in ('lh', 'rh')
    )
    subcortical_cerebellar = sum(
        hemi_vox[(hemi, name)]
        for name in names.values() if name not in LOBES
        for hemi in ('lh', 'rh')
    )
    rows.append((compartment, 'derived', 'cerebral-lobar-total', cerebral_lobar))
    rows.append((compartment, 'derived', 'subcortical-cerebellar', subcortical_cerebellar))
    rows.append((compartment, 'other', 'unlabeled', int(np.count_nonzero(wmh & (labels == 0)))))
    filled_values = [v + FILL_OFFSET for v in names] + [v + RIGHT_OFFSET + FILL_OFFSET for v in names]
    # QC only (already inside the region rows): WMH that got its lobe from the gap fill
    rows.append((compartment, 'qc', 'in-filled-gap', int(np.count_nonzero(wmh & np.isin(labels, filled_values)))))
    total = int(np.count_nonzero(wmh))
    rows.append((compartment, 'total', 'total', total))
    accounted = sum(r[3] for r in rows if r[1] in ('hemi', 'other'))
    if accounted != total:
        sys.exit(f'ERROR: {compartment}: atlas regions account for {accounted} of {total} WMH voxels '
                 f'(unexpected label values in the warped atlas?)')
    return [(c, k, s, n, round(n * voxel_mm3, 4)) for c, k, s, n in rows]


def cmd_count(args):
    lab_img = nib.load(args.labels)
    wmh_img = nib.load(args.wmh)
    pv_img = nib.load(args.pv_mask)
    for name, img in [('WMH mask', wmh_img), ('PV mask', pv_img)]:
        if img.shape != lab_img.shape or not np.allclose(img.affine, lab_img.affine, atol=1e-3):
            sys.exit(f'ERROR: {name} is not on the warped-atlas (native FLAIR) grid')

    labels = np.rint(np.asanyarray(lab_img.dataobj)).astype(np.int32)
    wmh = np.asanyarray(wmh_img.dataobj) > 0.5
    pv = np.asanyarray(pv_img.dataobj) > 0.5
    voxel_mm3 = float(np.prod(lab_img.header.get_zooms()[:3]))
    names = read_names(args.names)

    rows = []
    for compartment, mask in [('all', wmh), ('pv', wmh & pv), ('deep', wmh & ~pv)]:
        rows += count_rows(labels, mask, names, voxel_mm3, compartment)
    partial_csv = f'{args.out_csv}.partial'
    with open(partial_csv, 'w', newline='') as f:
        w = csv.writer(f, lineterminator='\n')   # plain \n: 04_aggregate.sh parses it with head/awk
        w.writerow(['compartment', 'kind', 'structure', 'wmh_voxels', 'wmh_mm3'])
        w.writerows(rows)
    os.replace(partial_csv, args.out_csv)

    all_rows = {r[2]: r[3] for r in rows if r[0] == 'all'}
    total, unlabeled, filled = all_rows['total'], all_rows['unlabeled'], all_rows['in-filled-gap']
    lobar = sum(all_rows[n] for n in LOBES if n in all_rows)
    pct = lambda n: 100 * n / max(total, 1)
    print(f'  WMH voxels: {total}; in lobes: {pct(lobar):.1f}% (of which via gap fill: {pct(filled):.1f}%); '
          f'subcortical/cerebellar: {pct(total - lobar - unlabeled):.1f}%; unlabeled: {pct(unlabeled):.1f}%')
    if total > 0 and pct(unlabeled) > args.warn_unlabeled_pct:
        print(f'  WARNING: {pct(unlabeled):.1f}% of WMH falls outside the (gap-filled) atlas '
              f'(> {args.warn_unlabeled_pct}%) - check registration / segmentation for this subject')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('split')
    s.add_argument('--atlas', required=True)
    s.add_argument('--xml', required=True)
    s.add_argument('--brain-mask', required=True)
    s.add_argument('--brainstem-atlas', required=True)
    s.add_argument('--brainstem-xml', required=True)
    s.add_argument('--out', required=True)
    s.add_argument('--out-names', required=True)
    s.add_argument('--fill-mm', type=float, default=20.0,
                   help='max distance (mm) for the nearest-lobe gap fill; 0 disables the fill')
    c = sub.add_parser('count')
    c.add_argument('--labels', required=True)
    c.add_argument('--names', required=True)
    c.add_argument('--wmh', required=True)
    c.add_argument('--pv-mask', required=True)
    c.add_argument('--out-csv', required=True)
    c.add_argument('--warn-unlabeled-pct', type=float, default=5.0)
    args = ap.parse_args()
    cmd_split(args) if args.cmd == 'split' else cmd_count(args)


if __name__ == '__main__':
    main()
