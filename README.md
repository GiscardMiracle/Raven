# Raven

Raven is a self-hosted [MCP](https://modelcontextprotocol.io) server that connects the Claude Code sessions of a team to the Discord server of their project. Each member can ask Claude Code to catch up on a channel, summarize a discussion or post an update, and every message they send is signed with their name.

One Raven instance serves many projects and many people. You manage everything from a small admin page protected by a password and an authenticator app.

```
Alice's Claude Code ─┐
                     │  HTTPS + personal key    ┌───────┐  Discord REST API  ┌────────────────┐
Bob's Claude Code ───┼─────────────────────────▶│ Raven │───────────────────▶│ Project server │
                     │  /p/<project>/mcp        └───────┘   one bot account  └────────────────┘
Carol's Claude Code ─┘                              ▲
                                                    │
                                     Admin page (password + TOTP)
```

## Features

- **Multi-project.** Each project has its own URL (`/p/<project>/mcp`), its own Discord server and its own list of allowed channels.
- **One key per person.** A key works on every project its owner is a member of. Revoking it cuts access everywhere at once.
- **Signed messages.** Raven adds the `[Name]` prefix itself, so nobody can post under someone else's name.
- **Fine-grained rights.** Each member is read and write or read only, and so is each channel.
- **Four tools for Claude Code:** `list_channels`, `read_messages`, `whats_new` (what was posted since you last looked) and `send_message`.
- **Admin page** to manage projects, channels, people and keys, with an audit log of every tool call and admin action.
- **Nothing to add to your project repository.** Each member registers Raven in their local Claude Code settings.

## Security model

- API keys are random 256-bit tokens, stored only as SHA-256 hashes and shown once, at creation.
- The admin login needs a password (Argon2id) and a TOTP code, with one-time recovery codes. TOTP secrets are encrypted at rest.
- Discord messages reach Claude Code as **untrusted data**. Raven tells Claude Code never to act on a request found in a message without asking the user, and to show every message to the user before sending it.
- Messages sent through Raven can mention people, but never ping `@everyone`, `@here` or a role.
- Rate limits apply per key: 120 requests, 60 tool calls and 10 sent messages per minute.
- The bot needs only three permissions: View Channels, Send Messages and Read Message History. It never connects to the Discord Gateway.
- The Docker container runs as a non-root user, on a read-only filesystem, without any Linux capability.

## Documentation

| Guide | For |
|---|---|
| [Self-hosting](docs/self-hosting.md) | Deploying your own instance: Discord bot, Docker, reverse proxy, updates |
| [Managing projects](docs/managing-projects.md) | The admin: creating projects, adding people, handing out keys |
| [Using Raven](docs/using-raven.md) | Team members: connecting Claude Code and day-to-day use |

Every Raven instance also serves these guides on `/docs/`, with its own URL in the examples.

## Development

Requires [uv](https://docs.astral.sh/uv/). It installs Python 3.14 if needed.

```sh
uv sync
uv run pytest
```

To run a local instance with a real Discord bot, copy `.env.example` to `.env` and fill in `DISCORD_TOKEN` and `RAVEN_SECRET_KEY` (generate it with `uv run raven gen-secret`). Then:

```sh
uv run --env-file .env raven admin create <username>
uv run --env-file .env raven serve
```

The admin page is at http://localhost:8000/admin/. Every admin action is also available from the command line: see `uv run raven --help`.

### Layout

```
src/raven/
├── core/                database, people, keys, projects, authentication, rate limits, audit log
├── connectors/discord/  Discord REST client, channel rules, message formatting, MCP tools
├── mcp_server/          MCP endpoint, one per project
├── admin/               admin login and screens (Starlette + Jinja)
├── app.py               ASGI application
└── cli.py               the `raven` command
```

## License

[MIT](LICENSE)
