"""Command line interface: ``raven <command>``."""

import argparse

from raven.core import db


def _cmd_migrate(args: argparse.Namespace) -> None:
    conn = db.connect(args.db)
    applied = db.migrate(conn)
    if applied:
        print("Applied migrations:", ", ".join(applied))
    else:
        print("Database is up to date.")
    print(f"Schema version: {db.schema_version(conn)}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="raven")
    parser.add_argument("--db", default="data/raven.db", help="path to the SQLite database")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("migrate", help="create or upgrade the database").set_defaults(
        func=_cmd_migrate
    )

    args = parser.parse_args()
    args.func(args)
