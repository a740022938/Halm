"""数据查询的回归：表格当表查 / SQLite 只读查。

两条底线必须证明：
  1. **只读**——INSERT/UPDATE/DROP/多条语句一律拒，否则「查询工具」就是改数据的后门；
  2. **类型要猜对**——金额存成 TEXT 的话，SUM 会算成字符串拼接、排序会 9 排在 10 后面，
     那种结果没人敢用。

跑法：venv\\Scripts\\python.exe tests\\test_dataquery.py
"""
from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.tools._framework import registry                       # noqa: E402
from core.tools._framework.loader import load_builtin           # noqa: E402

PASS = FAIL = 0
OLD_WORK = None


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {what}")
    else:
        FAIL += 1
        print(f"  FAIL  {what}")


def main() -> int:
    global OLD_WORK
    load_builtin()
    OLD_WORK = registry.WORK_DIR
    tmp = Path(tempfile.mkdtemp(prefix="halm_query_"))
    try:
        registry.configure({"work_dir": str(tmp)})

        # ── CSV：当表查 ──────────────────────────────────────────────
        (tmp / "sales.csv").write_text(
            "城市,金额\n锦州,120\n沈阳,90\n锦州,30\n", encoding="utf-8")
        out = registry.call("table_query", {
            "path": "sales.csv",
            "sql": "SELECT 城市, SUM(金额) AS 总额 FROM t GROUP BY 城市 ORDER BY 总额 DESC"})
        ok("| 锦州 | 150 |" in out, "中文列名 + GROUP BY 算得对（锦州 120+30=150）")
        ok("| 沈阳 | 90 |" in out, "第二组也在")

        out = registry.call("table_query", {"path": "sales.csv"})
        ok("预览" in out and "载入 3 行" in out, "不给 SQL 时回结构和样例行")
        ok("金额(INTEGER)" in out, "数字列认成 INTEGER（不是 TEXT）")

        out = registry.call("table_query", {"path": "sales.csv",
                                           "sql": "DELETE FROM t"})
        ok("只读" in out and "DELETE" in out, "DELETE 被拒，并说清为什么")

        out = registry.call("table_query", {"path": "sales.csv",
                                           "sql": "SELECT 1; DROP TABLE t"})
        ok("一条查询" in out, "分号拼多条被拒")

        out = registry.call("table_query", {"path": "sales.csv",
                                           "sql": "SELECT * FROM nope"})
        ok("跑不通" in out, "写错表名给一句人话，不抛异常")

        # ── Excel：同一套 ───────────────────────────────────────────
        try:
            import openpyxl
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.append(["月份", "收入"])
            ws.append(["一月", 100])
            ws.append(["二月", 250])
            wb.save(str(tmp / "book.xlsx"))
            out = registry.call("table_query", {"path": "book.xlsx",
                                               "sql": "SELECT SUM(收入) AS 合计 FROM t"})
            ok("350" in out, "xlsx 也照样能查")
        except ImportError:
            print("  SKIP  openpyxl 没装，跳过 xlsx 一条")

        # ── SQLite：只读打开 ─────────────────────────────────────────
        db = tmp / "log.db"
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, what TEXT)")
        con.executemany("INSERT INTO events (what) VALUES (?)",
                        [("开机",), ("下载",), ("关机",)])
        con.commit()
        con.close()

        out = registry.call("sqlite_query", {"path": "log.db"})
        ok("events" in out and "3 行" in out, "不給 SQL 时列出表和行数")

        out = registry.call("sqlite_query", {"path": "log.db",
                                            "sql": "SELECT what FROM events ORDER BY id"})
        ok("| 开机 |" in out and "| 关机 |" in out, "SELECT 查得到内容")

        out = registry.call("sqlite_query", {"path": "log.db", "sql": "DROP TABLE events"})
        ok("只读" in out, "DROP 被拒")
        ok(db.is_file() and sqlite3.connect(str(db)).execute(
            "SELECT COUNT(*) FROM events").fetchone()[0] == 3, "被拒之后库里数据还在")

        out = registry.call("sqlite_query", {"path": "missing.db"})
        ok("文件不在" in out, "库不存在时说人话")

    finally:
        registry.configure({"work_dir": str(OLD_WORK)})
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n" + "=" * 46)
    print(f"  PASS {PASS}   FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())


