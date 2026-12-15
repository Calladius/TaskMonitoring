PRAGMA foreign_keys = ON;
CREATE TABLE employee (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL CHECK(length(trim(name)) BETWEEN 1 AND 100),
    rank INTEGER CHECK(rank BETWEEN 1 AND 1000),
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))
) STRICT;
CREATE TABLE task (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    author_id INTEGER NOT NULL REFERENCES employee(id),
    title TEXT NOT NULL CHECK(length(trim(title)) BETWEEN 1 AND 150),
    description TEXT NOT NULL CHECK(length(description) <= 2000),
    created_on TEXT NOT NULL CHECK(date(created_on,'+0 days') IS created_on),
    due_on TEXT NOT NULL CHECK(date(due_on,'+0 days') IS due_on),
    monitored INTEGER NOT NULL DEFAULT 0 CHECK(monitored IN (0,1)),
    cancelled INTEGER NOT NULL DEFAULT 0 CHECK(cancelled IN (0,1)),
    CHECK(due_on >= created_on),
    CHECK(cancelled = 0 OR monitored = 0)
) STRICT;
CREATE TABLE assignment (
    task_id INTEGER NOT NULL REFERENCES task(id) ON DELETE CASCADE,
    employee_id INTEGER NOT NULL REFERENCES employee(id),
    result TEXT NOT NULL DEFAULT 'pending'
        CHECK(result IN ('pending','done','failed')),
    marked_on TEXT CHECK(marked_on IS NULL OR date(marked_on,'+0 days') IS marked_on),
    PRIMARY KEY(task_id,employee_id),
    CHECK((result = 'pending') = (marked_on IS NULL))
) STRICT;
CREATE TABLE event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES task(id) ON DELETE CASCADE,
    actor_id INTEGER NOT NULL REFERENCES employee(id),
    event_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    kind TEXT NOT NULL CHECK(kind IN ('create','due','monitor','result','cancel')),
    detail TEXT NOT NULL
) STRICT;
CREATE INDEX ix_task_due ON task(due_on);
CREATE INDEX ix_task_author ON task(author_id);
CREATE INDEX ix_assignment_employee ON assignment(employee_id,task_id);
CREATE INDEX ix_event_task ON event(task_id,id);
CREATE TRIGGER task_author_insert BEFORE INSERT ON task
WHEN NOT EXISTS (SELECT 1 FROM employee e
    WHERE e.id=NEW.author_id AND e.active=1 AND e.rank IS NOT NULL)
BEGIN
    SELECT RAISE(ABORT,'author_not_manager');
END;
CREATE TRIGGER task_immutable BEFORE UPDATE ON task
WHEN NEW.author_id<>OLD.author_id OR NEW.created_on<>OLD.created_on
     OR OLD.cancelled=1 OR NEW.id<>OLD.id
BEGIN
    SELECT RAISE(ABORT,'task_locked');
END;
CREATE TRIGGER task_delete_guard BEFORE DELETE ON task
WHEN OLD.cancelled=0
BEGIN
    SELECT RAISE(ABORT,'cancel_before_delete');
END;
CREATE TRIGGER assignment_insert_guard BEFORE INSERT ON assignment
WHEN NOT EXISTS (
    SELECT 1 FROM task t
    JOIN employee a ON a.id=t.author_id
    JOIN employee e ON e.id=NEW.employee_id
    WHERE t.id=NEW.task_id AND t.cancelled=0
      AND a.active=1 AND e.active=1 AND a.rank IS NOT NULL
      AND (e.rank IS NULL OR e.rank<a.rank)
      AND e.id<>a.id)
BEGIN
    SELECT RAISE(ABORT,'rank_or_active_violation');
END;
CREATE TRIGGER assignment_update_guard BEFORE UPDATE ON assignment
WHEN NEW.task_id<>OLD.task_id OR NEW.employee_id<>OLD.employee_id
     OR (SELECT cancelled FROM task WHERE id=OLD.task_id)=1
     OR (NEW.marked_on IS NOT NULL AND NEW.marked_on <
         (SELECT created_on FROM task WHERE id=OLD.task_id))
BEGIN
    SELECT RAISE(ABORT,'assignment_locked');
END;
CREATE TRIGGER employee_change_guard BEFORE UPDATE OF rank,active ON employee
WHEN EXISTS (
    SELECT 1 FROM task t JOIN assignment x ON x.task_id=t.id
    JOIN employee a ON a.id=t.author_id
    JOIN employee e ON e.id=x.employee_id
    WHERE t.cancelled=0 AND x.result='pending'
      AND (a.id=OLD.id OR e.id=OLD.id)
      AND (
        (CASE WHEN a.id=OLD.id THEN NEW.active ELSE a.active END)=0 OR
        (CASE WHEN e.id=OLD.id THEN NEW.active ELSE e.active END)=0 OR
        (CASE WHEN a.id=OLD.id THEN NEW.rank ELSE a.rank END) IS NULL OR
        ((CASE WHEN e.id=OLD.id THEN NEW.rank ELSE e.rank END) IS NOT NULL AND
         (CASE WHEN e.id=OLD.id THEN NEW.rank ELSE e.rank END)>=
         (CASE WHEN a.id=OLD.id THEN NEW.rank ELSE a.rank END))
      ))
BEGIN
    SELECT RAISE(ABORT,'pending_assignment_conflict');
END;
CREATE VIEW v_task AS
SELECT t.id,t.author_id,e.name AS author,t.title,t.description,
       t.created_on,t.due_on,t.monitored,t.cancelled,
       (SELECT count(*) FROM assignment x WHERE x.task_id=t.id) AS assignees,
       CASE WHEN t.cancelled=1 THEN 'Отменено'
            WHEN NOT EXISTS(SELECT 1 FROM assignment x WHERE x.task_id=t.id)
              OR EXISTS(SELECT 1 FROM assignment x WHERE x.task_id=t.id AND x.result='pending')
                THEN 'На выполнении'
            WHEN EXISTS(SELECT 1 FROM assignment x WHERE x.task_id=t.id AND x.result='failed')
                THEN 'Не выполнено'
            ELSE 'Выполнено' END AS status
FROM task t JOIN employee e ON e.id=t.author_id;
CREATE VIEW v_assignment AS
SELECT t.id,t.title,t.author,t.due_on,t.monitored,t.status,
       x.employee_id,e.name AS employee,x.result,x.marked_on
FROM v_task t JOIN assignment x ON x.task_id=t.id
JOIN employee e ON e.id=x.employee_id;
