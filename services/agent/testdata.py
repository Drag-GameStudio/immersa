"""Leftover test data: a safety net after every run of the saved tests.

Tests create accounts / profiles / rows with unique names ("Immersa B {{rand}}", "immersa-test-{{rand}}@example.com"). Their own `cleanup` steps remove them,
but an app may have no DELETE endpoint, a test may stop half way or a cleanup may fail — and then fake users show up in the real app. So after the run Immersa
looks for rows that carry the project's OWN test markers (every template of tests.json that contains {{rand}}) in the Postgres database of the stack and deletes them,
with the rows that depend on them (foreign keys). Real data is never matched: a pattern needs {{rand}} and at least 5 literal characters.
Postgres only. A project without Postgres is "not checked" (na), which is not a failure; a Postgres that does not answer is one."""
from __future__ import annotations

import base64
import re

PH = re.compile(r"\{\{[^}]*\}\}")
IDENT = re.compile(r"[A-Za-z0-9_]{1,63}")
PSQL = 'psql -U "${POSTGRES_USER:-postgres}" -d "${POSTGRES_DB:-${POSTGRES_USER:-postgres}}" -X -q -v ON_ERROR_STOP=1'


def _strings(x, out: list[str]) -> None:
    if isinstance(x, str):
        out.append(x)
    elif isinstance(x, dict):
        for k, v in x.items():
            if k not in ("path", "auth", "headers", "expect", "contains", "check", "save", "exec"):
                _strings(v, out)
    elif isinstance(x, list):
        for v in x:
            _strings(v, out)


def patterns(suite: dict) -> list[str]:
    """SQL LIKE patterns of the markers the tests put into the data: every string with {{rand}}, other placeholders become %."""
    raw: list[str] = []
    _strings({"vars": suite.get("vars"), "setup": suite.get("setup"), "tests": suite.get("tests"), "env": suite.get("env")}, raw)
    out: list[str] = []
    for s in raw:
        if "{{rand}}" not in s or "/" in s or s.lower().startswith("bearer"):
            continue
        lit = PH.sub("", s)
        if len(lit.strip()) < 5:
            continue
        p = re.sub(r"%+", "%", PH.sub("%", s.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")))
        if p not in out:
            out.append(p)
    return out[:30]


def lit(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _psql(sql: str) -> str:
    b = base64.b64encode(sql.encode()).decode()
    return f"echo {b} | base64 -d | {PSQL} -tA -f -"


def delete_sql(table: str, col: str, pats: list[str], fks: dict[str, list[tuple[str, str, str]]]) -> str:
    """DELETE of the matching rows of one table, children first (single-column foreign keys, 4 levels deep)."""
    where = f'"{col}" LIKE ANY (ARRAY(SELECT p FROM _p))'
    stmts: list[str] = []

    def walk(tbl: str, cond: str, depth: int, seen: tuple) -> None:
        if depth < 4:
            for child, ccol, pcol in fks.get(tbl, []):
                if child not in seen:
                    walk(child, f'"{ccol}" IN (SELECT "{pcol}" FROM "{tbl}" WHERE {cond})', depth + 1, seen + (child,))
        stmts.append(f'DELETE FROM "{tbl}" WHERE {cond};')
    walk(table, where, 0, (table,))
    return "\n".join(stmts)


async def sweep(exec_fn, services: list[str], suite: dict) -> dict:
    """-> {"checked": bool, "removed": int, "tables": [..], "note": str}. exec_fn(service, shell command) -> (code, output)."""
    pats = patterns(suite)
    if not pats:
        return {"checked": False, "removed": 0, "tables": [], "na": True, "note": "Not checked: the tests have no unique markers ({{rand}}) to look for."}
    cands = [s for s in services if re.search(r"db|postgres|pg|sql|database", s, re.I)] or services
    for svc in cands[:6]:
        code, out = await exec_fn(svc, f"command -v psql >/dev/null 2>&1 && {_psql('select 1')}")
        if code != 0 or out.strip() != "1":
            _, has = await exec_fn(svc, "command -v psql >/dev/null 2>&1 && test -n \"$POSTGRES_USER$POSTGRES_PASSWORD$POSTGRES_DB$PGDATA\" && echo has-postgres")
            if has.strip() == "has-postgres":  # it is there and does not answer: that is a real problem, not "no database"
                return {"checked": False, "removed": 0, "tables": [], "note": f"the Postgres of the service “{svc}” did not answer: " + (out.strip()[-160:] or "no message")}
            continue
        _, cols = await exec_fn(svc, _psql("select table_name||'.'||column_name from information_schema.columns where table_schema='public' "
                                           "and data_type in ('text','character varying','citext','character') order by 1"))
        cols_l = [c.split(".", 1) for c in cols.split() if "." in c and all(IDENT.fullmatch(x) for x in c.split(".", 1))]
        if not cols_l:
            return {"checked": True, "removed": 0, "tables": [], "note": ""}
        # ONE short query for all columns (the command line is limited to ~32k characters on Windows): the count is computed by the database itself
        arr = ", ".join(lit(p) for p in pats)
        probe = ("select table_name||'.'||column_name||'|'||(xpath('/row/c/text()', query_to_xml(format('select count(*) as c from %I where %I like any (array[" + arr.replace("'", "''").replace("%", "%%") + "])', "
                 "table_name, column_name), false, true, '')))[1]::text from information_schema.columns where table_schema='public' "
                 "and data_type in ('text','character varying','citext','character')")
        code, out = await exec_fn(svc, _psql(probe))
        hits = [ln.split("|")[0].split(".", 1) for ln in out.splitlines() if "|" in ln and ln.rsplit("|", 1)[1].strip().isdigit() and int(ln.rsplit("|", 1)[1]) > 0]
        if code != 0:
            return {"checked": False, "removed": 0, "tables": [], "note": "could not search the database: " + out.strip()[-160:]}
        if not hits:
            return {"checked": True, "removed": 0, "tables": [], "note": ""}
        _, fk = await exec_fn(svc, _psql(
            "select c.relname, a.attname, p.relname, pa.attname from pg_constraint k join pg_class c on c.oid=k.conrelid join pg_class p on p.oid=k.confrelid "
            "join pg_attribute a on a.attrelid=k.conrelid and a.attnum=k.conkey[1] join pg_attribute pa on pa.attrelid=k.confrelid and pa.attnum=k.confkey[1] "
            "join pg_namespace n on n.oid=c.relnamespace where k.contype='f' and array_length(k.conkey,1)=1 and n.nspname='public'"))
        fks: dict[str, list[tuple[str, str, str]]] = {}
        for ln in fk.splitlines():
            a = ln.split("|")
            if len(a) == 4 and all(IDENT.fullmatch(x) for x in a):
                fks.setdefault(a[2], []).append((a[0], a[1], a[3]))
        script = f"BEGIN;\nCREATE TEMP TABLE _p(p text);\nINSERT INTO _p VALUES {', '.join('(' + lit(p) + ')' for p in pats)};\n" + "\n".join(delete_sql(t, c, pats, fks) for t, c in hits) + "\nCOMMIT;"
        code, out = await exec_fn(svc, f"echo {base64.b64encode(script.encode()).decode()} | base64 -d | {PSQL} -f -")
        if code != 0:
            return {"checked": True, "removed": 0, "tables": sorted({t for t, _ in hits}), "note": "could not delete (rolled back): " + out.strip()[-200:]}
        n = sum(int(x) for x in re.findall(r"DELETE (\d+)", out))
        return {"checked": True, "removed": n, "tables": sorted({t for t, _ in hits}), "note": ""}
    return {"checked": False, "removed": 0, "tables": [], "na": True, "note": "Not checked: this project has no Postgres database in Docker, and Immersa can look for leftovers only there. The tests' own clean-up steps did run."}
