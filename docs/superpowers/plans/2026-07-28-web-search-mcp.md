# Web Search MCP Wrapper Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Expose a real, working web search as an ordinary MCP tool, backed by Bart's claude.ai Pro subscription via the Claude Code CLI running inside an isolated Docker container, so it works through gridctl regardless of what the Synapse connection supports.

**Architecture:** A single-file FastMCP stdio server (`server.py`) shells out to `docker run` per query, launching a disposable container (pre-built image with the Claude Code CLI) that mounts a persistent Docker volume holding Bart's Pro-account login. It parses the CLI's JSON output and returns the answer text. gridctl runs `server.py` as a local-process server, wired into `stack.yaml`.

**Tech Stack:** Python 3.11+, `uv`, `fastmcp`, Docker, Node 20 + `@anthropic-ai/claude-code` (inside the container only), gridctl 0.1.0-beta.15+.

## Global Constraints

- Single MCP tool: `web_search(query: str) -> str`. No multi-provider support, no caching/rate limiting, no configurable result count or model (all explicitly out of scope per spec).
- No Anthropic API key anywhere in this project. `anthropic` is not a dependency. The Pro-account credential lives only in the `claude-pro-home` Docker volume (already created and logged in — see spec) and is never referenced from any file in either repo.
- No automated test suite. Every verification step in this plan is a real, runnable command against the actual dependency (Docker, the Claude Code CLI, or gridctl) — not a mocked unit test.
- Project lives at `~/git/second-brain/web-search-mcp/`, its own git repo. Do not touch the vault repo (`~/git/second-brain/second-brain/`) for any file in this plan.
- `~/git/second-brain/stack.yaml` is **not** inside any git repository — changes to it are not committed by this plan.
- Task 1 (project scaffold: `pyproject.toml`, `.gitignore`) is already complete from the prior iteration of this plan — commits `29fc3a0`/later exist on `main`. This plan starts at Task 2 and corrects Task 1's now-unneeded `anthropic` dependency as part of Task 3.

---

### Task 2: Build the Docker image

**Files:**
- Create: `Dockerfile`

**Interfaces:**
- Produces: a locally tagged Docker image `web-search-claude:latest` that Task 3's `server.py` and Task 4's `stack.yaml` entry both depend on by name.

- [ ] **Step 1: Write `Dockerfile`**

```dockerfile
FROM node:20-slim
RUN npm install -g @anthropic-ai/claude-code
ENTRYPOINT ["claude"]
```

- [ ] **Step 2: Build and tag the image**

Run: `cd ~/git/second-brain/web-search-mcp && docker build -t web-search-claude:latest .`
Expected: build completes with no errors.

- [ ] **Step 3: Verify the image exists**

Run: `docker images web-search-claude`
Expected: a row showing `web-search-claude` with tag `latest`.

- [ ] **Step 4: Verify the image can reach the Pro-account login and perform a real search**

Run:
```bash
docker run --rm -v claude-pro-home:/root web-search-claude:latest -p "What is the capital of Belgium? Use web search to confirm." --output-format json --allowedTools WebSearch
```
Expected: JSON output on stdout with `"is_error":false`, a `"result"` field mentioning Brussels with a `Sources:` section, and `"webSearchRequests":1` somewhere under `modelUsage`. (This exact command was already verified manually before this plan was written — this step re-confirms it works from the newly built image, not just `node:20-slim` with an inline `npm install`.)

- [ ] **Step 5: Commit**

```bash
cd ~/git/second-brain/web-search-mcp
git add Dockerfile
git commit -m "Add Dockerfile for isolated Claude Code CLI image"
```

---

### Task 3: Rewrite `server.py` to use the Docker-based CLI

**Files:**
- Modify: `pyproject.toml` (drop the `anthropic` dependency)
- Modify: `server.py` (full rewrite — no more Anthropic SDK usage)

**Interfaces:**
- Consumes: the `web-search-claude:latest` image and `claude-pro-home` volume from Task 2.
- Produces: `web_search(query: str) -> str` MCP tool (unchanged signature from the prior iteration), backed by `_web_search_impl(query: str) -> str` (plain function, no decorator, for direct import in manual verification), exposed on a `FastMCP` instance named `mcp`.

- [ ] **Step 1: Update `pyproject.toml`**

Replace the `dependencies` list so it reads:

```toml
dependencies = [
    "fastmcp>=2.0",
]
```

(Remove the `anthropic>=0.40` line — nothing in this project calls the Anthropic API directly anymore. Leave every other line in the file unchanged.)

- [ ] **Step 2: Run `uv sync` to apply the dependency change**

Run: `cd ~/git/second-brain/web-search-mcp && uv sync`
Expected: no errors; `anthropic` is removed from the environment (or was never re-added — either way, no import of it should remain anywhere in the codebase after Step 3).

- [ ] **Step 3: Rewrite `server.py`**

```python
import json
import subprocess

from fastmcp import FastMCP

mcp = FastMCP("web-search")

DOCKER_IMAGE = "web-search-claude:latest"
DOCKER_VOLUME = "claude-pro-home"


def _web_search_impl(query: str) -> str:
    try:
        proc = subprocess.run(
            [
                "docker", "run", "--rm",
                "-v", f"{DOCKER_VOLUME}:/root",
                DOCKER_IMAGE,
                "-p", query,
                "--output-format", "json",
                "--allowedTools", "WebSearch",
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        return "web search failed: docker run timed out after 120s"

    if proc.returncode != 0:
        return f"web search failed: docker run exited {proc.returncode}: {proc.stderr.strip()}"

    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return f"web search failed: could not parse CLI output: {proc.stdout[:500]!r}"

    if payload.get("is_error"):
        return f"web search failed: {payload.get('result', 'unknown error from Claude Code CLI')}"

    return payload.get("result", "web search failed: no result field in CLI output")


@mcp.tool()
def web_search(query: str) -> str:
    """Search the web and return a synthesized, cited answer."""
    return _web_search_impl(query)


if __name__ == "__main__":
    mcp.run()
```

- [ ] **Step 4: Verify the happy path**

Run:
```bash
cd ~/git/second-brain/web-search-mcp
uv run python -c "from server import _web_search_impl; print(_web_search_impl('What is the capital of Belgium?'))"
```
Expected: printed text mentions Brussels, followed by a `Sources:` section with at least one real URL.

- [ ] **Step 5: Verify the error path with a nonexistent Docker image**

Temporarily verify error handling without touching the real image — run the same failure Docker itself would report for a missing image, by pointing at a name that doesn't exist:
```bash
cd ~/git/second-brain/web-search-mcp
uv run python -c "
import server
server.DOCKER_IMAGE = 'this-image-does-not-exist:latest'
print(server._web_search_impl('test query'))
"
```
Expected: prints a string starting with `web search failed:` — no traceback, no unhandled exception.

- [ ] **Step 6: Commit**

```bash
cd ~/git/second-brain/web-search-mcp
git add pyproject.toml server.py
git commit -m "Rewrite web_search to use Docker-isolated Claude Code CLI"
```

---

### Task 4: Wire into gridctl

**Files:**
- Modify: `/Users/bart.dorlandt/git/second-brain/stack.yaml`

**Interfaces:**
- Consumes: Task 3's `server.py` as the process gridctl launches.

- [ ] **Step 1: Add the new server entry to `stack.yaml`**

Append to the `mcp-servers:` list in `/Users/bart.dorlandt/git/second-brain/stack.yaml`:

```yaml
  - name: web-search
    command: [uv, run, --directory, /Users/bart.dorlandt/git/second-brain/web-search-mcp, python, server.py]
    transport: stdio
```

(No `env:` block — this server needs no credentials of its own; the Docker volume it shells out to already holds the login.)

- [ ] **Step 2: Reload the stack**

Run: `gridctl reload`
Expected: no validation errors; output confirms the `web-search` server was added/started.

- [ ] **Step 3: Confirm health**

Run: `gridctl status`
Expected: a `web-search` row present with a healthy/running status, matching the other entries (gitlab, confluence, jira, github, fathom).

No commit step — `stack.yaml` is not inside a git repository (see Global Constraints).

---

### Task 5: End-to-end validation through gridctl

**Files:** none (verification only).

**Interfaces:**
- Consumes: the live `web-search__web_search` MCP tool now exposed by gridctl per Task 4.

- [ ] **Step 1: Call the tool from a connected MCP client**

From any gridctl-connected session (e.g. this Claude Code session), invoke `web-search__web_search` with a real query, e.g. `"What is the capital of Belgium?"`.
Expected: a real, cited answer — same shape as Task 3 Step 4 — now arriving through the full gridctl path instead of a direct script call.

- [ ] **Step 2: Confirm it's independent of Synapse**

Note (no action needed beyond observing): this call succeeds even though the original built-in `WebSearch` tool call earlier in this session failed on Synapse's model group — confirming the wrapper genuinely routes through Bart's Pro account, not Synapse.
