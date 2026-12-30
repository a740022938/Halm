"""查数据：把表格文件当表查，或用 SQL 直接查一个 .db。

为什么不该让模型「整份读进来再数」：一张两万行的 CSV 读进来就是几十万 token，
而它真正想问的往往只是一句 `SELECT 城市, SUM(金额) FROM t GROUP BY 城市`。
所以这里把 CSV / Excel 装进内存里的 SQLite，让 SQL 去干它的老本行。

两条安全线：
- **只读**：SQL 只放行 SELECT / WITH，出现 INSERT/UPDATE/DELETE/DDL/ATTACH/PRAGMA
  或多条语句直接拒绝——查询工具不该有改数据的能力；
- **有上限**：载入行数、返回行数、单格宽度都有帽子，避免一次把结果撑爆上下文。
"""
from __future__ import annotations

import csv
import io
import re
import sqlite3
from pathlib import Path

from core.readers import size_text
from core.tools._framework.registry import resolve, tool

MAX_ROWS_LOAD = 200000          # 载入内存的行数上限
MAX_RESULT_ROWS = 200           # 返回行数上限
CELL_W = 60                     # 单格显示宽度
_BANNED = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|vacuum|reindex|replace)\b",
    re.IGNORECASE)


def _guard(sql: str) -> str:
    """只读守卫：不通过就返回一句为什么，通过返回空串。"""
    s = str(sql or "").strip().rstrip(";").strip()
    if not s:
        return ""
    if ";" in s:
        return "只允许一条查询（不允许分号拼多条语句）。"
    head = s.split(None, 1)[0].lower()
    if head not in ("select", "with"):
        return f"只读工具，只放行 SELECT / WITH，你这条以 {head.upper()} 开头。"
    m = _BANNED.search(s)
    if m:
        return f"只读工具，语句里出现了 {m.group(1).upper()}——改数据请用户自己在数据库工具里做。"
    return ""


def _q(name: str) -> str:
    """SQLite 标识符加引号：列名可能是中文、带空格，甚至是关键字。"""
    return '"' + str(name).replace('"', '""') + '"'


def _md(cols: list, rows: list) -> str:
    if not cols:
        return "(没有列)"
    def cell(v) -> str:
        s = "NULL" if v is None else str(v).replace("\n", " ").replace("|", "/")
        return s if len(s) <= CELL_W else s[:CELL_W - 1] + "…"
    out = ["| " + " | ".join(cell(c) for c in cols) + " |",
           "|" + "|".join("---" for _ in cols) + "|"]
    for r in rows:
        out.append("| " + " | ".join(cell(v) for v in r) + " |")
    return "\n".join(out)


def _infer(rows: list, n: int) -> list:
    """按样本猜每列类型：全整数→INTEGER，全数字→REAL，否则 TEXT。

    猜类型不是为了较真，是为了 `ORDER BY 金额`、`SUM` 能算对——
    全都存成 TEXT 的话，"9" 会排在 "10" 后面，这种结果没人敢用。
    """
    kinds = ["INTEGER"] * n
    seen = [0] * n
    for row in rows[:200]:
        for i in range(n):
            v = row[i] if i < len(row) else ""
            s = str(v).strip()
            if not s:
                continue
            seen[i] += 1
            if kinds[i] == "TEXT":
                continue
            try:
                int(s.replace(",", ""))
                continue
            except ValueError:  # silent-ok：不是整数就继续按数字/文本判，走到最后就是 TEXT
                pass
            try:
                float(s.replace(",", ""))
                kinds[i] = "REAL"
            except ValueError:
                kinds[i] = "TEXT"
    return [k if seen[i] else "TEXT" for i, k in enumerate(kinds)]


def _conv(v, kind: str):
    s = "" if v is None else str(v).strip()
    if not s:
        return None
    if kind == "INTEGER":
        try:
            return int(s.replace(",", ""))
        except ValueError:
            return s
    if kind == "REAL":
        try:
            return float(s.replace(",", ""))
        except ValueError:
            return s
    return str(v)


def _csv_rows(path: Path) -> tuple:
    data = path.read_bytes()
    for enc in ("utf-8-sig", "gb18030"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:  # silent-ok：编码解不开就试下一种，最后 delete 用 replace
            continue
    else:
        text = data.decode("utf-8", "replace")
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
    except csv.Error:
        dialect = csv.excel_tab if path.suffix.lower() in (".tsv", ".tab") else csv.excel
    rows = []
    for i, row in enumerate(csv.reader(io.StringIO(text), dialect)):
        if i > MAX_ROWS_LOAD:
            return rows, True
        rows.append(row)
    return rows, False


def _xlsx_rows(path: Path, sheet: str = "") -> tuple:
    import openpyxl
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    try:
        ws = wb[sheet] if sheet and sheet in wb.sheetnames else wb.worksheets[0]
        rows, truncated = [], False
        for i, row in enumerate(ws.iter_rows(values_only=True), 1):
            if i > MAX_ROWS_LOAD:
                truncated = True
                break
            rows.append(["" if v is None else v for v in row])
        return rows, truncated
    finally:
        wb.close()


def _load_table(path: Path, table: str = "t", sheet: str = "") -> tuple:
    """把 csv/tsv/xlsx 装进一个内存库。返回 (连接, 列名, 载入行数, 是否截断, 类型)。"""
    ext = path.suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        rows, truncated = _xlsx_rows(path, sheet)
    elif ext in (".csv", ".tsv", ".tab", ".txt"):
        rows, truncated = _csv_rows(path)
    else:
        raise ValueError(f"不认识的表格格式：{ext}（支持 .csv / .tsv / .xlsx）")
    if not rows:
        raise ValueError("这个表格是空的。")

    width = max(len(r) for r in rows[:200])
    header = [str(c).strip() if c is not None else "" for c in rows[0]]
    names, used = [], set()
    for i in range(width):
        raw = header[i] if i < len(header) else ""
        name = raw or f"col{i + 1}"
        base, k = name, 2
        while name.lower() in used:
            name = f"{base}_{k}"
            k += 1
        used.add(name.lower())
        names.append(name)

    body = rows[1:]
    kinds = _infer(body, width)
    con = sqlite3.connect(":memory:")
    con.execute(f"CREATE TABLE {_q(table)} ("
                + ", ".join(f"{_q(n)} {k}" for n, k in zip(names, kinds)) + ")")
    con.executemany(
        f"INSERT INTO {_q(table)} VALUES ({','.join('?' for _ in names)})",
        [[_conv((r[i] if i < len(r) else ""), kinds[i]) for i in range(width)] for r in body])
    con.commit()
    return con, names, kinds, len(body), truncated


def _describe(con, table: str, names: list, kinds: list, n: int, truncated: bool) -> str:
    cols = "  ".join(f"{n}({k})" for n, k in zip(names, kinds))
    out = [f"载入 {n} 行 × {len(names)} 列" + ("（到上限截断，只载了前若干行）" if truncated else ""),
           f"列：{cols}",
           f"表名 {table}，可以写 SQL 查它，例如：SELECT * FROM {table} LIMIT 5"]
    return "\n".join(out)


def _run(con, sql: str, limit: int) -> str:
    cur = con.cursor()
    cur.execute(sql)
    cols = [d[0] for d in (cur.description or [])]
    if not cols:
        return "这条查询没有返回结果集（只读工具也不改数据，那它是白跑的）。"
    rows = cur.fetchmany(limit)
    more = cur.fetchone() is not None
    out = [_md(cols, rows)]
    out.append(f"（{len(rows)} 行" + ("，还有更多——加 LIMIT 或改得更窄" if more else "") + "）")
    return "\n".join(out)


@tool(
    "table_query",
    "把 CSV / TSV / Excel 当表查：给文件和一句 SQL（表名统一叫 t），只读。"
    "不给 SQL 就回表结构和样例行。想统计、筛选、排序、分组时用它——"
    "比把几万行读进上下文快得多，也准得多（数字列会认成数字，排序不会 9 排在 10 后面）。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "表格文件（.csv / .tsv / .xlsx）"},
            "sql": {"type": "string",
                    "description": "只读查询，表名 t，如 SELECT 城市,SUM(金额) FROM t GROUP BY 城市。空则只看结构"},
            "sheet": {"type": "string", "description": "Excel 工作表名，默认第一个"},
            "limit": {"type": "integer", "description": "最多返回多少行，默认 50"},
        },
        "required": ["path"],
    },
    group="data",
    par=True,
    timeout=600,
)
def table_query(path: str, sql: str = "", sheet: str = "", limit: int = 50) -> str:
    f = resolve(path)
    if not f.is_file():
        return f"文件不在：{f}"
    size = f.stat().st_size
    if size > 200 * 1024 * 1024:
        return f"这个表格 {size_text(size)}，太大了——先切一份出来再查。"

    why = _guard(sql)
    if why:
        return why
    lim = max(1, min(int(limit or 50), MAX_RESULT_ROWS))

    try:
        con, names, kinds, n, truncated = _load_table(f, "t", sheet)
    except ValueError as e:
        return str(e)
    except Exception as e:                       # noqa: BLE001
        return f"读表格失败：{type(e).__name__}: {e}"
    try:
        head = f"[表] {f} · {size_text(size)}"
        desc = _describe(con, "t", names, kinds, n, truncated)
        if not str(sql or "").strip():
            cur = con.cursor()
            cur.execute("SELECT * FROM t LIMIT ?", (lim,))
            sample = cur.fetchall()
            return head + "\n" + desc + "\n\n" + _md(names, sample) + f"\n（预览前 {len(sample)} 行）"
        return head + "\n" + desc + "\n\n" + _run(con, sql, lim)
    except sqlite3.Error as e:
        return f"SQL 跑不通：{e}（表名是 t，列名见上面「列：」那一行；中文列名要加双引号）"
    finally:
        con.close()


@tool(
    "sqlite_query",
    "查一个 SQLite 数据库（.db / .sqlite / .sqlite3）：只读打开，跑 SELECT。"
    "不给 SQL 就列出全部表和字段。日志库、台账、下载器自己的库都能这么看。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "数据库文件路径"},
            "sql": {"type": "string", "description": "只读查询，空则列出表结构"},
            "limit": {"type": "integer", "description": "最多返回多少行，默认 50"},
        },
        "required": ["path"],
    },
    group="data",
    par=True,
    timeout=300,
)
def sqlite_query(path: str, sql: str = "", limit: int = 50) -> str:
    f = resolve(path)
    if not f.is_file():
        return f"文件不在：{f}"
    why = _guard(sql)
    if why:
        return why
    lim = max(1, min(int(limit or 50), MAX_RESULT_ROWS))

    uri = "file:" + f.as_posix() + "?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as e:
        return f"打不开这个库：{e}"
    try:
        if not str(sql or "").strip():
            cur = con.cursor()
            cur.execute("SELECT name, type FROM sqlite_master "
                        "WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name")
            items = cur.fetchall()
            if not items:
                return f"{f} 里没有表（{size_text(f.stat().st_size)}，可能是空库或不是 SQLite 文件）。"
            out = [f"[库] {f} · {size_text(f.stat().st_size)} · {len(items)} 张表/视图"]
            for name, kind in items[:12]:
                cur.execute(f"PRAGMA table_info({_q(name)})")
                cols = ", ".join(str(r[1]) for r in cur.fetchall())
                out.append(f"▸ {name}（{kind}）：{cols}")
                try:
                    cur.execute(f"SELECT COUNT(*) FROM {_q(name)}")
                    out[-1] += f"  · {cur.fetchone()[0]} 行"
                except sqlite3.Error:  # silent-ok：个别表 COUNT 失败（视图/坏表）不影响把结构列出来
                    pass
            if len(items) > 12:
                out.append(f"... 还有 {len(items) - 12} 张没列出来")
            out.append("给了 sql 就能查，例如：SELECT * FROM 表名 LIMIT 10")
            return "\n".join(out)
        return _run(con, sql, lim)
    except sqlite3.Error as e:
        return f"SQL 跑不通：{e}（表名/列名先跑一次空 sql 看看结构）"
    finally:
        con.close()
