"""Command line interface: ``raven <command>``.

Everything the admin page will do can also be done here, over SSH on the server.
"""

import argparse
import asyncio
import getpass
import sys
from collections.abc import Sequence

from raven import config
from raven.connectors.discord import store as discord_store
from raven.connectors.discord.client import DiscordClient, DiscordError, snowflake
from raven.core import audit, db, people, projects
from raven.core.errors import Conflict, NotFound


def _flag(value: bool, yes: str, no: str = "") -> str:
    return yes if value else no


# ---------------------------------------------------------------- database


def _migrate(conn, args):
    applied = db.migrate(conn)
    if applied:
        print("Applied migrations:", ", ".join(applied))
    else:
        print("Database is up to date.")
    print(f"Schema version: {db.schema_version(conn)}")


# ---------------------------------------------------------------- people


def _person_add(conn, args):
    person = people.create_person(conn, args.name, note=args.note)
    print(f"Created person {person.id}: {person.display_name}")


def _person_list(conn, args):
    for person in people.list_people(conn):
        print(f"{person.id:>4}  {person.display_name:<32}  {_flag(not person.active, 'disabled')}")


def _person_disable(conn, args):
    people.disable_person(conn, args.person_id)
    print(f"Person {args.person_id} disabled. All their keys stopped working.")


# ---------------------------------------------------------------- keys


def _key_create(conn, args):
    api_key, plaintext = people.create_key(conn, args.person_id, label=args.label)
    print(f"Created key {api_key.id} for person {args.person_id}.")
    print("Give it to its owner through a private channel. It will never be shown again:\n")
    print(f"    {plaintext}\n")


def _key_list(conn, args):
    for api_key in people.list_keys(conn, args.person_id):
        print(
            f"{api_key.id:>4}  ...{api_key.hint}  {api_key.label or '':<16}"
            f"  last used: {api_key.last_used_at or 'never':<20}"
            f"  {_flag(not api_key.active, 'revoked')}"
        )


def _key_revoke(conn, args):
    people.revoke_key(conn, args.key_id)
    print(f"Key {args.key_id} revoked.")


# ---------------------------------------------------------------- projects


def _project_add(conn, args):
    project = projects.create_project(conn, args.slug, args.name)
    print(f"Created project {project.slug!r}: {project.name}")


def _project_list(conn, args):
    for project in projects.list_projects(conn):
        print(f"{project.slug:<40}  {project.name:<32}  {_flag(not project.active, 'archived')}")


def _project_archive(conn, args):
    projects.archive_project(conn, args.slug)
    print(f"Project {args.slug!r} archived.")


def _member_set(conn, args):
    projects.set_member(conn, args.slug, args.person_id, can_write=not args.read_only)
    rights = "read only" if args.read_only else "read and write"
    print(f"Person {args.person_id} is a member of {args.slug!r} ({rights}).")


def _member_remove(conn, args):
    projects.remove_member(conn, args.slug, args.person_id)
    print(f"Person {args.person_id} removed from {args.slug!r}.")


def _member_list(conn, args):
    for member in projects.list_members(conn, args.slug):
        rights = "read/write" if member.can_write else "read only"
        print(
            f"{member.person_id:>4}  {member.display_name:<32}  {rights:<10}"
            f"  {_flag(not member.active, 'disabled')}"
        )


# ---------------------------------------------------------------- discord (manual checks)


def _discord(coroutine_factory):
    """Run an async Discord command with a client built from DISCORD_TOKEN."""

    def handler(conn, args):
        async def run():
            async with DiscordClient(config.discord_token()) as client:
                await coroutine_factory(client, args)

        asyncio.run(run())

    return handler


@_discord
async def _discord_whoami(client, args):
    me = await client.current_user()
    print(f"Connected as {me['username']} (id {me['id']}, bot: {me.get('bot', False)})")


@_discord
async def _discord_guilds(client, args):
    for guild in await client.guilds():
        print(f"{guild.id}  {guild.name}")


@_discord
async def _discord_channels(client, args):
    for channel in await client.text_channels(args.guild_id):
        print(f"{channel.id}  #{channel.name:<30}  {channel.kind:<12}  {channel.topic or ''}")


@_discord
async def _discord_read(client, args):
    for message in await client.messages(args.channel_id, limit=args.limit):
        reply = f" (reply to {message.reply_to_id})" if message.reply_to_id else ""
        print(f"[{message.timestamp[:19]}] {message.author_name}{reply}: {message.content}")
        for attachment in message.attachments:
            print(f"    attachment: {attachment.filename} {attachment.url}")


@_discord
async def _discord_send(client, args):
    message = await client.send_message(args.channel_id, args.text, reply_to=args.reply_to)
    print(f"Sent message {message.id}")


# ---------------------------------------------------------------- project Discord settings


def _with_discord(handler):
    """Run `handler(conn, args, client)` with a Discord client, from sync CLI code."""

    def run(conn, args):
        async def main():
            async with DiscordClient(config.discord_token()) as client:
                await handler(conn, args, client)

        asyncio.run(main())

    return run


@_with_discord
async def _project_discord(conn, args, client):
    project = projects.get_project(conn, args.slug)
    guild_id = snowflake(args.guild_id)
    guilds = {g.id: g.name for g in await client.guilds()}
    if guild_id not in guilds:
        raise ValueError(f"The bot is not a member of server {guild_id}. Invite it first.")
    discord_store.set_guild(conn, project.id, guild_id)
    print(f"Project {project.slug!r} uses the Discord server {guilds[guild_id]!r}.")


@_with_discord
async def _channel_set(conn, args, client):
    project = projects.get_project(conn, args.slug)
    guild_id = discord_store.guild_id(conn, project.id)
    if guild_id is None:
        raise ValueError(f"Run `raven project discord {project.slug} <server id>` first.")
    channels = {c.id: c for c in await client.text_channels(guild_id)}
    channel_id = snowflake(args.channel_id)
    if channel_id not in channels:
        raise ValueError(f"Channel {channel_id} is not a text channel the bot can see on that server.")
    discord_store.set_channel(conn, project.id, channel_id, can_read=True, can_write=not args.read_only)
    rights = "read only" if args.read_only else "read and write"
    print(f"#{channels[channel_id].name} is available in {project.slug!r} ({rights}).")


def _channel_remove(conn, args):
    project = projects.get_project(conn, args.slug)
    discord_store.remove_channel(conn, project.id, snowflake(args.channel_id))
    print(f"Channel {args.channel_id} removed from {project.slug!r}.")


@_with_discord
async def _channel_list(conn, args, client):
    project = projects.get_project(conn, args.slug)
    guild_id = discord_store.guild_id(conn, project.id)
    if guild_id is None:
        print("No Discord server configured.")
        return
    names = {c.id: c.name for c in await client.text_channels(guild_id)}
    for rule in discord_store.channel_rules(conn, project.id):
        name = f"#{names[rule.channel_id]}" if rule.channel_id in names else "(not visible)"
        rights = "read/write" if rule.can_write else "read only"
        print(f"{rule.channel_id}  {name:<30}  {rights}")


# ---------------------------------------------------------------- audit log


def _audit(conn, args):
    project_id = projects.get_project(conn, args.project).id if args.project else None
    for e in reversed(audit.recent(conn, limit=args.limit, project_id=project_id)):
        actor = e.actor_name or (f"{e.actor_type} {e.actor_id}" if e.actor_id else e.actor_type)
        print(
            f"{e.ts}  {e.status:<6}  {actor:<16}  {e.project_slug or '-':<16}  {e.action:<20}"
            f"  {e.target or ''}  {e.detail or ''}"
        )


# ---------------------------------------------------------------- admin accounts


def _gen_secret(conn, args):
    from raven.admin.security import SecretBox

    print(SecretBox.generate_key())


def _ask_password() -> str:
    from raven.admin.security import check_password_strength

    for _ in range(3):
        password = getpass.getpass("New password: ")
        try:
            check_password_strength(password)
        except ValueError as exc:
            print(exc)
            continue
        if getpass.getpass("Repeat it: ") == password:
            return password
        print("Passwords do not match.")
    raise ValueError("No valid password given")


def _enroll_totp(username: str) -> str:
    """Show a new TOTP secret as a QR code, and check that the phone app got it."""
    import qrcode

    from raven.admin import security

    secret = security.new_totp_secret()
    uri = security.provisioning_uri(secret, username)
    qr = qrcode.QRCode(border=2)
    qr.add_data(uri)
    print("\nScan this QR code with your authenticator app (Aegis, 2FAS, Google Authenticator...):\n")
    qr.print_ascii(tty=sys.stdout.isatty(), invert=True)
    print(f"\nOr enter this key by hand: {secret}\n")
    for _ in range(3):
        if security.match_totp(secret, input("Code shown by the app: "), last_step=0) is not None:
            return secret
        print("Wrong code, try again (check that your phone clock is right).")
    raise ValueError("The authenticator app could not be verified")


def _print_recovery_codes(codes: list[str]) -> None:
    print("\nRecovery codes. Each one works once, in place of an authenticator code.")
    print("Store them somewhere safe (password manager). They will never be shown again:\n")
    for code in codes:
        print(f"    {code}")
    print()


def _admin_create(conn, args):
    from raven.admin import accounts
    from raven.admin.security import SecretBox

    box = SecretBox(config.require_secret_key())
    if conn.execute("SELECT 1 FROM admins WHERE username = ?", (args.username,)).fetchone():
        raise Conflict(f"Admin {args.username!r} already exists")
    password = _ask_password()
    secret = _enroll_totp(args.username)
    admin, codes = accounts.create_admin(conn, box, args.username, password, secret)
    audit.record(conn, actor_type="system", action="admin.create", status="ok", target=admin.username)
    print(f"\nAdmin {admin.username!r} created.")
    _print_recovery_codes(codes)


def _admin_reset_totp(conn, args):
    from raven.admin import accounts
    from raven.admin.security import SecretBox

    box = SecretBox(config.require_secret_key())
    accounts.get_admin(conn, args.username)
    secret = _enroll_totp(args.username)
    codes = accounts.reset_totp(conn, box, args.username, secret)
    audit.record(conn, actor_type="system", action="admin.reset_totp", status="ok", target=args.username)
    print("\nNew authenticator set up. Old codes and sessions no longer work.")
    _print_recovery_codes(codes)


def _admin_password(conn, args):
    from raven.admin import accounts

    accounts.get_admin(conn, args.username)
    accounts.set_password(conn, args.username, _ask_password())
    audit.record(conn, actor_type="system", action="admin.password", status="ok", target=args.username)
    print("Password changed. All sessions were logged out.")


# ---------------------------------------------------------------- server


def _serve(conn, args):
    import uvicorn

    from raven.app import create_app

    app = create_app(config.Settings.from_env())
    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        proxy_headers=True,
        forwarded_allow_ips=config.forwarded_allow_ips(),
        server_header=False,
    )


# ---------------------------------------------------------------- parser


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="raven")
    parser.add_argument("--db", default=config.db_path(), help="path to the SQLite database")
    groups = parser.add_subparsers(dest="group", required=True)

    groups.add_parser("migrate", help="create or upgrade the database").set_defaults(func=_migrate)

    person = groups.add_parser("person", help="manage people").add_subparsers(required=True)
    cmd = person.add_parser("add", help="create a person")
    cmd.add_argument("name", help="display name, used in the [Name] message prefix")
    cmd.add_argument("--note")
    cmd.set_defaults(func=_person_add)
    person.add_parser("list", help="list people").set_defaults(func=_person_list)
    cmd = person.add_parser("disable", help="disable a person and all their keys")
    cmd.add_argument("person_id", type=int)
    cmd.set_defaults(func=_person_disable)

    key = groups.add_parser("key", help="manage API keys").add_subparsers(required=True)
    cmd = key.add_parser("create", help="create a key for a person")
    cmd.add_argument("person_id", type=int)
    cmd.add_argument("--label", help='e.g. "laptop"')
    cmd.set_defaults(func=_key_create)
    cmd = key.add_parser("list", help="list the keys of a person")
    cmd.add_argument("person_id", type=int)
    cmd.set_defaults(func=_key_list)
    cmd = key.add_parser("revoke", help="revoke a key")
    cmd.add_argument("key_id", type=int)
    cmd.set_defaults(func=_key_revoke)

    project = groups.add_parser("project", help="manage projects").add_subparsers(required=True)
    cmd = project.add_parser("add", help="create a project")
    cmd.add_argument("slug", help="lowercase letters, digits and -")
    cmd.add_argument("name")
    cmd.set_defaults(func=_project_add)
    project.add_parser("list", help="list projects").set_defaults(func=_project_list)
    cmd = project.add_parser("archive", help="archive a project")
    cmd.add_argument("slug")
    cmd.set_defaults(func=_project_archive)
    cmd = project.add_parser("discord", help="link a project to a Discord server")
    cmd.add_argument("slug")
    cmd.add_argument("guild_id", help="server ID (right click on the server > Copy Server ID)")
    cmd.set_defaults(func=_project_discord)

    channel = groups.add_parser("channel", help="manage the Discord channels of a project")
    channel = channel.add_subparsers(required=True)
    cmd = channel.add_parser("set", help="allow a channel in a project, or change its rights")
    cmd.add_argument("slug")
    cmd.add_argument("channel_id")
    cmd.add_argument("--read-only", action="store_true", help="nobody can post there")
    cmd.set_defaults(func=_channel_set)
    cmd = channel.add_parser("remove", help="remove a channel from a project")
    cmd.add_argument("slug")
    cmd.add_argument("channel_id")
    cmd.set_defaults(func=_channel_remove)
    cmd = channel.add_parser("list", help="list the channels of a project")
    cmd.add_argument("slug")
    cmd.set_defaults(func=_channel_list)

    cmd = groups.add_parser("audit", help="show the latest audit log entries")
    cmd.add_argument("--project", help="only this project (slug)")
    cmd.add_argument("--limit", type=int, default=30)
    cmd.set_defaults(func=_audit)

    groups.add_parser("gen-secret", help="print a new RAVEN_SECRET_KEY").set_defaults(
        func=_gen_secret, uses_db=False
    )

    admin = groups.add_parser("admin", help="manage admin accounts").add_subparsers(required=True)
    for name, func, text in [
        ("create", _admin_create, "create an admin account (password + authenticator app)"),
        ("reset-totp", _admin_reset_totp, "set up a new authenticator app (lost phone)"),
        ("password", _admin_password, "change an admin password"),
    ]:
        cmd = admin.add_parser(name, help=text)
        cmd.add_argument("username")
        cmd.set_defaults(func=func)

    cmd = groups.add_parser("serve", help="run the web server")
    cmd.add_argument("--host", default="127.0.0.1")
    cmd.add_argument("--port", type=int, default=8000)
    cmd.set_defaults(func=_serve, uses_db=False)

    member = groups.add_parser("member", help="manage project members").add_subparsers(
        required=True
    )
    cmd = member.add_parser("set", help="add a person to a project or change their rights")
    cmd.add_argument("slug")
    cmd.add_argument("person_id", type=int)
    cmd.add_argument("--read-only", action="store_true", help="cannot post messages")
    cmd.set_defaults(func=_member_set)
    cmd = member.add_parser("remove", help="remove a person from a project")
    cmd.add_argument("slug")
    cmd.add_argument("person_id", type=int)
    cmd.set_defaults(func=_member_remove)
    cmd = member.add_parser("list", help="list the members of a project")
    cmd.add_argument("slug")
    cmd.set_defaults(func=_member_list)

    disc = groups.add_parser("discord", help="talk to Discord directly (checks)").add_subparsers(
        required=True
    )
    disc.add_parser("whoami", help="show the bot account").set_defaults(func=_discord_whoami)
    disc.add_parser("guilds", help="list the servers the bot is in").set_defaults(
        func=_discord_guilds
    )
    cmd = disc.add_parser("channels", help="list the text channels of a server")
    cmd.add_argument("guild_id")
    cmd.set_defaults(func=_discord_channels)
    cmd = disc.add_parser("read", help="print the last messages of a channel")
    cmd.add_argument("channel_id")
    cmd.add_argument("--limit", type=int, default=20)
    cmd.set_defaults(func=_discord_read)
    cmd = disc.add_parser("send", help="post a message as the bot, without any prefix")
    cmd.add_argument("channel_id")
    cmd.add_argument("text")
    cmd.add_argument("--reply-to")
    cmd.set_defaults(func=_discord_send)
    for command in disc.choices.values():
        command.set_defaults(uses_db=False)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    conn = db.connect(args.db) if getattr(args, "uses_db", True) else None
    try:
        if conn is not None and args.func is not _migrate and db.migrate(conn):
            print("(database schema upgraded)", file=sys.stderr)
        args.func(conn, args)
    except (ValueError, NotFound, Conflict, config.ConfigError, DiscordError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()
    return 0
