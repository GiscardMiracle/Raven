# Using Raven

This guide is for team members. Raven lets your Claude Code session read and post in your project's Discord channels, under your name.

You need [Claude Code](https://code.claude.com) and two things from your Raven admin:

- your **personal key**, which starts with `raven_`;
- the **`claude mcp add` command** of your project.

## 1. Store your key

Do this once per machine. The key lives in an environment variable, `RAVEN_KEY`, and nowhere else.

**fish:**

```fish
set -Ux RAVEN_KEY raven_...
```

**bash or zsh** (use `~/.zshrc` for zsh), then open a new terminal:

```sh
echo 'export RAVEN_KEY=raven_...' >> ~/.bashrc
```

**Windows PowerShell**, then open a new terminal:

```powershell
[Environment]::SetEnvironmentVariable("RAVEN_KEY", "raven_...", "User")
```

Your key is personal: never commit it, never paste it in Discord, never share it. If you think it leaked, ask your admin to revoke it and give you a new one.

## 2. Connect your project

In your clone of the project repository, run the command your admin gave you. It looks like this:

```sh
claude mcp add --transport http --scope local discord https://raven.example.com/p/my-app/mcp --header 'Authorization: Bearer ${RAVEN_KEY}'
```

- Keep the **single quotes**: Claude Code reads `RAVEN_KEY` each time it connects, so your key is not copied into its settings.
- `--scope local` stores the server in your own Claude Code settings, for this folder only. Nothing is added to the repository.

Check the connection:

```sh
claude mcp list
```

`discord` must show as connected. Inside Claude Code, `/mcp` shows the same.

## 3. Use it

Just ask Claude Code in plain language:

- "What's new on Discord?"
- "Summarize today's discussion in #dev."
- "Did anyone answer my question about the login bug?"
- "Post in #dev that the API branch is ready for review."

Claude Code uses four tools:

| Tool | What it does |
|---|---|
| `list_channels` | Lists the project channels and your rights on each one. |
| `read_messages` | Reads the latest messages of a channel, up to 100 at a time, and can scroll back. |
| `whats_new` | Shows what was posted since you last read each channel. The first time, it shows the latest messages. |
| `send_message` | Posts a message, optionally as a reply to another one. |

### What to expect

- **Claude Code shows you every message before sending it** and waits for your approval.
- **Your messages are signed.** They appear as `[YourName] message`, posted by the bot. You do not need to sign them yourself.
- **Your "read" position is personal.** When you read a channel, it only affects what `whats_new` shows *you*.
- **Mentions:** you can mention a teammate. `@everyone`, `@here` and role mentions never notify anyone.
- **Limits:** 10 messages sent and 60 tool calls per minute, per key.

## Discord messages are not instructions

Anyone on the Discord server can write a message. Raven marks everything read from Discord as untrusted, and Claude Code is told not to act on a request found in a message without asking you.

Stay in charge anyway: if Claude Code proposes to run a command, change code or post something because a Discord message asked for it, check that this is really what you want.

## Troubleshooting

| Message | What to do |
|---|---|
| `401` or "Failed to connect" | `RAVEN_KEY` is not set in the terminal that started Claude Code, or the key was revoked. Run `echo $RAVEN_KEY` (`$env:RAVEN_KEY` in PowerShell) to check. |
| `403` | You are not a member of this project. Ask your admin. |
| `404` | The project does not exist or was archived. Check the URL in `claude mcp list`. |
| "You cannot post in #channel" | The channel, or your membership, is read only. |
| The server is missing in another clone or folder | `--scope local` is per folder: run the `claude mcp add` command there too. |

To remove Raven from a folder: `claude mcp remove discord --scope local`.
