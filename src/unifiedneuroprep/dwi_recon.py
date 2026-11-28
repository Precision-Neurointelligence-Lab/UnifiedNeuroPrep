"""Per-scan QSIRecon reconstruction: shell scheme, spec choice, FreeSurfer ACT and output-based completion.

QSIRecon runs once per DWI session (--session-id) and reconstruction spec. With recon_spec = "auto" every
scan gets DSI Studio GQI, and shelled scans also get MRtrix with HSVS ACT: single-shell SS3T-CSD or
multi-shell MSMT-CSD, chosen from the scan's b-values. Scans without shells (almost every volume has its
own b-value) get GQI only: MRtrix CSD needs several directions per shell.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess

from .dwi_matrix import _session_file
from .inventory import Session
from .local import _container_command, _qsirecon_args, _run, resources, runtime
from .project import Project
from .images import image_identity

REPO = Path(__file__).resolve().parents[2]
SPEC_DIR = REPO / "pipelines/dwi/specs"
# DSI Studio GQI uses QSIRecon's built-in spec as the lab pipeline does. Its connectivity node needs --atlases,
# so QSIRecon gets these atlases; those matrices are not used (the route builds SC on the 13 registered atlases).
DSI_SPEC = "dsi_studio_gqi"
QSIRECON_ATLASES = ("4S156Parcels", "4S256Parcels", "4S456Parcels", "AAL116", "Gordon333Ext", "Brainnetome246Ext")
# QSIRecon 1.2.0 passes plot_reports to DSIStudioAtlasGraph, which rejects it, when --skip-odf-reports is set.
DSI_OLD = "DSIStudioAtlasGraph(num_threads=omp_nthreads, **params)"
DSI_NEW = ('DSIStudioAtlasGraph(num_threads=omp_nthreads, '
           '**{k: v for k, v in params.items() if k != "plot_reports"})')
SS3T_SPEC = SPEC_DIR / "mrtrix_singleshell_ss3t_ACT-hsvs.yaml"
MSMT_SPEC = SPEC_DIR / "mrtrix_multishell_msmt_ACT-hsvs.yaml"
# Built-in MRtrix names mapped to the shipped copies: no connectivity node (its connectome would use the
# unregistered atlas), and ACT-fast -> HSVS because the built-in "fast" five-tissue image is never built in
# QSIRecon 1.2.0.
BUILTIN_COPIES = {
    "mrtrix_singleshell_ss3t_ACT-hsvs": SS3T_SPEC,
    "mrtrix_singleshell_ss3t_ACT-fast": SS3T_SPEC,
    "mrtrix_multishell_msmt_ACT-hsvs": MSMT_SPEC,
    "mrtrix_multishell_msmt_ACT-fast": MSMT_SPEC,
}
UNSHELLED_MIN_DIRS = 6
UNSHELLED_FRACTION = 0.8
# ODF/peak report nodes fail without a display; the reconstruction itself is complete.
TOLERATED_CRASH = re.compile(r"plot_peaks|peaks_report|odf_report")
COMMAND_TOOLS = re.compile(r"dsi_studio|tckgen|tcksift2|tck2connectome|dwi2fod|dwi2response|mtnormalise|ss3t|"
                           r"5ttgen|select_gradients")
GRADIENT_OLD = "    # Check if it's a DSI protocol\n    score = silhouette_score(X, shells)\n"
GRADIENT_NEW = ("    if n_clusters >= len(bvals):  # UnifiedNeuroPrep patch: every volume has its own b-value\n"
                "        return \"non-shelled\"\n"
                "    if n_clusters < 2:  # UnifiedNeuroPrep patch: silhouette_score needs at least 2 labels\n"
                "        return \"singleshell\"\n") + GRADIENT_OLD


# ---------- shell scheme ----------

def read_bvals(paths: list[Path]) -> list[float]:
    values: list[float] = []
    for path in paths:
        values.extend(float(item) for item in path.read_text(encoding="utf-8").split())
    return values


def n_shells(values: list[float]) -> int:
    """Non-zero shells: b > 50 rounded to the nearest 100."""
    return len({int((value + 50) // 100) for value in values if value > 50})


def b_scheme(values: list[float]) -> str:
    """'shelled' when >= 80% of weighted volumes lie on rounded b-values with >= 6 volumes."""
    counts: dict[int, int] = {}
    for value in values:
        if value > 50:
            counts[int((value + 50) // 100)] = counts.get(int((value + 50) // 100), 0) + 1
    weighted = sum(counts.values())
    on_shells = sum(count for count in counts.values() if count >= UNSHELLED_MIN_DIRS)
    return "shelled" if not weighted or on_shells >= UNSHELLED_FRACTION * weighted else "unshelled"


def shell_class(values: list[float]) -> str:
    if b_scheme(values) == "unshelled":
        return "unshelled"
    return {0: "none", 1: "single"}.get(n_shells(values), "multi")


def raw_bvals(bids: Path, row: Session) -> list[Path]:
    return sorted((bids / row.participant_id / row.session_id / "dwi").glob("*_dwi.bval"))


def session_bvals(project: Project, row: Session, derivatives: Path) -> list[Path]:
    """Preprocessed b-values of the session; the raw ones before QSIPrep has run."""
    folder = derivatives / row.participant_id
    preprocessed = sorted(path for path in folder.rglob("*_desc-preproc_dwi.bval")
                          if _session_file(path, row) and "dwi" in path.parts) if folder.is_dir() else []
    return preprocessed or raw_bvals(project.bids, row)


def qsiprep_extra_args(project: Project, rows: list[Session]) -> list[str]:
    """One anatomical space per session, and SHORELine head motion for scans without shells."""
    args: list[str] = []
    if len({row.session_id for row in rows if row.session_id}) > 1:
        args += ["--subject-anatomical-reference", "sessionwise"]
    if project.dwi_unshelled_hmc_model != "eddy" and any(
            b_scheme(read_bvals(raw_bvals(project.bids, row))) == "unshelled" for row in rows):
        # eddy predicts each volume from the other directions of its shell and stops on such scans.
        args += ["--hmc-model", project.dwi_unshelled_hmc_model]
    return args


# ---------- specs ----------

def resolve_spec(spec: str) -> str:
    return str(BUILTIN_COPIES[spec]) if spec in BUILTIN_COPIES else spec


def _spec_text(spec: str) -> str:
    path = Path(spec)
    return spec + ("\n" + path.read_text(encoding="utf-8", errors="replace")
                   if spec.endswith((".json", ".yaml", ".yml")) and path.is_file() else "")


def spec_kind(spec: str) -> str:
    text = _spec_text(spec)
    name = Path(spec).name.lower()
    if name.startswith("mrtrix") or "MRTrix3" in text:
        return "mrtrix"
    if name.startswith("dsi_studio") or "DSI Studio" in text:
        return "dsi_studio"
    return "custom"


def needs_freesurfer(spec: str) -> bool:
    return "hsvs" in _spec_text(spec).lower()


def spec_label(spec: str) -> str:
    name = Path(spec).name
    for suffix in (".json", ".yaml", ".yml"):
        name = name.removesuffix(suffix)
    return name


def uses_freesurfer(project: Project) -> bool:
    if not project.recon_spec:
        return False
    if project.recon_spec == "auto":
        return "mrtrix" in (project.dwi_connectomes or ("dsi_studio", "mrtrix"))
    return needs_freesurfer(resolve_spec(project.recon_spec))


def recon_requirements(project: Project) -> list[str]:
    missing: list[str] = []
    spec = project.recon_spec
    if not spec:
        return missing
    if spec != "auto" and spec.endswith((".json", ".yaml", ".yml")) and not Path(spec).is_file():
        return [f"reconstruction spec file {spec}"]
    if project.dwi_connectomes and spec != "auto":
        kind = spec_kind(resolve_spec(spec))
        if "mrtrix" in project.dwi_connectomes and kind not in ("mrtrix", "custom"):
            missing.append("a MRtrix QSIRecon spec (or recon_spec = \"auto\") for the selected MRtrix connectome")
        if "dsi_studio" in project.dwi_connectomes and kind not in ("dsi_studio", "custom"):
            missing.append("dsi_studio_gqi, \"auto\" or a custom spec for the selected DSI Studio connectome")
    if uses_freesurfer(project):
        root = project.dwi_fs_subjects_dir
        smri_root = project.output / "smri/derivatives/sourcedata/freesurfer"
        if root is None:
            missing.append("FreeSurfer for MRtrix HSVS ACT: add smri to [project].modalities "
                           "or set [dwi].fs_subjects_dir")
        elif root == smri_root:
            if "smri" in project.modalities and "dwi" in project.modalities and \
                    project.modalities.index("smri") > project.modalities.index("dwi"):
                missing.append("list smri before dwi in [project].modalities (MRtrix ACT reuses its FreeSurfer)")
        elif not root.is_dir():
            missing.append(f"FreeSurfer subjects directory {root}")
    return missing


def recon_jobs(project: Project, row: Session, derivatives: Path) -> tuple[list[tuple[str, str]], dict]:
    """(kind, spec) reconstructions for one scan, and a plan record with the reasons."""
    bvals = session_bvals(project, row, derivatives)
    values = read_bvals(bvals)
    scheme = shell_class(values)
    plan: dict = {"participant": row.participant_id, "session": row.session_id,
                  "bval_files": [str(path) for path in bvals], "shells": n_shells(values),
                  "shell_scheme": scheme, "max_b": max(values) if values else None,
                  "recon_spec": project.recon_spec, "jobs": [], "skipped": []}
    jobs: list[tuple[str, str]] = []
    no_mrtrix = {"unshelled": "b-table without shells: MRtrix CSD needs shells (DSI Studio GQI only)",
                 "none": "no diffusion-weighted volume (b > 50)"}.get(scheme)
    if project.recon_spec == "auto":
        wanted = project.dwi_connectomes or ("dsi_studio", "mrtrix")
        if "dsi_studio" in wanted:
            jobs.append(("dsi_studio", DSI_SPEC))
        if "mrtrix" in wanted:
            if no_mrtrix:
                plan["skipped"].append({"kind": "mrtrix", "reason": no_mrtrix})
            else:
                jobs.append(("mrtrix", str(MSMT_SPEC if scheme == "multi" else SS3T_SPEC)))
    elif project.recon_spec:
        spec = resolve_spec(project.recon_spec)
        kind = spec_kind(spec)
        if kind == "mrtrix" and no_mrtrix:
            plan["skipped"].append({"kind": kind, "spec": spec, "reason": no_mrtrix})
        else:
            jobs.append((kind, spec))
    plan["jobs"] = [{"kind": kind, "spec": spec} for kind, spec in jobs]
    return jobs, plan


# ---------- FreeSurfer for ACT ----------

def fs_subject(root: Path, row: Session, *, visit_only: bool = False) -> Path | None:
    """The same lookup order as QSIRecon: session folder first, then the subject folder.

    visit_only: the sMRI route runs one fMRIPrep per visit and names FreeSurfer sub-X_ses-Y, so a sub-X folder
    there is from an older per-subject run (possibly averaged over visits) and is not used for a session.
    """
    names = ([f"{row.participant_id}_{row.session_id}"] if row.session_id else [])
    if not (visit_only and row.session_id):
        names.append(row.participant_id)
    return next((root / name for name in names if (root / name).is_dir()), None)


def _fingerprint(paths: list[Path]) -> list[list[object]]:
    return [[str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns] for path in paths]


def act_freesurfer(project: Project, row: Session, output: Path, image: str, engine: str,
                   threads: int, memory_mb: int | None) -> tuple[Path, dict]:
    """Check the HSVS five-tissue image; return the FreeSurfer folder QSIRecon should read."""
    root = project.dwi_fs_subjects_dir
    participant = row.participant_id + ("_" + row.session_id if row.session_id else "")
    smri_root = project.output / "smri/derivatives/sourcedata/freesurfer"
    subject_dir = fs_subject(root, row, visit_only=root == smri_root) if root else None
    if subject_dir is None:
        raise ValueError(f"MRtrix ACT needs FreeSurfer for {participant}: no {row.participant_id}"
                         f"{'_' + row.session_id if row.session_id else ''} folder in {root}")
    log = subject_dir / "scripts/recon-all.log"
    if log.is_file() and "finished without error" not in log.read_text(encoding="utf-8", errors="replace"):
        raise ValueError(f"FreeSurfer did not finish for {participant}: {log}")
    script = REPO / "pipelines/dwi/generic/check_5tt.py"
    sources = [script, *(subject_dir / "mri" / name for name in ("aparc+aseg.mgz", "aseg.mgz"))]
    missing = [str(path) for path in sources if not path.is_file()]
    if missing:
        raise ValueError(f"FreeSurfer output incomplete for {participant}: " + ", ".join(missing))
    fingerprint = _fingerprint(sources) + [["image", image_identity(image)]]
    act_dir = output / "freesurfer_act"
    result_file = act_dir / f"{participant}_5tt_check.json"
    record = output / "qc" / f"{participant}_act_5tt.json"
    if record.is_file() and result_file.is_file():
        previous = json.loads(record.read_text(encoding="utf-8"))
        result = json.loads(result_file.read_text(encoding="utf-8"))
        if previous.get("status") == "complete" and previous.get("inputs") == fingerprint and \
                result.get("status") == "complete" and Path(result["fs_subjects_dir"]).is_dir():
            return Path(result["fs_subjects_dir"]), result
    arguments = [str(script), "--subject-dir", str(subject_dir), "--fix-root", str(act_dir / participant),
                 "--out", str(result_file), "--threads", str(max(1, threads - 1))]
    mounts = tuple(path for path in (script, subject_dir.parent)
                   if output.resolve() not in path.resolve().parents)
    command = _container_command(engine, image, project.bids, output, None, arguments, entry="python",
                                 threads=threads, memory_mb=memory_mb, extra_mounts=mounts)
    record.parent.mkdir(parents=True, exist_ok=True)
    _run(command, output / "logs" / f"{participant}_act_5tt.log", record,
         {"modality": "dwi_act_5tt", "participant": participant, "inputs": fingerprint})
    result = json.loads(result_file.read_text(encoding="utf-8"))
    if result.get("status") != "complete":
        raise ValueError(f"five-tissue image check failed for {participant}: {result.get('error')}")
    return Path(result["fs_subjects_dir"]), result


# ---------- QSIRecon run ----------

def dsi_report_patch(project: Project, image: str, engine: str, output: Path) -> tuple[tuple[str, str], ...]:
    """Patched QSIRecon DSI Studio workflow that drops plot_reports for DSIStudioAtlasGraph (lab patch)."""
    return _module_patch(project, image, engine, output, "qsirecon.workflows.recon.dsi_studio", "dsi_studio.py",
                         DSI_OLD, DSI_NEW, "QSIRecon DSI Studio report patch not applicable; ODF reports stay on")


def _module_patch(project: Project, image: str, engine: str, output: Path, module: str, filename: str,
                  old: str, new: str, warning: str) -> tuple[tuple[str, str], ...]:
    folder = output / "work" / "qsirecon_patches" / hashlib.sha256(image.encode()).hexdigest()[:12]
    patched, meta = folder / filename, folder / (filename + ".json")
    if patched.is_file() and meta.is_file():
        return ((str(patched), json.loads(meta.read_text(encoding="utf-8"))["target"]),)
    code = (f"import sys, {module} as m; print(m.__file__); sys.stdout.write(open(m.__file__).read())")
    command = _container_command(engine, image, project.bids, output, None, ["-c", code], entry="python")
    result = subprocess.run(command, capture_output=True, text=True)
    target, _, source = result.stdout.partition("\n")
    if result.returncode != 0 or not target.strip().endswith(filename) or source.count(old) != 1:
        print("WARNING: " + warning, flush=True)
        return ()
    folder.mkdir(parents=True, exist_ok=True)
    pending = patched.with_name(patched.name + ".part")
    pending.write_text(source.replace(old, new), encoding="utf-8")
    pending.replace(patched)
    meta.write_text(json.dumps({"target": target.strip(), "image": image}) + "\n", encoding="utf-8")
    return ((str(patched), target.strip()),)


def gradient_patch(project: Project, image: str, engine: str, output: Path) -> tuple[tuple[str, str], ...]:
    """Patched QSIRecon shell classifier so scans without shells do not crash while the workflow is built."""
    folder = output / "work" / "qsirecon_patches" / hashlib.sha256(image.encode()).hexdigest()[:12]
    patched, meta = folder / "gradients.py", folder / "gradients.json"
    if patched.is_file() and meta.is_file():
        return ((str(patched), json.loads(meta.read_text(encoding="utf-8"))["target"]),)
    code = ("import sys, qsirecon.interfaces.gradients as g; print(g.__file__); "
            "sys.stdout.write(open(g.__file__).read())")
    command = _container_command(engine, image, project.bids, output, None, ["-c", code], entry="python")
    result = subprocess.run(command, capture_output=True, text=True)
    target, _, source = result.stdout.partition("\n")
    if result.returncode != 0 or not target.strip().endswith("gradients.py") or source.count(GRADIENT_OLD) != 1:
        print("WARNING: QSIRecon shell-scheme patch not applicable; a scan without shells may fail", flush=True)
        return ()
    folder.mkdir(parents=True, exist_ok=True)
    pending = patched.with_name(patched.name + ".part")
    pending.write_text(source.replace(GRADIENT_OLD, GRADIENT_NEW), encoding="utf-8")
    pending.replace(patched)
    meta.write_text(json.dumps({"target": target.strip(), "image": image}) + "\n", encoding="utf-8")
    return ((str(patched), target.strip()),)


def _crashes(root: Path) -> dict[str, tuple[int, int]]:
    return {str(path): (path.stat().st_mtime_ns, path.stat().st_size)
            for path in root.rglob("crash-*") if path.is_file()} if root.is_dir() else {}


def _one_or_none(paths: list[Path]) -> Path | None:
    return paths[0] if len(paths) == 1 else None


def recon_products(recon: Path, job_work: Path, row: Session, kind: str, participant: str,
                   act_required: bool) -> tuple[dict[str, str], list[str]]:
    """Outputs a later step reads; completion is judged by them, not by QSIRecon's exit code."""
    products: dict[str, str] = {}
    missing: list[str] = []
    found = lambda pattern: sorted(path for path in recon.rglob(pattern) if _session_file(path, row))  # noqa: E731
    in_work = lambda pattern: sorted(job_work.rglob(pattern)) if job_work.is_dir() else []  # noqa: E731
    if kind == "dsi_studio":
        fib = _one_or_none(found("*_model-gqi_dwimap.fib.gz"))
        trk = _one_or_none(found("*_model-gqi_streamlines.trk.gz")) or _one_or_none(in_work("*.trk.gz"))
        for label, path in (("GQI FIB", fib), ("DSI Studio tractogram", trk)):
            if path is None:
                missing.append(label)
            else:
                products[label] = str(path)
    elif kind == "mrtrix":
        weights = _one_or_none(found("*_model-sift2_streamlineweights.csv"))
        tck = (_one_or_none(found("*_model-ifod2_streamlines.tck.gz")) or
               _one_or_none([path for path in in_work("tracked.tck") if "track_ifod2" in path.parts]))
        for label, path in (("SIFT2 weights", weights), ("iFOD2 tractogram", tck)):
            if path is None:
                missing.append(label)
            else:
                products[label] = str(path)
        commands = recon / f"commands_{participant}.txt"
        text = commands.read_text(encoding="utf-8", errors="replace") if commands.is_file() else ""
        if act_required and not re.search(r"\btckgen\b[^\n]*\s-act\b", text):
            missing.append("tckgen with -act in the QSIRecon command log")
    return products, missing


def write_commands(recon: Path, job_work: Path, participant: str) -> Path:
    lines = set()
    for path in (job_work.rglob("command.txt") if job_work.is_dir() else []):
        lines.update(line.strip() for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
                     if COMMAND_TOOLS.search(line))
    destination = recon / f"commands_{participant}.txt"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("".join(line + "\n" for line in sorted(lines)), encoding="utf-8")
    return destination


def keep_streamlines(products: dict[str, str], kind: str) -> None:
    """Copy work-folder streamlines next to the reconstruction outputs so later steps find them there."""
    if kind == "dsi_studio" and "GQI FIB" in products and "DSI Studio tractogram" in products:
        fib, trk = Path(products["GQI FIB"]), Path(products["DSI Studio tractogram"])
        destination = fib.with_name(fib.name.removesuffix("_model-gqi_dwimap.fib.gz") +
                                    "_model-gqi_streamlines.trk.gz")
        if trk != destination:
            pending = destination.with_name(destination.name + ".part")
            shutil.copyfile(trk, pending)
            pending.replace(destination)
            products["DSI Studio tractogram"] = str(destination)
    if kind == "mrtrix" and products.get("iFOD2 tractogram", "").endswith("tracked.tck"):
        weights, tck = Path(products["SIFT2 weights"]), Path(products["iFOD2 tractogram"])
        destination = weights.with_name(weights.name.removesuffix("_model-sift2_streamlineweights.csv") +
                                        "_model-ifod2_streamlines.tck.gz")
        pending = destination.with_name(destination.name + ".part")
        with tck.open("rb") as source, gzip.open(pending, "wb") as target:
            shutil.copyfileobj(source, target)
        pending.replace(destination)
        products["iFOD2 tractogram"] = str(destination)


def run_recon_job(project: Project, row: Session, kind: str, spec: str, *, output: Path, derivatives: Path,
                  work: Path, license_file: Path | None, qsiprep_record: Path,
                  input_fingerprint: list, unshelled: bool) -> dict[str, str]:
    image = project.images["qsirecon"]
    engine = runtime(project, image)
    if not engine:
        raise ValueError("Docker or Apptainer is required for the QSIRecon image")
    threads, memory_mb = resources(project)
    subject = row.participant_id
    participant = subject + ("_" + row.session_id if row.session_id else "")
    label = spec_label(spec)
    recon = output / "reconstruction" / label
    work_name = f"{participant}_{label}_recon"
    job_work = work / work_name
    act_required = needs_freesurfer(spec)
    fs_dir, act = (act_freesurfer(project, row, output, image, engine, threads, memory_mb)
                   if act_required else (None, None))
    # Threads stay below the CPU budget: workers plus the main thread and the workflow engine.
    if kind == "dsi_studio":
        nprocs, omp = min(2, threads), max(1, (threads - 1) // 2)
    else:
        nprocs = omp = max(1, threads - 1)
    is_file = spec.endswith((".json", ".yaml", ".yml"))
    # Lab pipeline: the built-in GQI spec with --atlases, and --skip-odf-reports with the DSIStudioAtlasGraph patch
    # (without the patch the reports stay on); MRtrix never gets --skip-odf-reports (select_gradients rejects it).
    builtin_gqi = spec == DSI_SPEC
    dsi_patch = dsi_report_patch(project, image, engine, output) if builtin_gqi else ()
    skip_odf = builtin_gqi and bool(dsi_patch)
    args = _qsirecon_args(spec, derivatives, recon, subject, work, nprocs, memory_mb, license_file,
                          session=row.session_id or None, output_resolution=project.dwi_output_resolution,
                          fs_subjects_dir=fs_dir, skip_odf_reports=skip_odf, omp_threads=omp,
                          work_name=work_name, atlases=QSIRECON_ATLASES if builtin_gqi else ())
    shell_patch = gradient_patch(project, image, engine, output) if unshelled else ()
    patches = tuple(dsi_patch) + tuple(shell_patch)
    mounts = [Path(spec)] if is_file and output.resolve() not in Path(spec).resolve().parents else []
    if fs_dir and output.resolve() not in fs_dir.resolve().parents:
        mounts.append(fs_dir)
    recon.mkdir(parents=True, exist_ok=True)
    command = _container_command(engine, image, project.bids, output, license_file, args,
                                 threads=threads, memory_mb=memory_mb, extra_mounts=tuple(mounts),
                                 writable_mounts=(work,) if work != output / "work" else (),
                                 file_mounts=patches, bids_roots=(derivatives,))
    status = output / "qc" / f"{participant}_{label}_qsirecon.json"
    inputs = [*input_fingerprint, ["session", row.session_id], ["spec", spec], ["image", image_identity(image)],
              ["qsiprep_record", qsiprep_record.stat().st_mtime_ns],
              ["output_resolution", project.dwi_output_resolution],
              ["fs_subjects_dir", str(fs_dir) if fs_dir else None], ["skip_odf_reports", skip_odf],
              ["shell_patch", bool(shell_patch)], ["dsi_report_patch", bool(dsi_patch)]]
    if is_file:
        inputs.extend(_fingerprint([Path(spec)]))
    previous = json.loads(status.read_text(encoding="utf-8")) if status.is_file() else {}
    products, missing = recon_products(recon, job_work, row, kind, participant, act_required)
    if previous.get("status") == "complete" and previous.get("inputs") == inputs and not missing:
        return products
    detail = {"modality": "qsirecon", "participant": participant, "kind": kind, "spec": spec,
              "threads": nprocs, "omp_threads": omp, "memory_mb": memory_mb, "qc_reports": str(recon),
              "inputs": inputs, "fs_subjects_dir": str(fs_dir) if fs_dir else None,
              "act_5tt": act, "shell_patch": [target for _, target in shell_patch],
              "dsi_report_patch": [target for _, target in dsi_patch]}
    before = _crashes(recon)
    error: RuntimeError | None = None
    try:
        _run(command, output / "logs" / f"{participant}_{label}_qsirecon.log", status, detail)
    except RuntimeError as exc:
        error = exc
    write_commands(recon, job_work, participant)
    crashes = sorted(path for path, stamp in _crashes(recon).items()
                     if before.get(path) != stamp and not TOLERATED_CRASH.search(
                         Path(path).name + Path(path).read_text(encoding="utf-8", errors="replace")[:4000]))
    products, missing = recon_products(recon, job_work, row, kind, participant, act_required)
    if crashes or missing or (error and kind == "custom"):
        detail.update(status="failed", missing_products=missing, crash_files=crashes)
        status.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
        reason = ", ".join(missing) or (f"{len(crashes)} Nipype crash file(s)" if crashes else str(error))
        raise ValueError(f"QSIRecon {label} incomplete for {participant}: {reason}; see {status}")
    keep_streamlines(products, kind)
    detail.update(status="complete", products=products)
    if error:
        detail["exit_code_ignored"] = "QSIRecon exited non-zero, but every required output exists " \
                                      "(report nodes fail without a display)"
    status.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
    return products


def run_subject_recon(project: Project, rows: list[Session], *, output: Path, derivatives: Path, work: Path,
                      license_file: Path | None, qsiprep_record: Path,
                      input_fingerprint: list) -> list[tuple[Session, list[str]]]:
    """Reconstruct every DWI session of one subject; return the reconstruction kinds per session."""
    built = []
    for row in rows:
        jobs, plan = recon_jobs(project, row, derivatives)
        participant = row.participant_id + ("_" + row.session_id if row.session_id else "")
        plan_file = output / "qc" / f"{participant}_dwi_recon_plan.json"
        plan_file.parent.mkdir(parents=True, exist_ok=True)
        plan_file.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        kinds = []
        for kind, spec in jobs:
            run_recon_job(project, row, kind, spec, output=output, derivatives=derivatives, work=work,
                          license_file=license_file, qsiprep_record=qsiprep_record,
                          input_fingerprint=input_fingerprint, unshelled=plan["shell_scheme"] == "unshelled")
            kinds.append(kind)
        built.append((row, kinds))
    return built
