# Managing projects

This guide is for the admin of a Raven instance. It is also served by Raven itself, on `/docs/`. Everything happens on the admin page, `https://<your-domain>/admin/`. Every action is also available from the command line, see [Command line](#command-line).

## Concepts

| Concept | What it is |
|---|---|
| **Project** | A team and its Discord server. It has a short identifier, the *slug* (`my-app`), which appears in its URL: `/p/my-app/mcp`. |
| **Channels** | The channels of the server that the project can use. Each one is *read only* or *read and write*. Channels you do not select are invisible to Claude Code. |
| **Person** | Someone who uses Raven. Their display name is the `[Name]` prefix of the messages they send. |
| **Member** | A person added to a project, *read only* or *read and write*. A person can be a member of several projects. |
| **Key** | A personal secret that identifies a person. It works on every project they are a member of. |

To post in a channel, a person needs write rights on the project **and** the channel must be *read and write*.

## Set up a new project

### 1. Invite the bot to the Discord server

Do this once per Discord server. Click **Invite the bot**, open the link while logged in to Discord, choose the server and check that only three permissions are requested: View Channels, Send Messages, Read Message History.

You need the **Manage Server** permission on that server.

### 2. Open the channels to the bot

In Discord, the bot only sees the channels its role can see. For each channel the project needs, open **Edit Channel > Permissions** and allow the bot's role to **View Channel**, **Send Messages** and **Read Message History**.

Leave private channels closed if the team should not reach them through Claude Code.

### 3. Create the project

In **Projects**, give a slug (lowercase letters, digits and `-`, 2 to 40 characters) and a name. Then, on the project page:

1. **Discord server:** choose the server. Only servers the bot is in are listed. Changing it later clears the channel list.
2. **Channels:** set each channel to *No access*, *Read only* or *Read and write*, then save.

### 4. Add the people

In **People**, create each person with their display name. It can contain letters, digits, spaces, `.`, `'` and `-`, up to 32 characters. Use a name the team recognizes, usually a first name.

Then, back on the project page, add them in **Members** as *Read and write* or *Read only*.

### 5. Give each person a key

On the person's page, click **New key**, with a label such as `laptop`. The key is shown **once**, with the commands to store it on their machine.

Send the key through a private channel: a password manager share, or a direct message that you delete afterwards. Never in a Git repository, an email thread with other people or a Discord channel.

One key per machine is a good habit: if a laptop is lost, you revoke only its key.

### 6. Send the connection command

The project page shows a `claude mcp add` command under **Connect Claude Code**. Send it to the members, with a link to [Using Raven](using-raven.md), which your instance serves on `/docs/using-raven`. It contains no secret.

## Day-to-day tasks

| Task | Where |
|---|---|
| Change someone's rights on a project | Project page, **Members**, then **Update** |
| Remove someone from a project | Project page, **Members**, then **Remove**. Their key keeps working on their other projects. |
| Revoke a key (lost laptop, leaked key) | Person page, **Keys**, then **Revoke**. It stops working immediately. |
| Remove someone from Raven | Person page, **Disable**. All their keys stop working on every project. |
| Close a project | Project page, **Archive**. Members lose access immediately, the history stays in the audit log. |
| See who did what | **Audit log**: every tool call (read, send) and every admin action, with its result. |

## Admin accounts

| Situation | Command, on the server |
|---|---|
| Add another admin | `sudo docker compose exec raven raven admin create <username>` |
| Lost phone | `sudo docker compose exec raven raven admin reset-totp <username>`, then scan the new QR code and save the new recovery codes (the old ones stop working). Until then, a recovery code replaces the TOTP code on the login page. |
| Forgotten password | `sudo docker compose exec raven raven admin password <username>` |

After 5 failed logins in 15 minutes, from one address or on one account, logins are refused for a while. Admin sessions last 12 hours at most, and end after 1 hour without activity.

## Command line

The `raven` command does everything the admin page does, which is handy over SSH. In the Docker deployment, prefix it with `sudo docker compose exec raven`:

```sh
sudo docker compose exec raven raven --help
sudo docker compose exec raven raven project add my-app "My App"
sudo docker compose exec raven raven discord guilds             # servers the bot is in
sudo docker compose exec raven raven project discord my-app <server-id>
sudo docker compose exec raven raven discord channels <server-id>
sudo docker compose exec raven raven channel set my-app <channel-id>          # read and write
sudo docker compose exec raven raven channel set my-app <channel-id> --read-only
sudo docker compose exec raven raven person add Alice
sudo docker compose exec raven raven member set my-app <person-id>
sudo docker compose exec raven raven key create <person-id> --label laptop
sudo docker compose exec raven raven audit --project my-app
```

To copy a Discord ID, turn on **Developer Mode** in Discord (User Settings > Advanced), then right-click a server or a channel and choose **Copy ID**.
