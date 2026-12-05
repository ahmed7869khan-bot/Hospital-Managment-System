"""Copy every table of the current database into another, empty database (e.g. SQLite -> PostgreSQL).

Used by `python manage.py copy-database --to URL`. Steps and checks (see docs/POSTGRES.md):
  1. the target must already have the tables, made by the real migrations (DATABASE_URL=<target> manage.py db upgrade),
     and be at the SAME migration version as the source;
  2. every target table must be empty (it never overwrites data);
  3. tables are copied parents-first, rows in id order, all inside ONE transaction (all or nothing);
  4. on PostgreSQL the id counters (sequences) are moved past the copied ids, so new records get new numbers;
  5. row counts of every table are compared at the end; any difference rolls everything back.
The source database is only read.
"""
from sqlalchemy import create_engine, func, inspect, select, text

BATCH = 1000


def _version(conn):
    try:
        return conn.execute(text("select version_num from alembic_version")).scalar()
    except Exception:
        return None


def copy_database(metadata, src_url, dst_url, echo=print):
    if src_url == dst_url:
        raise RuntimeError("The target is the same database as the source.")
    src = create_engine(src_url)
    dst = create_engine(dst_url)
    tables = metadata.sorted_tables  # parents before children
    with src.connect() as s, dst.connect() as d:
        sv, dv = _version(s), _version(d)
        if not dv:
            raise RuntimeError("The target has no tables yet. First run: set DATABASE_URL to the target and run "
                               "'python manage.py db upgrade'.")
        if sv != dv:
            raise RuntimeError(f"Database versions differ (source {sv}, target {dv}). Update both to the same version first.")
        existing = set(inspect(d).get_table_names())
        missing = [t.name for t in tables if t.name not in existing]
        if missing:
            raise RuntimeError("The target is missing tables: " + ", ".join(missing))
        busy = [t.name for t in tables if d.execute(select(func.count()).select_from(t)).scalar()]
        if busy:
            raise RuntimeError("The target already has data in: " + ", ".join(busy[:10]) + ". Use an empty database.")
        d.commit()

        counts = {}
        with d.begin():
            for t in tables:
                pk = list(t.primary_key.columns)
                q = select(t).order_by(*pk) if pk else select(t)
                n, batch = 0, []
                for row in s.execute(q).mappings():
                    batch.append(dict(row))
                    if len(batch) >= BATCH:
                        d.execute(t.insert(), batch)
                        n += len(batch)
                        batch = []
                if batch:
                    d.execute(t.insert(), batch)
                    n += len(batch)
                counts[t.name] = n
                if n:
                    echo(f"  {t.name}: {n}")
            if dst.dialect.name == "postgresql":
                for t in tables:
                    if "id" in t.c and t.c.id.primary_key and t.c.id.autoincrement in (True, "auto"):
                        seq = d.execute(text("select pg_get_serial_sequence(:t, 'id')"), {"t": t.name}).scalar()
                        if seq:
                            d.execute(text(f'select setval(:seq, coalesce((select max(id) from "{t.name}"), 0) + 1, false)'),
                                      {"seq": seq})
            bad = []
            for t in tables:
                got = d.execute(select(func.count()).select_from(t)).scalar()
                want = s.execute(select(func.count()).select_from(t)).scalar()
                if got != want or got != counts[t.name]:
                    bad.append(f"{t.name} ({want} -> {got})")
            if bad:
                raise RuntimeError("Row counts differ, nothing was saved: " + ", ".join(bad))
    src.dispose()
    dst.dispose()
    return counts
