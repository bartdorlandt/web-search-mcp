# Web Search MCP Wrapper — Design

## Problem

The main AI connection for this environment (Synapse) proxies to a model group that doesn't expose Anthropic's built-in `web_search` server tool (`tool type 'web_search_20250305' is not supported for this model`). Bart has a personal Anthropic Console API key (separate account) that does support it. gridctl aggregates MCP tool servers but has no concept of "model backend" — it can't reroute a built-in server-tool call to a different account mid-session. The fix is to stop treating web search as a built-in tool and instead expose it as an ordinary MCP tool, backed by a tiny wrapper that makes its own Messages API call with the personal key.

## Architecture

A new standalone project, `~/git/second-brain/web-search-mcp/` (own git repo, sibling to `gridctl/` and `stack.yaml` — kept out of the second-brain vault repo, whose CLAUDE.md scopes it to personal notes/tasks/projects data). It's a single-tool FastMCP (Python/uv) stdio server. gridctl runs it as a local-process server, exposing `web-search__web_search` to any connected client (this session included) regardless of what the primary chat connection supports.

```
Claude Code (via Synapse) ──tool call──▶ gridctl gateway ──stdio──▶ web-search-mcp/server.py
                                                                          │
                                                                          ▼
                                                          Anthropic Messages API
                                                          (personal API key, web_search tool)
```

## Components

- **`pyproject.toml`** — dependencies: `fastmcp`, `anthropic`.
- **`server.py`** — one `@mcp.tool` function `web_search(query: str) -> str`:
  1. Reads `ANTHROPIC_API_KEY` and `WEB_SEARCH_MODEL` (default `claude-haiku-4-5-20251001`) from the environment.
  2. Makes a single Messages API call: one user turn containing `query`, `tools=[{"type": "web_search_20250305", "name": "web_search"}]`.
  3. Concatenates the response's text blocks into the answer body.
  4. Collects citation URLs from any `web_search_tool_result`/citation blocks and appends them as a `Sources:` list.
  5. Returns the combined string as the tool result.
- **gridctl wiring** — new entry in `~/git/second-brain/stack.yaml`:
  ```yaml
  - name: web-search
    command: [uv, run, --directory, /Users/bart.dorlandt/git/second-brain/web-search-mcp, python, server.py]
    transport: stdio
    env:
      ANTHROPIC_API_KEY: "${var:ANTHROPIC_API_KEY_PERSONAL}"
      WEB_SEARCH_MODEL: "claude-haiku-4-5-20251001"
  ```

## Credentials

The personal Anthropic API key lives in gridctl's encrypted variable store under `ANTHROPIC_API_KEY_PERSONAL` (already set by Bart, confirmed via `gridctl var list` as `secret` visibility). It is referenced in `stack.yaml` only as `${var:ANTHROPIC_API_KEY_PERSONAL}` — the raw key is never written to any YAML or source file. The wrapper process receives it as a plain `ANTHROPIC_API_KEY` env var at runtime, matching how the `anthropic` SDK expects it.

## Data flow

1. Any connected client calls the `web-search__web_search` tool with a query string.
2. gridctl dispatches over stdio to the running `server.py` process.
3. `server.py` calls the Anthropic Messages API directly with the personal key — this network call is entirely independent of Synapse; it neither knows nor cares what backs the calling session.
4. The synthesized, cited text comes back through gridctl to the caller as the tool result.

## Error handling

- Missing or invalid `ANTHROPIC_API_KEY` → the `anthropic` SDK's `AuthenticationError` is caught and the tool returns an error string (`"web search unavailable: invalid or missing API key"`) rather than raising, so the calling agent gets an actionable in-band message instead of a crashed tool call.
- Rate limit / timeout / other API errors → caught the same way, returned as a readable error string naming the failure.
- No retries — a single failed attempt surfaces immediately; the calling agent decides whether to retry.

## Testing

No automated test suite — this is a ~40-line pass-through wrapper with a single external dependency (the Messages API), and its correctness is entirely determined by that live call. Validation is functional, not unit-tested:

1. `gridctl reload` after the `stack.yaml` change.
2. `gridctl status` confirms `web-search` is healthy.
3. Call `web-search__web_search` for a real query from a live Claude Code session and confirm the answer text and Sources list look right.

## Out of scope

- No support for multiple search-provider backends (e.g. Brave/Tavily) — this wrapper is Anthropic-only by design, since its purpose is specifically to route through the personal account.
- No caching, rate limiting, or usage tracking beyond what gridctl's own `limits:` block could add later if desired.
- No configurable number of search results / domains filtering — a single fixed `web_search` tool call per query, using Anthropic's defaults. Can be added later if needed.
