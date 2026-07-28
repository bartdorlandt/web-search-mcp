# Web Search MCP Wrapper Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Expose Anthropic's `web_search` tool as an ordinary MCP tool, backed by Bart's personal API key, so it works through gridctl regardless of what the Synapse connection supports.

**Architecture:** A single-file FastMCP stdio server (`server.py`) makes its own Messages API call per query using the personal key, formats the result, and returns it as plain text. gridctl runs it as a local-process server and wires it into `stack.yaml` alongside the other MCP entries.

**Tech Stack:** Python 3.11+, `uv`, `fastmcp`, `anthropic` SDK, gridctl 0.1.0-beta.15+.

## Global Constraints

- Single MCP tool: `web_search(query: str) -> str`. No multi-provider support, no caching/rate limiting, no configurable result count or domain filtering (all explicitly out of scope per spec).
- Model: `claude-haiku-4-5-20251001` by default, overridable via the `WEB_SEARCH_MODEL` env var — no hardcoded model string outside that one default.
- Credentials: the personal Anthropic key is read from the `ANTHROPIC_API_KEY` env var at runtime, sourced via gridctl's `${var:ANTHROPIC_API_KEY_PERSONAL}` in `stack.yaml`. The raw key must never appear in any file in this plan.
- No automated test suite. Every verification step in this plan is a real, runnable command against the actual dependency (Anthropic API or gridctl) — not a mocked unit test.
- Project lives at `~/git/second-brain/web-search-mcp/`, its own git repo (already initialized, with the design spec as its first commit). Do not touch the vault repo (`~/git/second-brain/second-brain/`) for any file in this plan.
- `~/git/second-brain/stack.yaml` is **not** inside any git repository — changes to it are not committed by this plan.

---

### Task 1: Project scaffold

**Files:**
- Create: `pyproject.toml`
- Create: `.gitignore`

**Interfaces:**
- Produces: an installable `uv` project with `fastmcp` and `anthropic` available to later tasks.

- [ ] **Step 1: Write `pyproject.toml`**

```toml
[project]
name = "web-search-mcp"
version = "0.1.0"
description = "MCP wrapper exposing Anthropic's web_search tool via a personal API key"
requires-python = ">=3.11"
dependencies = [
    "fastmcp>=2.0",
    "anthropic>=0.40",
]
```

- [ ] **Step 2: Write `.gitignore`**

```
.venv/
__pycache__/
*.pyc
uv.lock
.superpowers/
```

- [ ] **Step 3: Install dependencies**

Run: `cd ~/git/second-brain/web-search-mcp && uv sync`
Expected: creates `.venv/`, resolves and installs `fastmcp` and `anthropic` with no errors.

- [ ] **Step 4: Verify imports resolve**

Run: `cd ~/git/second-brain/web-search-mcp && uv run python -c "import fastmcp, anthropic; print('deps ok')"`
Expected output: `deps ok`

- [ ] **Step 5: Commit**

```bash
cd ~/git/second-brain/web-search-mcp
git add pyproject.toml .gitignore
git commit -m "Scaffold web-search-mcp project"
```

---

### Task 2: Implement the `web_search` tool

**Files:**
- Create: `server.py`

**Interfaces:**
- Consumes: `fastmcp.FastMCP`, `anthropic.Anthropic`, `anthropic.AnthropicError` from Task 1's dependencies.
- Produces: module-level `MODEL: str`, `_format_response(response) -> str`, `_web_search_impl(query: str) -> str` (plain function, no decorator — this is what Task 2's verification steps and any future caller import directly), and the MCP tool `web_search(query: str) -> str` (a thin `@mcp.tool()` wrapper around `_web_search_impl`) exposed on a `FastMCP` instance named `mcp`. Task 3 runs this file directly (`python server.py`) as the gridctl-managed process.

- [ ] **Step 1: Write `server.py`**

```python
import os

import anthropic
from fastmcp import FastMCP

mcp = FastMCP("web-search")

MODEL = os.environ.get("WEB_SEARCH_MODEL", "claude-haiku-4-5-20251001")


def _format_response(response) -> str:
    text_parts = []
    sources = []
    for block in response.content:
        if block.type != "text":
            continue
        text_parts.append(block.text)
        for citation in getattr(block, "citations", None) or []:
            url = getattr(citation, "url", None)
            title = getattr(citation, "title", None)
            if url:
                sources.append(f"- [{title or url}]({url})")

    answer = "\n".join(text_parts).strip()
    if not sources:
        return answer

    unique_sources = list(dict.fromkeys(sources))
    return f"{answer}\n\nSources:\n" + "\n".join(unique_sources)


def _web_search_impl(query: str) -> str:
    try:
        client = anthropic.Anthropic()
        response = client.messages.create(
            model=MODEL,
            max_tokens=1024,
            tools=[{"type": "web_search_20250305", "name": "web_search"}],
            messages=[{"role": "user", "content": query}],
        )
    except anthropic.AnthropicError as exc:
        return f"web search failed ({type(exc).__name__}): {exc}"

    return _format_response(response)


@mcp.tool()
def web_search(query: str) -> str:
    """Search the web and return a synthesized, cited answer."""
    return _web_search_impl(query)


if __name__ == "__main__":
    mcp.run()
```

- [ ] **Step 2: Verify the happy path with the real personal key**

Run:
```bash
cd ~/git/second-brain/web-search-mcp
export ANTHROPIC_API_KEY=$(gridctl var get ANTHROPIC_API_KEY_PERSONAL --plain)
uv run python -c "from server import _web_search_impl; print(_web_search_impl('What is the capital of Belgium?'))"
unset ANTHROPIC_API_KEY
```
Expected: printed text mentions Brussels, followed by a `Sources:` section with at least one `- [title](url)` line.

- [ ] **Step 3: Verify the error path with a deliberately invalid key**

Run:
```bash
cd ~/git/second-brain/web-search-mcp
ANTHROPIC_API_KEY=sk-invalid-test-key uv run python -c "from server import _web_search_impl; print(_web_search_impl('test query'))"
```
Expected: prints a string starting with `web search failed (` — no traceback, no unhandled exception.

- [ ] **Step 4: Commit**

```bash
cd ~/git/second-brain/web-search-mcp
git add server.py
git commit -m "Implement web_search MCP tool"
```

---

### Task 3: Wire into gridctl

**Files:**
- Modify: `/Users/bart.dorlandt/git/second-brain/stack.yaml`

**Interfaces:**
- Consumes: Task 2's `server.py` as the process gridctl launches; the existing `ANTHROPIC_API_KEY_PERSONAL` secret already present in gridctl's variable store (confirmed via `gridctl var list`).

- [ ] **Step 1: Add the new server entry to `stack.yaml`**

Append to the `mcp-servers:` list in `/Users/bart.dorlandt/git/second-brain/stack.yaml`:

```yaml
  - name: web-search
    command: [uv, run, --directory, /Users/bart.dorlandt/git/second-brain/web-search-mcp, python, server.py]
    transport: stdio
    env:
      ANTHROPIC_API_KEY: "${var:ANTHROPIC_API_KEY_PERSONAL}"
      WEB_SEARCH_MODEL: "claude-haiku-4-5-20251001"
```

- [ ] **Step 2: Reload the stack**

Run: `gridctl reload`
Expected: no validation errors; output confirms the `web-search` server was added/started.

- [ ] **Step 3: Confirm health**

Run: `gridctl status`
Expected: a `web-search` row present with a healthy/running status, matching the other entries (gitlab, confluence, jira, github, fathom).

No commit step — `stack.yaml` is not inside a git repository (see Global Constraints).

---

### Task 4: End-to-end validation through gridctl

**Files:** none (verification only).

**Interfaces:**
- Consumes: the live `web-search__web_search` MCP tool now exposed by gridctl per Task 3.

- [ ] **Step 1: Call the tool from a connected MCP client**

From any gridctl-connected session (e.g. this Claude Code session, or `gridctl` CLI's own test-call facility if available), invoke `web-search__web_search` with a real query, e.g. `"What is the capital of Belgium?"`.
Expected: same shape of result as Task 2 Step 2 — synthesized text plus a `Sources:` list — now arriving through the full gridctl path instead of a direct script call.

- [ ] **Step 2: Confirm it's independent of Synapse**

Note (no action needed beyond observing): this call succeeds even though the original built-in `WebSearch` tool call earlier in this session failed on Synapse's model group — confirming the wrapper is not affected by whatever limitation Synapse has.
