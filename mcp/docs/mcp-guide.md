# Gitea MCP guide

Use your agent to explore repositories, inspect a proposed change, or follow work as it happens. The Model Context Protocol (MCP) server gives the agent tools for reading Gitea and saving subscriptions. The MCP endpoint does not authenticate the agent. Gitea reads use the GITEA_TOKEN in .env.local, so every agent sees that one Gitea account. Run these prompts in your connected agent. Replace the placeholders with your own repository, interests, or review question.

## Start with a question

> Which Gitea account and instance can you see? Find [repository] and summarize the open work that relates to [topic]. Link me to the items that deserve attention first.

> Help me review [pull request link]. Read the description, list the changed files, and check CI on the current revision. Tell me what the available evidence supports and what I should inspect next.

## Ask for a standing watch

> Watch [owner/repository] for [the activity I care about]. Whenever something matches, tell me what changed, link to it, and [the action I want you to take]. Use a consistent destination for this conversation. Check that collection is healthy and confirm when the listener is connected. Keep listening until I explicitly ask you to stop. Do not stop after a fixed time. If the connection drops, pick up pending deliveries and reconnect.

Describe the activity in your own words. For example, you can follow issues from creation through edits, follow new pull requests and changes to existing ones, or follow CI activity for a repository or a particular PR. For issue triage, an appropriate action is “suggest the next step.” For review, try “summarize what changed and which checks need attention.”

**What to expect.** The agent saves one watch per matching category and reports the destination and watch IDs. A harness worker listens for server-sent events (SSE) and sends matching work to that destination. Each delivery has an ID, a repository, a task, and details about the change. Watches survive a restart. Continuous notification requires a running server and harness listener. A terminal listener attached to a chat can receive deliveries while the turn is active; waking an idle chat requires a background worker in the harness.

> Show me what arrived for this conversation while I was away. Process pending deliveries, link each result to its source, and then continue listening.

> Stop watching [repository] for this conversation. Pause the watches you created for me, close this listener, and confirm which watch IDs you paused.

## Tool reference

Repository names use `owner/name`. For list tools that accept pagination, `page` starts at 1 and `limit` defaults to 25 (maximum 50). Follow `has_more` to retrieve the next page.

| Tool | Inputs | When to use it |
| --- | --- | --- |
| `get_identity` | None | Check the instance URL, login, and authentication state. This is the identity of the server's Gitea token. |
| `list_repositories` | Optional `query`, `page`, `limit` | Discover visible repositories by name. Use the returned full name in later calls. |
| `get_repository` | `repository` | Inspect the default branch, repository settings, and metadata before narrowing a search. |
| `list_pull_requests` | Optional `repository`, `state`, `query`, `page`, `limit` | Find PRs by topic or state. Omitting the repository searches across visible repositories. |
| `get_pull_request` | `repository`, `number` | Read the PR description, author, base, and head revision. |
| `list_pull_request_files` | `repository`, `number`; optional `page`, `limit` | Identify the files affected by a PR and which ones to inspect first. |
| `get_pull_request_checks` | `repository`, `number` | Read the combined status and named checks for the current head SHA. Open the linked job for its logs. |
| `list_issues` | Optional `repository`, `state`, `query`, `page`, `limit` | Find related issues before triaging a report. The default state for issue and PR lists is `open`; other choices are `closed` and `all`. |
| `get_issue` | `repository`, `number` | Read the report, labels and assignees before suggesting an action plan. |
| `create_watch` | `repository`, `kind`, `session`, `task`; optional `pr` | Save the standing instruction. Use a PR number to narrow an Actions watch. Retrying with the same repository, kind, session, and PR updates the task on the same watch. |
| `list_watches` | None | Check watch IDs, destinations, active flags, last poll, and collection errors. |
| `set_watch_active` | `watch_id`, `active` | Pause or resume one watch. Pending deliveries remain available. |
| `read_deliveries` | `session`; optional `after` | Recover up to 100 pending deliveries in ID order. Start at zero to include all unacknowledged work. |
| `acknowledge_delivery` | `session`, `delivery_id` | Mark a delivery handled after the harness has durably queued its task. |

### How the agent translates a watch

| User interest | Watch kind |
| --- | --- |
| Newly opened issues | `issue` |
| Changes to existing issues | `issue_updated` |
| Newly opened pull requests | `pull_request` |
| Changes to existing pull requests | `pull_request_updated` |
| New Gitea Actions runs | `workflow_run` |
| Failed Gitea Actions runs, jobs, or PR commit statuses | `ci_failure` |

## When a notification seems missing

1. Check the repository and destination in the saved watch. Chats that share a project can still use different destinations.
2. Read pending deliveries for that exact destination. If the item is present, the agent can process it immediately and reconnect its listener.
3. If the inbox is empty, inspect the watch's start time, last poll, and error. Opening watches apply from creation onward. Polling observes retained state and can combine rapid edits. Actions polling requires an authenticated token with repository access.
4. For a failure, compare the PR revision, run ID, and attempt. A commit status and the workflow that produced it can generate separate deliveries for the same underlying failure.
