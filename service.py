"""Операции прикладного уровня. Только учебный локальный стенд."""
from contextlib import contextmanager, closing
from datetime import date
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parent
DB = ROOT / 'taskmonitoring.db'


def connect(path=DB):
    c = sqlite3.connect(path, timeout=5)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    return c


@contextmanager
def transaction(path=DB):
    with closing(connect(path)) as c:
        c.execute('BEGIN IMMEDIATE')
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise


def initialize(path=DB):
    with closing(connect(path)) as c:
        c.executescript((ROOT / 'schema.sql').read_text(encoding='utf-8'))


def validate_date(value):
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError()
    except (ValueError, TypeError):
        raise ValueError('Укажите дату в формате ГГГГ-ММ-ДД.') from None
    return value


def get_employee(c, ident):
    row = c.execute('SELECT * FROM employee WHERE id=? AND active=1', (ident,)).fetchone()
    if row is None:
        raise ValueError('Активный сотрудник не найден.')
    return row


def owner(c, actor, task_id):
    e = get_employee(c, actor)
    t = c.execute('SELECT * FROM task WHERE id=?', (task_id,)).fetchone()
    if not t or t['author_id'] != actor or e['rank'] is None:
        raise ValueError('Операция доступна только руководителю — автору поручения.')
    if t['cancelled']:
        raise ValueError('Поручение отменено.')
    return t


def log(c, task_id, actor, kind, detail):
    c.execute('INSERT INTO event(task_id,actor_id,kind,detail) VALUES(?,?,?,?)',
              (task_id, actor, kind, detail))


def personnel(actor, action, name='', rank=None, ident=None, path=DB):
    # actor=0: отдельный режим кадрового оператора локального стенда.
    if actor != 0:
        raise ValueError('Изменение справочника доступно кадровому оператору.')
    if rank is not None and (not isinstance(rank, int) or not 1 <= rank <= 1000):
        raise ValueError('Ранг должен быть целым числом от 1 до 1000.')
    with transaction(path) as c:
        if action == 'hire':
            return c.execute('INSERT INTO employee(name,rank) VALUES(?,?)',
                             (name.strip(), rank)).lastrowid
        get_employee(c, ident)
        if action == 'rank':
            c.execute('UPDATE employee SET rank=? WHERE id=?', (rank, ident))
        elif action == 'dismiss':
            c.execute('UPDATE employee SET active=0 WHERE id=?', (ident,))
        else:
            raise ValueError('Неизвестная кадровая операция.')


def create(actor, title, description, due, employees, path=DB, today=None):
    today = today or date.today().isoformat()
    validate_date(today)
    validate_date(due)
    if due < today:
        raise ValueError('Срок не может быть раньше даты постановки.')
    if not employees or len(set(employees)) != len(employees):
        raise ValueError('Выберите хотя бы одного исполнителя без повторов.')
    with transaction(path) as c:
        get_employee(c, actor)
        ident = c.execute('''INSERT INTO task
            (author_id,title,description,created_on,due_on)
            VALUES(?,?,?,?,?)''',
            (actor, title.strip(), description.strip(), today, due)).lastrowid
        for employee in employees:
            c.execute('INSERT INTO assignment(task_id,employee_id) VALUES(?,?)',
                      (ident, employee))
        log(c, ident, actor, 'create', f'Назначено исполнителей: {len(employees)}')
        return ident


def change(actor, ident, action, value='', employee=None, path=DB, today=None):
    today = today or date.today().isoformat()
    validate_date(today)
    with transaction(path) as c:
        t = owner(c, actor, ident)
        if action == 'due':
            validate_date(value)
            if value < max(t['created_on'], today):
                raise ValueError('Новый срок не может быть в прошлом.')
            c.execute('UPDATE task SET due_on=? WHERE id=?', (value, ident))
            detail = f"{t['due_on']} → {value}"
        elif action == 'monitor':
            if value not in ('0','1'):
                raise ValueError('Недопустимый признак контроля.')
            c.execute('UPDATE task SET monitored=? WHERE id=?', (int(value), ident))
            detail = 'Поставлено на контроль' if value == '1' else 'Снято с контроля'
        elif action == 'result':
            if value not in ('done','failed'):
                raise ValueError('Выберите итог выполнения.')
            row = c.execute('SELECT result FROM assignment WHERE task_id=? AND employee_id=?',
                            (ident, employee)).fetchone()
            if not row:
                raise ValueError('Исполнитель не назначен.')
            c.execute('''UPDATE assignment SET result=?,marked_on=?
                WHERE task_id=? AND employee_id=?''', (value,today,ident,employee))
            detail = f'Сотрудник №{employee}: {row[0]} → {value}'
        elif action == 'cancel':
            c.execute('UPDATE task SET cancelled=1,monitored=0 WHERE id=?', (ident,))
            detail = 'Поручение отменено'
        else:
            raise ValueError('Неизвестная операция.')
        log(c, ident, actor, action, detail)


def purge(actor, ident, path=DB):
    if actor != 0:
        raise ValueError('Очистка доступна только кадровому оператору.')
    with transaction(path) as c:
        row = c.execute('SELECT cancelled FROM task WHERE id=?', (ident,)).fetchone()
        if not row or not row[0]:
            raise ValueError('Можно удалить только отмененное поручение.')
        c.execute('DELETE FROM task WHERE id=?', (ident,))


# В демонстрационном режиме доступны все отчеты. При аутентификации
# область чтения ограничивается поручениями автора/исполнителя.
REPORTS = {
    'all': ('Реестр поручений', '''SELECT id,title,author,due_on,status,monitored
        FROM v_task ORDER BY due_on,id''', ()),
    'date': ('Поручения на дату', '''SELECT id,title,author,due_on,status
        FROM v_task WHERE due_on=:due AND cancelled=0 ORDER BY id''', ('due',)),
    'employee': ('Поручения исполнителя', '''SELECT id,title,employee,due_on,result,status
        FROM v_assignment WHERE employee_id=:employee ORDER BY due_on,id''', ('employee',)),
    'author': ('Поручения руководителя', '''SELECT id,title,author,due_on,status
        FROM v_task WHERE author_id=:employee ORDER BY due_on,id''', ('employee',)),
    'employee_date': ('Поручения исполнителя на дату', '''SELECT id,title,employee,due_on,result,status
        FROM v_assignment WHERE employee_id=:employee AND due_on=:due
        AND status<>'Отменено' ORDER BY id''', ('employee','due')),
    'monitor': ('Поручения на контроле', '''SELECT id,title,author,due_on,status
        FROM v_task WHERE monitored=1 AND cancelled=0 ORDER BY due_on,id''', ()),
    'overdue': ('Просроченные поручения', '''SELECT id,title,author,due_on,
        CAST(julianday(:due)-julianday(due_on) AS INTEGER) AS days_late
        FROM v_task WHERE status='На выполнении' AND due_on<:due
        ORDER BY days_late DESC,id''', ('due',)),
    'stats': ('Распределение по состояниям', '''SELECT status,COUNT(*) AS total
        FROM v_task GROUP BY status ORDER BY total DESC,status''', ()),
    'staff': ('Справочник сотрудников', '''SELECT id,name,rank,active
        FROM employee ORDER BY active DESC,rank DESC,name''', ()),
    'search': ('Поиск по названию', '''SELECT id,title,author,due_on,status
        FROM v_task WHERE instr(title,:text)>0 ORDER BY id''', ('text',)),
    'history': ('История поручения', '''SELECT e.id,e.kind,e.event_at,
        p.name AS actor,e.detail FROM event e JOIN employee p ON p.id=e.actor_id
        WHERE e.task_id=:task ORDER BY e.id''', ('task',)),
}


def visible(c, actor, task_id):
    return actor == 0 or bool(c.execute('''SELECT 1 FROM task t
        WHERE t.id=? AND (t.author_id=? OR EXISTS
        (SELECT 1 FROM assignment a WHERE a.task_id=t.id AND a.employee_id=?))''', (task_id,actor,actor)).fetchone())


def report(key, params=None, path=DB, scope_actor=None):
    if key not in REPORTS:
        raise ValueError('Неизвестный отчет.')
    title, sql, required = REPORTS[key]
    params = dict(params or {})
    for k in required:
        if k not in params:
            raise ValueError('Не заданы параметры отчета.')
        if k == 'due':
            validate_date(params[k])
    if scope_actor not in (None,0) and key != 'staff':
        params['_viewer']=scope_actor
        prefix = '''WITH visible_task AS (
            SELECT v.* FROM v_task v WHERE v.author_id=:_viewer OR EXISTS
            (SELECT 1 FROM assignment a WHERE a.task_id=v.id AND a.employee_id=:_viewer)
        ), visible_assignment AS (
            SELECT a.* FROM v_assignment a JOIN visible_task v ON v.id=a.id
        ) '''
        if key=='history':
            sql=sql.replace('WHERE e.task_id=:task','WHERE e.task_id=:task AND EXISTS (SELECT 1 FROM visible_task v WHERE v.id=e.task_id)')
        else:
            sql=sql.replace('FROM v_task','FROM visible_task').replace('FROM v_assignment','FROM visible_assignment')
        sql=prefix+sql
    with closing(connect(path)) as c:
        cur = c.execute(sql, params)
        return title, [x[0] for x in cur.description], [tuple(r) for r in cur]
