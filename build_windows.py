"""Build a genuine Windows x64 PE executable on Linux/macOS/Windows with Zig.
Python embed & Zig are build dependencies only. Runtime is entirely offline.
Run from project root: python build_windows.py --zig /path/to/zig --embed python-win.zip
"""
import argparse,hashlib,io,json,os,subprocess,zipfile
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--zig',required=True);p.add_argument('--embed',required=True);p.add_argument('--output',default='Pharmacy.exe');a=p.parse_args()
root=Path(__file__).resolve().parent;build=root/'build-out';build.mkdir(exist_ok=True)
b=io.BytesIO()
with zipfile.ZipFile(b,'w',zipfile.ZIP_DEFLATED,compresslevel=7) as z:
 with zipfile.ZipFile(a.embed) as emb:
  for n in emb.namelist():
   if n=='python312._pth':z.writestr(n,'python312.zip\n.\n');continue
   z.writestr(n,emb.read(n))
 z.write(root/'app.py','app.py')
 for f in (root/'static').iterdir():z.write(f,'static/'+f.name)
payload=b.getvalue();(build/'payload.zip').write_bytes(payload);tag=hashlib.sha256(payload).hexdigest()[:12]
asm='.section .rdata,"dr"\n.global payload_start\n.global payload_end\npayload_start:\n.incbin "'+(build/'payload.zip').as_posix()+'"\npayload_end:\n';(build/'payload.s').write_text(asm)
(build/'tmp').mkdir(exist_ok=True);(build/'zig-cache-global').mkdir(exist_ok=True);(build/'zig-cache').mkdir(exist_ok=True)
env=dict(os.environ);env['TMPDIR']=str(build/'tmp');env['ZIG_GLOBAL_CACHE_DIR']=str(build/'zig-cache-global');env['ZIG_LOCAL_CACHE_DIR']=str(build/'zig-cache')
subprocess.run([str(Path(a.zig).resolve()),'cc','-target','x86_64-windows-gnu','-O2','-s','-municode','-Wl,--subsystem,windows','-DBUILD_TAG=L"'+tag+'"',str(root/'launcher.c'),str(build/'payload.s'),'-o',str(Path(a.output).resolve()),'-lshell32','-lole32','-luuid'],check=True,env=env)
print(json.dumps({'file':str(Path(a.output).resolve()),'runtime_tag':tag,'payload_bytes':len(payload)}))
