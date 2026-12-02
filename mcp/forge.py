import os
from typing import Annotated, Literal
from urllib.parse import quote

import httpx
from mcp.types import ToolAnnotations
from pydantic import Field

Page = Annotated[int, Field(ge=1)]
Limit = Annotated[int, Field(ge=1, le=50)]
State = Literal["open", "closed", "all"]
READ = ToolAnnotations(readOnlyHint=True)


def repo_path(repository):
    parts = repository.strip().split("/")
    if len(parts) != 2 or any(not p or p in (".", "..") or "\\" in p for p in parts):
        raise ValueError("Supply a repository as owner/name")
    return "repos/" + "/".join(quote(p, safe="") for p in parts)


def register_reads(server, url):
    base = url.rstrip("/") + "/api/v1/"
    token = os.getenv("GITEA_TOKEN")
    headers = {"Authorization": f"token {token}"} if token else {}

    async def get(path, **params):
        async with httpx.AsyncClient(base_url=base, headers=headers, timeout=15) as client:
            response = await client.get(path, params=params)
        if response.is_error:
            raise ValueError(f"Gitea returned HTTP {response.status_code} for {path}. Check the resource and the configured user's access.")
        return response

    @server.tool(annotations=READ)
    async def get_identity() -> dict:
        """Show the Gitea instance and identity used for all repository reads."""
        login = (await get("user")).json()["login"] if token else None
        return {"instance": url, "login": login, "authenticated": bool(token)}

    @server.tool(annotations=READ)
    async def list_repositories(query: str = "", page: Page = 1, limit: Limit = 25) -> dict:
        """Find visible Gitea repositories by name. Anonymous access lists public repositories."""
        response = await get("repos/search", q=query, page=page, limit=limit)
        fields = ("full_name", "description", "html_url", "private", "empty", "default_branch", "open_pr_counter")
        rows = [{k: repo.get(k) for k in fields} for repo in response.json()["data"]]
        return {"repositories": rows, "page": page, "has_more": "next" in response.links}

    @server.tool(annotations=READ)
    async def get_repository(repository: str) -> dict:
        """Read repository metadata, enabled features, branch, permissions and counts."""
        return (await get(repo_path(repository))).json()

    async def list_items(kind, repository, state, page, limit, query):
        path = repo_path(repository) + "/issues" if repository else "repos/issues/search"
        response = await get(path, type=kind, state=state, page=page, limit=limit, q=query)
        rows = []
        for item in response.json():
            rows.append({"number": item["number"], "title": item["title"], "state": item["state"],
                         "author": (item.get("user") or {}).get("login"), "url": item["html_url"],
                         "repository": (item.get("repository") or {}).get("full_name") or repository,
                         "updated_at": item["updated_at"]})
        return {"items": rows, "page": page, "has_more": "next" in response.links}

    @server.tool(annotations=READ)
    async def list_pull_requests(repository: str = "", state: State = "open", page: Page = 1,
                                 limit: Limit = 25, query: str = "") -> dict:
        """List open PRs across visible repositories or in owner/name, optionally filtering by title or state."""
        return await list_items("pulls", repository, state, page, limit, query)

    @server.tool(annotations=READ)
    async def list_issues(repository: str = "", state: State = "open", page: Page = 1,
                          limit: Limit = 25, query: str = "") -> dict:
        """List or search issues in a repository or across the instance. Excludes PRs."""
        return await list_items("issues", repository, state, page, limit, query)

    @server.tool(annotations=READ)
    async def get_pull_request(repository: str, number: Page) -> dict:
        """Read one PR, including author, description, base and head revisions."""
        return (await get(f"{repo_path(repository)}/pulls/{number}")).json()

    @server.tool(annotations=READ)
    async def get_issue(repository: str, number: Page) -> dict:
        """Read an issue's description, author, labels and assignees."""
        return (await get(f"{repo_path(repository)}/issues/{number}")).json()

    @server.tool(annotations=READ)
    async def list_pull_request_files(repository: str, number: Page, page: Page = 1, limit: Limit = 25) -> dict:
        """List changed files for one pull request."""
        response = await get(f"{repo_path(repository)}/pulls/{number}/files", page=page, limit=limit)
        return {"files": response.json(), "page": page, "has_more": "next" in response.links}

    @server.tool(annotations=READ)
    async def get_pull_request_checks(repository: str, number: Page) -> dict:
        """Read combined CI commit status and named checks for the current PR head."""
        path = repo_path(repository)
        pr = (await get(f"{path}/pulls/{number}")).json()
        sha = pr["head"]["sha"]
        return {"head_sha": sha, "checks": (await get(f"{path}/commits/{sha}/status")).json()}
