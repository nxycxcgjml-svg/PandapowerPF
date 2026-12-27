# -*- coding: utf-8 -*-
"""PFBench 本地用户管理 CLI。"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pfbench import auth  # noqa: E402


def _password(args) -> str:
    if getattr(args, "password", None):
        return args.password
    first = getpass.getpass("密码（至少 8 位）：")
    second = getpass.getpass("再次输入密码：")
    if first != second:
        raise SystemExit("两次密码不一致")
    return first


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="PFBench local user management")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="列出用户")

    p_add = sub.add_parser("add", help="新增用户")
    p_add.add_argument("username")
    p_add.add_argument("--role", choices=auth.ROLES, default="operator")
    p_add.add_argument("--password", default=None, help="不推荐：命令行明文密码")
    p_add.add_argument("--overwrite", action="store_true")

    p_pw = sub.add_parser("passwd", help="修改密码")
    p_pw.add_argument("username")
    p_pw.add_argument("--password", default=None)

    p_role = sub.add_parser("role", help="修改角色")
    p_role.add_argument("username")
    p_role.add_argument("role", choices=auth.ROLES)

    p_del = sub.add_parser("delete", help="删除用户")
    p_del.add_argument("username")

    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            for row in auth.list_users():
                print(f"{row['username']}\t{row['role']}\t{row['created']}")
        elif args.command == "add":
            rec = auth.create_user(args.username, _password(args), role=args.role,
                                   overwrite=args.overwrite)
            print(f"已创建用户 {rec['username']} ({rec['role']})")
        elif args.command == "passwd":
            auth.set_password(args.username, _password(args))
            print(f"已更新 {args.username} 的密码")
        elif args.command == "role":
            auth.set_role(args.username, args.role)
            print(f"已把 {args.username} 设为 {args.role}")
        elif args.command == "delete":
            auth.delete_user(args.username)
            print(f"已删除 {args.username}")
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
