"""Автоматизированные проверки на отдельной временной базе."""
import unittest
import tempfile
from pathlib import Path
from contextlib import closing
import sqlite3
from service import connect, create, change, personnel, purge, report
from seed import seed


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'test.db'
        seed(self.db)

    def one(self, sql, args=()):
        with closing(connect(self.db)) as c:
            return c.execute(sql,args).fetchone()[0]

    def new(self, actor=1, ids=(3,), due='2026-12-20'):
        return create(actor,'Проверка','Описание',due,list(ids),self.db,today='2026-12-15')

    def test_01_initial_integrity(self):
        self.assertEqual(self.one('PRAGMA integrity_check'),'ok')
        with closing(connect(self.db)) as c:
            self.assertEqual(c.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_02_hire_executor(self):
        i=personnel(0,'hire','Новый исполнитель',None,path=self.db)
        self.assertIsNone(self.one('SELECT rank FROM employee WHERE id=?',(i,)))

    def test_03_hire_manager(self):
        i=personnel(0,'hire','Новый руководитель',20,path=self.db)
        self.assertEqual(self.one('SELECT rank FROM employee WHERE id=?',(i,)),20)

    def test_04_invalid_rank(self):
        with self.assertRaises(ValueError):
            personnel(0,'hire','Неверный',0,path=self.db)

    def test_05_staff_permission(self):
        with self.assertRaises(ValueError):
            personnel(1,'hire','Запрет',None,path=self.db)

    def test_06_create_multiple(self):
        i=self.new(ids=(2,3))
        self.assertEqual(self.one('SELECT assignees FROM v_task WHERE id=?',(i,)),2)
        self.assertEqual(self.one('SELECT count(*) FROM event WHERE task_id=?',(i,)),1)

    def test_07_executor_cannot_issue(self):
        with self.assertRaisesRegex(sqlite3.IntegrityError,'author_not_manager'):
            self.new(3,(4,))

    def test_08_equal_rank(self):
        with self.assertRaisesRegex(sqlite3.IntegrityError,'rank_or_active_violation'):
            self.new(2,(6,))

    def test_09_higher_rank(self):
        with self.assertRaises(sqlite3.IntegrityError): self.new(2,(1,))

    def test_10_self(self):
        with self.assertRaises(sqlite3.IntegrityError): self.new(1,(1,))

    def test_11_atomic_rollback(self):
        before=self.one('SELECT count(*) FROM task')
        with self.assertRaises(sqlite3.IntegrityError): self.new(2,(3,6))
        self.assertEqual(self.one('SELECT count(*) FROM task'),before)
        self.assertEqual(self.one('SELECT count(*) FROM assignment'),10)

    def test_12_empty_duplicate(self):
        for ids in [(),(3,3)]:
            with self.assertRaises(ValueError): self.new(ids=ids)

    def test_13_invalid_date(self):
        for d in ['2026-02-30','2026-12-14','15.12.2026']:
            with self.assertRaises(ValueError): self.new(due=d)

    def test_14_change_due(self):
        change(1,1,'due','2026-12-21',path=self.db,today='2026-12-15')
        self.assertEqual(self.one('SELECT due_on FROM task WHERE id=1'),'2026-12-21')

    def test_15_wrong_author(self):
        with self.assertRaises(ValueError):
            change(2,1,'monitor','0',path=self.db)

    def test_16_toggle_monitor(self):
        change(1,1,'monitor','0',path=self.db)
        self.assertEqual(self.one('SELECT monitored FROM task WHERE id=1'),0)
        change(1,1,'monitor','1',path=self.db)
        self.assertEqual(self.one('SELECT monitored FROM task WHERE id=1'),1)

    def test_17_partial_then_done(self):
        i=self.new(ids=(2,3))
        change(1,i,'result','done',2,self.db,today='2026-12-16')
        self.assertEqual(self.one('SELECT status FROM v_task WHERE id=?',(i,)),'На выполнении')
        change(1,i,'result','done',3,self.db,today='2026-12-16')
        self.assertEqual(self.one('SELECT status FROM v_task WHERE id=?',(i,)),'Выполнено')

    def test_18_failed(self):
        change(1,1,'result','failed',2,self.db,today='2026-12-15')
        self.assertEqual(self.one('SELECT status FROM v_task WHERE id=1'),'Не выполнено')

    def test_19_cancel(self):
        change(1,1,'cancel',path=self.db)
        self.assertEqual(self.one('SELECT status FROM v_task WHERE id=1'),'Отменено')
        self.assertEqual(self.one('SELECT monitored FROM task WHERE id=1'),0)
        with self.assertRaises(ValueError): change(1,1,'monitor','1',path=self.db)

    def test_20_purge(self):
        with self.assertRaises(ValueError): purge(0,1,self.db)
        with self.assertRaises(ValueError): purge(1,8,self.db)
        purge(0,8,self.db)
        for table in ('assignment','event'):
            self.assertEqual(self.one(f'SELECT count(*) FROM {table} WHERE task_id=8'),0)
        self.assertEqual(self.one('SELECT count(*) FROM task WHERE id=8'),0)

    def test_21_rank_conflict(self):
        with self.assertRaisesRegex(sqlite3.IntegrityError,'pending_assignment_conflict'):
            personnel(0,'rank',rank=100,ident=2,path=self.db)
        self.assertEqual(self.one('SELECT rank FROM employee WHERE id=2'),50)

    def test_22_safe_rank(self):
        personnel(0,'rank',rank=40,ident=2,path=self.db)
        self.assertEqual(self.one('SELECT rank FROM employee WHERE id=2'),40)

    def test_23_dismissal(self):
        with self.assertRaises(sqlite3.IntegrityError):
            personnel(0,'dismiss',ident=3,path=self.db)
        personnel(0,'dismiss',ident=6,path=self.db)
        self.assertEqual(self.one('SELECT active FROM employee WHERE id=6'),0)
        with self.assertRaises(sqlite3.IntegrityError): self.new(ids=(6,))

    def test_24_reports(self):
        expected={'all':8,'date':2,'employee':3,'author':3,
                  'employee_date':1,'monitor':4,'overdue':1,'stats':4,
                  'staff':6,'search':1,'history':3}
        p={'due':'2026-12-16','employee':3,'text':'шаблон','task':1}
        for key,n in expected.items():
            # Для отчета по автору выбирается руководитель №2.
            q=dict(p,employee=2) if key=='author' else p
            self.assertEqual(len(report(key,q,self.db)[2]),n,key)

    def test_25_literal_search(self):
        self.assertEqual(report('search',{'text':"' OR 1=1 --"},self.db)[2],[])

    def test_26_fk_and_unique(self):
        with closing(connect(self.db)) as c:
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute('INSERT INTO assignment(task_id,employee_id) VALUES(1,3)')
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute('INSERT INTO event(task_id,actor_id,kind,detail) VALUES(99,1,\'create\',\'x\')')

if __name__=='__main__': unittest.main(verbosity=2)
