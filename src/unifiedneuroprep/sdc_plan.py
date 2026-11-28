"""Distortion correction (SDC) decided per site before any processing (fMRI and DWI).

Mixing corrected and uncorrected visits biases within-subject and between-visit comparisons (in the source
pipeline's test of the same scans with and without SDC, the bias was 0.17 of the true longitudinal change, RMS;
limbic regions 0.29), and a covariate cannot remove that. So the pre-flight decides once, before any visit is
processed, which visits run without SDC, and every later run keeps that decision.

Rule (source pipeline, final form):
  1. By default every visit gets SDC where its data allow, none where they cannot.
  2. One subject is processed one way: a subject with a visit (or some runs) without a usable SDC source has NO visit
     with SDC (action nosdc, reason subject_mixed), at any site.
  3. A whole site without SDC is never the default. When sdc_max_fraction (default 0.50) or more of a mixed site's
     visits lack a full source, the decision is sdc_advise_nosdc (SDC kept, subject rule) and the notice RECOMMENDS
     running the site without SDC; a person follows it before processing with sdc_site_nosdc = "all" (every such
     site) or a list of sites (those sites, whatever their share) -> nosdc_mixed (reason site_mixed). Below the
     fraction: sdc_minority. sdc_mixed = "keep" / sdc_keep_sites: mixed sites keep SDC where it works, without the
     subject rule (keep_mixed).
  4. Cross-sectional data: SDC where it works (the SDC status is a covariate).
  5. Field-map-less SyN is no remedy for fMRI.

A "usable SDC source" comes from the route's pre-flight (preflight.fieldmap_findings): fMRI, a field map linked by
IntendedFor or B0FieldSource whose estimator has a reverse phase encoding (no fmap_same_pe_as_bold,
fmap_cross_session or fmap_intendedfor_ignored); DWI, what QSIPrep 1.1.1 uses, a field map naming the run by
IntendedFor (not same-PE only) or a reverse phase-encoded DWI run of the visit.

Sites, first match: (1) a site column (site, site_id, siteid, site_name, scan_site, scanner_site, acquisition_site,
study_site, center, centre) in sub-X/sub-X_sessions.tsv (per visit) or participants.tsv (per subject); (2) scanner
identity from the visit's first image sidecar (InstitutionName / Manufacturer / ManufacturersModelName /
DeviceSerialNumber, else StationName); (3) one site for the whole dataset. Visits without a value form their own group
("site n/a" / "scanner n/a").

Files (<output>/<route>/): sdc_plan.tsv (the plan in force), sdc_plan_preflight.tsv (the plan of the latest
pre-flight), sdc_plan_notice.md (the notice). The plan is installed while no visit of the route has a run record and
replaced by every pre-flight until then; once a visit has started it is kept, new visits are added with their site's
decision, and a pre-flight that would change a site's decision or the SDC of a planned visit blocks the route for a
person. A route whose visits started before a plan existed gets none (forward only; the notice says "NOT APPLIED").

Plan table, one row per visit: sub ses site site_method n_runs n_source sdc_source site_decision action reason
  sdc_source     all / some / none: runs of the visit with a usable SDC source
  site_decision  sdc / no_source / sdc_minority / sdc_advise_nosdc / nosdc_mixed / keep_mixed (rule above)
  action         nosdc = the visit HAS a source and runs without SDC on purpose (--ignore fieldmaps); as_is = processed
                 as its data allow
  reason         site_mixed / subject_mixed for nosdc; empty for as_is
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # no import at run time: project.py imports SdcSettings from here
    from .project import Project

SITE_COLS = ("site", "site_id", "siteid", "site_name", "scan_site", "scanner_site", "acquisition_site", "study_site",
             "center", "centre")
SCANNER_FIELDS = ("InstitutionName", "Manufacturer", "ManufacturersModelName")
PLAN_COLS = ["sub", "ses", "site", "site_method", "n_runs", "n_source", "sdc_source", "site_decision", "action",
             "reason"]
MAX_FRACTION_DEFAULT = 0.50  # from this share of a mixed site's visits lacking a source on, no SDC is recommended
MIXED_DECISIONS = ("nosdc_mixed", "keep_mixed", "sdc_minority", "sdc_advise_nosdc")
DECISION_TEXT = {"sdc": "SDC (every visit has a source)",
                 "no_source": "no SDC (no visit has a source)",
                 "sdc_minority": "SDC where it works; subjects with a visit without a source run without SDC "
                                 "(mixed, below sdc_max_fraction)",
                 "sdc_advise_nosdc": "SDC where it works (subject rule); RECOMMENDED: no SDC for the whole site "
                                     "(sdc_site_nosdc)",
                 "nosdc_mixed": "NO SDC for every visit of the site (chosen with sdc_site_nosdc)",
                 "keep_mixed": "SDC where it works (mixed; kept by sdc_mixed / sdc_keep_sites)"}
MODALITY = {"fmri": ("fMRI", "BOLD", "fMRIPrep"), "dwi": ("DWI", "DWI", "QSIPrep")}


@dataclass(frozen=True)
class SdcSettings:
    """[fmri] / [dwi] keys of the SDC plan (project.toml)."""
    mixed: str = "nosdc"                       # sdc_mixed: "nosdc" (the rule above) or "keep"
    keep_sites: tuple[str, ...] = ()           # sdc_keep_sites: mixed sites kept without the subject rule
    site_nosdc: str | tuple[str, ...] = ""     # sdc_site_nosdc: "" / "all" / sites run without SDC
    max_fraction: float = MAX_FRACTION_DEFAULT  # sdc_max_fraction: recommendation threshold, 0-1


def parse_settings(table: dict, route: str) -> SdcSettings:
    """The SDC plan keys of one route table ([fmri] or [dwi]), validated."""
    mixed = table.get("sdc_mixed", "nosdc")
    if mixed not in ("nosdc", "keep"):
        raise ValueError(f'{route}.sdc_mixed must be "nosdc" (default) or "keep"')
    keep = table.get("sdc_keep_sites", [])
    if not isinstance(keep, list) or any(not isinstance(site, str) or not site.strip() for site in keep):
        raise ValueError(f"{route}.sdc_keep_sites must be a list of site labels (as printed in the SDC notice)")
    site_nosdc = table.get("sdc_site_nosdc", "")
    if isinstance(site_nosdc, str):
        if site_nosdc.strip().lower() not in ("", "all"):
            raise ValueError(f'{route}.sdc_site_nosdc must be "", "all" or a list of site labels')
        site_nosdc = site_nosdc.strip().lower()
    elif isinstance(site_nosdc, list) and all(isinstance(site, str) and site.strip() for site in site_nosdc):
        site_nosdc = tuple(site.strip() for site in site_nosdc)
    else:
        raise ValueError(f'{route}.sdc_site_nosdc must be "", "all" or a list of site labels')
    fraction = table.get("sdc_max_fraction", MAX_FRACTION_DEFAULT)
    if isinstance(fraction, bool) or not isinstance(fraction, (int, float)) or not 0 <= fraction <= 1:
        raise ValueError(f"{route}.sdc_max_fraction must be a number from 0 to 1")
    return SdcSettings(mixed, tuple(site.strip() for site in keep), site_nosdc, float(fraction))


# ---------- the rule (port of the source pipeline's common/sdc_plan.py) ----------

def _bare(x, pre):
    x = str(x or "").strip()
    return x[len(pre):] if x.startswith(pre) else x


def _read_tsv(path):
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh, delimiter="\t"))
    except (OSError, UnicodeDecodeError, csv.Error):
        return []


def _site_col(rows):
    if not rows:
        return None
    low = {c.lower(): c for c in rows[0].keys() if c}
    for c in SITE_COLS:
        if c in low:
            return low[c]
    return None


def _value(v):
    v = str(v if v is not None else "").strip()
    return "" if v.lower() in ("", "n/a", "na", "nan", "none", "-") else v


def site_columns(bids, sessions):
    """{(sub, ses): site} from sessions.tsv / participants.tsv site columns, and the label of the source; ({}, "")
    when the dataset has no such column. sessions: [(sub, ses)] without the sub- / ses- prefixes (ses "" = none)."""
    out, src = {}, set()
    part = _read_tsv(os.path.join(bids, "participants.tsv"))
    pc = _site_col(part)
    per_sub = {}
    if pc:
        for r in part:
            if _value(r.get(pc)):
                per_sub[_bare(r.get("participant_id"), "sub-")] = _value(r.get(pc))
    per_ses = {}
    for sub in sorted({s for s, _ in sessions}):
        rows = _read_tsv(os.path.join(bids, "sub-" + sub, "sub-%s_sessions.tsv" % sub))
        sc = _site_col(rows)
        if sc:
            for r in rows:
                if _value(r.get(sc)):
                    per_ses[(sub, _bare(r.get("session_id"), "ses-"))] = _value(r.get(sc))
            src.add("sessions.tsv:" + sc)
    if pc and per_sub:
        src.add("participants.tsv:" + pc)
    if not per_sub and not per_ses:
        return {}, ""
    for s, e in sessions:
        v = per_ses.get((s, e)) or per_sub.get(s)
        out[(s, e)] = v if v else "site n/a"
    return out, "site column (" + ", ".join(sorted(src)) + ")"


def scanner_label(meta):
    """Scanner identity of a sidecar dict: InstitutionName / Manufacturer / ManufacturersModelName /
    DeviceSerialNumber (else StationName); "" when none of them is there."""
    meta = meta or {}
    parts = [_value(meta.get(k)) for k in SCANNER_FIELDS]
    serial = _value(meta.get("DeviceSerialNumber")) or _value(meta.get("StationName"))
    if not any(parts) and not serial:
        return ""
    return " / ".join(p or "?" for p in parts) + (" / " + serial if serial else "")


def assign_sites(bids, sessions, metas):
    """({(sub, ses): site}, method). metas: {(sub, ses): sidecar dict of the visit's first image}."""
    cols, method = site_columns(bids, sessions)
    if cols:
        return cols, method
    scan = {k: scanner_label(metas.get(k)) for k in sessions}
    if any(scan.values()):
        return ({k: (v or "scanner n/a") for k, v in scan.items()},
                "scanner identity (InstitutionName / Manufacturer / ManufacturersModelName / DeviceSerialNumber or "
                "StationName of the sidecars)")
    return {k: "all" for k in sessions}, "one site (no site column, no scanner fields in the sidecars)"


def max_fraction(value=None):
    """The recommendation threshold: value (0-1), else MAX_FRACTION_DEFAULT."""
    if value is None or str(value).strip() == "":
        return MAX_FRACTION_DEFAULT
    try:
        f = float(value)
    except ValueError:
        raise ValueError("sdc_max_fraction must be a number between 0 and 1, got %r" % (value,)) from None
    return min(max(f, 0.0), 1.0)


def set_actions(rows):
    """action / reason of every plan row from its site decision and its subject: nosdc_mixed site -> every visit with
    a source loses SDC (site_mixed); sdc / sdc_minority / sdc_advise_nosdc site -> a visit with a source loses SDC
    when its subject has any visit (at any site) without a full source (subject_mixed); keep_mixed / no_source ->
    as_is."""
    lacking = {r["sub"] for r in rows if r["sdc_source"] != "all"}
    for r in rows:
        d, has = r["site_decision"], r["sdc_source"] != "none"
        if d == "nosdc_mixed" and has:
            r["action"], r["reason"] = "nosdc", "site_mixed"
        elif d in ("sdc", "sdc_minority", "sdc_advise_nosdc") and has and r["sub"] in lacking:
            r["action"], r["reason"] = "nosdc", "subject_mixed"
        else:
            r["action"], r["reason"] = "as_is", ""
    return rows


def _site_set(value):
    if isinstance(value, str):
        return value.strip().lower() == "all", {x.strip() for x in value.split(";") if x.strip()} \
            if value.strip().lower() != "all" else set()
    return False, {x.strip() for x in (value or ()) if str(x).strip()}


def make_plan(rows, sites, method, mixed="nosdc", keep_sites=(), max_frac=None, nosdc_sites=""):
    """rows: [(sub, ses, n_runs, n_source)] for visits with at least one image of the route; returns plan rows.
    mixed "keep" = every mixed site keep_mixed. nosdc_sites: "all" / a list of sites (or "a;b") run without SDC
    ("all" = every mixed site at or above max_frac)."""
    keep = {s.strip() for s in keep_sites if s.strip()}
    frac = max_fraction(max_frac)
    ns_all, ns_set = _site_set(nosdc_sites)
    per = {}
    out = []
    for sub, ses, n, k in rows:
        st = "none" if k == 0 else ("all" if k >= n else "some")
        site = sites.get((sub, ses), "all")
        per.setdefault(site, []).append(st)
        out.append({"sub": sub, "ses": ses, "site": site, "site_method": method, "n_runs": str(n),
                    "n_source": str(k), "sdc_source": st})
    dec = {}
    for site, sts in per.items():
        lack = sum(1 for x in sts if x != "all")
        if lack == 0:
            dec[site] = "sdc"
        elif set(sts) == {"none"}:
            dec[site] = "no_source"
        elif mixed == "keep" or site in keep:
            dec[site] = "keep_mixed"
        elif site in ns_set or (ns_all and lack >= frac * len(sts)):
            dec[site] = "nosdc_mixed"
        elif lack < frac * len(sts):
            dec[site] = "sdc_minority"
        else:
            dec[site] = "sdc_advise_nosdc"
    for r in out:
        r["site_decision"] = dec[r["site"]]
    return set_actions(out)


def write_plan(path, rows):
    path = str(path)
    tmp = path + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=PLAN_COLS, delimiter="\t", extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    os.replace(tmp, path)


def read_plan(path):
    return _read_tsv(path) if path and os.path.isfile(str(path)) else []


def site_stats(rows):
    """[(site, n_visits, n_with_source, n_without, decision)] sorted by site."""
    per = {}
    for r in rows:
        p = per.setdefault(r["site"], [0, 0, 0, r["site_decision"]])
        p[0] += 1
        p[1 if r["sdc_source"] != "none" else 2] += 1
    return [(s,) + tuple(v) for s, v in sorted(per.items())]


def notice_lines(rows, modality="fMRI", state="", route="fmri", max_frac=None):
    """The pre-flight notice: a WARNING block when a site is mixed or a visit loses SDC, else one line."""
    st = site_stats(rows)
    method = rows[0]["site_method"] if rows else "-"
    frac = round(100 * max_fraction(max_frac))
    mixed = [x for x in st if x[4] in MIXED_DECISIONS]
    advise = [x[0] for x in st if x[4] == "sdc_advise_nosdc"]
    n_lost = sum(1 for r in rows if r["action"] == "nosdc")
    n_subj = sum(1 for r in rows if r["action"] == "nosdc" and r.get("reason") == "subject_mixed")
    if not mixed and not n_lost:
        return ["SDC plan (%s, per site): no site mixes visits with and without an SDC source (%s); sites from %s.%s"
                % (modality, "; ".join("%s: %s" % (s, DECISION_TEXT[d]) for s, _, _, _, d in st) or "no visit",
                   method, (" " + state) if state else "")]
    bar = "=" * 110
    w = max([len("site")] + [len(s) for s, *_ in st])
    out = [bar, "WARNING: distortion correction (SDC) of %s is decided PER SITE (pre-flight)" % modality,
           "Sites from: " + method,
           "  %-*s  %8s  %15s  %18s  %s" % (w, "site", "visits", "with SDC source", "without SDC source", "decision")]
    for s, n, a, b, d in st:
        out.append("  %-*s  %8d  %15d  %18d  %s" % (w, s, n, a, b, DECISION_TEXT[d]))
    out.append("Default: SDC where the data allow; a subject with a visit without a usable source runs ALL its "
               "visits without SDC (one subject, one way). A whole site without SDC is only recommended, from %d %% "
               "of its visits without a full source on." % frac)
    if advise:
        out.append("RECOMMENDED: run site(s) %s WITHOUT SDC (%d %% or more of their visits lack a source): set "
                   "[%s].sdc_site_nosdc = [%s] (or \"all\") before processing starts and plan again; otherwise they "
                   "keep SDC where it works." % (", ".join(advise), frac, route,
                                                  ", ".join('"%s"' % s for s in advise)))
    out.append("Here %d visit(s) with an SDC source run without SDC on purpose (%d because of their subject, %d "
               "because of their site)." % (n_lost, n_subj, n_lost - n_subj))
    out.append('Options in project.toml [%s], before processing starts: sdc_site_nosdc = "all" or ["<site>", ...] '
               '(whole site without SDC), sdc_mixed = "keep" / sdc_keep_sites = ["<site>", ...] (SDC where it works, '
               "no subject rule), sdc_max_fraction = <0-1> (recommendation threshold)." % route)
    out.append("Records: per visit in sdc_plan.tsv; qc_summary.json (sdc_plan) and METHODS.md list every visit that "
               "loses SDC and one note per site.")
    if state:
        out.append(state)
    out.append(bar)
    return out


def a_full(rows, site):
    """Visits of a site with a full SDC source (every run)."""
    return sum(1 for r in rows if r["site"] == site and r["sdc_source"] == "all")


def known_issue_rows(rows, modality="fMRI", image="BOLD", tool="fMRIPrep", max_frac=None):
    """Records of a plan: one dataset_note per site whose decision is not plain sdc, one row per visit that has an
    SDC source and runs without SDC on purpose (no_sdc_site, or no_sdc_longitudinal for the subject rule)."""
    out = []
    frac = round(100 * max_fraction(max_frac))
    for site, n, a, b, d in site_stats(rows):
        if d == "sdc":
            continue
        txt = {"sdc_minority": "%s of site %s: SDC kept; %d of its %d visits lack a usable SDC source (fewer than "
                               "%d %%), so only their subjects run all their visits without SDC (pre-flight SDC plan)"
                               % (image, site, n - a_full(rows, site), n, frac),
               "sdc_advise_nosdc": "%s of site %s: SDC kept where it works; %d of its %d visits lack a usable SDC "
                                   "source (%d %% or more: no SDC for the whole site was recommended, not chosen); "
                                   "their subjects run all their visits without SDC"
                                   % (image, site, n - a_full(rows, site), n, frac),
               "nosdc_mixed": "%s of site %s processed WITHOUT distortion correction (SDC) on purpose: %d of its %d "
                              "visits have a usable SDC source, %d have none; every visit of the site is processed "
                              "the same way (pre-flight SDC plan, decided per site before processing)"
                              % (image, site, a, n, b),
               "keep_mixed": "%s of site %s: SDC where the visit has a usable source (%d of %d visits), none in %d "
                             "visits; kept mixed by sdc_mixed / sdc_keep_sites (a person's decision)"
                             % (image, site, a, n, b),
               "no_source": "%s of site %s: no visit has a usable SDC source (%d visits): no distortion correction"
                            % (image, site, n)}[d]
        eff = {"sdc_minority": "SDC in this site except the subjects listed in no_sdc_longitudinal rows: within a "
                               "subject every visit is the same; between subjects treat sdc_applied as a covariate",
               "sdc_advise_nosdc": "SDC in this site except the subjects listed in no_sdc_longitudinal rows; many "
                                   "visits without SDC: treat sdc_applied as a covariate or analyse the site with care",
               "nosdc_mixed": "no SDC in any %s of this site: within-site comparisons are not confounded by the "
                              "processing; between-site differences include SDC (site covariate)" % image,
               "keep_mixed": "SDC differs between visits of this site: treat sdc_applied as a covariate",
               "no_source": "no SDC in any %s of this site" % image}[d]
        out.append({"category": "dataset_note", "severity": "info" if d not in ("keep_mixed", "sdc_advise_nosdc")
                    else "warning", "site": site, "site_decision": d,
                    "subject_id": "all", "time_id": "-", "bids_session": "-", "run": "-", "issue": txt,
                    "effect_in_package": eff, "evidence": "sdc_plan.tsv (sites from %s)" % rows[0]["site_method"],
                    "to_check": "-"})
    for r in rows:
        if r.get("action") != "nosdc":
            continue
        tag = "sub-%s" % r["sub"] + ("_ses-%s" % r["ses"] if r["ses"] else "")
        if r.get("reason") == "subject_mixed":
            out.append({"category": "no_sdc_longitudinal", "severity": "info", "site": r["site"],
                        "site_decision": r["site_decision"], "subject_id": r["sub"],
                        "time_id": r["ses"] or "-", "bids_session": tag, "run": "all",
                        "issue": "%s processed WITHOUT distortion correction on purpose (decision before "
                                 "processing): this visit has a usable SDC source (%s of %s runs), but the subject has "
                                 "a visit (or runs) without one, and every visit of a subject is processed the same "
                                 "way" % (image, r["n_source"], r["n_runs"]),
                        "effect_in_package": "no SDC for this visit (%s --ignore fieldmaps), like the subject's other "
                                             "visits" % tool,
                        "evidence": "sdc_plan.tsv", "to_check": "-"})
            continue
        out.append({"category": "no_sdc_site", "severity": "info", "site": r["site"],
                    "site_decision": r["site_decision"], "subject_id": r["sub"], "time_id": r["ses"] or "-",
                    "bids_session": tag, "run": "all",
                    "issue": "%s processed WITHOUT distortion correction on purpose (decision before processing): "
                             "this visit has a usable SDC source (%s of %s runs), but site %s runs without SDC, and "
                             "every visit of a site is processed the same way"
                             % (image, r["n_source"], r["n_runs"], r["site"]),
                    "effect_in_package": "no SDC for this visit (%s --ignore fieldmaps)" % tool,
                    "evidence": "sdc_plan.tsv", "to_check": "-"})
    return out


def apply(new, plan_path, started, modality="fMRI", route="fmri", max_frac=None, write=True):
    """Decide which plan is in force. new: the rows of this pre-flight; started: visits of the route with a run
    record. Returns (rc, notice lines, rows in force, in_force); rc 3 = a person decides (nothing is changed).

    No visit started: the new plan is installed (replacing one an earlier pre-flight installed). Visits started and
    no plan: nothing is installed (forward only). A plan and visits started: kept, new visits are added with their
    site's decision; a site whose decision would change, or a planned visit whose SDC would change because of a new
    visit of its subject, stops."""
    old = read_plan(plan_path)
    rc, state, used, in_force = 0, "", new, True
    if not old or not started:
        if started:
            state = ("NOT APPLIED: %d visit(s) of this route were processed before a per-site SDC plan existed (forward "
                     "only: nothing is changed; visits keep SDC as their field maps allow). The plan of this pre-flight "
                     "is only reported." % started)
            in_force = False
        elif old:
            # nothing processed yet, so no visit followed the old plan: the plan of this pre-flight replaces it (a person
            # who follows the recommendation with sdc_site_nosdc, or fixes field maps, runs again without a stop)
            sd_old = {r["site"]: r["site_decision"] for r in old}
            diff = sorted("%s: %s -> %s" % (r["site"], sd_old[r["site"]], r["site_decision"])
                          for r in {x["site"]: x for x in new}.values()
                          if r["site"] in sd_old and sd_old[r["site"]] != r["site_decision"])
            if write:
                write_plan(plan_path, new)
            state = ("Plan replaced: %s (nothing processed yet, the plan of this pre-flight is used%s)."
                     % (plan_path, "; changed: " + "; ".join(diff) if diff else ""))
        else:
            if write:
                write_plan(plan_path, new)
            state = ("Plan installed: %s (decided before any processing; kept for every later run once a visit has "
                     "started)." % plan_path)
    else:
        have = {(r["sub"], r["ses"]) for r in old}
        sd_old = {r["site"]: r["site_decision"] for r in old}
        added = [dict(r) for r in new if (r["sub"], r["ses"]) not in have]
        sd_new = {r["site"]: r["site_decision"] for r in new}
        changed = sorted(s for s in sd_old if s in sd_new and sd_new[s] != sd_old[s])
        if changed:
            rc, used = 3, old
            state = ("STOP: the decision of site(s) %s would change with the visits now present (%s); visits already "
                     "processed follow the plan in force %s. A person decides: delete the plan and rerun the affected "
                     "visits (a new plan is made before processing), or accept sdc_plan_changed to keep the plan as it "
                     "is." % (", ".join(changed), "; ".join("%s: %s -> %s" % (s, sd_old[s], sd_new[s])
                                                           for s in changed), plan_path))
        else:
            for r in added:  # a new visit of a known site follows that site's decision
                if r["site"] in sd_old:
                    r["site_decision"] = sd_old[r["site"]]
            before = [r.get("action") or "as_is" for r in old]
            candidate = set_actions([dict(r) for r in old] + added)  # a new visit can bring its subject's rule
            moved = sorted("sub-%s" % r["sub"] + ("_ses-%s" % r["ses"] if r["ses"] else "")
                           for r, b in zip(candidate, before) if r["action"] != b)
            if moved:
                rc, used = 3, old
                state = ("STOP: the new visits change the SDC of planned visit(s) %s (subject rule); the plan %s is not "
                         "changed. A person decides: delete the plan and rerun them without SDC, or keep the plan with "
                         'sdc_mixed = "keep" (no subject rule) or by accepting sdc_plan_changed.'
                         % (", ".join(moved[:20]), plan_path))
            else:
                used = candidate
                if added and write:
                    write_plan(plan_path, used)
                state = "Plan kept: %s (%d visit(s) added)." % (plan_path, len(added))
    return rc, notice_lines(new if rc else used, modality, state, route, max_frac), used, in_force


def action(rows, sub, ses):
    """nosdc or as_is of one visit in plan rows (sub- / ses- prefixes optional)."""
    sub, ses = _bare(sub, "sub-"), _bare(ses, "ses-")
    for r in rows:
        if r.get("sub") == sub and r.get("ses") == ses:
            return r.get("action") or "as_is"
    return "as_is"


def ignore_args(args):
    """Add fieldmaps to the ONE --ignore list of an argument list (a second --ignore replaces the first in fMRIPrep
    25.1.3 / QSIPrep 1.1.1); later --ignore lists are merged into the first."""
    tok = list(args)
    if "--ignore" not in tok:
        return tok + ["--ignore", "fieldmaps"]
    i = tok.index("--ignore") + 1
    j = i
    while j < len(tok) and not tok[j].startswith("-"):
        j += 1
    vals = tok[i:j]
    rest, k = [], j
    while k < len(tok):  # never two --ignore lists
        if tok[k] == "--ignore":
            k += 1
            while k < len(tok) and not tok[k].startswith("-"):
                if tok[k] not in vals:
                    vals.append(tok[k])
                k += 1
            continue
        rest.append(tok[k])
        k += 1
    if "fieldmaps" not in vals:
        vals.append("fieldmaps")
    return tok[:i] + vals + rest


def summary(rows):
    if not rows:
        return "SDC plan: none (no per-site decision recorded)"
    return "SDC plan: " + "; ".join("%s %d visits (%d with source) -> %s" % (s, n, a, d)
                                    for s, n, a, b, d in site_stats(rows))


# ---------- the public workflow ----------

def settings_of(project: Project, route: str) -> SdcSettings:
    return getattr(project, f"{route}_sdc", None) or SdcSettings()


def plan_file(project: Project, route: str) -> Path:
    return Path(project.output) / route / "sdc_plan.tsv"


def notice_file(project: Project, route: str) -> Path:
    return Path(project.output) / route / "sdc_plan_notice.md"


def started_visits(project: Project, route: str) -> int:
    """Units of the route with a run record of the main step (fMRIPrep per visit, QSIPrep per subject)."""
    qc = Path(project.output) / route / "qc"
    return len(list(qc.glob(f"*_{route}.json"))) if qc.is_dir() else 0


def visit_action(project: Project, route: str, subject: str, session: str) -> str:
    """nosdc or as_is of one visit from the plan in force (no plan: as_is)."""
    return action(read_plan(plan_file(project, route)), subject, session)


def nosdc_labels(project: Project, route: str, subject: str, sessions) -> list[str]:
    """sub-X[_ses-Y] labels of the given visits of one subject that run without SDC by the plan."""
    rows = read_plan(plan_file(project, route))
    return [subject + ("_" + session if session else "") for session in sessions
            if action(rows, subject, session) == "nosdc"]


def fingerprint(project: Project, route: str, subject: str, sessions) -> list[list[object]]:
    """Run-record input of the plan; empty when no visit of the call is nosdc (older records stay current)."""
    labels = nosdc_labels(project, route, subject, sessions)
    return [["sdc_plan_nosdc", labels]] if labels else []


def route_findings(project: Project, route: str, rows, sources: dict, *, leave_out=None,
                   write: bool = True) -> list:
    """See _route_findings; an ERROR whose code is in [execution].accept_preflight becomes a WARN."""
    from dataclasses import replace
    accepted = set(getattr(project, "accept_preflight", ()) or ())
    return [replace(item, level="WARN", detail=item.detail + "; accepted by [execution].accept_preflight")
            if item.level == "ERROR" and item.code in accepted else item
            for item in _route_findings(project, route, rows, sources, leave_out=leave_out, write=write)]


def _route_findings(project: Project, route: str, rows, sources: dict, *, leave_out=None,
                    write: bool = True) -> list:
    """Make the plan of this pre-flight, decide which plan is in force (apply) and return its findings.

    rows: the visits the route would process; sources: {run path: (usable SDC source, reverse-PE DWI source)} from
    preflight.fieldmap_findings; leave_out: run files that do not count (e.g. duplicate copies left out by another
    check; default none). Visits a researcher excluded are not counted.
    Findings: INFO / WARN sdc_plan (dataset level, the notice), INFO no_sdc_by_plan per visit that runs without SDC,
    ERROR sdc_plan_changed (dataset level: blocks the route); DWI also ERROR sdc_plan_reverse_pe,
    sdc_plan_partial_subject, sdc_plan_syn_conflict (dataset level)."""
    from .leftout import review_exclusions
    from .preflight import Finding, bids_owner, inherited_metadata
    if route not in MODALITY:
        return []
    modality, image, tool = MODALITY[route]
    settings = settings_of(project, route)
    excluded = set(review_exclusions(project, route, rows))
    wanted = {(row.participant_id, row.session_id) for row in rows} - excluded
    skip = {str(path) for path in (leave_out or ())}
    per: dict[tuple[str, str], list] = {}
    metas: dict[tuple[str, str], dict] = {}
    reverse: dict[tuple[str, str], list[str]] = {}
    for run, (usable, rpe) in sorted(sources.items(), key=lambda item: str(item[0])):
        owner = bids_owner(Path(run), project.bids)
        if owner not in wanted or str(run) in skip:
            continue
        key = (_bare(owner[0], "sub-"), _bare(owner[1], "ses-"))
        counts = per.setdefault(key, [0, 0])
        counts[0] += 1
        counts[1] += int(bool(usable))
        if usable and rpe:
            reverse.setdefault(key, []).append(Path(run).name)
        if key not in metas:
            metas[key] = inherited_metadata(Path(run), project.bids)[0]
    if not per:
        return []
    sites, method = assign_sites(str(project.bids), list(per), metas)
    new = make_plan([(k[0], k[1], n[0], n[1]) for k, n in per.items()], sites, method, settings.mixed,
                    settings.keep_sites, settings.max_fraction, settings.site_nosdc)
    plan_path = plan_file(project, route)
    if write:
        plan_path.parent.mkdir(parents=True, exist_ok=True)
        write_plan(plan_path.with_name("sdc_plan_preflight.tsv"), new)
    rc, lines, used, in_force = apply(new, plan_path, started_visits(project, route), modality, route,
                                      settings.max_fraction, write)
    notice = notice_file(project, route)
    if write:
        notice.write_text("\n".join(lines) + "\n", encoding="utf-8")
    warning = any(line.startswith("WARNING:") for line in lines)
    said = [line for line in lines if line.startswith(("RECOMMENDED", "Here ", "STOP", "NOT APPLIED", "Plan "))]
    detail = (" ".join(said) + f" Sites from {method}. " if warning else lines[0] + " ") + \
        summary(used if in_force else new) + f" (notice: {notice})"
    findings = [Finding("WARN" if warning or not in_force else "INFO", "sdc_plan", str(notice), detail)]
    if rc:
        findings.append(Finding("ERROR", "sdc_plan_changed", str(plan_path), next(
            (line for line in lines if line.startswith("STOP:")), "the SDC plan would change")))
    if not in_force:
        return findings
    for r in used:
        visit = ("sub-" + r["sub"], "ses-" + r["ses"] if r["ses"] else "")
        if r.get("action") == "nosdc" and visit in wanted:
            findings.append(Finding("INFO", "no_sdc_by_plan", str(project.bids / visit[0] / visit[1]),
                                    f"runs without distortion correction on purpose ({tool} --ignore fieldmaps; "
                                    f"reason {r.get('reason')}, site {r['site']}: "
                                    f"{DECISION_TEXT.get(r['site_decision'], r['site_decision'])})", *visit))
    if route == "dwi":
        findings.extend(_dwi_conflicts(project, used, wanted, reverse, plan_path))
    return findings


def _dwi_conflicts(project: Project, used, wanted, reverse, plan_path) -> list:
    """QSIPrep cannot run these visits as the plan says: a person decides (dataset-level ERRORs)."""
    from .dwi_recon import syn_listed
    from .preflight import Finding
    findings = []
    nosdc = [r for r in used if r.get("action") == "nosdc" and
             ("sub-" + r["sub"], "ses-" + r["ses"] if r["ses"] else "") in wanted]
    label = lambda r: "sub-" + r["sub"] + ("_ses-" + r["ses"] if r["ses"] else "")  # noqa: E731
    rpe = [r for r in nosdc if (r["sub"], r["ses"]) in reverse]
    if rpe:
        sites = sorted({r["site"] for r in rpe})
        findings.append(Finding(
            "ERROR", "sdc_plan_reverse_pe", str(plan_path),
            f"the SDC plan says no SDC for {', '.join(label(r) for r in rpe)} (site(s) {', '.join(sites)}), but their "
            "SDC comes from a reverse phase-encoded DWI run, which QSIPrep 1.1.1 --ignore fieldmaps does not turn off; "
            "runs are never dropped automatically. A person decides, then plans again: keep SDC at the site with "
            f"[dwi].sdc_keep_sites = [{', '.join(chr(34) + s + chr(34) for s in sites)}] (while no visit has started), "
            "or exclude those visits (./run.sh review, decision exclude)"))
    syn = [r for r in nosdc if syn_listed(project, "sub-" + r["sub"], "ses-" + r["ses"] if r["ses"] else "")]
    if syn:
        findings.append(Finding(
            "ERROR", "sdc_plan_syn_conflict", str(plan_path),
            f"{', '.join(label(r) for r in syn)} are in [dwi].syn_sdc_sessions, but the SDC plan runs them without "
            "SDC: a person decides (remove them from syn_sdc_sessions, or keep SDC at their site with "
            "[dwi].sdc_keep_sites)"))
    by_subject: dict[str, list] = {}
    for r in used:
        if ("sub-" + r["sub"], "ses-" + r["ses"] if r["ses"] else "") in wanted:
            by_subject.setdefault(r["sub"], []).append(r)
    partial = [sub for sub, items in sorted(by_subject.items())
               if any(r.get("action") == "nosdc" for r in items) and
               any(r.get("action") != "nosdc" and r["sdc_source"] != "none" for r in items)]
    if partial:
        findings.append(Finding(
            "ERROR", "sdc_plan_partial_subject", str(plan_path),
            f"subject(s) {', '.join('sub-' + s for s in partial)} have visits with and without SDC in the plan, but "
            "QSIPrep runs all visits of a subject in one call and --ignore fieldmaps applies to all of them: a "
            "person decides ([dwi].sdc_keep_sites or [dwi].sdc_site_nosdc for the sites involved, or exclude visits)"))
    return findings


def qsiprep_args(project: Project, rows) -> list[str]:
    """--ignore fieldmaps for a QSIPrep call (one subject) whose visits the plan runs without SDC; refuses a call
    that mixes nosdc visits with visits that keep a source, or a nosdc visit listed for SyN."""
    if not rows:
        return []
    plan = read_plan(plan_file(project, "dwi"))
    if not plan:
        return []
    from .dwi_recon import project_sdc_sources, syn_listed, visit_label
    actions = {visit_label(row): action(plan, row.participant_id, row.session_id) for row in rows}
    nosdc = [label for label, value in actions.items() if value == "nosdc"]
    if not nosdc:
        return []
    planned = {("sub-" + r["sub"], "ses-" + r["ses"] if r["ses"] else ""): r for r in plan}

    def has_source(row) -> bool:  # the plan's count; a visit outside the plan: the raw links
        entry = planned.get((row.participant_id, row.session_id))
        return entry["sdc_source"] != "none" if entry else bool(project_sdc_sources(project, row))
    keep = [visit_label(row) for row in rows if actions[visit_label(row)] != "nosdc" and has_source(row)]
    if keep:
        raise ValueError(f"the SDC plan runs {', '.join(nosdc)} without SDC but not {', '.join(keep)}, which has a "
                         "field-map source; QSIPrep runs all visits of a subject in one call (sdc_plan_partial_subject)")
    syn = [visit_label(row) for row in rows if syn_listed(project, row.participant_id, row.session_id)]
    if syn:
        raise ValueError(f"{', '.join(syn)} are in [dwi].syn_sdc_sessions, but the SDC plan runs them without SDC "
                         "(sdc_plan_syn_conflict)")
    return ["--ignore", "fieldmaps"]


def dwi_report_problems(project: Project, derivatives: Path, rows) -> list[str]:
    """After QSIPrep: the report of every visit the plan runs without SDC must say None."""
    from .dwi_recon import qsiprep_report, sdc_report, visit_label
    plan = read_plan(plan_file(project, "dwi"))
    problems = []
    for row in rows:
        if plan and action(plan, row.participant_id, row.session_id) == "nosdc":
            report = qsiprep_report(derivatives, row)
            value = sdc_report(report)
            if value and not value.lower().startswith("none"):
                problems.append(f"{visit_label(row)}: the SDC plan says no distortion correction, but the QSIPrep "
                                f"report says '{value}' ({report})")
    return problems


def qc_records(project: Project, route: str) -> dict | None:
    """The plan in force for qc_summary.json: sites, the per-site notes and one row per visit without SDC."""
    rows = read_plan(plan_file(project, route))
    if not rows or route not in MODALITY:
        return None
    modality, image, tool = MODALITY[route]
    settings = settings_of(project, route)
    notice = notice_file(project, route)
    return {"file": str(plan_file(project, route)), "notice": str(notice) if notice.is_file() else None,
            "site_method": rows[0].get("site_method", ""),
            "settings": {"sdc_mixed": settings.mixed, "sdc_keep_sites": list(settings.keep_sites),
                         "sdc_site_nosdc": settings.site_nosdc if isinstance(settings.site_nosdc, str)
                         else list(settings.site_nosdc), "sdc_max_fraction": settings.max_fraction},
            "sites": [{"site": s, "visits": n, "with_source": a, "without_source": b, "decision": d}
                      for s, n, a, b, d in site_stats(rows)],
            "visits_without_sdc": sum(1 for r in rows if r.get("action") == "nosdc"),
            "records": known_issue_rows(rows, modality, image, tool, settings.max_fraction)}
