#!/usr/bin/env python3
"""Get the FULL Aspera transfer spec of a web-portal download by replaying the portal's token request found in a HAR
file, with the user's own logged-in session (the cookie in the HAR; ask the user before replaying it).

When: a portal (e.g. BALSA / ConnectomeDB-style imaging portals) offers no HTTPS link, only "download with Aspera
Connect": the page POSTs to a token endpoint and hands the returned transfer spec to Aspera Connect on the user's
computer. Browser devtools truncate response bodies at about 1 MB (one browser pads the rest with NUL), and the spec of
a large package is bigger, so the token / remote_host part is lost from the saved HAR. Replaying the request returns
the whole spec. Run this ON THE HOST whose IP address the browser used (tokens can be bound to it), then download there
with aspera_download.sh.

Usage: aspera_spec_from_har.py <file.har> [url_suffix=/project/downloadToken] [out=~/.aspera_spec/ts_full.json]
  url_suffix  end of the token request URL as seen in the devtools Network panel
Secrets (cookie, token) are never printed; the output is written with mode 600 in a mode-700 folder.
Delete the HAR, the spec and file lists after the download (ask the user first). Standard library only.
"""
import collections, json, os, re, sys, urllib.request

if len(sys.argv) < 2 or sys.argv[1] in ('-h', '--help'):
    sys.exit(__doc__)
har = sys.argv[1]
suffix = sys.argv[2] if len(sys.argv) > 2 else '/project/downloadToken'
out = os.path.expanduser(sys.argv[3] if len(sys.argv) > 3 else '~/.aspera_spec/ts_full.json')
reqs = [x['request'] for x in json.load(open(har))['log']['entries'] if x['request']['url'].split('?')[0].endswith(suffix)]
if not reqs:
    sys.exit('no request ending with %s in the HAR' % suffix)
e = reqs[-1]
body = (e.get('postData') or {}).get('text') or ''
if len(body) >= 1048576 or '\x00' in body:
    sys.exit('request body truncated in the HAR (devtools 1 MB limit) - cannot replay')
skip = {'host', 'content-length', 'connection', 'te', 'priority', 'accept-encoding'}
hdr = {h['name']: h['value'] for h in e['headers'] if h['name'].lower() not in skip}
req = urllib.request.Request(e['url'], data=body.encode() if body else None, headers=hdr, method=e['method'])
data = urllib.request.urlopen(req, timeout=300).read()
print('response bytes', len(data), 'NUL', data.count(b'\x00'))
d = json.loads(data.decode())
os.makedirs(os.path.dirname(out), mode=0o700, exist_ok=True)
old = os.umask(0o077)
with open(out, 'w') as f:
    json.dump(d, f)
os.umask(old)
os.chmod(out, 0o600)
for i, s in enumerate(d['transfer_specs']):
    ts = s['transfer_spec']
    print('spec', i, {k: ('<hidden len %d>' % len(str(v)) if re.search('token|cookie|pass|secret', k, re.I) else v)
                      for k, v in ts.items() if k != 'paths'})
    src = [p['source'] for p in ts['paths']]
    print('  paths', len(src), collections.Counter(os.path.splitext(x)[1] for x in src).most_common(5))
print('saved', out)
