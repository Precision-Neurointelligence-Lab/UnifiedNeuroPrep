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
# ERROR codes that stop the route instead of leaving their visit out: the visit's kept run must still be processed
# once a person has removed the copy from the input (the route's reason gives DUPLICATE_RUN_FIX).
STOP_CODES = frozenset({"duplicate_run"})
DUPLICATE_RUN_FIX = ("keep the earlier run, make a working copy of the BIDS input without the copy (raw data stay "
                     "read only), repoint field-map IntendedFor entries that name it, point [project].bids at the "
                     "working copy, record the left-out run with ./run.sh review, and run again")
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
    """Runs of ONE visit and modality that hold the same scan twice.

    ERROR duplicate_run: the voxel data equal those of an earlier run of the visit (same header dimensions, data type
    and voxel size, then the first 4 MB, then every voxel byte). The earlier run (sorted file name, i.e. the lower run
    number) is the one to keep; the ERROR is on the later run only. It is in STOP_CODES: the route stops.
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
    findings = [Finding("ERROR", "duplicate_run", str(path), f"same voxel data as {earlier.name}: {DUPLICATE_RUN_FIX}",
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


def fieldmap_findings(visit: Path, bids: Path, runs: list[Path], datatype: str) -> list[Finding]:
    """Field-map links of the runs a route processes (fMRIPrep and QSIPrep skip SDC silently otherwise).

    A field map is used for a run when its IntendedFor names the run, or its B0FieldIdentifier equals the run's
    B0FieldSource. datatype is "func" or "dwi".
    """
    subject = visit.name if visit.name.startswith("sub-") else visit.parent.name
    session = visit.name if visit.name.startswith("ses-") else ""
    subject_dir = bids / subject
    findings: list[Finding] = []
    fmap = visit / "fmap"
    maps = []
    for sidecar in sorted(fmap.glob("*.json")) if fmap.is_dir() else []:
        try:
            data = json.loads(sidecar.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
        except (OSError, ValueError):
            continue  # reported by the JSON check
        targets, identifiers = _as_list(data.get("IntendedFor")), _as_list(data.get("B0FieldIdentifier"))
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
        maps.append((targets, identifiers))
    has_images = fmap.is_dir() and any(path.name.endswith((".nii", ".nii.gz")) for path in fmap.iterdir())
    if not has_images or not runs:
        return findings
    named = [_bids_target(target) for targets, _ in maps for target in targets]
    for run in runs:
        relative = {run.relative_to(subject_dir).as_posix(), run.relative_to(bids).as_posix()}
        metadata, _ = inherited_metadata(run, bids)
        sources = _as_list(metadata.get("B0FieldSource"))
        linked = any(name in relative for name in named) or any(
            identifier in sources for _, identifiers in maps for identifier in identifiers)
        if datatype == "dwi" and not linked:
            direction = metadata.get("PhaseEncodingDirection", "")
            for other in sorted((run.parent).glob("*_dwi.nii*")):
                opposite = inherited_metadata(other, bids)[0].get("PhaseEncodingDirection", "") if other != run else ""
                if direction and opposite and opposite.rstrip("-") == direction.rstrip("-") and opposite != direction:
                    linked = True  # reverse phase-encoded DWI run: TOPUP / DRBUDDI source
        if linked:
            continue
        names_own = any(f"/{datatype}/" in "/" + name for name in named)
        if not names_own and (named or datatype == "dwi"):
            # DWI: an ERROR only when the visit's field maps name DWI files but not this run (source DWI pre-flight)
            findings.append(Finding("WARN" if datatype == "func" else "INFO", "fmap_for_other_modality", str(run),
                                    "the visit's field maps name other data only; no distortion correction",
                                    subject, session))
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
