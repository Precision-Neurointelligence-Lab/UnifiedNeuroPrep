"""Rule 8 of common/README.md (2026-11-10): a dataset-level file that is rebuilt from per-session outputs on disk must
not lose IDs that the existing copy has.

Every pipeline rebuilds its dataset-level products (tables, aggregate .mat, confounds / QC zips, index rows) from the
per-session files that are on disk at that moment. When those files are gone (freed after the Box upload) or not
finished yet (reruns, retries), the rebuild is silently shorter than the delivered version. Found in the fMRI pipeline:
PennLEAD mean FD table 2 of 412 runs, SUDMEX-CONN 3 reruns missing, both uploaded unnoticed.

  import no_shrink
  no_shrink.check("<file name>", new_ids, old_ids)        # SystemExit when old_ids has IDs that new_ids lacks

Compare IDs in one form (the lab ID rule, tools/lab_ids.py), so an old-format copy does not count as a loss.
ALLOW_SHRINK=1 lets an intended removal through (e.g. a session the user decided to drop); it is printed, not silent.
"""
import csv
import os
import zipfile


def check(what, new_ids, old_ids):
    new, old = set(new_ids), set(old_ids)
    lost = sorted(old - new)
    if not lost:
        return []
    msg = (f"rebuilt {what} would drop {len(lost)} of the {len(old)} IDs of the existing copy (e.g. {lost[:3]}). "
           f"The per-session files are probably freed (free_local) or not finished: update only the changed sessions "
           f"(see the pipeline guide), or set ALLOW_SHRINK=1 when the removal is intended.")
    if os.environ.get("ALLOW_SHRINK") == "1":
        print(f"WARNING (ALLOW_SHRINK=1): {msg}")
        return lost
    raise SystemExit(f"STOP (common/no_shrink.py): {msg}")


def table_ids(path, column, sep=None, convert=None):
    """IDs of one column of an existing CSV / TSV (empty when the file or the column is missing)."""
    if not os.path.isfile(path):
        return []
    sep = sep or ("\t" if str(path).endswith(".tsv") else ",")
    with open(path, newline="", encoding="utf-8", errors="replace") as fh:
        rows = csv.DictReader(fh, delimiter=sep)
        if column not in (rows.fieldnames or []):
            return []
        vals = [r[column] for r in rows if r.get(column)]
    return [convert(v) for v in vals] if convert else vals


def zip_names(path):
    """Member names of an existing zip (empty when there is none)."""
    if not os.path.isfile(path):
        return []
    with zipfile.ZipFile(path) as z:
        return z.namelist()
