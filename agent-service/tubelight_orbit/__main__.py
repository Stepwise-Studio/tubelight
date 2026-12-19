"""Manage a private task database without starting Tubelight."""
import argparse
from contextlib import closing
import json
import sqlite3

from . import Tasks


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("database")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("list")
    commands.add_parser("add").add_argument("text")
    for action in ("done", "reopen"):
        commands.add_parser(action).add_argument("id")
    args = parser.parse_args()
    try:
        with closing(sqlite3.connect(args.database)) as db, db:
            tasks = Tasks(db)
            tasks.migrate()
            if args.action == "add":
                print(tasks.add(args.text))
            elif args.action == "list":
                print(json.dumps(tasks.list(), ensure_ascii=False))
            else:
                tasks.set_done(args.id, args.action == "done")
    except KeyError:
        parser.error("Unknown task")
    except (ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
