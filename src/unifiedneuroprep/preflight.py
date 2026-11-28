"""Fast, dependency-free checks before costly BIDS preprocessing."""
from __future__ import annotations

from dataclasses import dataclass
import gzip
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import zlib


_SCALAR_NIFTI_TYPES = {
    2: "B", 4: "h", 8: "i", 16: "f", 64: "d",
    256: "b", 512: "H", 768: "I", 1024: "q", 1280: "Q",
}


def negative_intensity_fraction(path: Path, *, slices: int = 4) -> float | None:
    """Fraction of clearly negative scaled voxels in the first slices.

    A missing NIfTI intensity intercept can shift a magnitude T1w or BOLD
    image below zero. Sampling a few slices keeps this check cheap even for a
    4D BOLD image. Unsupported data types and incomplete images return None.
    """
    opener = gzip.open if path.name.endswith(".gz") else open
    try:
        with opener(path, "rb") as stream:
            head = stream.read(352)
            if len(head) < 352:
                return None
            if struct.unpack("<I", head[:4])[0] == 348:
                endian = "<"
            elif struct.unpack(">I", head[:4])[0] == 348:
                endian = ">"
            else:
                return None
            dims = struct.unpack(endian + "8h", head[40:56])
            datatype = struct.unpack(endian + "h", head[70:72])[0]
            code = _SCALAR_NIFTI_TYPES.get(datatype)
            if code is None or min(dims[1:4]) < 1:
                return None
            item_size = struct.calcsize(code)
            bitpix = struct.unpack(endian + "h", head[72:74])[0]
            offset = struct.unpack(endian + "f", head[108:112])[0]
            slope, intercept = struct.unpack(endian + "2f", head[112:120])
            if bitpix != 8 * item_size or not math.isfinite(offset) or not 352 <= offset <= 16 * 1024 * 1024:
                return None
            count = dims[1] * dims[2] * min(slices, dims[3])
            if count * item_size > 64 * 1024 * 1024:
                return None
            stream.read(int(offset) - 352)
            payload = stream.read(count * item_size)
            if len(payload) != count * item_size:
                return None
    except (OSError, EOFError, ValueError, struct.error, zlib.error):
        return None
    if not math.isfinite(slope) or slope == 0:
        slope, intercept = 1.0, 0.0
    elif math.isnan(intercept):
        intercept = 0.0
    elif not math.isfinite(intercept):
        return None
    stride = max(1, count // 200_000)
    scaled = (struct.unpack_from(endian + code, payload, i * item_size)[0] * slope + intercept
              for i in range(0, count, stride))
    values = [value for value in scaled if math.isfinite(value)]
    if not values:
        return None
    tolerance = .01 * max(abs(value) for value in values)
    return sum(value < -tolerance for value in values) / len(values)


def nifti_header(path: Path) -> dict:
    opener = gzip.open if path.name.endswith(".gz") else open
    with opener(path, "rb") as stream:
        head = stream.read(352)
    if len(head) < 348:
        raise ValueError("NIfTI header is truncated")
    if struct.unpack("<I", head[:4])[0] == 348:
        endian = "<"
    elif struct.unpack(">I", head[:4])[0] == 348:
        endian = ">"
    else:
        raise ValueError("not a NIfTI-1 image")
    dims = struct.unpack(endian + "8h", head[40:56])
    if dims[0] < 3 or any(value < 1 for value in dims[1:4]):
        raise ValueError("invalid NIfTI image dimensions")
    pixdim = struct.unpack(endian + "8f", head[76:108])
    qform, sform = struct.unpack(endian + "2h", head[252:256])
    return {"volumes": dims[4] if dims[0] >= 4 else 1,
            "shape": tuple(dims[1:4]), "voxel_size": tuple(round(abs(v), 3) for v in pixdim[1:4]),
            "tr": float(pixdim[4]) if dims[0] >= 4 else None,
            "orientation_known": qform > 0 or sform > 0}


def check_image(path: Path, *, min_volumes: int = 1) -> list[str]:
    issues = []
    try:
        header = nifti_header(path)
    except (OSError, EOFError, ValueError, struct.error) as exc:
        return [f"{path}: {exc}"]
    if not header["orientation_known"]:
        issues.append(f"{path}: qform and sform orientation are both missing")
    if header["volumes"] < min_volumes:
        issues.append(f"{path}: {header['volumes']} volume(s); at least {min_volumes} required")
    suffix = path.name.removesuffix(".nii.gz").removesuffix(".nii").rsplit("_", 1)[-1]
    if suffix in {"T1w", "bold"}:
        negative = negative_intensity_fraction(path)
        if negative is not None and negative > .5:
            issues.append(f"{path}: negative_intensity: {negative:.0%} of sampled scaled voxels are clearly "
                          "negative; inspect NIfTI scl_slope/scl_inter and repair a working copy before processing")
    sidecar = path.with_name(path.name.removesuffix(".nii.gz").removesuffix(".nii") + ".json")
    if sidecar.is_file():
        try:
            data = json.loads(sidecar.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                issues.append(f"{sidecar}: expected a JSON object")
        except (OSError, ValueError) as exc:
            issues.append(f"{sidecar}: invalid JSON ({exc})")
    return issues


def inherited_metadata(path: Path, bids: Path) -> tuple[dict, list[str]]:
    """Validate and merge BIDS sidecars from dataset to the input run."""
    entities = dict(re.findall(r"(?:^|_)([A-Za-z]+)-([A-Za-z0-9]+)", path.name))
    folders = [bids, bids / path.relative_to(bids).parts[0]]
    if path.parent.parent.name.startswith("ses-"):
        folders.append(path.parent.parent)
    folders.append(path.parent)
    suffix = path.name.removesuffix(".nii.gz").removesuffix(".nii").rsplit("_", 1)[-1]
    merged: dict = {}
    issues = []
    for folder in folders:
        for sidecar in sorted(folder.glob(f"*{suffix}.json"), key=lambda p: (p.name.count("_"), p.name)):
            sidecar_entities = dict(re.findall(r"(?:^|_)([A-Za-z]+)-([A-Za-z0-9]+)", sidecar.name))
            if any(entities.get(key) != value for key, value in sidecar_entities.items()):
                continue
            try:
                data = json.loads(sidecar.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("metadata must be a JSON object")
                merged.update(data)
            except (OSError, ValueError) as exc:
                issues.append(f"{sidecar}: invalid BIDS metadata ({exc})")
    return merged, issues


def check_dwi(path: Path, *, bids: Path | None = None, advisories: list[str] | None = None) -> list[str]:
    issues = check_image(path, min_volumes=7)
    stem = path.name.removesuffix(".nii.gz").removesuffix(".nii")
    bval = path.with_name(stem + ".bval")
    bvec = path.with_name(stem + ".bvec")
    for file in (bval, bvec):
        if not file.is_file():
            issues.append(f"missing gradient sidecar: {file}")
    if not bval.is_file() or not bvec.is_file():
        return issues
    try:
        values = [float(item) for item in bval.read_text(encoding="utf-8").split()]
        vectors = [[float(item) for item in line.split()] for line in
                   bvec.read_text(encoding="utf-8").splitlines() if line.strip()]
        if not values or not all(math.isfinite(v) and v >= 0 for v in values):
            raise ValueError("b-values must be finite and nonnegative")
        if len(vectors) != 3 or any(len(row) != len(values) for row in vectors):
            raise ValueError("b-vectors must have three rows matching the b-values")
        if not all(math.isfinite(v) for row in vectors for v in row):
            raise ValueError("b-vectors contain non-finite values")
        if min(values) > 50:
            issues.append(f"{bval}: no b0 volume (b <= 50)")
        header = nifti_header(path)
        if len(values) != header["volumes"]:
            issues.append(f"{bval}: {len(values)} entries for {header['volumes']} image volumes")
        for index, value in enumerate(values):
            if value <= 50 or any(len(row) <= index for row in vectors):
                continue
            norm = math.sqrt(sum(row[index] ** 2 for row in vectors))
            if abs(norm - 1) > .05:
                if advisories is not None:
                    advisories.append(f"{bvec}: b-vector {index + 1} has norm {norm:.3f}; inspect gradient orientation")
                break
    except (OSError, EOFError, ValueError, struct.error) as exc:
        issues.append(f"{path}: invalid diffusion gradients ({exc})")
    if bids is not None:
        metadata, sidecar_issues = inherited_metadata(path, bids)
        issues.extend(sidecar_issues)
        if not metadata.get("PhaseEncodingDirection"):
            issues.append(f"{path}: PhaseEncodingDirection is missing from BIDS metadata")
        if not metadata.get("TotalReadoutTime") and not metadata.get("EffectiveEchoSpacing"):
            if advisories is not None:
                advisories.append(f"{path}: TotalReadoutTime and EffectiveEchoSpacing are both absent")
        # The run-sidecar rule (no_run_sidecar) and the field-map links (intendedfor_missing_dwi,
        # fmap_not_linked) are coded findings: dwi_sidecar_findings and fieldmap_findings.
    return issues


# Structured findings (level, code) as in the source pipeline's pre-flights: an ERROR leaves its visit out (or the
# whole route when it is a dataset-level problem or in STOP_CODES), WARN and INFO are listed for review.
BOLD_MIN_VOLUMES = 34      # the 0.01-0.1 Hz band-pass (filtfilt, padlen 33) needs at least 34 volumes
BOLD_NEAR_MIN_VOLUMES = 40  # non-steady volumes are dropped before the band-pass, so 34-39 may fall below 34
BOLD_SHORT_RUN = 100
BOLD_MIN_SLICES = 10        # fewer slices: not a whole-brain BOLD (e.g. an incomplete conversion)
T2_USED_BELOW_MM = 1.2      # FreeSurfer refines the pial surface with T2w/FLAIR finer than this
_ECHO = re.compile(r"_echo-[A-Za-z0-9]+")


@dataclass(frozen=True)
class Finding:
    level: str
    code: str
    path: str
    detail: str = ""
    subject: str = ""   # empty: dataset level (every visit)
    session: str = ""   # empty with a subject: subject level (every visit of the subject)

    def message(self) -> str:
        return f"{self.path}: {self.code}" + (f" ({self.detail})" if self.detail else "")


def bids_owner(path: Path, bids: Path) -> tuple[str, str]:
    """(subject, session) a BIDS path belongs to; ('', '') for dataset-level files."""
    parts = path.relative_to(bids).parts
    subject = parts[0] if len(parts) > 1 and parts[0].startswith("sub-") else ""
    session = parts[1] if subject and len(parts) > 2 and parts[1].startswith("ses-") else ""
    return subject, session


def _image_code(message: str) -> str:
    if "orientation" in message:
        return "no_orientation"
    if "negative_intensity" in message:
        return "negative_intensity"
    if "volume(s); at least" in message:
        return "too_few_volumes"
    if "JSON" in message:
        return "json_invalid"
    return "unreadable_header"


# Header voxel size vs the sidecar slice values. A wrong header voxel size changes the size of the head for every
# tool (a T1w with 2.0 mm on one axis while its sidecar says SliceThickness 1: a 406 mm head, brain mask over half of
# the brain, eTIV doubled). Which side is wrong is decided by the extent the header gives along that axis.
GEOMETRY_RATIO = 1.5
HEAD_MAX_MM = 250.0        # a header extent above this on the mismatching axis is not a head: the header is wrong
FOV_LIMIT_MM = 350.0


def _positive(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def geometry_findings(path: Path, metadata: dict) -> list[tuple[str, str, str]]:
    """[(level, code, detail)] from the header geometry and the (inherited) sidecar; header-only, cheap.

    ERROR voxel_size_vs_sidecar: the largest voxel side is > 1.5x SliceThickness / SpacingBetweenSlices and the
    header extent on that axis is > 250 mm (the header voxel size is wrong). WARN sidecar_slice_mismatch: the same
    mismatch with a head-sized extent (the sidecar value is probably wrong, or slices are missing).
    WARN voxel_smaller_than_sidecar: a squeezed head or interpolated slices. WARN fov_too_large: > 350 mm on one axis.
    """
    try:
        header = nifti_header(path)
    except (OSError, EOFError, ValueError, struct.error):
        return []  # reported by check_image
    shape, voxels = header["shape"], header["voxel_size"]
    if min(voxels) <= 0:
        return []
    reference = [value for value in (_positive(metadata.get("SliceThickness")),
                                     _positive(metadata.get("SpacingBetweenSlices"))) if value]
    found = []
    largest = max(voxels)
    sizes = "x".join(f"{value:.2f}" for value in voxels)
    refs = "/".join(f"{value:g}" for value in reference)
    if reference and largest > GEOMETRY_RATIO * max(reference) + .01:
        extent = shape[voxels.index(largest)] * largest
        if extent > HEAD_MAX_MM:
            found.append(("ERROR", "voxel_size_vs_sidecar",
                          f"voxel {sizes} mm, sidecar SliceThickness/SpacingBetweenSlices {refs} mm, header extent "
                          f"{extent:.0f} mm on that axis (larger than a head): the header voxel size is wrong; check the "
                          "head size on a picture and repair a working copy of the header (voxel data unchanged)"))
        else:
            found.append(("WARN", "sidecar_slice_mismatch",
                          f"voxel {sizes} mm, sidecar SliceThickness/SpacingBetweenSlices {refs} mm, header extent "
                          f"{extent:.0f} mm on that axis (head-sized): the sidecar value is probably wrong or slices "
                          "are missing; look at the image"))
    elif reference and largest < min(reference) / GEOMETRY_RATIO - .01:
        found.append(("WARN", "voxel_smaller_than_sidecar",
                      f"voxel {sizes} mm, sidecar SliceThickness/SpacingBetweenSlices {refs} mm: a squeezed head or "
                      "interpolated slices; look at the image"))
    fov = [count * size for count, size in zip(shape, voxels)]
    if max(fov) > FOV_LIMIT_MM:
        found.append(("WARN", "fov_too_large",
                      f"field of view {'x'.join(f'{value:.0f}' for value in fov)} mm (matrix "
                      f"{'x'.join(str(count) for count in shape)}, voxel {sizes} mm): larger than a head; wrong voxel "
                      "size?"))
    return found


def _geometry(path: Path, bids: Path, subject: str, session: str) -> list[Finding]:
    try:
        metadata, _ = inherited_metadata(path, bids)
    except (OSError, ValueError):
        metadata = {}
    return [Finding(level, code, str(path), detail, subject, session)
            for level, code, detail in geometry_findings(path, metadata)]


def image_findings(path: Path, bids: Path, *, min_volumes: int = 1) -> list[Finding]:
    """check_image results as findings of the visit the image belongs to, plus the header/sidecar geometry check."""
    subject, session = bids_owner(path, bids)
    return [Finding("ERROR", _image_code(message), str(path), message.split(": ", 1)[-1], subject, session)
            for message in check_image(path, min_volumes=min_volumes)] + _geometry(path, bids, subject, session)


def _as_list(value) -> list[str]:
    return [str(item) for item in ([value] if isinstance(value, str) else (value or []))]


def _bids_target(target: str) -> str:
    return target.split("bids::", 1)[1] if target.startswith("bids::") else target.lstrip("/")


def bold_findings(bolds: list[Path], bids: Path) -> list[Finding]:
    """Run-level BOLD checks (TR, slice timing, slices, volumes) on the runs a route will process.

    Echoes of a multi-echo run form one run (fMRIPrep combines them); its first echo gives volumes, TR and slice
    timing, every echo is checked for a readable, oriented, non-negative image.
    """
    findings: list[Finding] = []
    groups: dict[str, list[Path]] = {}
    for bold in sorted(bolds):
        groups.setdefault(_ECHO.sub("", bold.name), []).append(bold)
    for name, echoes in groups.items():
        for echo in echoes:
            findings.extend(image_findings(echo, bids))
        first = echoes[0]
        subject, session = bids_owner(first, bids)

        def flag(level: str, code: str, detail: str = "") -> None:
            findings.append(Finding(level, code, str(first), detail, subject, session))
        try:
            header = nifti_header(first)
        except (OSError, EOFError, ValueError, struct.error):
            continue  # reported by image_findings
        if len(echoes) > 1:
            counts = set()
            for echo in echoes:
                try:
                    counts.add(nifti_header(echo)["volumes"])
                except (OSError, EOFError, ValueError, struct.error):
                    pass
            flag("INFO", "multi_echo", f"{len(echoes)} echoes form one run")
            if len(counts) > 1:
                flag("ERROR", "echo_volumes_differ", f"volumes per echo: {sorted(counts)}")
        slices, volumes = header["shape"][2], header["volumes"]
        if slices < BOLD_MIN_SLICES:
            flag("ERROR", "too_few_slices", f"{slices} slices; not a whole-brain BOLD")
        if volumes < BOLD_MIN_VOLUMES:
            flag("ERROR", "run_too_short", f"{volumes} volumes; the band-pass needs at least {BOLD_MIN_VOLUMES}")
        elif volumes < BOLD_NEAR_MIN_VOLUMES:
            flag("WARN", "near_min_volumes", f"{volumes} volumes; after the non-steady volumes are dropped fewer "
                 f"than {BOLD_MIN_VOLUMES} may remain for the band-pass")
        elif volumes < BOLD_SHORT_RUN:
            flag("WARN", "short_run", f"{volumes} volumes")
        metadata, _ = inherited_metadata(first, bids)
        tr = metadata.get("RepetitionTime")
        if tr is None:
            flag("ERROR", "no_tr", "RepetitionTime missing from every sidecar")
        elif not isinstance(tr, (int, float)) or isinstance(tr, bool) or not math.isfinite(tr) or tr <= 0:
            flag("ERROR", "tr_invalid", f"RepetitionTime {tr!r}"[:200])
            tr = None
        elif header["tr"] is not None and abs(tr - header["tr"]) > 1e-3 and abs(tr * 1000 - header["tr"]) > 1:
            flag("WARN", "header_tr_differs", f"header {header['tr']} s, JSON {tr} s")
        timing = metadata.get("SliceTiming")
        if timing is None:
            flag("WARN", "no_slicetiming", "fMRIPrep skips slice-timing correction for this run")
        elif not isinstance(timing, list) or not timing or not all(
                isinstance(value, (int, float)) and not isinstance(value, bool) for value in timing):
            flag("ERROR", "slicetiming_invalid", f"not a list of numbers: {timing!r}"[:200])
        else:
            if len(timing) != slices:
                flag("ERROR", "slicetiming_length", f"{len(timing)} values for {slices} slices")
            if tr is not None and (min(timing) < 0 or max(timing) >= tr):
                flag("ERROR", "slicetiming_range", f"range {min(timing)}..{max(timing)} s, TR {tr} s")
    return findings


# One scan delivered as two runs of a visit: an archive can list one acquisition twice (a second upload under a new
# ID, one image converted twice, a "split" series that is a copy). Both copies then become run-01 / run-02 of the
# same visit, and every result counts the scan twice (the two runs also look perfectly reproducible).
DUPLICATE_PREFIX_BYTES = 4 << 20   # compare the first 4 MB of voxel data first, every voxel byte only when equal
# ERROR codes that stop the route instead of leaving their visit out (the dataset-wide duplicate check,
# duplicates.py): which subject owns a scan, or whose anatomy a T1w is, is never guessed, and a copy no BIDS filter
# can leave out needs a working copy of the input. Copies the rules settle (duplicate_run, duplicate_scan_session,
# duplicate_session) are left out automatically and never stop the route.
STOP_CODES = frozenset({"duplicate_scan_subject", "duplicate_t1w_session", "duplicate_run_unfilterable"})
DUPLICATE_RUN_FIX = ("a person decides which copy to keep and records it in the duplicate decisions table "
                     "([execution].duplicate_decisions, default <output>/duplicate_decisions.tsv; columns file, "
                     "decision exclude|keep, reason, decided_by, date; a group is resolved when at most one copy is "
                     "undecided), or makes a working copy of the BIDS input without the copy (raw data stay read "
                     "only) and points [project].bids at it, then runs again")
_RUN_PART = re.compile(r"_(?:echo|part)-[A-Za-z0-9]+")


def _voxel_layout(path: Path) -> tuple | None:
    """(dims, datatype, pixdim[1:5], vox_offset) of a NIfTI-1 header, or None when it cannot be read."""
    try:
        with (gzip.open if path.name.endswith(".gz") else open)(path, "rb") as stream:
            head = stream.read(352)
        if len(head) < 348:
            return None
        endian = "<" if struct.unpack("<I", head[:4])[0] == 348 else ">"
        dims = struct.unpack(endian + "8h", head[40:56])
        datatype = struct.unpack(endian + "h", head[70:72])[0]
        pixdim = tuple(round(value, 4) for value in struct.unpack(endian + "8f", head[76:108])[1:5])
        offset = int(struct.unpack(endian + "f", head[108:112])[0]) or 352
    except (OSError, EOFError, zlib.error, struct.error, ValueError, OverflowError):
        return None
    return dims, datatype, pixdim, offset


def _voxel_digest(path: Path, offset: int, limit: int | None = None) -> str | None:
    """SHA-1 of the voxel bytes from offset (the first `limit` bytes, or all); None on a read error."""
    digest = hashlib.sha1()
    try:
        with (gzip.open if path.name.endswith(".gz") else open)(path, "rb") as stream:
            stream.read(offset)
            left = limit
            while left is None or left > 0:
                chunk = stream.read(1 << 22 if left is None else min(1 << 22, left))
                if not chunk:
                    break
                digest.update(chunk)
                if left is not None:
                    left -= len(chunk)
    except (OSError, EOFError, zlib.error):
        return None
    return digest.hexdigest()


def duplicate_findings(images: list[Path], bids: Path) -> list[Finding]:
    """Runs of ONE visit and modality that hold the same scan twice (the per-visit form; the plan runs the
    dataset-wide check of duplicates.py, which leaves such a copy out automatically).

    ERROR duplicate_run: the voxel data equal those of an earlier run of the visit (same header dimensions, data type
    and voxel size, then the first 4 MB, then every voxel byte). The earlier run (sorted file name, i.e. the lower run
    number) is the one to keep; the ERROR is on the later run only.
    WARN same_acquisition: same SeriesNumber and AcquisitionTime in the (inherited) sidecars as an earlier run, but
    different data (a split or partial conversion?): look at both. Echoes and parts (magnitude / phase) of one run
    share these values by design and are not compared with each other.
    Cost: the header and the first 4 MB of every image that shares its dimensions with another image of the visit;
    the whole image only when those bytes are equal (almost only for real copies).
    """
    images = sorted(Path(path) for path in images)
    layouts = {path: _voxel_layout(path) for path in images}
    groups: dict[tuple, list[Path]] = {}
    for path in images:
        if layouts[path] is not None:
            groups.setdefault(layouts[path][:3], []).append(path)
    copy_of: dict[Path, Path] = {}
    for group in groups.values():
        if len(group) < 2:
            continue
        prefix = {path: _voxel_digest(path, layouts[path][3], DUPLICATE_PREFIX_BYTES) for path in group}
        full: dict[Path, str | None] = {}
        for index, path in enumerate(group):
            for earlier in group[:index]:
                if earlier in copy_of or prefix[path] is None or prefix[path] != prefix[earlier]:
                    continue
                for item in (path, earlier):
                    if item not in full:
                        full[item] = _voxel_digest(item, layouts[item][3])
                if full[path] is not None and full[path] == full[earlier]:
                    copy_of[path] = earlier
                    break
    findings = [Finding("ERROR", "duplicate_run", str(path), f"same voxel data as {earlier.name}: keep the earlier run, "
                        "leave this copy out",
                        *bids_owner(path, bids)) for path, earlier in sorted(copy_of.items())]
    seen: dict[tuple[str, str], Path] = {}
    for path in images:
        metadata, _ = inherited_metadata(path, bids)
        series, time = metadata.get("SeriesNumber"), metadata.get("AcquisitionTime")
        if series is None or time in (None, "", "None"):
            continue
        key = (str(series), str(time))
        earlier = seen.setdefault(key, path)
        if earlier != path and path not in copy_of and \
                _RUN_PART.sub("", earlier.name) != _RUN_PART.sub("", path.name):
            findings.append(Finding("WARN", "same_acquisition", str(path),
                                    f"SeriesNumber {series} and AcquisitionTime {time} as {earlier.name}, but "
                                    "different data: a split or partial copy? look at both", *bids_owner(path, bids)))
    return findings


DWI_FMAP = re.compile(r"_acq-[A-Za-z0-9]*(dwi|dti|diff)", re.I)  # DWI field maps by name


def _visible_images(folder: Path) -> list[Path]:
    """NIfTI images of a folder without hidden files (download .etag files; pybids ignores them too)."""
    return sorted(path for path in folder.iterdir() if path.name.endswith((".nii", ".nii.gz"))
                  and not path.name.startswith(".")) if folder.is_dir() else []


def _subject_relative(target: str, subject: str) -> str:
    """An IntendedFor entry as a path relative to the subject folder (bids:: URI and dataset-relative forms too)."""
    target = _bids_target(target)
    return target[len(subject) + 1:] if target.startswith(subject + "/") else target


def b0_subject_index(bids: Path, subject_dir: Path) -> dict[str, list[tuple]]:
    """B0FieldIdentifier / IntendedFor records of every session of one subject, as fMRIPrep's layout holds them.

    {session folder: [(file name, B0FieldIdentifiers, the ones inherited from a sidecar above the run level,
    IntendedFor targets written as plain paths, targets written as bids:: URIs)]} over the NIfTIs of fmap/ and func/
    (sidecars merged with BIDS inheritance; targets relative to the subject folder). sdcflows 2.13 (fMRIPrep 25.1)
    looks B0FieldIdentifier up over ALL sessions of the subject: the per-session BIDS filter limits only its
    IntendedFor / heuristic steps, and those run only when no B0FieldIdentifier estimator was found.
    """
    index: dict[str, list[tuple]] = {}
    for session in sorted(path for path in subject_dir.glob("ses-*") if path.is_dir()):
        records = []
        for image in _visible_images(session / "fmap") + _visible_images(session / "func"):
            metadata, _ = inherited_metadata(image, bids)
            identifiers = _as_list(metadata.get("B0FieldIdentifier"))
            own_sidecar = image.with_name(image.name.removesuffix(".nii.gz").removesuffix(".nii") + ".json")
            try:
                own = json.loads(own_sidecar.read_text(encoding="utf-8")) if own_sidecar.is_file() else {}
            except (OSError, ValueError):
                own = {}
            own = own if isinstance(own, dict) else {}
            above = {item for item in identifiers if item not in _as_list(own.get("B0FieldIdentifier"))}
            targets = _as_list(metadata.get("IntendedFor")) if image.parent.name == "fmap" else []
            plain = {_subject_relative(item, subject_dir.name) for item in targets if not item.startswith("bids:")}
            uri = {_subject_relative(item, subject_dir.name) for item in targets if item.startswith("bids:")}
            if identifiers or targets:
                records.append((image.name, identifiers, above, plain, uri))
        index[session.name] = records
    return index


def cross_session_findings(run: Path, bids: Path, metadata: dict, index: dict[str, list[tuple]]) -> list[tuple]:
    """[(level, code, detail)] for one BOLD of a subject with session folders (sdcflows 2.13 find_estimators +
    fMRIPrep 25.1 get_estimator, checked against both on synthetic trees in the source pipeline).

    ERROR fmap_cross_session: the estimator of this run (its B0FieldSource; without one, the B0FieldIdentifier of
    the field maps whose plain IntendedFor names it) is also, or only, carried by files of another session of the
    subject: sdcflows builds ONE field map from the images of all these sessions and applies it without a message.
    ERROR fmap_intendedfor_ignored: no B0FieldSource, field maps of the session name the run in IntendedFor, files of
    the subject carry a B0FieldIdentifier (so sdcflows builds only those estimators), and no field map with a
    B0FieldIdentifier names the run by a plain path: the run gets no distortion correction without a message.
    """
    subject_dir = bids / run.relative_to(bids).parts[0]
    session = run.parent.parent.name
    relative = run.relative_to(subject_dir).as_posix()
    own = index.get(session, [])
    others = {name: records for name, records in index.items() if name != session}
    sources = _as_list(metadata.get("B0FieldSource"))
    holders = sorted({name for name, records in index.items() for record in records if record[1]})
    estimators = sources or sorted({identifier for records in index.values() for record in records
                                    if record[1] and relative in record[3] for identifier in record[1]})
    reasons = []
    for identifier in estimators if holders else []:
        other = sorted(name for name, records in others.items() if any(identifier in r[1] for r in records))
        if not other:
            continue
        mine = any(identifier in record[1] for record in own)
        above = any(identifier in record[2] for records in index.values() for record in records
                    if identifier in record[1])
        reasons.append(f"B0FieldIdentifier {identifier!r} is " +
                       ("also carried by files of " if mine else "carried only by files of ") + ", ".join(other) +
                       (" (inherited from a sidecar above the run level)" if above else ""))
    if reasons:
        return [("ERROR", "fmap_cross_session",
                 "; ".join(reasons) + ": sdcflows builds ONE field map from the images of all these sessions and "
                 "applies it to this run without a message (B0FieldIdentifier is looked up over every session of "
                 "the subject). Give each session its own identifier in a working copy of the BIDS input, or unlink "
                 "the field maps and run without distortion correction")]
    named = [record for record in own if relative in record[3] or relative in record[4]]
    if not sources and not estimators and named and holders:
        without = sorted(record[0] for record in named if not record[1])
        why = (f"the field maps naming it ({', '.join(without)}) have no B0FieldIdentifier while files of "
               f"{', '.join(holders)} carry one" if without else
               f"the field maps naming it ({', '.join(sorted(record[0] for record in named))}) write IntendedFor as "
               "a bids:: URI, which the B0FieldIdentifier step of sdcflows does not match to the run")
        return [("ERROR", "fmap_intendedfor_ignored",
                 f"linked only by IntendedFor, but {why}: sdcflows then uses only B0FieldIdentifier estimators and "
                 "this run gets no distortion correction without a message. Link the subject's field maps one way: "
                 "B0FieldSource on the BOLD (one identifier per session), or IntendedFor with subject-relative paths")]
    return []


def _single_pe_estimator(run: Path, bold_metadata: dict[Path, dict], maps: list[dict],
                         relative: set[str]) -> tuple[list[str], list[str]]:
    """(PhaseEncodingDirection values, field-map names) of the estimator(s) fMRIPrep would use for this BOLD when
    NONE of them has a reverse phase encoding, else ([], []).

    As fMRIPrep's get_estimator: B0FieldSource first (estimator = the field maps with that B0FieldIdentifier plus the
    BOLD files carrying it, the single-EPI PEPOLAR case); IntendedFor only without B0FieldSource (estimator = the
    field maps naming this BOLD plus the BOLD itself). Nothing when an estimator is not PEPOLAR (phasediff,
    fieldmap, ...), has a reverse PE, or an image lacks PhaseEncodingDirection."""
    sources = _as_list(bold_metadata[run].get("B0FieldSource"))
    groups = []
    for identifier in sources:
        members = [item for item in maps if identifier in item["identifiers"]]
        if members:
            groups.append((members, [meta.get("PhaseEncodingDirection") for meta in bold_metadata.values()
                                     if identifier in _as_list(meta.get("B0FieldIdentifier"))]))
    if not sources:
        members = [item for item in maps if relative & set(item["targets"])]
        if members:
            groups.append((members, [bold_metadata[run].get("PhaseEncodingDirection")]))
    directions, names = set(), set()
    for members, bold_directions in groups:
        values = [item["direction"] for item in members] + bold_directions
        if any(item["suffix"] != "epi" for item in members) or \
                not all(isinstance(value, str) and value for value in values) or len(set(values)) > 1:
            return [], []
        directions |= set(values)
        names |= {item["name"] for item in members}
    return sorted(directions), sorted(names)


def _opposite(a: str, b: str) -> bool:
    return bool(a and b) and a.rstrip("-") == b.rstrip("-") and a != b


def fieldmap_findings(visit: Path, bids: Path, runs: list[Path], datatype: str,
                      subject_index: dict | None = None, sources: dict | None = None) -> list[Finding]:
    """Field-map links of the runs a route processes (fMRIPrep and QSIPrep skip SDC silently otherwise).

    datatype "func": a field map is used for a BOLD run when its IntendedFor names the run, or its
    B0FieldIdentifier (BIDS inheritance included) equals the run's B0FieldSource; WARN fmap_same_pe_as_bold when
    that estimator has one phase-encoding direction only; per BOLD of a subject with session folders (also in
    sessions without fmap/) ERROR fmap_cross_session / fmap_intendedfor_ignored (cross_session_findings).
    subject_index: a dict the caller keeps over the visits of one pre-flight (b0_subject_index per subject).
    datatype "dwi": QSIPrep 1.1.1 finds field maps by IntendedFor only (pybids get_fieldmap), or pairs a reverse
    phase-encoded DWI run of the visit; a B0FieldSource link alone is WARN dwi_b0field_only_link (no SDC), linked
    EPI field maps with the run's own phase encoding and no reverse-PE DWI run WARN fmap_same_pe_as_dwi.
    sources: a dict filled with {run: (usable SDC source, the source is a reverse-PE DWI run)} for the per-site SDC
    plan (sdc_plan.py): fMRI a linked estimator with a reverse phase encoding and no cross-session problem; DWI an
    IntendedFor field map that is not same-PE only, or a reverse-PE DWI run.
    """
    found = _fieldmap_findings(visit, bids, runs, datatype, subject_index, sources)
    if sources is not None and datatype == "func":
        unusable = {item.path for item in found if item.code in ("fmap_cross_session", "fmap_intendedfor_ignored")}
        for run in runs:
            if str(run) in unusable:
                sources[run] = (False, False)
    return found


def _fieldmap_findings(visit: Path, bids: Path, runs: list[Path], datatype: str, subject_index: dict | None,
                       sdc_out: dict | None) -> list[Finding]:
    if sdc_out is not None:
        for run in runs:
            sdc_out[run] = (False, False)
    subject = visit.name if visit.name.startswith("sub-") else visit.parent.name
    session = visit.name if visit.name.startswith("ses-") else ""
    subject_dir = bids / subject
    findings: list[Finding] = []
    if datatype == "func" and session and runs:
        # field maps shared across the subject's sessions, with or without fmap/ in this visit
        index = subject_index.get(subject_dir) if subject_index is not None else None
        if index is None:
            index = b0_subject_index(bids, subject_dir)
            if subject_index is not None:
                subject_index[subject_dir] = index
        for run in runs:
            metadata, _ = inherited_metadata(run, bids)
            findings.extend(Finding(level, code, str(run), detail, subject, session)
                            for level, code, detail in cross_session_findings(run, bids, metadata, index))
    fmap = visit / "fmap"
    maps, dwi_unlinked = [], []
    for sidecar in sorted(fmap.glob("*.json")) if fmap.is_dir() else []:
        try:
            data = json.loads(sidecar.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
        except (OSError, ValueError):
            continue  # reported by the JSON check
        stem = sidecar.name[:-len(".json")]
        # B0FieldIdentifier and PhaseEncodingDirection with BIDS inheritance (pybids / sdcflows read them so): an
        # identifier set in a dataset- or subject-level sidecar is a link, not a false fmap_not_linked
        merged, _ = inherited_metadata(sidecar.with_name(stem + ".nii.gz"), bids)
        merged = {**merged, **data}
        targets, identifiers = _as_list(data.get("IntendedFor")), _as_list(merged.get("B0FieldIdentifier"))
        for target in targets:
            name = _bids_target(target)
            if not ((subject_dir / name).exists() or (bids / name).exists()):
                own = f"/{datatype}/" in "/" + name
                findings.append(Finding("ERROR" if own and datatype == "dwi" else "WARN",
                                        "intendedfor_missing_dwi" if own and datatype == "dwi" else
                                        "intendedfor_missing_target", str(sidecar), target, subject, session))
        if not targets and not identifiers:
            findings.append(Finding("WARN", "fmap_json_unlinked", str(sidecar),
                                    "neither IntendedFor nor B0FieldIdentifier", subject, session))
        maps.append({"targets": [_bids_target(target) for target in targets], "identifiers": identifiers,
                     "suffix": stem.rsplit("_", 1)[-1], "direction": merged.get("PhaseEncodingDirection"),
                     "name": sidecar.name})
        # a DWI field map by name (acq-dwi/dti/diff) or with a .bvec and no link at all is not meant for BOLD
        dwi_unlinked.append(not targets and not identifiers and bool(
            DWI_FMAP.search(sidecar.name) or sidecar.with_name(stem + ".bvec").exists()))
    has_images = fmap.is_dir() and any(path.name.endswith((".nii", ".nii.gz")) for path in fmap.iterdir())
    if not has_images or not runs:
        if sdc_out is not None and datatype == "dwi":  # a reverse phase-encoded DWI run needs no fmap/
            for run in runs:
                direction = inherited_metadata(run, bids)[0].get("PhaseEncodingDirection", "")
                reverse = any(_opposite(direction, inherited_metadata(other, bids)[0].get(
                    "PhaseEncodingDirection", "")) for other in sorted(run.parent.glob("*_dwi.nii*")) if other != run)
                sdc_out[run] = (reverse, reverse)
        return findings
    named = [target for item in maps for target in item["targets"]]
    bold_metadata = ({path: inherited_metadata(path, bids)[0] for path in sorted(
        {*(visit / "func").glob("*_bold.nii*"), *runs}) if path.name.endswith((".nii", ".nii.gz"))}
        if datatype == "func" else {})
    for run in runs:
        relative = {run.relative_to(subject_dir).as_posix(), run.relative_to(bids).as_posix()}
        metadata = bold_metadata.get(run) if datatype == "func" else None
        if metadata is None:
            metadata, _ = inherited_metadata(run, bids)
        sources = _as_list(metadata.get("B0FieldSource"))
        intended = [item for item in maps if relative & set(item["targets"])]
        by_identifier = [item for item in maps if set(sources) & set(item["identifiers"]) and item not in intended]
        if datatype == "func":
            if intended or by_identifier:
                # linked, but no reverse phase encoding in the estimator: sdcflows drops it silently
                directions, names = _single_pe_estimator(run, bold_metadata, maps, relative)
                if sdc_out is not None:
                    sdc_out[run] = (not directions, False)
                if directions:
                    findings.append(Finding("WARN", "fmap_same_pe_as_bold", str(run),
                                            "no reverse phase-encoding in the field-map estimator (every image of "
                                            f"the estimator has PhaseEncodingDirection {'/'.join(directions)}; field "
                                            f"maps: {', '.join(names)}): fMRIPrep runs without distortion correction "
                                            "silently; unlink the field map in a working copy and record it",
                                            subject, session))
                continue
        else:
            direction = metadata.get("PhaseEncodingDirection", "")
            reverse = any(_opposite(direction, inherited_metadata(other, bids)[0].get("PhaseEncodingDirection", ""))
                          for other in sorted(run.parent.glob("*_dwi.nii*")) if other != run)
            linked_maps = intended or by_identifier
            if linked_maps and direction and not reverse and all(item["suffix"] == "epi" for item in linked_maps) \
                    and all(item["direction"] == direction for item in linked_maps):
                findings.append(Finding("WARN", "fmap_same_pe_as_dwi", str(run),
                                        "no reverse phase-encoding: the run and its field maps "
                                        f"{', '.join(sorted(item['name'] for item in linked_maps))} all have "
                                        f"PhaseEncodingDirection {direction}: TOPUP / DRBUDDI need a reversed one, "
                                        "expect no distortion correction", subject, session))
            if sdc_out is not None:
                same = any(item.code == "fmap_same_pe_as_dwi" and item.path == str(run) for item in findings)
                sdc_out[run] = (reverse or (bool(intended) and not same), reverse)
            if intended or reverse:  # IntendedFor field map, or a reverse phase-encoded DWI run (TOPUP / DRBUDDI)
                continue
            if by_identifier:
                same = any(item.code == "fmap_same_pe_as_dwi" and item.path == str(run) for item in findings)
                findings.append(Finding("WARN", "dwi_b0field_only_link", str(run),
                                        f"field map(s) {', '.join(sorted(item['name'] for item in by_identifier))} "
                                        "linked to this run only by B0FieldIdentifier / B0FieldSource, no "
                                        "IntendedFor: QSIPrep 1.1.1 finds field maps by IntendedFor only, expect no "
                                        "distortion correction; add IntendedFor in a working copy or accept no SDC"
                                        + (" (same phase encoding as the run: IntendedFor would not help either)"
                                           if same else ""), subject, session))
                continue
        names_own = any(f"/{datatype}/" in "/" + name for name in named)
        if not names_own and (named or datatype == "dwi"):
            # DWI: an ERROR only when the visit's field maps name DWI files but not this run (source DWI pre-flight)
            findings.append(Finding("WARN" if datatype == "func" else "INFO", "fmap_for_other_modality", str(run),
                                    "the visit's field maps name other data only; no distortion correction",
                                    subject, session))
        elif datatype == "func" and dwi_unlinked and all(dwi_unlinked):
            findings.append(Finding("WARN", "fmap_for_other_modality", str(run),
                                    "only DWI field maps (by name or .bvec) without any link: not for BOLD; "
                                    "no distortion correction", subject, session))
        else:
            findings.append(Finding("ERROR", "fmap_not_linked", str(run),
                                    "field maps in the visit, none linked by IntendedFor or B0FieldSource; "
                                    "distortion correction would be skipped silently", subject, session))
    return findings


def anatomy_findings(visit: Path, bids: Path, *, uses_t2w: bool, uses_flair: bool) -> list[Finding]:
    """Visit-level anatomy: several T1w, and T2w/FLAIR that recon-all would use for the pial surface."""
    anat = visit / "anat"
    subject = visit.name if visit.name.startswith("sub-") else visit.parent.name
    session = visit.name if visit.name.startswith("ses-") else ""
    findings: list[Finding] = []

    def images(suffix: str) -> list[Path]:
        return sorted(path for path in anat.glob(f"*_{suffix}.nii*") if path.name.endswith((".nii", ".nii.gz"))
                      and not path.name.startswith(".")) if anat.is_dir() else []
    t1w = images("T1w")
    if len(t1w) > 1:
        findings.append(Finding("WARN", "multiple_t1w", str(anat), ", ".join(path.name for path in t1w) +
                                "; fMRIPrep and QSIPrep average them into one anatomy, check that all are usable",
                                subject, session))

    def fine(path: Path) -> bool:
        try:
            return max(nifti_header(path)["voxel_size"]) < T2_USED_BELOW_MM
        except (OSError, EOFError, ValueError, struct.error):
            return False
    t2w = [path for path in images("T2w") if fine(path)] if uses_t2w else []
    if t2w:
        findings.append(Finding("WARN", "t2w_would_be_used", str(t2w[0]),
                                "recon-all -T2pial at this visit only; pass --ignore t2w to keep visits comparable",
                                subject, session))
    flair = [path for path in images("FLAIR") if fine(path)] if uses_flair else []
    if flair and not t2w:
        findings.append(Finding("WARN", "flair_would_be_used", str(flair[0]),
                                "recon-all -FLAIRpial at this visit only; pass --ignore flair", subject, session))
    return findings


def dwi_sidecar_findings(path: Path, bids: Path) -> list[Finding]:
    """QSIPrep reads the run's own sidecar for its eddy/TOPUP inputs; an inherited one alone fails late."""
    subject, session = bids_owner(path, bids)
    sidecar = path.with_name(path.name.removesuffix(".nii.gz").removesuffix(".nii") + ".json")
    if sidecar.is_file():
        return []
    return [Finding("ERROR", "no_run_sidecar", str(path), "the DWI has no JSON sidecar of its own; QSIPrep needs "
                    "one next to the image (write per-run sidecars in a copy of the BIDS tree)", subject, session)]


def _dwi_code(message: str) -> str:
    for key, code in (("missing gradient sidecar", "no_gradients"), ("no b0", "no_b0"),
                      ("entries for", "bval_count"), ("invalid diffusion gradients", "gradients_invalid"),
                      ("PhaseEncodingDirection", "no_phase_encoding"), ("b-vector", "bvec_norm"),
                      ("TotalReadoutTime", "no_readout_time"), ("BIDS metadata", "json_invalid")):
        if key in message:
            return code
    return _image_code(message)


def dwi_findings(path: Path, bids: Path) -> list[Finding]:
    """check_dwi results (errors and advisories) as coded findings, plus the run-sidecar rule."""
    subject, session = bids_owner(path, bids)
    notes: list[str] = []
    findings = [Finding("ERROR", _dwi_code(message), str(path), message.split(": ", 1)[-1], subject, session)
                for message in check_dwi(path, bids=bids, advisories=notes)]
    findings += [Finding("WARN", _dwi_code(message), str(path), message.split(": ", 1)[-1], subject, session)
                 for message in notes]
    return findings + dwi_sidecar_findings(path, bids) + _geometry(path, bids, subject, session)
