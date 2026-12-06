"""Build an embeddable Windows x64 Python 3.12 runtime zip from conda-forge packages.

Use this ONLY when python.org is unreachable (the official python-3.12.8-embed-amd64.zip is preferred).
The output has the same layout as the official embeddable package (python312.zip + .pyd/.dll in the root),
so it can be passed straight to build_windows.py --embed.
Needs: pip install zstandard packaging   (build machine only; the finished exe needs nothing).
"""
import argparse, hashlib, io, json, re, sys, tarfile, urllib.request, zipfile
import zstandard
from packaging.specifiers import SpecifierSet
from packaging.version import Version
BASE = 'https://conda.anaconda.org/conda-forge/win-64/'
PY = '3.12.8'
NEEDED = ['bzip2', 'libexpat', 'libffi', 'liblzma', 'libsqlite', 'libzlib', 'openssl', 'vc14_runtime']
DROP_LIB = ('test/', 'tests/', 'idlelib/', 'tkinter/', 'turtledemo/', 'ensurepip/', 'site-packages/', 'lib2to3/', 'distutils/', 'pydoc_data/', 'venv/')
ap = argparse.ArgumentParser(); ap.add_argument('--output', default='python-win-conda.zip'); ap.add_argument('--cache', default='conda-cache'); a = ap.parse_args()
import os; os.makedirs(a.cache, exist_ok=True)

def get(url, path):
    if not os.path.exists(path):
        with urllib.request.urlopen(url) as r, open(path, 'wb') as f: f.write(r.read())
    return path
repo = json.loads(zstandard.ZstdDecompressor().stream_reader(open(get(BASE + 'repodata.json.zst', os.path.join(a.cache, 'repodata.json.zst')), 'rb')).read())
pk = {**repo['packages'], **repo['packages.conda']}
def ver(x):
    try: return Version(x)
    except Exception: return Version('0')
def pick(name, spec=None, version=None, build=None):
    c = [(k, v) for k, v in pk.items() if v['name'] == name and (version is None or v['version'] == version) and (build is None or build in v['build'])]
    if spec:
        ss = SpecifierSet(spec, prereleases=True)
        c = [(k, v) for k, v in c if ver(v['version']) in ss]
    return max(c, key=lambda t: (ver(t[1]['version']), t[1]['build_number'], t[1]['timestamp']))
py_file, py_meta = pick('python', version=PY, build='cpython')
specs = {d.split()[0]: ' '.join(d.split()[1:2]) for d in py_meta['depends']}
chosen = {'python': (py_file, py_meta)}
for n in NEEDED:
    spec = specs.get(n, '')
    chosen[n] = pick(n, spec or None)
files = {}
for n, (fn, meta) in chosen.items():
    p = get(BASE + fn, os.path.join(a.cache, fn)); raw = open(p, 'rb').read()
    assert hashlib.sha256(raw).hexdigest() == meta['sha256'], 'checksum mismatch: ' + fn
    print('ok', fn)
    if fn.endswith('.conda'):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            inner = next(x for x in z.namelist() if x.startswith('pkg-') and x.endswith('.tar.zst'))
            tf = tarfile.open(fileobj=zstandard.ZstdDecompressor().stream_reader(io.BytesIO(z.read(inner))), mode='r|')
            for m in tf:
                if m.isfile(): files[(n, m.name)] = tf.extractfile(m).read()
    else:
        with tarfile.open(fileobj=io.BytesIO(raw), mode='r:bz2') as tf:
            for m in tf:
                if m.isfile(): files[(n, m.name)] = tf.extractfile(m).read()
out = io.BytesIO()
with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    std = io.BytesIO()
    with zipfile.ZipFile(std, 'w', zipfile.ZIP_DEFLATED) as sz:
        for (n, name), data in sorted(files.items()):
            if n == 'python' and name.startswith('Lib/') and not name.startswith('Lib/site-packages') and not any(name[4:].startswith(d) for d in DROP_LIB):
                rel = name[4:]
                if rel.endswith('.py'): sz.writestr(rel, data)
    z.writestr('python312.zip', std.getvalue())
    z.writestr('python312._pth', 'python312.zip\n.\n')
    for (n, name), data in sorted(files.items()):
        base = name.split('/')[-1]
        if n == 'python' and name in ('python.exe', 'pythonw.exe', 'python3.dll', 'python312.dll', 'vcruntime140.dll', 'vcruntime140_1.dll'): z.writestr(base, data)
        elif n == 'python' and name.startswith('DLLs/') and base.endswith(('.pyd', '.dll')) and not base.startswith(('_tkinter', '_testcapi', '_test', 'xxlimited', '_ctypes_test', 'tcl', 'tk')): z.writestr(base, data)
        elif n != 'python' and name.startswith('Library/bin/') and base.endswith('.dll') and not base.startswith(('tcl', 'tk', 'sqlite3.exe', 'vcamp', 'vccorlib', 'concrt')): z.writestr(base, data)
        elif n == 'python' and name == 'LICENSE_PYTHON.txt': z.writestr('LICENSE.txt', data)
open(a.output, 'wb').write(out.getvalue()); print('written', a.output, len(out.getvalue()))
