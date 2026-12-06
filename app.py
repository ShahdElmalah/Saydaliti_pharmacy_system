"""Offline Pharmacy — Python standard library only. Windows 10/11 x64."""
import base64, datetime as dt, hashlib, hmac, io, json, os, re, secrets, shutil, sqlite3, sys, threading, time, webbrowser, zipfile
from pathlib import Path
from contextlib import closing
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from http.cookies import SimpleCookie
from urllib.parse import urlparse, parse_qs
from xml.sax.saxutils import escape
ROOT=Path(__file__).resolve().parent
DATA=Path(os.environ.get('PHARMACY_DATA', str(Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'OfflinePharmacy')))
DATA.mkdir(parents=True,exist_ok=True)
DB=DATA/'pharmacy.db'
SESSIONS={}; ATTEMPTS={}; LOCK=threading.RLock()
ROLES=('manager','pharmacist','employee')
def now(): return dt.datetime.now().isoformat(timespec='seconds')
def today(): return dt.date.today()
def connect():
 c=sqlite3.connect(DB,timeout=20);c.row_factory=sqlite3.Row;c.execute('PRAGMA foreign_keys=ON');return c
SCHEMA='''
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,name TEXT NOT NULL,username TEXT NOT NULL COLLATE NOCASE UNIQUE,email TEXT NOT NULL COLLATE NOCASE UNIQUE,password_hash TEXT NOT NULL,role TEXT NOT NULL CHECK(role IN ('manager','pharmacist','employee')),active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS medicines(id INTEGER PRIMARY KEY,name TEXT NOT NULL COLLATE NOCASE UNIQUE,ingredient TEXT NOT NULL,quantity INTEGER NOT NULL CHECK(quantity>=0),expiry TEXT NOT NULL,price INTEGER NOT NULL CHECK(price>=0),minimum INTEGER NOT NULL CHECK(minimum>=0),rx INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS invoices(id INTEGER PRIMARY KEY,date TEXT NOT NULL,total INTEGER NOT NULL,discount INTEGER NOT NULL,paid INTEGER NOT NULL,method TEXT NOT NULL,approver_id INTEGER REFERENCES users(id));
CREATE TABLE IF NOT EXISTS sales(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),invoice_id INTEGER NOT NULL UNIQUE REFERENCES invoices(id),date TEXT NOT NULL,total INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sale_items(id INTEGER PRIMARY KEY,sale_id INTEGER NOT NULL REFERENCES sales(id),medicine_id INTEGER NOT NULL REFERENCES medicines(id),name TEXT NOT NULL,ingredient TEXT NOT NULL,quantity INTEGER NOT NULL,unit_price INTEGER NOT NULL,subtotal INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS prescriptions(id INTEGER PRIMARY KEY,sale_id INTEGER NOT NULL UNIQUE REFERENCES sales(id),patient TEXT NOT NULL,doctor TEXT NOT NULL,date TEXT NOT NULL,dosage TEXT NOT NULL,duration TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,date TEXT NOT NULL,user_id INTEGER REFERENCES users(id),action TEXT NOT NULL,details TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stock_movements(id INTEGER PRIMARY KEY,date TEXT NOT NULL,user_id INTEGER NOT NULL REFERENCES users(id),medicine_id INTEGER NOT NULL REFERENCES medicines(id),delta INTEGER NOT NULL,reason TEXT NOT NULL);
PRAGMA user_version=1;
'''
def initialize():
 with connect() as c: c.executescript(SCHEMA)
def hashpw(p):
 salt=secrets.token_hex(16);return salt+'$'+hashlib.pbkdf2_hmac('sha256',p.encode(),bytes.fromhex(salt),240000).hex()
def verify(p,stored):
 try:
  salt,digest=stored.split('$');return hmac.compare_digest(hashlib.pbkdf2_hmac('sha256',p.encode(),bytes.fromhex(salt),240000).hex(),digest)
 except Exception:return False
def require(ok,msg):
 if not ok:raise ValueError(msg)
def textfield(d,k,maxlen=150):
 v=str(d.get(k,'')).strip();require(0<len(v)<=maxlen,'أدخل قيمة صحيحة للحقل: '+k);return v
def integer(v,minimum=0,maximum=100000000):
 require(not isinstance(v,bool) and str(v).isdigit(),'أدخل عددًا صحيحًا موجبًا');v=int(v);require(minimum<=v<=maximum,'العدد خارج النطاق المسموح');return v
def money(v):
 from decimal import Decimal,InvalidOperation
 try:
  d=Decimal(str(v));require(d.is_finite() and 0<=d<=100000000 and d.as_tuple().exponent>=-2,'المبلغ غير صحيح؛ استخدم منزلتين عشريتين بحد أقصى');return int(d*100)
 except InvalidOperation:raise ValueError('المبلغ غير صحيح')
def userfields(d):
 name=textfield(d,'name');username=textfield(d,'username',60);email=textfield(d,'email',150).lower();role=d.get('role')
 require(re.fullmatch(r'[A-Za-z0-9_.-]{3,60}',username),'اسم المستخدم: حروف إنجليزية وأرقام و . _ - بحد أدنى 3 أحرف')
 require(re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',email),'الإيميل غير صحيح');require(role in ROLES,'الدور غير صحيح');return name,username,email,role
def audit(c,uid,action,details=''):c.execute('INSERT INTO audit(date,user_id,action,details) VALUES(?,?,?,?)',(now(),uid,action,str(details)[:1000]))
def rows(c,sql,args=()):return [dict(x) for x in c.execute(sql,args)]
def status(m):
 days=(dt.date.fromisoformat(m['expiry'])-today()).days
 return 'منتهي' if days<0 else ('ينتهي اليوم' if days==0 else ('خلال 30 يوم' if days<=30 else ('خلال 60 يوم' if days<=60 else 'سليم')))
def backup():
 target=DATA/'backups'/f'pharmacy-{today()}.db';target.parent.mkdir(exist_ok=True)
 if not target.exists() or time.time()-target.stat().st_mtime>300:
  temp=target.with_suffix('.tmp')
  with LOCK,connect() as c:
   if c.execute('SELECT COUNT(*) FROM users').fetchone()[0]==0:return
   with closing(sqlite3.connect(temp)) as dest:c.backup(dest)
   os.replace(temp,target)
  for old in sorted(target.parent.glob('pharmacy-*.db'))[:-14]:old.unlink()
def auto_backup():
 while True:
  try:backup()
  except Exception:pass
  time.sleep(60)
def xlsx(data):
 out=io.BytesIO()
 with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
  z.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
  z.writestr('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
  z.writestr('xl/workbook.xml','<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Report" sheetId="1" r:id="rId1"/></sheets></workbook>')
  z.writestr('xl/_rels/workbook.xml.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
  body=''
  for i,row in enumerate(data,1):
   body+=f'<row r="{i}">'+''.join('<c t="inlineStr"><is><t>'+escape(str(v))+'</t></is></c>' if not isinstance(v,(int,float)) else '<c><v>'+str(v)+'</v></c>' for v in row)+'</row>'
  z.writestr('xl/worksheets/sheet1.xml','<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetViews><sheetView workbookViewId="0" rightToLeft="1"/></sheetViews><sheetData>'+body+'</sheetData></worksheet>')
 return out.getvalue()
def report(c,start,end):
 dt.date.fromisoformat(start);dt.date.fromisoformat(end);require(start<=end,'بداية الفترة بعد نهايتها')
 items=rows(c,'''SELECT s.*,i.discount,i.method,u.name as user FROM sales s JOIN invoices i ON i.id=s.invoice_id JOIN users u ON u.id=s.user_id WHERE substr(s.date,1,10) BETWEEN ? AND ? ORDER BY s.id DESC''',(start,end))
 risk=rows(c,'SELECT * FROM medicines WHERE expiry<=? AND quantity>0 ORDER BY expiry',((today()+dt.timedelta(days=60)).isoformat(),))
 for m in risk:m['status']=status(m);m['value']=m['price']*m['quantity']
 return dict(sales=items,risk=risk,revenue=sum(x['total'] for x in items),discount=sum(x['discount'] for x in items),count=len(items),expired_value=sum(x['value'] for x in risk if x['expiry']<today().isoformat()),near_value=sum(x['value'] for x in risk if x['expiry']>=today().isoformat()))
class Handler(BaseHTTPRequestHandler):
 server_version='OfflinePharmacy/1.0'
 def log_message(self,*a):pass
 def send(self,data,code=200,kind='application/json; charset=utf-8',headers=None):
  if kind.startswith('application/json'):data=json.dumps(data,ensure_ascii=False).encode()
  elif isinstance(data,str):data=data.encode()
  self.send_response(code);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('X-Frame-Options','DENY');self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; form-action 'self'")
  for k,v in (headers or {}).items():self.send_header(k,v)
  self.end_headers();self.wfile.write(data)
 def user(self,c):
  cookie=SimpleCookie();cookie.load(self.headers.get('Cookie',''));token=cookie.get('session');s=SESSIONS.get(token.value if token else '')
  require(s and s['expires']>time.time(),'انتهت الجلسة؛ سجل الدخول')
  u=c.execute('SELECT id,name,username,email,role,active FROM users WHERE id=?',(s['uid'],)).fetchone();require(u and u['active'],'الحساب غير مفعل')
  if self.command=='POST':require(hmac.compare_digest(self.headers.get('X-CSRF',''),s['csrf']),'طلب غير مصرح')
  return dict(u),s
 def manager(self,u):require(u['role']=='manager','هذه العملية للمدير فقط')
 def do_GET(self):self.handle_request(False)
 def do_POST(self):self.handle_request(True)
 def handle_request(self,post):
  try:
   require(self.headers.get('Host')==f'127.0.0.1:{self.server.server_port}','عنوان غير مسموح')
   path=urlparse(self.path).path;q=parse_qs(urlparse(self.path).query)
   if post:
    require(self.headers.get('Origin')==f'http://127.0.0.1:{self.server.server_port}','مصدر الطلب غير مسموح')
    n=int(self.headers.get('Content-Length','0'));require(0<n<=30*1024*1024,'حجم الطلب غير مسموح');d=json.loads(self.rfile.read(n))
   else:d={}
   if not path.startswith('/api/'):
    require(not post,'طلب غير مسموح');f={'/':'index.html','/app.js':'app.js','/style.css':'style.css'}.get(path);require(f,'الصفحة غير موجودة')
    return self.send((ROOT/'static'/f).read_bytes(),kind={'index.html':'text/html; charset=utf-8','app.js':'application/javascript; charset=utf-8','style.css':'text/css; charset=utf-8'}[f])
   with LOCK,connect() as c:
    if path=='/api/status':return self.send({'setup':c.execute('SELECT COUNT(*) FROM users').fetchone()[0]==0})
    if path=='/api/setup' and post:
     require(c.execute('SELECT COUNT(*) FROM users').fetchone()[0]==0,'تم إعداد النظام بالفعل');d['role']='manager';name,username,email,role=userfields(d);pw=textfield(d,'password',128);require(len(pw)>=10,'كلمة المرور 10 أحرف على الأقل')
     c.execute('INSERT INTO users(name,username,email,password_hash,role) VALUES(?,?,?,?,?)',(name,username,email,hashpw(pw),role));audit(c,1,'إعداد النظام');return self.send({'ok':True})
    if path=='/api/login' and post:
     key=self.client_address[0];a=ATTEMPTS.get(key,[]);a=[t for t in a if t>time.time()-300];require(len(a)<8,'محاولات كثيرة؛ انتظر خمس دقائق');ATTEMPTS[key]=a+[time.time()]
     ident=textfield(d,'identity');u=c.execute('SELECT * FROM users WHERE username=? COLLATE NOCASE OR email=? COLLATE NOCASE',(ident,ident)).fetchone()
     require(u and u['active'] and verify(str(d.get('password','')),u['password_hash']),'بيانات الدخول غير صحيحة أو الحساب غير مفعل');ATTEMPTS.pop(key,None)
     token=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(32);SESSIONS[token]={'uid':u['id'],'csrf':csrf,'expires':time.time()+8*3600};audit(c,u['id'],'تسجيل دخول')
     return self.send({'ok':True},headers={'Set-Cookie':f'session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800'})
    u,s=self.user(c);uid=u['id']
    if path=='/api/me':return self.send({'user':u,'csrf':s['csrf'],'data_path':str(DATA) if u['role']=='manager' else '', 'today':str(today())})
    if path=='/api/logout' and post:
     for k,v in list(SESSIONS.items()):
      if v is s:SESSIONS.pop(k,None)
     return self.send({'ok':True},headers={'Set-Cookie':'session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'})
    if path=='/api/shutdown' and post:
     audit(c,uid,'إغلاق البرنامج');self.send({'ok':True});threading.Thread(target=self.server.shutdown,daemon=True).start();return
    if path=='/api/password' and post:
     old=c.execute('SELECT password_hash FROM users WHERE id=?',(uid,)).fetchone()[0];require(verify(str(d.get('old','')),old),'كلمة المرور الحالية غير صحيحة');pw=textfield(d,'password',128);require(len(pw)>=10,'كلمة المرور 10 أحرف على الأقل');c.execute('UPDATE users SET password_hash=? WHERE id=?',(hashpw(pw),uid));audit(c,uid,'تغيير كلمة المرور')
     for k,v in list(SESSIONS.items()):
      if v['uid']==uid and v is not s:SESSIONS.pop(k,None)
     return self.send({'ok':True})
    if path=='/api/medicines' and not post:
     meds=rows(c,'SELECT * FROM medicines ORDER BY name')
     for m in meds:m['status']=status(m);m['days']=(dt.date.fromisoformat(m['expiry'])-today()).days
     audit(c,uid,'عرض المخزون');return self.send(meds)
    if path=='/api/medicine' and post:
     require(u['role']!='employee','إضافة وتعديل الأدوية للمدير والصيدلي');name=textfield(d,'name');ingredient=textfield(d,'ingredient');quantity=integer(d.get('quantity'));minimum=integer(d.get('minimum'));price=money(d.get('price'));expiry=textfield(d,'expiry',10);dt.date.fromisoformat(expiry);rx=1 if d.get('rx') else 0;mid=d.get('id')
     if mid:
      old=c.execute('SELECT quantity FROM medicines WHERE id=?',(integer(mid,1),)).fetchone();require(old,'الدواء غير موجود');require(quantity==old['quantity'],'عدّل الكمية من حركة المخزون لمنع تعارض التعديلات')
      c.execute('UPDATE medicines SET name=?,ingredient=?,expiry=?,price=?,minimum=?,rx=? WHERE id=?',(name,ingredient,expiry,price,minimum,rx,mid))
     else:
      cur=c.execute('INSERT INTO medicines(name,ingredient,quantity,expiry,price,minimum,rx) VALUES(?,?,?,?,?,?,?)',(name,ingredient,quantity,expiry,price,minimum,rx));mid=cur.lastrowid
      c.execute('INSERT INTO stock_movements(date,user_id,medicine_id,delta,reason) VALUES(?,?,?,?,?)',(now(),uid,mid,quantity,'رصيد افتتاحي'))
     audit(c,uid,'حفظ دواء',mid);return self.send({'ok':True,'id':mid})
    if path=='/api/stock' and post:
     mid=integer(d.get('id'),1);require(re.fullmatch(r'-?[0-9]+',str(d.get('delta',''))),'أدخل فرق كمية صحيحًا');delta=int(d.get('delta',0));require(-100000000<=delta<=100000000 and delta!=0,'أدخل فرق كمية صحيحًا غير صفر');reason=textfield(d,'reason',250)
     m=c.execute('SELECT * FROM medicines WHERE id=?',(mid,)).fetchone();require(m,'الدواء غير موجود');require(0<=m['quantity']+delta<=100000000,'الكمية الناتجة غير صحيحة')
     c.execute('UPDATE medicines SET quantity=quantity+? WHERE id=?',(delta,mid));c.execute('INSERT INTO stock_movements(date,user_id,medicine_id,delta,reason) VALUES(?,?,?,?,?)',(now(),uid,mid,delta,reason));audit(c,uid,'تعديل المخزون',f'{mid}: {delta}; {reason}');return self.send({'ok':True})
    if path=='/api/sale' and post:
     lines=d.get('items');require(isinstance(lines,list) and 0<len(lines)<=500,'الفاتورة فارغة أو كبيرة جدًا');seen=set();items=[];subtotal=0;needs_rx=False
     for line in lines:
      mid=integer(line.get('id'),1);qty=integer(line.get('quantity'),1);require(mid not in seen,'دواء مكرر في الفاتورة');seen.add(mid);m=c.execute('SELECT * FROM medicines WHERE id=?',(mid,)).fetchone();require(m,'دواء غير موجود');require(m['expiry']>=str(today()),'لا يمكن بيع دواء منتهي: '+m['name']);require(qty<=m['quantity'],'الكمية غير متاحة: '+m['name']);require(integer(line.get('unit_price'),0,10000000000)==m['price'],'تغير سعر الدواء؛ أعد إضافته للسلة: '+m['name']);subtotal+=qty*m['price'];needs_rx=needs_rx or m['rx'];items.append((m,qty))
     rx=d.get('prescription') or {}
     if needs_rx:
      for k in ['patient','doctor','dosage','duration']:textfield(rx,k,300)
      dt.date.fromisoformat(textfield(rx,'date',10));require(rx['date']<=str(today()),'تاريخ الروشتة لا يكون في المستقبل')
     discount=money(d.get('discount',0));require(discount<=subtotal,'الخصم أكبر من الإجمالي');approver=None
     if discount:
      if u['role']=='manager':approver=uid
      else:
       a=c.execute('SELECT * FROM users WHERE (username=? COLLATE NOCASE OR email=? COLLATE NOCASE) AND active=1 AND role="manager"',(str(d.get('manager','')),str(d.get('manager','')))).fetchone();require(a and verify(str(d.get('manager_password','')),a['password_hash']),'الخصم يتطلب موافقة المدير وبياناته الصحيحة');approver=a['id']
     total=subtotal-discount;paid=money(d.get('paid',0));require(paid>=total,'المبلغ المدفوع أقل من المطلوب');method=d.get('method');require(method in ['cash','card','wallet'],'طريقة الدفع غير صحيحة');stamp=now()
     inv=c.execute('INSERT INTO invoices(date,total,discount,paid,method,approver_id) VALUES(?,?,?,?,?,?)',(stamp,total,discount,paid,method,approver)).lastrowid
     sale=c.execute('INSERT INTO sales(user_id,invoice_id,date,total) VALUES(?,?,?,?)',(uid,inv,stamp,total)).lastrowid
     for m,qty in items:
      c.execute('UPDATE medicines SET quantity=quantity-? WHERE id=?',(qty,m['id']));c.execute('INSERT INTO sale_items(sale_id,medicine_id,name,ingredient,quantity,unit_price,subtotal) VALUES(?,?,?,?,?,?,?)',(sale,m['id'],m['name'],m['ingredient'],qty,m['price'],qty*m['price']));c.execute('INSERT INTO stock_movements(date,user_id,medicine_id,delta,reason) VALUES(?,?,?,?,?)',(stamp,uid,m['id'],-qty,'بيع #'+str(inv)))
     if needs_rx:c.execute('INSERT INTO prescriptions(sale_id,patient,doctor,date,dosage,duration) VALUES(?,?,?,?,?,?)',(sale,rx['patient'],rx['doctor'],rx['date'],rx['dosage'],rx['duration']))
     audit(c,uid,'إتمام بيع',inv);return self.send({'ok':True,'invoice_id':inv,'change':paid-total})
    if path=='/api/invoice':
     inv=integer(q.get('id',['0'])[0],1);srow=c.execute('SELECT s.*,u.name as user,i.discount,i.paid,i.method FROM sales s JOIN invoices i ON i.id=s.invoice_id JOIN users u ON u.id=s.user_id WHERE i.id=?',(inv,)).fetchone();require(srow,'الفاتورة غير موجودة');require(u['role']!='employee' or srow['user_id']==uid,'غير مسموح');audit(c,uid,'عرض فاتورة',inv);return self.send(dict(sale=dict(srow),items=rows(c,'SELECT * FROM sale_items WHERE sale_id=?',(srow['id'],)),prescription=rows(c,'SELECT * FROM prescriptions WHERE sale_id=?',(srow['id'],))))
    if path in ['/api/report','/api/export']:
     require(u['role']!='employee','التقارير للمدير والصيدلي');start=q.get('start',[str(today())])[0];end=q.get('end',[str(today())])[0];r=report(c,start,end);audit(c,uid,'تقرير',start+' / '+end)
     if path=='/api/export':
      data=[['تقرير المبيعات',start,end],['الفاتورة','التاريخ','المستخدم','الصافي ج.م','الخصم ج.م','الدفع']]+[[x['invoice_id'],x['date'],x['user'],x['total']/100,x['discount']/100,x['method']] for x in r['sales']]+[['إجمالي الإيراد',r['revenue']/100],[],['مخاطر المخزون الحالية'],['الدواء','الصلاحية','الكمية','الحالة','قيمة بيع تقديرية ج.م']]+[[x['name'],x['expiry'],x['quantity'],x['status'],x['value']/100] for x in r['risk']]
      return self.send(xlsx(data),kind='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':'attachment; filename="pharmacy-report.xlsx"'})
     return self.send(r)
    if path=='/api/users' and not post:
     self.manager(u);return self.send(rows(c,'SELECT id,name,username,email,role,active FROM users ORDER BY id'))
    if path=='/api/user' and post:
     self.manager(u);name,username,email,role=userfields(d);active=1 if d.get('active') else 0;pw=str(d.get('password',''));target=d.get('id')
     if target:
      target=integer(target,1);old=c.execute('SELECT * FROM users WHERE id=?',(target,)).fetchone();require(old,'الحساب غير موجود')
      if old['role']=='manager' and old['active'] and (role!='manager' or not active):require(c.execute('SELECT COUNT(*) FROM users WHERE role="manager" AND active=1').fetchone()[0]>1,'لا يمكن تعطيل أو تخفيض صلاحية آخر مدير')
      require(target!=uid or (active and role=='manager'),'لا يمكن تعطيل حسابك أو تغيير دورك الحالي');c.execute('UPDATE users SET name=?,username=?,email=?,role=?,active=? WHERE id=?',(name,username,email,role,active,target))
      if pw:require(len(pw)>=10 and len(pw)<=128,'كلمة المرور من 10 إلى 128 حرفًا');c.execute('UPDATE users SET password_hash=? WHERE id=?',(hashpw(pw),target))
     else:
      require(10<=len(pw)<=128,'كلمة المرور من 10 إلى 128 حرفًا');target=c.execute('INSERT INTO users(name,username,email,password_hash,role,active) VALUES(?,?,?,?,?,?)',(name,username,email,hashpw(pw),role,active)).lastrowid
     for k,v in list(SESSIONS.items()):
      if v['uid']==target and v is not s:SESSIONS.pop(k,None)
     audit(c,uid,'حفظ مستخدم',target);return self.send({'ok':True})
    if path=='/api/audit':self.manager(u);return self.send(rows(c,'SELECT a.*,u.name as user FROM audit a LEFT JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT 500'))
    if path=='/api/movements':self.manager(u);return self.send(rows(c,'SELECT sm.*,m.name as medicine,u.name as user FROM stock_movements sm JOIN medicines m ON m.id=sm.medicine_id JOIN users u ON u.id=sm.user_id ORDER BY sm.id DESC LIMIT 500'))
    if path=='/api/backup':
     self.manager(u);audit(c,uid,'تصدير نسخة احتياطية');c.commit();dest=DATA/'export.db'
     with closing(sqlite3.connect(dest)) as out:c.backup(out)
     data=dest.read_bytes();dest.unlink();return self.send(data,kind='application/octet-stream',headers={'Content-Disposition':f'attachment; filename="pharmacy-{today()}.db"'})
    if path=='/api/restore' and post:
     self.manager(u);require(verify(str(d.get('password','')),c.execute('SELECT password_hash FROM users WHERE id=?',(uid,)).fetchone()[0]),'كلمة مرور المدير غير صحيحة');raw=base64.b64decode(d.get('file',''),validate=True);require(raw.startswith(b'SQLite format 3\x00'),'ملف غير صحيح');temp=DATA/'restore-check.db';temp.write_bytes(raw)
     try:
      with closing(sqlite3.connect(temp)) as test:
       require(test.execute('PRAGMA integrity_check').fetchone()[0]=='ok','ملف النسخة تالف');require(test.execute('PRAGMA user_version').fetchone()[0]==1,'إصدار النسخة غير مدعوم')
       expected={r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")};actual={r[0] for r in test.execute("SELECT name FROM sqlite_master WHERE type='table'")};require(actual==expected,'النسخة ليست من هذا النظام')
       for table in expected:require(list(test.execute(f'PRAGMA table_info({table})'))==[tuple(r) for r in c.execute(f'PRAGMA table_info({table})')],'بنية النسخة غير صحيحة')
       require(not list(test.execute('PRAGMA foreign_key_check')),'علاقات النسخة تالفة');require(test.execute('SELECT COUNT(*) FROM users WHERE role="manager" AND active=1').fetchone()[0]>0,'النسخة لا تحتوي على مدير مفعل')
      c.commit();safe=DATA/'backups'/('before-restore-'+dt.datetime.now().strftime('%Y%m%d-%H%M%S')+'.db');safe.parent.mkdir(exist_ok=True)
      with closing(sqlite3.connect(safe)) as out:c.backup(out)
      with closing(sqlite3.connect(temp)) as source:source.backup(c)
      audit(c,None,'استعادة نسخة احتياطية');SESSIONS.clear()
     finally:temp.unlink(missing_ok=True)
     return self.send({'ok':True})
    raise ValueError('العملية غير موجودة')
  except sqlite3.IntegrityError:self.send({'error':'الاسم أو الإيميل مكرر، أو البيانات تخالف قواعد النظام'},400)
  except (ValueError,TypeError,KeyError,OverflowError) as e:self.send({'error':str(e) if isinstance(e,ValueError) else 'تحقق من البيانات المدخلة'},400)
  except Exception:
   import traceback
   with open(DATA/'errors.log','a',encoding='utf-8') as log:log.write(now()+'\n'+traceback.format_exc()+'\n')
   self.send({'error':'تعذر تنفيذ العملية؛ حاول مرة أخرى وتحقق من مساحة القرص'},500)
def main():
 global INSTANCE_LOCK
 INSTANCE_LOCK=open(DATA/'instance.lock','a+b')
 if sys.platform=='win32':
  import msvcrt
  INSTANCE_LOCK.seek(0);INSTANCE_LOCK.write(b'0');INSTANCE_LOCK.flush();INSTANCE_LOCK.seek(0)
  try:msvcrt.locking(INSTANCE_LOCK.fileno(),msvcrt.LK_NBLCK,1)
  except OSError:
   if (DATA/'running.url').exists():webbrowser.open((DATA/'running.url').read_text())
   return
 initialize();backup();threading.Thread(target=auto_backup,daemon=True).start()
 server=ThreadingHTTPServer(('127.0.0.1',int(os.environ.get('PHARMACY_PORT','0'))),Handler);server.daemon_threads=True
 url=f'http://127.0.0.1:{server.server_port}/';(DATA/'running.url').write_text(url)
 if not os.environ.get('PHARMACY_NO_BROWSER'):webbrowser.open(url)
 print(url,flush=True);server.serve_forever()
if __name__=='__main__':main()
