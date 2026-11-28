#!/usr/bin/env python3
"""Progress + md5 check of an ascp download made from a transfer-spec file list (data-transfer skill).

In progress: <name>.aspera-ckpt beside the final name (multi-session ascp creates the final name as a 0-byte /
sparse file at the start, so never count existence as finished). A <name>.partial beside an existing final file is
STALE when an earlier single-session run was stopped and a later multi-session run finished the file. Such a file
counts as finished only if it verifies (zip: md5 equals its <name>.md5; .md5 sidecar: holds a 32-hex hash); then the
stale .partial is removed. Only OK md5 results are cached (<dest>/md5_check.tsv), so files still BAD are checked again
next time. Writes <dest>/missing_files.txt (everything not finished, BAD included).

Usage: check_aspera_download.py <dest> <file_list> [src_base_prefix]
Reading every file for md5 is I/O heavy: on a shared cluster run it inside a job. Standard library only.
"""
import hashlib, os, re, sys

if len(sys.argv) < 3 or sys.argv[1] in ('-h', '--help'):
    sys.exit(__doc__)
dest, lst = sys.argv[1], sys.argv[2]
base = sys.argv[3] if len(sys.argv) > 3 else ''
rel = [l.strip()[len(base):].lstrip('/') if base and l.strip().startswith(base) else l.strip()
       for l in open(lst) if l.strip()]
cache_f = os.path.join(dest, 'md5_check.tsv')
ok = set()
if os.path.exists(cache_f):
    ok = {l.split('\t')[0] for l in open(cache_f) if l.rstrip('\n').endswith('\tOK')}


def md5_of(f):
    h = hashlib.md5()
    with open(f, 'rb') as fh:
        for b in iter(lambda: fh.read(1 << 24), b''):
            h.update(b)
    return h.hexdigest()


def verified(r):
    """True if the final file of r is complete. A zip without a .md5 sidecar counts as complete when no
    .partial is beside it (nothing to check it against)."""
    f = os.path.join(dest, r)
    if r.endswith('.md5'):
        return bool(re.match(r'[0-9a-f]{32}\b', open(f).read().strip()))
    if r in ok:
        return True
    if not os.path.exists(f + '.md5'):
        return not os.path.exists(f + '.partial')
    if md5_of(f) == open(f + '.md5').read().split()[0]:
        ok.add(r)
        return True
    return False


done, bad, stale_removed = [], [], 0
for r in rel:
    f = os.path.join(dest, r)
    if not os.path.exists(f) or os.path.exists(f + '.aspera-ckpt'):
        continue
    if not verified(r):
        if r.endswith('.zip') and os.path.exists(f + '.md5'):
            bad.append(r)
        continue
    if os.path.exists(f + '.partial'):
        os.remove(f + '.partial')
        stale_removed += 1
    done.append(r)
with open(cache_f, 'w') as out:
    out.write(''.join('%s\tOK\n' % r for r in sorted(ok)))
done_set = set(done)
missing = [r for r in rel if r not in done_set]
size = sum(os.path.getsize(os.path.join(dest, r)) for r in done)
print('files %d/%d finished (%.2f TB), missing %d, md5 OK %d, BAD %d, stale .partial removed %d'
      % (len(done), len(rel), size / 1e12, len(missing), len(ok), len(bad), stale_removed))
for r in bad:
    print('BAD', r)
with open(os.path.join(dest, 'missing_files.txt'), 'w') as f:
    f.write(''.join(m + '\n' for m in missing))
