"""Локальное веб-приложение TaskMonitoring; запуск: python app.py."""
from contextlib import closing
from datetime import date
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit
import secrets
import hmac
import hashlib
import sqlite3
import argparse
import json
from pathlib import Path
from auth import verify
from service import DB, REPORTS, connect, create, change, personnel, purge, report, visible
from seed import seed

TOKEN = secrets.token_urlsafe(32)

def token_for(actor):
    return hmac.new(TOKEN.encode(),str(actor).encode(),hashlib.sha256).hexdigest()
HEADERS = {'id':'№','title':'Поручение','author':'Руководитель',
           'due_on':'Срок','status':'Состояние','monitored':'Контроль',
           'employee':'Исполнитель','result':'Итог','days_late':'Дней просрочки',
           'total':'Количество','name':'Сотрудник','rank':'Ранг',
           'active':'Активен','kind':'Действие','event_at':'Время (UTC)',
           'actor':'Автор изменения','detail':'Подробности'}
RESULT = {'pending':'Ожидается','done':'Выполнено','failed':'Не выполнено'}
ERRORS = {'author_not_manager':'Поручения выдает только руководитель.',
          'rank_or_active_violation':'Исполнитель неактивен или имеет равный/высший ранг.',
          'pending_assignment_conflict':'Есть незавершенное назначение, несовместимое с изменением.',
          'assignment_locked':'Назначение недоступно для изменения.',
          'task_locked':'Поручение заблокировано.',
          'cancel_before_delete':'Сначала отмените поручение.'}
CSS = '''<style>
*{box-sizing:border-box}body{margin:0;background:#f4f6fa;color:#17283c;font:16px Arial,sans-serif}
header{background:#18324f;color:white;padding:22px 5%;display:flex;justify-content:space-between;align-items:center}
header h1{margin:0;font-size:26px}header small{color:#d5e0ed}nav{background:#fff;padding:14px 5%;border-bottom:1px solid #d5deea}
nav a{margin-right:25px}a{color:#175b96;text-decoration:none}a:hover{text-decoration:underline}
main{max-width:1180px;margin:26px auto;padding:0 20px}section{background:white;border:1px solid #d5deea;border-radius:10px;padding:20px;margin-bottom:18px}
h2{font-size:23px;margin:0 0 16px}h3{font-size:18px;margin:16px 0 12px}p{line-height:1.45}label{display:block;margin:10px 0 5px;font-weight:bold}
input,textarea,select{font:inherit;padding:9px;border:1px solid #98aabc;border-radius:5px;max-width:100%}textarea{width:100%;height:78px}
button{background:#1d6096;color:white;font:inherit;border:0;border-radius:5px;padding:10px 15px;cursor:pointer;margin:8px 0}button:hover{background:#164a74}
input[type=text]{min-width:240px}input[type=checkbox]{margin:8px}table{width:100%;border-collapse:collapse;font-size:15px}th,td{text-align:left;padding:10px;border-bottom:1px solid #e0e6ee;vertical-align:top}th{background:#e8eef5}tr:nth-child(even){background:#f9fbfd}
.row{display:flex;gap:20px;flex-wrap:wrap;align-items:end}.muted{color:#52657a;font-size:14px}.notice{padding:14px;background:#fff0d3;border:1px solid #e5bc66;border-radius:6px;margin-bottom:15px}.bar{height:24px;background:#2c699b;border-radius:4px;min-width:2px}.chart td{border:0}.tag{background:#e1edf6;padding:5px 9px;border-radius:5px}form.inline{display:inline-block;margin-right:12px}footer{margin:30px 0;color:#52657a;font-size:13px}
</style>'''


def h(value):
    return escape('—' if value is None else str(value), quote=True)


def link(actor, page='home', **params):
    return '/?' + urlencode(dict(actor=actor,page=page,**params))


def a(actor, page, label, **params):
    return f'<a href="{h(link(actor,page,**params))}">{h(label)}</a>'


def hidden(name, value):
    return f'<input type="hidden" name="{h(name)}" value="{h(value)}">'


def form(actor, action, content, button, ident=None, inline=False):
    cls = ' class="inline"' if inline else ''
    fields = hidden('token',token_for(actor))+hidden('actor',actor)+hidden('action',action)
    if ident is not None:
        fields += hidden('id',ident)
    return f'<form method="post"{cls}>{fields}{content}<button>{h(button)}</button></form>'


def options(rows, selected=None):
    return ''.join(f'<option value="{h(v)}"'+(' selected' if str(v)==str(selected) else '')+f'>{h(n)}</option>' for v,n in rows)


def table(columns, rows, actor=None, tasks=False):
    out = '<table><thead><tr>' + ''.join(f'<th>{h(HEADERS.get(c,c))}</th>' for c in columns) + '</tr></thead><tbody>'
    if not rows:
        out += f'<tr><td colspan="{len(columns)}">Записи не найдены.</td></tr>'
    for r in rows:
        out += '<tr>'
        for c,v in zip(columns,r):
            value = RESULT.get(v,v) if c=='result' else v
            if c in ('monitored','active'):
                value = 'Да' if v else 'Нет'
            out += '<td>'+(a(actor,'task',v,id=v) if tasks and c=='id' else h(value))+'</td>'
        out += '</tr>'
    return out+'</tbody></table>'


def current(c, actor):
    if actor==0:
        return 'Кадровый оператор', None
    row=c.execute('SELECT name,rank FROM employee WHERE id=? AND active=1',(actor,)).fetchone()
    if not row:
        raise ValueError('Выберите активного сотрудника.')
    return row['name'],row['rank']


def render(actor, page, params, db, message='', authenticated=False):
    with closing(connect(db)) as c:
        name,rank=current(c,actor)
        scope=actor if authenticated else None
        people=c.execute('SELECT id,name,rank,active FROM employee ORDER BY id').fetchall()
        identities=[(0,'Кадровый оператор')]+[(r['id'],r['name']) for r in people if r['active']]
        selector='<form method="get"><label for="actor">Учебная роль</label><select id="actor" name="actor">'+options(identities,actor)+'</select> <button>Перейти</button></form>'
        if authenticated:
            selector='<span>Локальная учетная запись: '+h(name)+'</span>'
        nav=a(actor,'home','Реестр')+a(actor,'reports','Отчеты')+a(actor,'staff','Сотрудники')
        if rank is not None:
            nav+=a(actor,'new','Создать поручение')
        body=''
        if message:
            body+=f'<div class="notice">{h(message)}</div>'
        if page=='home':
            title,cols,rows=report('all',path=db,scope_actor=scope)
            body+=f'<section><h2>{h(title)}</h2><p class="muted">Выберите номер, чтобы открыть карточку. Учебные данные.</p>{table(cols,rows,actor,True)}</section>'
        elif page=='staff':
            title,cols,rows=report('staff',path=db)
            body+=f'<section><h2>{h(title)}</h2>{table(cols,rows)}</section>'
            if actor==0:
                body+='<section><h2>Кадровые операции</h2>'+form(actor,'hire','<label>Имя / ФИО</label><input name="name" type="text" required maxlength="100"><label>Ранг (пусто — исполнитель)</label><input type="number" name="rank" min="1" max="1000"><br>','Добавить сотрудника')
                active=[(r['id'],r['name']) for r in people if r['active']]
                person='<label>Сотрудник</label><select name="employee">'+options(active)+'</select>'
                body+=form(actor,'rank',person+'<label>Новый ранг (пусто — исполнитель)</label><input type="number" name="rank" min="1" max="1000"><br>','Изменить ранг')+form(actor,'dismiss',person+'<br>','Исключить сотрудника')+'</section>'
        elif page=='new':
            if rank is None:
                raise ValueError('Создание доступно руководителю.')
            eligible=[r for r in people if r['active'] and r['id']!=actor and (r['rank'] is None or r['rank']<rank)]
            checks=''.join(f'<label><input type="checkbox" name="employee" value="{r["id"]}">{h(r["name"])} (ранг: {h(r["rank"])})</label>' for r in eligible)
            content='<label>Название</label><input name="title" type="text" maxlength="150" required><label>Описание</label><textarea name="description" maxlength="2000"></textarea><label>Срок</label><input type="date" name="due" required value="'+date.today().isoformat()+'"><h3>Исполнители</h3>'+checks
            body+='<section><h2>Новое поручение</h2>'+form(actor,'create',content,'Зарегистрировать')+'</section>'
        elif page=='task':
            ident=int(params.get('id','0'))
            t=c.execute('SELECT * FROM v_task WHERE id=?',(ident,)).fetchone()
            if not t or (authenticated and not visible(c,actor,ident)):
                raise ValueError('Поручение не найдено или недоступно.')
            body+=f'<section><h2>Поручение №{ident}. {h(t["title"])}</h2><p>{h(t["description"])}</p><p>Автор: {h(t["author"])} | Дата постановки: {h(t["created_on"])} | Срок: {h(t["due_on"])}</p><p><span class="tag">{h(t["status"])}</span> Контроль: {"Да" if t["monitored"] else "Нет"}</p>'
            assignments=c.execute('SELECT employee_id,employee,result,marked_on FROM v_assignment WHERE id=? ORDER BY employee_id',(ident,)).fetchall()
            body+=table(['employee','result','Дата отметки'],[(r[1],r[2],r[3]) for r in assignments])+'</section>'
            if actor==t['author_id'] and rank is not None and not t['cancelled']:
                body+='<section><h2>Управление поручением</h2>'+form(actor,'due','<input type="date" name="value" required value="'+h(t['due_on'])+'"> ','Изменить срок',ident,True)+form(actor,'monitor',hidden('value',0 if t['monitored'] else 1),'Снять с контроля' if t['monitored'] else 'На контроль',ident,True)
                content='<label>Исполнитель</label><select name="employee">'+options([(r[0],r[1]) for r in assignments])+'</select><label>Итог</label><select name="value">'+options([('done','Выполнено'),('failed','Не выполнено')])+'</select><br>'
                body+=form(actor,'result',content,'Зафиксировать итог',ident)+form(actor,'cancel','<label><input type="checkbox" name="confirm" value="1" required>Подтверждаю отмену</label>','Отменить поручение',ident)+'</section>'
            if actor==0 and t['cancelled']:
                body+='<section>'+form(actor,'purge','<label><input type="checkbox" name="confirm" value="1" required>Удалить также назначения и историю</label>','Удалить окончательно',ident)+'</section>'
            title,cols,rows=report('history',{'task':ident},db,scope_actor=scope)
            body+=f'<section><h2>{h(title)}</h2>{table(cols,rows)}</section>'
        elif page=='reports':
            key=params.get('key','monitor')
            if key not in REPORTS:
                raise ValueError('Неизвестный отчет.')
            due=params.get('due',date.today().isoformat())
            person=params.get('employee','3')
            text=params.get('text','отчет')
            task=params.get('task','1')
            fields=hidden('actor',actor)+hidden('page','reports')+'<label>Отчет</label><select name="key">'+options([(k,v[0]) for k,v in REPORTS.items()],key)+'</select><div class="row"><div><label>Дата</label><input type="date" name="due" value="'+h(due)+'"></div><div><label>Сотрудник</label><select name="employee">'+options([(r['id'],r['name']) for r in people],person)+'</select></div><div><label>Текст поиска</label><input name="text" value="'+h(text)+'"></div><div><label>№ поручения</label><input type="number" name="task" min="1" value="'+h(task)+'"></div></div><button>Сформировать</button>'
            title,cols,rows=report(key,{'due':due,'employee':person,'text':text,'task':task},db,scope_actor=scope)
            body+='<section><h2>Формирование отчетов</h2><form method="get">'+fields+'</form><p class="muted">Учитываются только параметры, необходимые для выбранного отчета.</p></section><section><h2>'+h(title)+'</h2>'+table(cols,rows,actor,key not in ('history','staff','stats'))
            if key=='stats':
                maxv=max(1,max((r[1] for r in rows),default=0))
                body+='<h3>Диаграмма распределения</h3><table class="chart">'+''.join(f'<tr><td style="width:180px">{h(r[0])}</td><td><div class="bar" style="width:{100*r[1]/maxv:.1f}%"></div></td><td>{r[1]}</td></tr>' for r in rows)+'</table>'
            body+='</section>'
        else:
            raise ValueError('Страница не найдена.')
        return '<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>TaskMonitoring</title>'+CSS+'</head><body><header><div><h1>TaskMonitoring</h1><small>Контроль исполнения поручений · учебный стенд</small></div>'+selector+'</header><nav>'+nav+'</nav><main><p class="muted">Текущая роль: '+h(name)+(' · ранг '+str(rank) if rank is not None else '')+'</p>'+body+'<footer>Демонстрационная база. '+('Локальная аутентификация; поручения и отчеты ограничены областью доступа.' if authenticated else 'Переключение ролей не является аутентификацией.')+'</footer></main></body></html>'


class Handler(BaseHTTPRequestHandler):
    def respond(self, content, status=200):
        data=content.encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('Content-Length',str(len(data)))
        if status==401:
            self.send_header('WWW-Authenticate','Basic realm="TaskMonitoring", charset="UTF-8"')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def identity(self, requested):
        accounts=getattr(self.server,'accounts',None)
        if accounts is None:
            return int(requested or '0')
        actor=verify(self.headers.get('Authorization',''),accounts)
        if actor is None:
            self.respond('Требуется локальная учетная запись.',401)
            return None
        if requested not in (None,'') and int(requested)!=actor:
            self.respond('Подмена учетной записи запрещена.',403)
            return None
        with closing(connect(self.server.db)) as c:
            current(c,actor)
        return actor

    def do_GET(self):
        p={k:v[-1] for k,v in parse_qs(urlsplit(self.path).query,keep_blank_values=True).items()}
        try:
            actor=self.identity(p.get('actor'))
            if actor is None: return
            self.respond(render(actor,p.get('page','home'),p,self.server.db,p.get('message',''),getattr(self.server,'accounts',None) is not None))
        except (ValueError,sqlite3.Error) as e:
            self.respond('<h2>Ошибка</h2><p>'+h(e)+'</p><a href="/">Вернуться</a>',400)

    def do_POST(self):
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=16384:
                raise ValueError('Недопустимый размер запроса.')
            p=parse_qs(self.rfile.read(n).decode(),keep_blank_values=True)
            def v(k,default=''):
                return p.get(k,[default])[-1]
            actor=self.identity(v('actor'))
            if actor is None: return
            if not secrets.compare_digest(v('token'),token_for(actor)):
                raise ValueError('Обновите страницу и повторите операцию.')
            action=v('action'); db=self.server.db
            ident=int(v('id','0')); page='task'; params={'id':ident}
            if action=='create':
                ident=create(actor,v('title'),v('description'),v('due'),[int(x) for x in p.get('employee',[])],db)
                params={'id':ident}
            elif action in ('hire','rank','dismiss'):
                personnel(actor,action,v('name'),int(v('rank')) if v('rank') else None,int(v('employee','0')),db)
                page='staff';params={}
            elif action=='purge':
                if v('confirm')!='1': raise ValueError('Требуется подтверждение.')
                purge(actor,ident,db);page='home';params={}
            else:
                if action=='cancel' and v('confirm')!='1': raise ValueError('Требуется подтверждение.')
                change(actor,ident,action,v('value'),int(v('employee','0')),db)
            self.send_response(303)
            self.send_header('Location',link(actor,page,message='Изменения сохранены.',**params))
            self.end_headers()
        except (ValueError,sqlite3.Error) as e:
            message=ERRORS.get(str(e),str(e) if isinstance(e,ValueError) else 'Данные не прошли проверку базы.')
            self.respond('<!doctype html><meta charset="utf-8">'+CSS+'<main><section><h2>Операция отклонена</h2><p>'+h(message)+'</p><p>Вернитесь назад в браузере и исправьте данные.</p><a href="/">Реестр</a></section></main>',400)


def main():
    parser=argparse.ArgumentParser(description='TaskMonitoring — локальный учебный сервер')
    parser.add_argument('--port',type=int,default=8000)
    parser.add_argument('--accounts',type=Path,help='JSON локальных учетных записей; без параметра — учебный режим')
    args=parser.parse_args()
    if not DB.exists(): seed()
    server=HTTPServer(('127.0.0.1',args.port),Handler)
    server.db=DB
    server.accounts=json.loads(args.accounts.read_text(encoding='utf-8')) if args.accounts else None
    print(f'Откройте http://127.0.0.1:{args.port}',flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()

if __name__=='__main__': main()
