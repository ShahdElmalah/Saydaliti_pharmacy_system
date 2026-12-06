"""Integration tests using an isolated database and real HTTP requests."""
import concurrent.futures,datetime as dt,http.cookiejar,io,json,os,subprocess,sys,tempfile,time,unittest,urllib.request,urllib.error,zipfile,base64,sqlite3
from pathlib import Path
class Client:
 def __init__(self,url):self.url=url.rstrip('/');self.csrf='';self.jar=http.cookiejar.CookieJar();self.opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
 def call(self,path,data=None,raw=False):
  h={'Origin':self.url,'X-CSRF':self.csrf};body=None
  if data is not None:body=json.dumps(data).encode();h['Content-Type']='application/json'
  req=urllib.request.Request(self.url+'/api/'+path,data=body,headers=h)
  try:
   with self.opener.open(req) as r:return r.read() if raw else json.load(r)
  except urllib.error.HTTPError as e:raise ValueError(json.load(e)['error'])
 def login(self,identity,pw):self.call('login',{'identity':identity,'password':pw});self.csrf=self.call('me')['csrf'];return self
class SystemTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.temp=tempfile.TemporaryDirectory();env=dict(os.environ,PHARMACY_DATA=cls.temp.name,PHARMACY_NO_BROWSER='1',PHARMACY_PORT='0');cls.proc=subprocess.Popen([sys.executable,str(Path(__file__).with_name('app.py'))],env=env,stdout=subprocess.PIPE,text=True);cls.url=cls.proc.stdout.readline().strip();cls.c=Client(cls.url);cls.pw='Manager-Test-123!';cls.c.call('setup',dict(name='مدير الاختبار',username='admin',email='admin@example.com',password=cls.pw));cls.c.login('ADMIN@example.com',cls.pw)
 @classmethod
 def tearDownClass(cls):cls.proc.terminate();cls.proc.wait();cls.proc.stdout.close();cls.temp.cleanup()
 def med(self,name,quantity=10,days=100,rx=False,ingredient='Test ingredient'):
  return self.c.call('medicine',dict(name=name,ingredient=ingredient,quantity=quantity,expiry=str(dt.date.today()+dt.timedelta(days=days)),price='12.50',minimum=5,rx=rx))['id']
 def sale(self,mid,qty=1,**kw):
  d=dict(items=[dict(id=mid,quantity=qty,unit_price=1250)],discount=0,paid='1000',method='cash');d.update(kw);return self.c.call('sale',d)
 def test_01_setup_and_unique(self):
  self.assertFalse(self.c.call('status')['setup'])
  with self.assertRaises(ValueError):self.c.call('setup',{})
  self.med('Duplicate')
  with self.assertRaises(ValueError):self.med('duplicate')
 def test_02_expiry_stock_rx_atomic(self):
  mid=self.med('Expired',days=-1)
  with self.assertRaises(ValueError):self.sale(mid)
  mid=self.med('RX',rx=True)
  with self.assertRaises(ValueError):self.sale(mid)
  with self.assertRaises(ValueError):self.sale(mid,qty=11)
  self.assertEqual(next(m for m in self.c.call('medicines') if m['id']==mid)['quantity'],10)
  r=self.sale(mid,prescription=dict(patient='مريض',doctor='طبيب',date=str(dt.date.today()),dosage='RX قرص يومي',duration='أسبوع'))
  self.assertEqual(len(self.c.call('invoice?id='+str(r['invoice_id']))['prescription']),1)
  self.assertEqual(next(m for m in self.c.call('medicines') if m['id']==mid)['quantity'],9)
 def test_03_employee_permissions_discount(self):
  self.c.call('user',dict(name='Employee',username='employee',email='staff@example.com',password='Employee-123!',role='employee',active=True));staff=Client(self.url).login('employee','Employee-123!')
  for path in ['users','report','audit','movements','backup']:
   with self.assertRaises(ValueError):staff.call(path)
  with self.assertRaises(ValueError):staff.call('medicine',dict(name='bypass'))
  mid=self.med('Employee sale')
  data=dict(items=[dict(id=mid,quantity=1,unit_price=1250)],discount='1.00',paid='20',method='wallet')
  with self.assertRaises(ValueError):staff.call('sale',data)
  data.update(manager='admin@example.com',manager_password=self.pw);r=staff.call('sale',data);self.assertEqual(staff.call('invoice?id='+str(r['invoice_id']))['sale']['total'],1150)
  staff.call('stock',dict(id=mid,delta=-1,reason='تسوية'))
  with self.assertRaises(ValueError):staff.call('stock',dict(id=mid,delta=-100,reason='test'))
  self.c.call('user',dict(id=2,name='Employee',username='employee',email='staff@example.com',password='',role='employee',active=False))
  with self.assertRaises(ValueError):staff.call('me')
 def test_03b_removed_pages_gone(self):
  for path in ['sales','prescriptions']:
   with self.assertRaises(ValueError):self.c.call(path)
 def test_04_concurrent_overselling(self):
  mid=self.med('Last box',quantity=1)
  def sell(_):
   try:self.sale(mid);return True
   except ValueError:return False
  with concurrent.futures.ThreadPoolExecutor(max_workers=2) as p:result=list(p.map(sell,[1,2]))
  self.assertEqual(sorted(result),[False,True]);self.assertEqual(next(m for m in self.c.call('medicines') if m['id']==mid)['quantity'],0)
 def test_05_reports_exports(self):
  r=self.c.call('report');self.assertGreater(r['revenue'],0);self.assertTrue(any(x['status']=='منتهي' for x in r['risk']))
  raw=self.c.call('export',raw=True)
  with zipfile.ZipFile(io.BytesIO(raw)) as z:self.assertIn('xl/worksheets/sheet1.xml',z.namelist())
  try:
   import openpyxl
   wb=openpyxl.load_workbook(io.BytesIO(raw));self.assertGreater(wb.active.max_row,5)
  except ImportError:pass
 def test_06_csrf_and_last_manager(self):
  old=self.c.csrf;self.c.csrf='wrong'
  with self.assertRaises(ValueError):self.c.call('stock',dict(id=1,delta=1,reason='CSRF'))
  self.c.csrf=old
  with self.assertRaises(ValueError):self.c.call('user',dict(id=1,name='Admin',username='admin',email='admin@example.com',role='employee',active=True))
  with self.assertRaises(ValueError):self.c.call('sale',dict(items=[dict(id=1,quantity=1,unit_price=1)],paid=100,method='cash'))
 def test_07_backup_restore_persistence(self):
  raw=self.c.call('backup',raw=True);self.assertTrue(raw.startswith(b'SQLite format 3'))
  name='After backup';self.med(name);self.c.call('restore',dict(file=base64.b64encode(raw).decode(),password=self.pw))
  with self.assertRaises(ValueError):self.c.call('me')
  self.c.login('admin',self.pw);self.assertNotIn(name,[m['name'] for m in self.c.call('medicines')]);self.assertTrue(list(Path(self.temp.name,'backups').glob('before-restore-*.db')))
  with sqlite3.connect(Path(self.temp.name,'pharmacy.db')) as c:
   self.assertEqual(c.execute('PRAGMA integrity_check').fetchone()[0],'ok');stored=c.execute('SELECT password_hash FROM users WHERE id=1').fetchone()[0];self.assertNotIn(self.pw,stored)
 def test_08_boundaries_and_validation(self):
  for days,expected in [(-1,'منتهي'),(0,'ينتهي اليوم'),(30,'خلال 30 يوم'),(31,'خلال 60 يوم'),(60,'خلال 60 يوم'),(61,'سليم')]:
   mid=self.med('Boundary '+str(days),days=days)
   self.assertEqual(next(m for m in self.c.call('medicines') if m['id']==mid)['status'],expected)
   if days==0:self.sale(mid)
  with self.assertRaises(ValueError):self.c.call('stock',dict(id=mid,delta=1.5,reason='fraction'))
  with self.assertRaises(ValueError):self.sale(mid,discount='10000')
  with self.assertRaises(ValueError):self.sale(mid,paid='0')
  with self.assertRaises(ValueError):self.sale(mid,items=[dict(id=mid,quantity=1,unit_price=1250),dict(id=mid,quantity=1,unit_price=1250)])
if __name__=='__main__':unittest.main(verbosity=2)
