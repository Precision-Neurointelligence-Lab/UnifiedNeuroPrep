"""./run.sh images: list, fetch and build, tested with fake `apptainer` and `docker` executables on PATH.

No real pulls or builds, no network (registry queries are off or mocked) and no Slurm."""
import contextlib
import gzip
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep import cli, images
from unifiedneuroprep.doctor import WARN, run_doctor

REPO = Path(__file__).resolve().parents[1]

FAKE_APPTAINER = r"""#!/bin/bash
# Fake apptainer: logs each call; pull/build write a minimal SIF header unless FAKE_* asks for a failure.
echo "$*" >> "$FAKE_LOG"
case "$1" in
  --version) echo "apptainer version 9.9.9-fake"; exit 0 ;;
  pull)
    echo "${APPTAINER_CACHEDIR:-unset}|${APPTAINER_TMPDIR:-unset}" >> "$FAKE_LOG.env"
    if [ -n "$FAKE_PULL_FAIL" ]; then echo "FATAL: While making image from oci registry: $FAKE_PULL_FAIL" >&2; exit 255; fi
    printf '#!/usr/bin/env run-singularity\n' > "$2"; printf 'SIF_MAGIC fake image %s\n' "$3" >> "$2"; exit 0 ;;
  build)
    shift
    if [ "$1" = --fakeroot ]; then
      shift
      if [ "$FAKE_BUILD" = deny-all ]; then echo "FATAL: could not use fakeroot: no mapping entry found in /etc/subuid" >&2; exit 255; fi
    elif [ "$FAKE_BUILD" = deny ] || [ "$FAKE_BUILD" = deny-all ]; then
      echo "FATAL: You must be the root user, however you can use --remote or --fakeroot to build" >&2; exit 255
    fi
    [ -f "$2" ] || { echo "no definition $2" >&2; exit 1; }
    cp "$2" "$FAKE_LOG.def"; pwd > "$FAKE_LOG.cwd"
    printf '#!/usr/bin/env run-singularity\nSIF_MAGIC built\n' > "$1"; exit 0 ;;
esac
echo "unexpected: $*" >&2; exit 3
"""

FAKE_DOCKER = r"""#!/bin/bash
# Fake docker: daemon up unless FAKE_DOCKER_DOWN; images "exist" once pulled (state file).
echo "$*" >> "$FAKE_LOG"
case "$1" in
  --version) echo "Docker version 99.0-fake"; exit 0 ;;
  info) [ -z "$FAKE_DOCKER_DOWN" ] && { echo "27.0"; exit 0; }; exit 1 ;;
  image) grep -qxF "$3" "$FAKE_LOG.pulled" 2>/dev/null || exit 1
         echo "[{\"Id\": \"sha256:abc123def4567890\", \"RepoDigests\": [\"$3@sha256:feed\"], \"Size\": 1234}]"; exit 0 ;;
  pull) echo "$2" >> "$FAKE_LOG.pulled"; echo "Status: Downloaded newer image for $2"; exit 0 ;;
esac
echo "unexpected: $*" >&2; exit 3
"""

CONFIG = """# Study configuration (comments must survive --write-config)
[project]
name = "Toy"
bids = "bids"
output = "out"
modalities = ["smri", "dwi"]

[execution]
backend = "local"
container_runtime = "{runtime}"
memory_gb = 32
{extra}
[images]
# Route images below; keep this comment.
fmriprep = "{fmriprep}" # fMRIPrep for sMRI
qsiprep = "docker://pennlinc/qsiprep:1.1.1"   # QSIPrep, trailing comment
# flair_regional = "/somewhere/regional.sif"

[tools]
fs_license = "license.txt"
"""


def _nifti(path: Path, volumes: int = 1) -> None:
    header = bytearray(352)
    struct.pack_into("<I", header, 0, 348)
    struct.pack_into("<8h", header, 40, 4 if volumes > 1 else 3, 10, 10, 10, volumes, 1, 1, 1)
    struct.pack_into("<8f", header, 76, 1, 1, 1, 1, 2, 1, 1, 1)
    struct.pack_into("<2h", header, 252, 1, 0)
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wb") as stream:
        stream.write(header)


def _write_exe(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class ImagesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        bids = self.root / "bids"
        _nifti(bids / "sub-01" / "anat" / "sub-01_T1w.nii.gz")
        _nifti(bids / "sub-01" / "dwi" / "sub-01_dwi.nii.gz", volumes=7)
        (bids / "sub-01" / "dwi" / "sub-01_dwi.bval").write_text("0 1000 1000 1000 1000 1000 1000\n")
        (bids / "sub-01" / "dwi" / "sub-01_dwi.bvec").write_text("0 1 0 0 1 0 0\n0 0 1 0 0 1 0\n"
                                                                  "0 0 0 1 0 0 1\n")
        (bids / "sub-01" / "dwi" / "sub-01_dwi.json").write_text('{"PhaseEncodingDirection": "j-", '
                                                                  '"TotalReadoutTime": 0.05}')
        (bids / "dataset_description.json").write_text('{"Name": "Toy", "BIDSVersion": "1.8.0"}')
        (self.root / "license.txt").write_text("license")
        # PATH holds only the fakes and the few tools they call, so a real apptainer or docker can never run.
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for tool in ("cp", "grep", "cat"):
            os.symlink(shutil.which(tool), self.bin / tool)
        self.log = self.root / "calls.log"
        self.config = self.root / "project.toml"
        # Fixed container cache/temp folders outside the image cache, so the host's own APPTAINER_* settings
        # (set on many clusters, unset on CI runners) never change what a test sees; tests of the defaults blank them.
        self.env = {"PATH": str(self.bin), "FAKE_LOG": str(self.log),
                    "APPTAINER_CACHEDIR": str(self.root / "apptainer-cache"),
                    "APPTAINER_TMPDIR": str(self.root / "apptainer-tmp"),
                    "SINGULARITY_CACHEDIR": "", "SINGULARITY_TMPDIR": ""}
        for name in ("apptainer", "singularity", "docker", "sbatch"):
            found = shutil.which(name, path=self.env["PATH"])
            self.assertIsNone(found, f"real {name} reachable in the test PATH")
        # The host must not decide the outcome: a run inside a Slurm job (SLURM_JOB_ID set) or on a small
        # allocation (< 8 GiB) would otherwise block routes. Tests that need a job set SLURM_JOB_ID themselves.
        host_env = patch.dict(os.environ)
        host_env.start()
        self.addCleanup(host_env.stop)
        for name in [k for k in os.environ if k.startswith(("SLURM_", "SBATCH_"))]:
            del os.environ[name]
        memory = patch("unifiedneuroprep.local._available_memory_gb", return_value=64.0)
        memory.start()
        self.addCleanup(memory.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def tools(self, *names):
        for name in names:
            _write_exe(self.bin / name, FAKE_APPTAINER if name == "apptainer" else FAKE_DOCKER)

    def write(self, runtime="apptainer", fmriprep="docker://nipreps/fmriprep:25.1.3", extra="", modalities=None):
        text = CONFIG.format(runtime=runtime, fmriprep=fmriprep, extra=extra)
        if modalities:
            text = text.replace('modalities = ["smri", "dwi"]', f"modalities = {json.dumps(modalities)}")
        self.config.write_text(text)

    def cli(self, *argv, env=None, network=False):
        """Run the CLI with the fake PATH; the registry query fails the test unless network=True (then it is
        answered with "not obtainable", still without any network access)."""
        out, err = io.StringIO(), io.StringIO()
        registry = {"return_value": None} if network else {"side_effect": AssertionError("network used")}
        with patch.dict(os.environ, {**self.env, **(env or {})}), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err), patch("unifiedneuroprep.images.registry_info", **registry):
            code = cli.main(list(argv))
        return code, out.getvalue() + err.getvalue()

    def calls(self):
        return self.log.read_text().splitlines() if self.log.is_file() else []

    # ---------------------------------------------------------------- Apptainer

    def test_dry_run_prints_commands_paths_and_space_and_changes_nothing(self):
        self.tools("apptainer")
        self.write()
        code, out = self.cli("images", "fetch", str(self.config), "--dry-run", "--offline")
        self.assertEqual(code, 0, out)
        cache = self.root / "out" / "images"
        self.assertIn("Dry run", out)
        self.assertIn(f"apptainer pull {cache}/.fmriprep_25.1.3.partial-", out)
        self.assertIn("docker://nipreps/fmriprep:25.1.3", out)
        self.assertIn(f"then rename to {cache / 'fmriprep_25.1.3.sif'}", out)
        self.assertIn(str(cache / "qsiprep_1.1.1.sif"), out)
        self.assertRegex(out, r"cache .*out/images \(\d")  # free space of the cache folder
        self.assertIn("APPTAINER_CACHEDIR", out)
        self.assertIn("Space needed: unknown", out)
        self.assertFalse((self.root / "out").exists(), "dry run must not create the cache")
        self.assertEqual([c for c in self.calls() if not c.startswith("--version")], [])

    def test_unset_apptainer_folders_point_into_the_image_cache(self):
        self.tools("apptainer")
        self.write(modalities=["smri"])
        blank = {"APPTAINER_CACHEDIR": "", "APPTAINER_TMPDIR": "", "SINGULARITY_CACHEDIR": "", "SINGULARITY_TMPDIR": ""}
        cache = self.root / "out" / "images"
        with patch("unifiedneuroprep.images.free_bytes", return_value=5 * 1024**3):  # small /tmp: move it
            code, out = self.cli("images", "fetch", str(self.config), "--offline", env=blank)
        self.assertEqual(code, 0, out)
        env_log = Path(str(self.log) + ".env").read_text().splitlines()
        self.assertEqual(env_log, [f"{cache / '.apptainer' / 'cache'}|{cache / '.apptainer' / 'tmp'}"])
        self.assertTrue((cache / ".apptainer" / "tmp").is_dir())

    def test_large_system_tmp_is_kept_for_unpacking(self):
        self.tools("apptainer")
        self.write(modalities=["smri"])
        blank = {"APPTAINER_CACHEDIR": "", "APPTAINER_TMPDIR": "", "SINGULARITY_CACHEDIR": "", "SINGULARITY_TMPDIR": ""}
        cache = self.root / "out" / "images"
        with patch("unifiedneuroprep.images.free_bytes", return_value=500 * 1024**3):
            code, out = self.cli("images", "fetch", str(self.config), "--offline", env=blank)
        self.assertEqual(code, 0, out)
        self.assertEqual(Path(str(self.log) + ".env").read_text().splitlines(),
                         [f"{cache / '.apptainer' / 'cache'}|unset"])
        self.assertFalse((cache / ".apptainer" / "tmp").exists())

    def test_user_apptainer_folders_are_kept(self):
        self.tools("apptainer")
        self.write(modalities=["smri"])
        mine = {"APPTAINER_CACHEDIR": str(self.root / "mycache"), "APPTAINER_TMPDIR": str(self.root / "mytmp")}
        code, out = self.cli("images", "fetch", str(self.config), "--offline", env=mine)
        self.assertEqual(code, 0, out)
        self.assertEqual(Path(str(self.log) + ".env").read_text().splitlines(),
                         [f"{self.root / 'mycache'}|{self.root / 'mytmp'}"])
        self.assertFalse((self.root / "out" / "images" / ".apptainer").exists())

    def test_dry_run_estimate_from_registry(self):
        self.tools("apptainer")
        self.write()
        out = io.StringIO()
        with patch.dict(os.environ, self.env), contextlib.redirect_stdout(out), \
                patch("unifiedneuroprep.images.registry_info", return_value={"digest": "sha256:aa", "size": 3 * 1024**3}):
            code = cli.main(["images", "fetch", str(self.config), "--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("Space needed: about 6.0 GiB to download", out.getvalue())

    def test_fetch_pulls_to_temporary_name_renames_and_records(self):
        self.tools("apptainer")
        self.write()
        code, out = self.cli("images", "fetch", str(self.config), "--offline")
        self.assertEqual(code, 0, out)
        cache = self.root / "out" / "images"
        sif = cache / "fmriprep_25.1.3.sif"
        pulls = [line.split() for line in self.calls() if line.startswith("pull ")]
        self.assertEqual(len(pulls), 2)
        temporary = Path(pulls[0][1])
        self.assertTrue(temporary.name.startswith(".fmriprep_25.1.3.partial-"), temporary)
        self.assertEqual(temporary.parent, cache)
        self.assertEqual(pulls[0][2], "docker://nipreps/fmriprep:25.1.3")
        self.assertFalse(temporary.exists())
        self.assertTrue(sif.is_file())
        sidecar = (cache / "fmriprep_25.1.3.sif.sha256").read_text()
        self.assertEqual(sidecar, f"{images.sha256_file(sif)}  fmriprep_25.1.3.sif\n")
        record = json.loads((cache / "fmriprep_25.1.3.sif.json").read_text())
        self.assertEqual(record["source"], "docker://nipreps/fmriprep:25.1.3")
        self.assertEqual(record["tag"], "25.1.3")
        self.assertEqual(record["size_bytes"], sif.stat().st_size)
        self.assertIn("9.9.9-fake", record["tool_version"])
        self.assertIn("date", record)
        self.assertEqual(sorted(p.name for p in cache.iterdir() if p.name.startswith(".")), [])
        # Without --write-config the lines to paste are printed and project.toml is unchanged.
        self.assertIn(f'fmriprep = "{sif}"', out)
        self.assertIn("--write-config", out)
        self.assertIn("docker://nipreps/fmriprep:25.1.3", self.config.read_text())

    def test_skip_when_verified_copy_exists_and_verify_detects_change(self):
        self.tools("apptainer")
        self.write()
        self.assertEqual(self.cli("images", "fetch", str(self.config), "--offline")[0], 0)
        before = len(self.calls())
        code, out = self.cli("images", "fetch", str(self.config), "--offline", "--verify")
        self.assertEqual(code, 0, out)
        self.assertEqual([c for c in self.calls()[before:] if c.startswith("pull")], [])
        self.assertIn("verified record; not pulled again", out)
        # A copy whose record no longer matches is pulled again.
        sif = self.root / "out" / "images" / "fmriprep_25.1.3.sif"
        with sif.open("ab") as stream:
            stream.write(b"changed")
        before = len(self.calls())
        self.assertEqual(self.cli("images", "fetch", str(self.config), "--offline", "--route", "smri")[0], 0)
        self.assertEqual(len([c for c in self.calls()[before:] if c.startswith("pull")]), 1)

    def test_write_config_keeps_comments_and_other_text(self):
        self.tools("apptainer")
        self.write()
        original = self.config.read_text()
        code, out = self.cli("images", "fetch", str(self.config), "--offline", "--write-config")
        self.assertEqual(code, 0, out)
        cache = self.root / "out" / "images"
        text = self.config.read_text()
        self.assertIn(f'fmriprep = "{cache / "fmriprep_25.1.3.sif"}" # fMRIPrep for sMRI\n', text)
        self.assertIn(f'qsiprep = "{cache / "qsiprep_1.1.1.sif"}"   # QSIPrep, trailing comment\n', text)
        changed = [(a, b) for a, b in zip(original.splitlines(), text.splitlines()) if a != b]
        self.assertEqual(len(changed), 2)
        self.assertEqual(len(original.splitlines()), len(text.splitlines()))
        for keep in ("# Study configuration", "# Route images below; keep this comment.",
                     '# flair_regional = "/somewhere/regional.sif"', 'fs_license = "license.txt"'):
            self.assertIn(keep, text)
        self.assertEqual((self.root / "project.toml.bak").read_text(), original)
        # The doctor now finds local files.
        with patch.dict(os.environ, self.env):
            report = run_doctor(self.config, registry=False)
        image = [c for c in report["checks"] if c["name"] == "Image fmriprep"][0]
        self.assertEqual(image["status"], "OK", image)

    def test_failed_pull_exit_code_hint_and_no_partial_file(self):
        self.tools("apptainer")
        self.write()
        code, out = self.cli("images", "fetch", str(self.config), "--offline",
                             env={"FAKE_PULL_FAIL": "write /x: no space left on device"})
        self.assertEqual(code, 1)
        self.assertIn("apptainer pull failed (no space", out)
        self.assertIn("APPTAINER_TMPDIR", out)
        self.assertIn("2 image(s) failed", out)
        cache = self.root / "out" / "images"
        self.assertEqual(list(cache.iterdir()), [])
        code, out = self.cli("images", "fetch", str(self.config), "--offline", "--route", "dwi",
                             env={"FAKE_PULL_FAIL": "dial tcp: lookup registry-1.docker.io: no such host"})
        self.assertEqual(code, 1)
        self.assertIn("(no network", out)

    def test_missing_apptainer_and_missing_local_file(self):
        self.tools("apptainer")
        self.write(fmriprep=str(self.root / "missing.sif"))
        code, out = self.cli("images", "fetch", str(self.config), "--offline", "--route", "fmriprep")
        self.assertEqual(code, 1)
        self.assertIn("file not found", out)
        (self.bin / "apptainer").unlink()
        self.write()
        code, out = self.cli("images", "fetch", str(self.config), "--offline")
        self.assertEqual(code, 0)  # every route is blocked by the missing runtime: nothing to fetch, reason shown
        self.assertIn("blocked: missing: Docker or Apptainer", out)
        code, out = self.cli("images", "fetch", str(self.config), "--offline", "--route", "smri")
        self.assertEqual(code, 1)
        self.assertIn("no container runtime found", out)
        self.assertIn("Apptainer", out)

    def test_route_filter_and_unknown_route(self):
        self.tools("apptainer")
        self.write()
        code, out = self.cli("images", "fetch", str(self.config), "--offline", "--dry-run", "--route", "dwi")
        self.assertEqual(code, 0)
        self.assertNotIn("fmriprep", out)
        code, out = self.cli("images", "fetch", str(self.config), "--route", "eeg")
        self.assertEqual(code, 2)
        self.assertIn("no image for it", out)

    def test_cache_inside_input_is_refused(self):
        self.tools("apptainer")
        self.write()
        code, out = self.cli("images", "fetch", str(self.config), "--dry-run", "--offline",
                             "--cache", str(self.root / "bids" / "images"))
        self.assertEqual(code, 2)
        self.assertIn("inside the input", out)

    def test_list_is_read_only_and_shows_hash_after_fetch(self):
        self.tools("apptainer")
        local = self.root / "fmriprep.sif"
        local.write_bytes(b"#!/usr/bin/env run-singularity\nSIF_MAGIC local")
        self.write(fmriprep=str(local))
        code, out = self.cli("images", "list", str(self.config))
        self.assertEqual(code, 0, out)
        self.assertIn("[local file]", out)
        self.assertIn("present, readable", out)
        self.assertIn("not recorded (--hash computes it)", out)
        self.assertIn("[registry name]", out)
        self.assertIn("qsiprep_1.1.1.sif", out)
        self.assertFalse((self.root / "out").exists())
        code, out = self.cli("images", "list", str(self.config), "--hash", "--json")
        rows = {row["name"]: row for row in json.loads(out)["images"]}
        self.assertEqual(rows["fmriprep"]["sha256"], images.sha256_file(local))
        self.assertEqual(rows["qsiprep"]["kind"], "registry")
        self.assertFalse(rows["qsiprep"]["present"])
        self.cli("images", "fetch", str(self.config), "--offline")
        code, out = self.cli("images", "list", str(self.config))
        self.assertIn("fetched (verified record)", out)
        sif = self.root / "out" / "images" / "qsiprep_1.1.1.sif"
        self.assertIn(images.sha256_file(sif), out)

    def test_doctor_warns_with_fetch_hint_without_network(self):
        self.tools("apptainer")
        self.write()
        with patch.dict(os.environ, self.env), \
                patch("unifiedneuroprep.images.registry_info", side_effect=AssertionError("network")):
            report = run_doctor(self.config, registry=False)
        check = [c for c in report["checks"] if c["name"] == "Image fmriprep"][0]
        self.assertEqual(check["status"], WARN)
        self.assertIn(f"./run.sh images fetch {self.config}", check["fix"])
        self.cli("images", "fetch", str(self.config), "--offline")
        with patch.dict(os.environ, self.env):
            report = run_doctor(self.config, registry=False)
        check = [c for c in report["checks"] if c["name"] == "Image fmriprep"][0]
        self.assertEqual(check["status"], WARN)
        self.assertIn("a local copy exists", check["detail"])
        self.assertIn("--write-config", check["fix"])

    # ---------------------------------------------------------------- on demand

    def drop_dwi(self):
        for path in sorted((self.root / "bids" / "sub-01" / "dwi").iterdir()):
            path.unlink()
        (self.root / "bids" / "sub-01" / "dwi").rmdir()

    def test_fetch_only_images_of_routes_that_will_run(self):
        self.tools("apptainer")
        self.drop_dwi()
        self.write(modalities=["smri", "dwi", "eeg"], extra="")
        with self.config.open("a") as stream:
            stream.write('\n[eeg]\nruntime = "python"\n')
        code, out = self.cli("images", "fetch", str(self.config), "--offline")
        self.assertEqual(code, 0, out)
        pulls = [line for line in self.calls() if line.startswith("pull ")]
        self.assertEqual(len(pulls), 1, pulls)
        self.assertIn("docker://nipreps/fmriprep:25.1.3", pulls[0])
        self.assertIn("skip  qsiprep          not needed now (dwi: no eligible BIDS sessions)", out)
        self.assertNotIn("eeg", out.replace("[eeg]", ""))  # EEG on host Python needs no image
        code, out = self.cli("images", "list", str(self.config), "--json")
        rows = {row["name"]: row for row in json.loads(out)["images"]}
        self.assertEqual(set(rows), {"fmriprep", "qsiprep"})
        self.assertTrue(rows["fmriprep"]["needed"])
        self.assertFalse(rows["qsiprep"]["needed"])
        self.assertEqual(rows["qsiprep"]["need_reasons"], ["dwi: no eligible BIDS sessions"])
        code, out = self.cli("images", "list", str(self.config))
        self.assertIn("needed      no (dwi: no eligible BIDS sessions)", out)
        self.assertIn("needed      yes (smri: 1 of 1 unit(s) to process)", out)
        # An explicit --route fetches a route's images even when it is not needed now.
        code, out = self.cli("images", "fetch", str(self.config), "--offline", "--route", "dwi")
        self.assertEqual(code, 0, out)
        self.assertEqual(len([line for line in self.calls() if line.startswith("pull ")]), 2)

    def test_complete_routes_need_nothing(self):
        self.tools("apptainer")
        self.write()
        with patch("unifiedneuroprep.scheduler.unit_complete", return_value=True):
            code, out = self.cli("images", "fetch", str(self.config), "--offline")
        self.assertEqual(code, 0, out)
        self.assertIn("outputs already complete (1 unit(s))", out)
        self.assertIn("Nothing to fetch", out)
        self.assertEqual([line for line in self.calls() if line.startswith("pull")], [])

    def test_plan_and_doctor_name_only_needed_missing_images_with_route_command(self):
        self.tools("apptainer")
        self.drop_dwi()
        self.write()
        code, out = self.cli("plan", str(self.config))
        self.assertIn("images: not available locally yet", out)
        self.assertIn(f"get them with: ./run.sh images fetch {self.config} --route smri\n", out)
        self.assertNotIn("qsiprep (", out)
        with patch.dict(os.environ, self.env):
            report = run_doctor(self.config, registry=False)
        checks = {c["name"]: c for c in report["checks"]}
        self.assertEqual(checks["Image fmriprep"]["status"], WARN)
        self.assertIn(f"./run.sh images fetch {self.config} --route smri --write-config",
                      checks["Image fmriprep"]["fix"])
        self.assertEqual(checks["Image qsiprep"]["status"], "INFO")
        self.assertIn("not needed now (dwi: no eligible BIDS sessions)", checks["Image qsiprep"]["detail"])
        self.cli("images", "fetch", str(self.config), "--offline", "--write-config")
        code, out = self.cli("plan", str(self.config))
        self.assertNotIn("images:", out)

    # ---------------------------------------------------------------- automatic fetch in run (opt-in)

    def run_slurm(self, *extra_args, env=None):
        """./run.sh run with the Slurm backend; submit_project is replaced by a recorder (no Slurm)."""
        _write_exe(self.bin / "sbatch", '#!/bin/bash\necho "sbatch $*" >> "$FAKE_LOG"; echo 1\n')
        seen = []

        def submit(project, config, stages, rows, **kwargs):
            seen.append({"images": dict(project.images), "pulls": len([c for c in self.calls()
                                                                        if c.startswith("pull ")])})
            return {"finish": "1"}

        with patch("unifiedneuroprep.scheduler.submit_project", side_effect=submit), \
                patch("unifiedneuroprep.scheduler.render_project", return_value=None):
            code, out = self.cli("run", str(self.config), *extra_args, network=True,
                                 env={"UNIFIEDNEUROPREP_BACKEND": "slurm", **(env or {})})
        return code, out, seen

    def test_auto_fetch_is_off_by_default(self):
        self.tools("apptainer")
        self.write()
        code, out, seen = self.run_slurm()
        self.assertEqual(code, 0, out)
        self.assertEqual(len(seen), 1)
        self.assertEqual([c for c in self.calls() if c.startswith("pull")], [])
        self.assertIn("get them with: ./run.sh images fetch", out)  # plan names the missing images

    def test_auto_fetch_key_fetches_needed_images_before_submission(self):
        self.tools("apptainer")
        self.drop_dwi()
        self.write(extra="auto_fetch_images = true\n")
        code, out, seen = self.run_slurm()
        self.assertEqual(code, 0, out)
        sif = self.root / "out" / "images" / "fmriprep_25.1.3.sif"
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0]["pulls"], 1)  # fetched before submit_project was called
        self.assertEqual(seen[0]["images"]["fmriprep"], str(sif))  # jobs use the local copy
        self.assertEqual(seen[0]["images"]["qsiprep"], "docker://pennlinc/qsiprep:1.1.1")  # dwi not needed
        self.assertIn("images: fetching before this run: fmriprep", out)
        self.assertIn(f'fmriprep = "{sif}"', self.config.read_text())

    def test_auto_fetch_failure_stops_before_any_submission(self):
        self.tools("apptainer")
        self.write()
        code, out, seen = self.run_slurm("--fetch-images", env={"FAKE_PULL_FAIL": "disk quota exceeded"})
        self.assertEqual(code, 1, out)
        self.assertEqual(seen, [])
        self.assertFalse(any(c.startswith("sbatch") for c in self.calls()))
        self.assertIn("nothing was started or submitted", out)
        self.assertIn("(no space", out)

    def test_auto_fetch_dry_run_fetches_nothing(self):
        self.tools("apptainer")
        self.write(extra="auto_fetch_images = true\n")
        code, out, seen = self.run_slurm("--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("images: would fetch before this run", out)
        self.assertEqual([c for c in self.calls() if c.startswith("pull")], [])
        self.assertFalse((self.root / "out" / "images").exists())

    def test_auto_fetch_skipped_inside_a_job(self):
        self.tools("apptainer")
        self.write(extra="auto_fetch_images = true\n")
        code, out, seen = self.run_slurm(env={"SLURM_JOB_ID": "42"})
        self.assertIn("automatic fetch skipped inside a Slurm job", out)
        self.assertEqual([c for c in self.calls() if c.startswith("pull")], [])

    # ---------------------------------------------------------------- Docker

    def test_docker_pull_records_image_id_and_skips_present(self):
        self.tools("docker")
        self.write(runtime="docker", fmriprep="nipreps/fmriprep:25.1.3")
        code, out = self.cli("images", "fetch", str(self.config), "--offline", "--route", "smri", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("docker pull nipreps/fmriprep:25.1.3", out)
        code, out = self.cli("images", "fetch", str(self.config), "--offline", "--route", "smri")
        self.assertEqual(code, 0, out)
        record = json.loads((self.root / "out/images/docker_fmriprep_25.1.3.json").read_text())
        self.assertEqual(record["image_id"], "sha256:abc123def4567890")
        self.assertIn("pull nipreps/fmriprep:25.1.3", self.calls())
        before = len(self.calls())
        code, out = self.cli("images", "fetch", str(self.config), "--offline", "--route", "smri")
        self.assertEqual(code, 0)
        self.assertNotIn("pull nipreps/fmriprep:25.1.3", self.calls()[before:])
        self.assertIn("in the local Docker cache", out)
        code, out = self.cli("images", "fetch", str(self.config), "--offline", "--route", "smri",
                             env={"FAKE_DOCKER_DOWN": "1"})
        self.assertEqual(code, 1)
        self.assertIn("daemon is not reachable", out)

    # ---------------------------------------------------------------- build eeg

    def test_definition_file_is_generic_and_avoids_tmp(self):
        text = images.shared_def(REPO)
        files = text.split("%files\n", 1)[1].split("\n\n", 1)[0].splitlines()
        self.assertTrue(files)
        for line in files:
            source, target = line.split()
            self.assertFalse(source.startswith("/"), line)
            self.assertTrue((REPO / source).exists(), line)
            self.assertFalse(target.startswith(("/tmp", "/var/tmp", "/home")), line)
        self.assertNotIn("/tmp", text.split("%files", 1)[1].split("%post", 1)[0])
        self.assertIn(f"{images.BUILD_ROOT}/eeg-requirements.lock.txt", text.split("%post", 1)[1])
        self.assertNotIn("/tmp/eeg-requirements.lock.txt", text)
        for private in (str(REPO), str(Path.home()), os.environ.get("USER") or "\0"):
            self.assertNotIn(private, text)
        self.assertRegex(text, r"(?m)^From: python:")
        self.assertIn("export PATH=", text.split("%environment", 1)[1])
        self.assertIn('exec unifiedneuroprep "$@"', text)
        with self.assertRaises(ValueError):
            images.dockerfile_to_def("FROM x\nARG Y=1\n")
        with self.assertRaises(ValueError):
            images.dockerfile_to_def("FROM x\nCOPY /etc/passwd /opt/x\n")

    def test_build_dry_run_writes_nothing(self):
        self.tools("apptainer")
        cache = self.root / "sif"
        code, out = self.cli("images", "build", "eeg", "--cache", str(cache), "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("%files", out)
        self.assertIn("apptainer build", out)
        self.assertIn("--fakeroot", out)
        self.assertFalse(cache.exists())

    def test_build_falls_back_to_fakeroot_and_prints_eeg_settings(self):
        self.tools("apptainer")
        cache = self.root / "sif"
        code, out = self.cli("images", "build", "eeg", "--cache", str(cache), env={"FAKE_BUILD": "deny"})
        self.assertEqual(code, 0, out)
        sif = cache / "unifiedneuroprep_0.1.sif"
        self.assertTrue(sif.is_file())
        builds = [c for c in self.calls() if c.startswith("build")]
        self.assertEqual(len(builds), 2)
        self.assertIn("--fakeroot", builds[1])
        self.assertEqual(Path(self.log.with_name(self.log.name + ".cwd").read_text().strip()), REPO.resolve())
        record = json.loads((cache / "unifiedneuroprep_0.1.sif.json").read_text())
        self.assertEqual(record["build_mode"], "fakeroot")
        self.assertTrue((cache / "unifiedneuroprep_0.1.sif.def").is_file())
        self.assertIn('runtime = "apptainer"', out)
        self.assertIn(f'image = "{sif}"', out)
        # Unchanged definition and verified SIF: not rebuilt.
        before = len(self.calls())
        self.assertEqual(self.cli("images", "build", "eeg", "--cache", str(cache))[0], 0)
        self.assertEqual([c for c in self.calls()[before:] if c.startswith("build")], [])

    def test_build_not_allowed_explains_docker_route(self):
        self.tools("apptainer")
        cache = self.root / "sif"
        code, out = self.cli("images", "build", "eeg", "--cache", str(cache), env={"FAKE_BUILD": "deny-all"})
        self.assertEqual(code, 1)
        self.assertIn("not allowed", out)
        self.assertIn("docker-archive://", out)
        self.assertFalse((cache / "unifiedneuroprep_0.1.sif").exists())
        self.assertEqual([p.name for p in cache.iterdir() if p.suffix == ".sif"], [])

    def test_build_needs_project_or_cache(self):
        code, out = self.cli("images", "build", "eeg")
        self.assertEqual(code, 2)
        self.assertIn("--cache", out)

    # ---------------------------------------------------------------- helpers

    def test_names_and_reference_parsing(self):
        self.assertEqual(images.sif_name("nipreps/fmriprep:25.1.3"), "fmriprep_25.1.3.sif")
        self.assertEqual(images.sif_name("docker://jqmcginnis/lst-ai:v1.2.0"), "lst-ai_v1.2.0.sif")
        self.assertEqual(images.sif_name("ubuntu"), "ubuntu_latest.sif")
        self.assertEqual(images.sif_name("ghcr.io/org/tool@sha256:" + "a" * 64), "tool_sha256-aaaaaaaaaaaa.sif")
        parts = images.parse_reference("ghcr.io/org/tool:1.0")
        self.assertEqual((parts["registry"], parts["repository"], parts["tag"]), ("ghcr.io", "org/tool", "1.0"))
        self.assertEqual(images.parse_reference("python:3.11")["repository"], "library/python")
        self.assertEqual(images.kind_of("unifiedneuroprep:0.1"), "build")
        self.assertEqual(images.kind_of("/x/y.sif"), "file")

    def test_update_images_text_appends_missing_keys_and_tables(self):
        text = '[project]\nname = "A"\n\n[images]\nfmriprep = "a" # keep\n\n[tools]\nx = "y"\n'
        new = images.update_images_text(text, {"fmriprep": "/b.sif", "qsiprep": "/c.sif"})
        self.assertEqual(new, '[project]\nname = "A"\n\n[images]\nfmriprep = "/b.sif" # keep\n'
                              'qsiprep = "/c.sif"\n\n[tools]\nx = "y"\n')
        new = images.update_images_text('[project]\nname = "A"\n', {"lstai": "/d.sif"})
        self.assertTrue(new.endswith('\n[images]\nlstai = "/d.sif"\n'))
        with self.assertRaises(ValueError):
            images.update_images_text('[images]\nfmriprep = """a"""\n', {"fmriprep": "/b.sif"})

    def test_registry_info_follows_token_challenge_and_index(self):
        import urllib.error

        class Response:
            def __init__(self, body, headers=None):
                self.body, self.headers = json.dumps(body).encode(), headers or {}

            def read(self, *_):
                return self.body

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        seen = []

        def urlopen(request, timeout):
            url = request.full_url
            seen.append((url, request.headers.get("Authorization")))
            if url.startswith("https://auth.example/token"):
                return Response({"token": "T"})
            if request.headers.get("Authorization") is None:
                raise urllib.error.HTTPError(url, 401, "auth", {"WWW-Authenticate":
                                             'Bearer realm="https://auth.example/token",service="reg",'
                                             'scope="repository:org/tool:pull"'}, None)
            if url.endswith("/manifests/1.0"):
                return Response({"manifests": [{"digest": "sha256:arm", "platform": {"os": "linux",
                                                                                     "architecture": "arm64"}},
                                               {"digest": "sha256:amd", "platform": {"os": "linux",
                                                                                     "architecture": "amd64"}}]},
                                {"Docker-Content-Digest": "sha256:index"})
            self.assertTrue(url.endswith("/manifests/sha256:amd"))
            return Response({"config": {"size": 10}, "layers": [{"size": 100}, {"size": 1000}]})

        with patch("urllib.request.urlopen", side_effect=urlopen), patch("platform.machine", return_value="x86_64"):
            info = images.registry_info("ghcr.io/org/tool:1.0")
        self.assertEqual(info, {"digest": "sha256:index", "size": 1110})
        self.assertTrue(any("service=reg" in url and "scope=repository" in url for url, _ in seen))
        with patch("urllib.request.urlopen", side_effect=OSError("offline")):
            self.assertIsNone(images.registry_info("nipreps/fmriprep:25.1.3"))

    def test_help_lists_images(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
            cli.main(["images", "--help"])
        self.assertTrue(re.search(r"\{list,fetch,build\}", out.getvalue()))


if __name__ == "__main__":
    unittest.main()
