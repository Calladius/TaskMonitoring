"""Проверки HTTP через стандартный клиент на временной базе."""
from contextlib import closing
from http.server import HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.request import urlopen, Request
from urllib.error import HTTPError
from urllib.parse import urlencode
from datetime import date,timedelta
import unittest
from app import Handler, token_for
from seed import seed
from service import connect


class QuietHandler(Handler):
    def log_message(self, *args):
        pass


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=Path(self.tmp.name)/'http.db'
        seed(self.db)
        self.server=HTTPServer(('127.0.0.1',0),QuietHandler)
        self.server.db=self.db
        self.url=f'http://127.0.0.1:{self.server.server_port}/'
        self.worker=Thread(target=self.server.serve_forever,daemon=True)
        self.worker.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.worker.join()
        self.server.server_close()

    def get(self,**params):
        with urlopen(self.url+'?'+urlencode(params),timeout=5) as r:
            return r.read().decode()

    def post(self,**params):
        data=urlencode(params,doseq=True).encode()
        with urlopen(Request(self.url,data=data),timeout=5) as r:
            return r.read().decode()

    def test_home_and_reports(self):
        self.assertIn('Реестр поручений',self.get(actor=1))
        self.assertIn('Диаграмма распределения',self.get(actor=1,page='reports',key='stats'))

    def test_create_and_update(self):
        due=(date.today()+timedelta(days=4)).isoformat()
        html=self.post(token=token_for(1),actor=1,action='create',title='HTTP проверка',
                       description='Тест',due=due,employee=[2,3])
        self.assertIn('Изменения сохранены',html)
        self.assertIn('HTTP проверка',html)
        self.assertIn('Изменения сохранены',self.post(token=token_for(1),actor=1,action='monitor',id=9,value=1))
        with closing(connect(self.db)) as c:
            self.assertEqual(c.execute('SELECT monitored FROM task WHERE id=9').fetchone()[0],1)

    def test_bad_token(self):
        with self.assertRaises(HTTPError) as err:
            self.post(token='invalid',actor=1,action='monitor',id=1,value=0)
        self.assertEqual(err.exception.code,400)

    def test_wrong_owner(self):
        with self.assertRaises(HTTPError) as err:
            self.post(token=token_for(2),actor=2,action='monitor',id=1,value=0)
        self.assertEqual(err.exception.code,400)

    def test_safe_output(self):
        due=(date.today()+timedelta(days=4)).isoformat()
        html=self.post(token=token_for(1),actor=1,action='create',title='<script>bad</script>',
                       description='',due=due,employee=[3])
        self.assertIn('&lt;script&gt;bad&lt;/script&gt;',html)
        self.assertNotIn('<script>bad</script>',html)


class AuthTest(HttpTest):
    # Наследуем только инфраструктуру, а не дублируем прежние сценарии.
    def setUp(self):
        super().setUp()
        from auth import record
        self.server.accounts={'manager':record(1,'local-test-password'), 'employee':record(3,'employee-test-password')}
    def auth_request(self, params, post=False, auth=True, credentials=b'manager:local-test-password'):
        import base64
        query=urlencode(params,doseq=True)
        r=Request(self.url if post else self.url+'?'+query,data=query.encode() if post else None)
        if auth: r.add_header('Authorization','Basic '+base64.b64encode(credentials).decode())
        with urlopen(r,timeout=5) as reply: return reply.read().decode()
    def test_auth_required(self):
        with self.assertRaises(HTTPError) as err: self.auth_request({},auth=False)
        self.assertEqual(err.exception.code,401)
    def test_auth_get(self):
        self.assertIn('Реестр поручений',self.auth_request({}))
    def test_auth_actor_get(self):
        with self.assertRaises(HTTPError) as err: self.auth_request({'actor':0})
        self.assertEqual(err.exception.code,403)
    def test_auth_actor_post(self):
        with self.assertRaises(HTTPError) as err: self.auth_request({'token':token_for(0),'actor':0,'action':'hire','name':'Test'},True)
        self.assertEqual(err.exception.code,403)
    def test_auth_wrong_password(self):
        with self.assertRaises(HTTPError) as err:
            self.auth_request({},credentials=b'manager:wrong')
        self.assertEqual(err.exception.code,401)
    def test_auth_create(self):
        due=(date.today()+timedelta(days=4)).isoformat()
        html=self.auth_request({'actor':1,'token':token_for(1),'action':'create','title':'Auth create','description':'','due':due,'employee':3},True)
        self.assertIn('Auth create',html)
    def test_scope_report(self):
        from service import report
        ids=[r[0] for r in report('all',path=self.db,scope_actor=3)[2]]
        self.assertEqual(set(ids),{1,3,7})
        stats=report('stats',path=self.db,scope_actor=3)[2]
        self.assertEqual(sum(r[1] for r in stats),3)
        self.assertFalse(report('history',{'task':2},self.db,scope_actor=3)[2])
    def test_scope_card(self):
        credentials=b'employee:employee-test-password'
        self.assertIn('Поручение №1',self.auth_request({'page':'task','id':1},credentials=credentials))
        with self.assertRaises(HTTPError) as err:
            self.auth_request({'page':'task','id':2},credentials=credentials)
        self.assertEqual(err.exception.code,400)
    def test_other_actor_token(self):
        with self.assertRaises(HTTPError) as err:
            self.auth_request({'token':token_for(2),'actor':1,'action':'monitor','id':1,'value':0},True)
        self.assertEqual(err.exception.code,400)

for _name in ('test_home_and_reports','test_create_and_update','test_bad_token','test_wrong_owner','test_safe_output'):
    setattr(AuthTest,_name,None)

if __name__=='__main__': unittest.main(verbosity=2)
