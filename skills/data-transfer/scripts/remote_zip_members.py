#!/usr/bin/env python3
"""
Fetch only selected members of large remote zip files without downloading the whole zips (data-transfer skill).
Typical use: a release ships one multi-GB zip per session, and you need a few files of each (e.g. the cleaned rest
volumes and motion files: ~1.6 of ~4.4 GB per zip, terabytes saved over a whole release).

How: per zip, an HTTP Range read of the tail (end-of-central-directory, ZIP64 records, central directory) with curl;
select the members matching --keep; per member read the local header and stream the compressed bytes through zlib
(method 8) or as is (method 0). Each member must match the CRC32 and size of the central directory before its .part
file is renamed. ZIP64 sizes / offsets come from extra field 0x0001.

Two ways to reach the zips:
  --socket <sock>   a job-private `rclone serve http <remote:folder> --addr unix://<sock>` (see zip_members_job.sh).
                    Serving lists the folder once; a separate `rclone cat` per read re-resolves the path (~30 s per
                    call in a folder with thousands of files on some cloud drives).
  --base-url <url>  any HTTP(S) server that supports Range requests (the zip names are appended to it).
curl, not Python http.client: on the same node http.client reached 3.5-6 MB/s, curl 21 MB/s.

Work queue: several tasks (array jobs on different nodes, or one process) claim zips one at a time
(<out>_claims/<zip>.claim, O_EXCL) and write <zip>.done when every selected member is verified and at least one
member matches --require; fast-network nodes therefore do more. On error the claim is released (<zip>.err) and another
task retries; after 2 errors the zip is skipped (move the .err files aside to retry them later with one task). After a
requeue a task releases its own unfinished claims. Existing verified members are skipped, so reruns resume.

Rate limits and token refreshes of cloud drives surface as curl rc=18 with 0 bytes ("transfer closed"); old curl
versions do not retry those, so reads are retried here (6 attempts, 15-120 s backoff). Keep concurrency moderate
(about 8 tasks x 4 workers was at one provider's rate limit).

Usage: remote_zip_members.py (--socket <sock> | --base-url <url>) --zip-list <listing> --out <dir> --log <tsv>
       --keep <regex> [--require <regex>] [--task-id i] [--workers 4] [--limit N]
  --zip-list  lines '<size> <date> <time> <name>' (rclone lsl) or '<size> <name>' (rclone lsf --format sp --separator ' ')
Standard library + curl only.
"""
import argparse
import csv
import os
import re
import subprocess
import struct
import sys
import time
import urllib.parse
import zlib

KEEP = None      # compiled --keep
REQUIRE = None   # compiled --require
TAIL = 4_000_000
CHUNK = 8 << 20


SOCKET = None    # path of the job-private unix socket of `rclone serve http` (set in main)
BASE_URL = None  # or an HTTP(S) base URL with Range support (set in main)


def curl_cmd(path, start, count):
    target = ["--unix-socket", SOCKET, "http://localhost/" + urllib.parse.quote(path)] if SOCKET else \
             ["-L", BASE_URL.rstrip("/") + "/" + urllib.parse.quote(path)]
    return ["curl", "-sS", "--fail", "--retry", "5", "--retry-delay", "10",
            "-r", f"{start}-{start + count - 1}"] + target


RETRIES = 6   # provider rate limits and concurrent token refreshes surface as curl rc=18 with 0 bytes; old curl
              # versions do not retry those (without these retries ~1 % of zips failed twice in one large run)


def backoff(attempt):
    time.sleep(min(15 * (attempt + 1), 120))


def rclone_bytes(path, offset, count, size=None):
    """bytes [offset, offset+count) through curl (negative offset = from the end)."""
    if offset < 0:
        offset, count = size + offset, -offset
    for attempt in range(RETRIES):
        r = subprocess.run(curl_cmd(path, offset, count), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if not r.returncode and len(r.stdout) == count:
            return r.stdout
        if attempt < RETRIES - 1:
            backoff(attempt)
    raise RuntimeError(f"range read failed {path} @{offset}+{count}: rc={r.returncode} got={len(r.stdout)} {r.stderr.decode()[-200:]}")


def central_directory(zipname, size):
    tail = rclone_bytes(zipname, -min(TAIL, size), None, size)
    base = size - len(tail)
    e = tail.rfind(b"PK\x05\x06")
    if e < 0:
        raise RuntimeError("no end-of-central-directory record")
    n_ent, cd_size, cd_off = struct.unpack("<HII", tail[e + 10:e + 20])
    loc = tail.rfind(b"PK\x06\x07", 0, e)
    if loc >= 0:  # ZIP64
        z64 = struct.unpack("<Q", tail[loc + 8:loc + 16])[0] - base
        n_ent, cd_size, cd_off = struct.unpack("<QQQ", tail[z64 + 32:z64 + 56])
    if cd_off < base:
        tail = rclone_bytes(zipname, cd_off, size - cd_off)
        base = cd_off
    cd = tail[cd_off - base:cd_off - base + cd_size]
    out, i = [], 0
    while i + 46 <= len(cd) and cd[i:i + 4] == b"PK\x01\x02":
        method = struct.unpack("<H", cd[i + 10:i + 12])[0]
        crc, csize, usize = struct.unpack("<III", cd[i + 16:i + 28])
        nlen, elen, clen = struct.unpack("<HHH", cd[i + 28:i + 34])
        off = struct.unpack("<I", cd[i + 42:i + 46])[0]
        name = cd[i + 46:i + 46 + nlen].decode("utf-8")
        extra = cd[i + 46 + nlen:i + 46 + nlen + elen]
        j = 0
        while j + 4 <= len(extra):
            hid, hl = struct.unpack("<HH", extra[j:j + 4])
            if hid == 1:
                vals = list(struct.unpack("<" + "Q" * (hl // 8), extra[j + 4:j + 4 + (hl // 8) * 8]))
                if usize == 0xFFFFFFFF:
                    usize = vals.pop(0)
                if csize == 0xFFFFFFFF:
                    csize = vals.pop(0)
                if off == 0xFFFFFFFF:
                    off = vals.pop(0)
            j += 4 + hl
        out.append(dict(name=name, method=method, crc=crc, csize=csize, usize=usize, off=off))
        i += 46 + nlen + elen + clen
    if len(out) != n_ent:
        raise RuntimeError(f"central directory parsed {len(out)} of {n_ent} entries")
    return out


def fetch_member(zipname, m, dst):
    if os.path.exists(dst) and os.path.getsize(dst) == m["usize"]:
        return "exists", 0.0
    for attempt in range(RETRIES):
        try:
            return _fetch_member_once(zipname, m, dst)
        except RuntimeError:
            if attempt == RETRIES - 1:
                raise
            backoff(attempt)


def _fetch_member_once(zipname, m, dst):
    t0 = time.time()
    lh = rclone_bytes(zipname, m["off"], 30)
    if lh[:4] != b"PK\x03\x04":
        raise RuntimeError(f"bad local header for {m['name']}")
    nlen, elen = struct.unpack("<HH", lh[26:30])
    start = m["off"] + 30 + nlen + elen
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".part"
    crc, n = 0, 0
    dec = zlib.decompressobj(-15) if m["method"] == 8 else None
    if m["method"] not in (0, 8):
        raise RuntimeError(f"unsupported compression {m['method']}")
    p = subprocess.Popen(curl_cmd(zipname, start, m["csize"]), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    got = 0
    with open(tmp, "wb") as f:
        while True:
            b = p.stdout.read(CHUNK)
            if not b:
                break
            got += len(b)
            if dec:
                b = dec.decompress(b)
            f.write(b)
            crc = zlib.crc32(b, crc)
            n += len(b)
        if dec:
            b = dec.flush()
            f.write(b)
            crc = zlib.crc32(b, crc)
            n += len(b)
    rc = p.wait()
    if rc:
        os.remove(tmp)
        raise RuntimeError(f"curl failed rc={rc} {m['name']}: {p.stderr.read().decode()[-200:]}")
    if got != m["csize"]:
        os.remove(tmp)
        raise RuntimeError(f"short stream {m['name']}: {got} of {m['csize']}")
    if n != m["usize"] or (crc & 0xFFFFFFFF) != m["crc"]:
        os.remove(tmp)
        raise RuntimeError(f"CRC/size mismatch {m['name']}: {n} vs {m['usize']}")
    os.replace(tmp, dst)
    return "fetched_crc_ok", time.time() - t0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--zip-list", required=True, help="lines '<size> <date> <time> <name>' (rclone lsl) or '<size> <name>'")
    ap.add_argument("--out", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--task-id", type=int, default=0)
    ap.add_argument("--n-tasks", type=int, default=1)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, default=0)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--socket", help="unix socket of the job's rclone serve http (rooted at the zip folder)")
    src.add_argument("--base-url", help="HTTP(S) URL of the folder holding the zips (Range requests required)")
    ap.add_argument("--keep", required=True, help="regex on member paths to fetch")
    ap.add_argument("--require", default=None, help="regex: a zip counts as done only if >=1 kept member matches it")
    ap.add_argument("--zip-regex", default=r"\.zip$", help="regex on zip names in --zip-list")
    a = ap.parse_args()
    global SOCKET, BASE_URL, KEEP, REQUIRE
    SOCKET, BASE_URL = a.socket, a.base_url
    KEEP = re.compile(a.keep)
    REQUIRE = re.compile(a.require) if a.require else None
    zips = []
    for line in open(a.zip_list):
        p = line.split()
        if p and re.search(a.zip_regex, p[-1]):
            zips.append((p[-1], int(p[0])))
    zips = sorted(zips)
    claims = a.out.rstrip("/") + "_claims"
    os.makedirs(claims, exist_ok=True)
    me = f"{os.environ.get('SLURM_ARRAY_JOB_ID', os.environ.get('SLURM_JOB_ID', 'local'))}_{a.task_id}"
    for f in os.listdir(claims):   # after a requeue, release this task's unfinished claims
        if f.endswith(".claim") and not os.path.exists(os.path.join(claims, f[:-6] + ".done")):
            try:
                if open(os.path.join(claims, f)).read().split()[0] == me:
                    os.remove(os.path.join(claims, f))
            except (OSError, IndexError):
                pass

    def claim(name):
        if os.path.exists(os.path.join(claims, name + ".done")):
            return False
        ep = os.path.join(claims, name + ".err")
        if os.path.exists(ep) and sum(1 for _ in open(ep)) >= 2:
            return False
        try:
            fd = os.open(os.path.join(claims, name + ".claim"), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False
        os.write(fd, f"{me} {os.uname().nodename} {time.strftime('%F %T')}\n".encode())
        os.close(fd)
        return True

    def todo():
        k = 0
        for z in zips:
            if a.limit and k >= a.limit:
                return
            if claim(z[0]):
                k += 1
                yield z
    print(f"{len(zips)} zips; task {me} on {os.uname().nodename}", flush=True)
    new = not os.path.exists(a.log)
    logf = open(a.log, "a", newline="")
    w = csv.writer(logf, delimiter="\t")
    if new:
        w.writerow(["zip", "member", "usize", "status", "seconds"])

    def do_zip(z):
        name, size = z
        rows = []
        try:
            cd = central_directory(name, size)
            sel = [m for m in cd if KEEP.search(m["name"]) and not m["name"].endswith("/")]
            runs = [m for m in sel if REQUIRE.search(m["name"])] if REQUIRE else sel
            if not runs:
                rows.append((name, "-", 0, "NO_REQUIRED_MEMBER", 0))
            for m in sel:
                st, sec = fetch_member(name, m, os.path.join(a.out, m["name"]))
                rows.append((name, m["name"], m["usize"], st, round(sec, 1)))
            if runs:
                with open(os.path.join(claims, name + ".done"), "w") as f:
                    f.write(f"{me} {len(sel)} members {time.strftime('%F %T')}\n")
        except Exception as e:  # noqa
            rows.append((name, "-", 0, f"ERROR {type(e).__name__}: {e}"[:400], 0))
            # release the claim so another task (another node) retries it; give up after 2 errors
            with open(os.path.join(claims, name + ".err"), "a") as f:
                f.write(f"{me} {time.strftime('%F %T')} {type(e).__name__}: {str(e)[:200]}\n")
            try:
                os.remove(os.path.join(claims, name + ".claim"))
            except OSError:
                pass
        return rows

    import threading
    lock = threading.Lock()
    queue = todo()

    def worker():
        while True:
            with lock:
                z = next(queue, None)
            if z is None:
                return
            rows = do_zip(z)
            with lock:
                for r in rows:
                    w.writerow(r)
                logf.flush()
                print(rows[0][0], sorted({s for *_, s, _ in rows}), flush=True)

    threads = [threading.Thread(target=worker) for _ in range(a.workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


if __name__ == "__main__":
    sys.exit(main())
