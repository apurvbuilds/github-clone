# GitHub clone

This checkout has two parts:

- `gitea/` is the forge. Sign in, open repositories, and edit pull requests and issues in the web UI.
- `mcp/` is the agent server. It reads Gitea and streams repository events.

## Start both

From this directory:

```sh
sh scripts/start.sh
```

The script generates the SVG assets Vite imports, builds Gitea if needed, writes `gitea/custom/conf/app.ini` from the example, creates the demo account, writes `.env.local`, and starts both servers.

| | |
| --- | --- |
| Web UI | http://127.0.0.1:3000 |
| Sign in | `demo` / `demo-pass` |
| Repositories | `demo/payments`, `demo/billing` |
| Pull request | http://127.0.0.1:3000/demo/payments/pulls/1 |
| MCP | http://127.0.0.1:8765/mcp |

The MCP endpoint does not authenticate the agent. Gitea calls use the demo token in `.env.local`.

Register the MCP URL with an agent, open a new session, and ask it to watch `demo/payments` for issues and pull requests. Edit the pull request or issue in the UI. The agent receives an event for each change.

To start one process by itself, use `sh scripts/start-gitea.sh` or `sh scripts/start-mcp.sh`. Gitea in dev mode also starts the MCP server, so the combined script is the normal path.

Details for the agent server are in [mcp/README.md](mcp/README.md). The test sequence is [mcp/TESTING.md](mcp/TESTING.md).
