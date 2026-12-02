# Test the MCP integration

Run `sh scripts/start.sh` from the repository root. Sign in as `demo` / `demo-pass`. The token in `.env.local` is that user's token. The MCP endpoint does not check who the agent is.

The MCP endpoint does not check who the agent is. `get_identity` reports the Gitea account named by `GITEA_TOKEN`.

## 1. Confirm both services

```sh
curl -fsS http://127.0.0.1:3000/api/v1/version
curl -fsS -X POST http://127.0.0.1:8765/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"check","version":"0"}}}'
```

Gitea returns a version. The MCP response names `Gitia Demo, MCP Demo`.

Ask the connected agent: **Call get_identity. Show the instance URL, login, and authenticated flag.**

- `authenticated: true` and a login mean `.env.local` has a valid `GITEA_TOKEN`. Later reads use that user.
- `authenticated: false` means the token is missing or the server was started before the file existed. Public repository search can still work. Private data and Actions runs will not.

## 2. Read a repository

Ask: **Find [owner/repository]. Summarize the open issues and pull requests, then open one pull request and list its changed files and checks.**

The agent uses `list_repositories`, `list_issues`, `list_pull_requests`, `get_pull_request`, `list_pull_request_files`, and `get_pull_request_checks`. A 401 or 404 on a private repository means the token user cannot see it.

## 3. Watch activity

Pick a destination label, for example `demo-01`. Chats that should share deliveries must use the same label.

Ask: **Watch [owner/repository] for new and updated issues, new and updated pull requests, and CI activity. Whenever something matches, tell me what changed and link to it. Use destination demo-01. Check that collection is healthy. Keep listening until I ask you to stop.**

The agent saves one watch per matching category and reports the watch IDs. Confirm with `list_watches`: each watch is active, the last check has no error, and the destination is `demo-01`.

Open a second view of the same stream:

```sh
SESSION=demo-01
curl --no-buffer --fail --show-error --get \
  --data-urlencode "session=$SESSION" \
  http://127.0.0.1:8765/events
```

Stop that command when you are done. The watch itself stays active until you pause it.

## 4. Produce events

In the Gitea UI, signed in as any user the token can read:

1. Open a pull request. Expect a `pull_request` delivery with that number and link.
2. Enable Actions and a matching runner if you want CI. A new run produces `workflow_run`. A failed run or job produces `ci_failure`. Actions polling returns 401 when `GITEA_TOKEN` is unset.
3. Open an issue. Expect an `issue` delivery. Change the title only after an `issue_updated` watch exists if you want the edit as well.

Each delivery has an ID, a repository, a task, and a link. Polling can collapse rapid edits into the latest retained state.

## 5. Recover and stop

Ask: **Show deliveries that arrived for demo-01 while I was away. Link each one, acknowledge the ones we reviewed, and pause the watches created for this test.**

`read_deliveries` with `after=0` returns unacknowledged rows. An empty inbox plus a watch error means collection failed. An empty inbox and a healthy watch means the change happened before the watch started, or the token cannot see it.
