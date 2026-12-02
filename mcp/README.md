# MCP server

This folder is the agent server for the Gitea checkout beside it. Start both from the repository root:

```sh
sh scripts/start.sh
```

Sign in at http://127.0.0.1:3000 with `demo` / `demo-pass`. The account owns `demo/payments` and `demo/billing`. `demo/payments` already has pull request 1 and an issue. Edit either one in the UI after an agent is watching.

Register http://127.0.0.1:8765/mcp with an agent, then ask it to watch `demo/payments` for issues, pull requests, and CI. For Grok, from the repository root:

```sh
grok mcp add --scope project --transport http gitea-watch http://127.0.0.1:8765/mcp
```

Open a new agent session after registering. The MCP endpoint does not authenticate the agent. Gitea reads use the demo token in the root `.env.local`. Set `GITEA_AGENT_WATCH=0` before `scripts/start-gitea.sh` to leave this server off. Logs go to `gitea/data/gitea-local.log` and `gitea/data/agent-watch.log`.

How to test reads and event streams: [TESTING.md](TESTING.md). Prompts and tools: [docs/mcp-guide.md](docs/mcp-guide.md).

The MCP endpoint at `http://127.0.0.1:8765/mcp` does not authenticate the agent. Gitea reads use the account in `GITEA_TOKEN`. Set `GITEA_AGENT_WATCH=0` to leave the server off. Logs go to `data/agent-watch.log`.

How to test reads and event streams: [TESTING.md](TESTING.md). Prompts and tools: [docs/mcp-guide.md](docs/mcp-guide.md).

## Create the token

Sign in to the local Gitea UI, open **Settings → Applications → Generate New Token**, and select:

- `read:user`
- `read:repository`
- `read:issue`
- `read:commitstatus`

Name the token `agent-watch`. Copy the value once. Gitea does not show it again.

From the Gitea checkout, the same token can be created for an existing user:

```sh
./gitea admin user generate-access-token \
  --username YOUR_USER \
  --token-name agent-watch \
  --scopes 'read:user,read:repository,read:issue,read:commitstatus' \
  --raw
```

Use a new `--token-name` if that name already exists.

## Configure .env.local

Copy the example and paste the token. Keep this file out of git.

```sh
cp mcp/.env.example .env.local
```

Put `.env.local` at the repository root. The server also reads `mcp/.env.local`. A variable already exported in the shell wins over the file.

```sh
GITEA_URL=http://127.0.0.1:3000
GITEA_TOKEN=paste-the-token-here
```

Restart `./gitea web` after changing the file. The running process does not reload it.

## Run

From the Gitea checkout, after `make build`:

```sh
./gitea web
```

The MCP server listens on `http://127.0.0.1:8765/mcp`. Register that URL with the agent client. For Grok, from this checkout:

```sh
grok mcp add --scope project --transport http gitea-watch http://127.0.0.1:8765/mcp
```

Open a new agent session so the server is connected. Ask it to call `get_identity`. `authenticated: true` and your login mean the token is in use.

To run this server without the web process:

```sh
sh scripts/start-mcp.sh
```
