"""维护工具：备份、恢复数据库，生成字段说明。

python manage.py backup [--demo]          备份到 backups/（实验进行中也可以备份）
python manage.py restore <备份文件> [--demo]  从备份恢复（须先关闭 App；恢复前自动另存当前数据库）
python manage.py dictionary               重新生成 docs/字段说明.md
"""
import argparse
import datetime
import os
import socket
import sqlite3
import sys

BASE = os.path.dirname(os.path.abspath(__file__))


def db_path(demo):
    return os.path.join(BASE, "data", "demo.db" if demo else "agelens_lab.db")


def stamp():
    return datetime.datetime.now().strftime("%Y%m%d_%H%M%S")


def copy_db(src, dst):
    s = sqlite3.connect(src)
    d = sqlite3.connect(dst)
    with d:
        s.backup(d)
    d.close()
    s.close()


def port_in_use(port):
    with socket.socket() as sk:
        sk.settimeout(0.5)
        return sk.connect_ex(("127.0.0.1", port)) == 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["backup", "restore", "dictionary"])
    ap.add_argument("file", nargs="?")
    ap.add_argument("--demo", action="store_true")
    a = ap.parse_args()
    os.makedirs(os.path.join(BASE, "backups"), exist_ok=True)
    if a.cmd == "dictionary":
        import exporter
        out = os.path.join(BASE, "docs", "字段说明.md")
        with open(out, "w", encoding="utf-8") as f:
            f.write(exporter.dictionary_markdown())
        print("已生成", out)
        return 0
    src = db_path(a.demo)
    if a.cmd == "backup":
        if not os.path.exists(src):
            print("没有找到数据库：", src)
            return 1
        dst = os.path.join(BASE, "backups", f"{'demo' if a.demo else 'agelens_lab'}_{stamp()}.db")
        copy_db(src, dst)
        print("已备份到", dst)
        return 0
    # restore
    if not a.file or not os.path.exists(a.file):
        print("请给出要恢复的备份文件路径。")
        return 1
    if port_in_use(5001 if a.demo else 5000):
        print("App 似乎还在运行。请先关闭 App 窗口，再恢复。")
        return 1
    chk = sqlite3.connect(a.file)
    ok = chk.execute("PRAGMA integrity_check").fetchone()[0]
    has = chk.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'trials'").fetchone()[0]
    chk.close()
    if ok != "ok" or not has:
        print("备份文件损坏或不是本 App 的数据库，未恢复。")
        return 1
    if os.path.exists(src):
        keep = os.path.join(BASE, "backups", f"before_restore_{stamp()}.db")
        copy_db(src, keep)
        print("当前数据库已另存为", keep)
    os.makedirs(os.path.dirname(src), exist_ok=True)
    copy_db(a.file, src)
    print("已从", a.file, "恢复到", src)
    return 0


if __name__ == "__main__":
    sys.exit(main())
