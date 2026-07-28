# Web Search MCP Wrapper — Design

## Problem

The main AI connection for this environment (Synapse) proxies to a model group that doesn't expose Anthropic's built-in `web_search` server tool (`tool type 'web_search_20250305' is not supported for this model`). Bart has a claude.ai Pro subscription (separate account) where the built-in `WebSearch` tool works natively through the Claude Code CLI. gridctl aggregates MCP tool servers but has no concept of "model backend" — it can't reroute a built-in server-tool call to a different account mid-session. The fix is to stop treating web search as a built-in tool and instead expose it as an ordinary MCP tool, backed by a tiny wrapper that shells out to the Claude Code CLI itself, logged into the Pro account, running in an isolated Docker container.

### Path not taken: a raw Anthropic API key

The original design (see git history of this file) called the Anthropic Messages API directly with a personal API key. That key turned out to be a `platform.claude.com` subscription-billed key, not a usable Anthropic Console key, and its errors carried the same "Model Group" / "Available Model Group Fallbacks" signature as Synapse's own gateway — meaning it was *also* proxied and gated, defeating the point. The actual goal — Bart's claude.ai **Pro** subscription — has no supported direct API access at all; the only officially supported way to spend a Pro subscription's included usage programmatically is the Claude Code CLI's own subscription login (`claude /login`).

### Why Docker

`claude /login` writes its OAuth session into `~/.claude/` and the OS keychain. On this machine, `~/.claude/settings.json` already carries Synapse's `ANTHROPIC_BASE_URL`/`ANTHROPIC_AUTH_TOKEN` override, applied by Claude Code itself regardless of shell-level env unsetting — so a plain second login on the host doesn't cleanly separate from Synapse. A Docker container gives a completely fresh `$HOME`, so `claude /login` inside it never sees Synapse's settings at all. Verified end-to-end on 2026-07-28: a `claude -p` call inside a container using a persisted Docker volume for `$HOME`, with `--allowedTools WebSearch` (needed because headless/non-TTY runs otherwise deny tool permissions), returned a real, cited answer and reported `webSearchRequests: 1` under `claude-haiku-4-5-20251001` — confirming genuine Anthropic model access, independent of Synapse.

## Architecture

```
Claude Code (via Synapse) ──tool call──▶ gridctl gateway ──stdio──▶ web-search-mcp/server.py (host process)
                                                                          │
                                                                          ▼
                                                  docker run --rm -v claude-pro-home:/root <image>
                                                    claude -p "<query>" --output-format json --allowedTools WebSearch
                                                                          │
                                                                          ▼
                                                          Claude Code CLI, logged into Bart's Pro account
                                                          (real web_search tool, real Anthropic models)
```

`web-search-mcp/` stays a standalone project (own git repo, sibling to `gridctl/` and `stack.yaml`, outside the vault). `server.py` is unchanged in kind from the original design — a single-tool FastMCP stdio server run as a gridctl local-process server — but its tool implementation now shells out to `docker run` instead of calling the Anthropic SDK.

## Components

- **`pyproject.toml`** — dependencies: `fastmcp` only. (`anthropic` is no longer a dependency — nothing in this project calls the Anthropic API directly anymore.)
- **`Dockerfile`** — `FROM node:20-slim`, `RUN npm install -g @anthropic-ai/claude-code`, `ENTRYPOINT ["claude"]`. Built once and tagged locally (e.g. `web-search-claude:latest`) so queries don't pay an `npm install` on every call.
- **`claude-pro-home`** — a persistent Docker volume (already created and logged in) holding the Pro-account OAuth session under `/root`. Never referenced from git, never touches gridctl's variable store — it's pure Docker state, managed with `docker volume` commands only.
- **`server.py`** — one `@mcp.tool()` function `web_search(query: str) -> str`:
  1. Runs `docker run --rm -v claude-pro-home:/root web-search-claude:latest -p "<query>" --output-format json --allowedTools WebSearch` as a subprocess.
  2. Parses the JSON stdout, reads the `result` field (Claude Code's CLI output already includes a `Sources:` section when it searched — no manual citation formatting needed).
  3. Returns `result` as the tool's return value.
- **gridctl wiring** — unchanged in kind: a local-process entry in `~/git/second-brain/stack.yaml` running `uv run --directory ~/git/second-brain/web-search-mcp python server.py` over stdio. No gridctl-level change needed for Docker — that's entirely inside `server.py`'s own subprocess call, invisible to gridctl.

## Credentials

There is no API key anywhere in this design. The Pro-account login lives only in the `claude-pro-home` Docker volume (OAuth session data), created once via an interactive `claude /login` run by Bart inside a throwaway container. Nothing related to this credential is ever written to `stack.yaml`, gridctl's variable store, or any file in either git repo.

## Data flow

1. Any connected client calls the `web-search__web_search` tool with a query string.
2. gridctl dispatches over stdio to the running `server.py` process on the host.
3. `server.py` runs `docker run` as a subprocess, which starts a fresh, disposable container mounting the `claude-pro-home` volume.
4. Inside the container, the Claude Code CLI authenticates via the volume's OAuth session, performs a real web search, and prints a JSON result to stdout.
5. `server.py` parses that JSON, extracts the answer text (with Sources), and returns it as the MCP tool result. The container is removed (`--rm`) immediately after.

## Error handling

- Non-zero exit code from `docker run` (Docker not running, image missing, container crashed) → caught, returned as an error string naming the failure — never raised.
- Malformed/non-JSON stdout → caught (JSON decode error), returned as an error string with a truncated excerpt of the raw output for debuggability.
- A JSON result with `"is_error": true` → returned as an error string surfacing whatever Claude Code itself reported.
- No retries — a single failed attempt surfaces immediately.

## Testing

Still no automated test suite — the wrapper's only real logic is "run this subprocess, parse this JSON," and its correctness is entirely determined by the live Docker + Claude Code CLI behavior already verified manually. Validation is functional:

1. `docker build` the image once, confirm it exists via `docker images`.
2. Run the `docker run ... claude -p ...` command directly (as already verified) to confirm the happy path.
3. `gridctl reload` / `gridctl status` after wiring into `stack.yaml`.
4. Call `web-search__web_search` for a real query from a live Claude Code session.

## Operational assumptions

- **Calls are serial, not concurrent.** Every `web_search` call runs `docker run -v claude-pro-home:/root ...`, mounting the same credential volume read-write. Two calls running at once would both mount it simultaneously, risking lock contention or corruption of the OAuth session the whole tool depends on. This design assumes gridctl dispatches calls to this local-process MCP server one at a time, which matches its actual behavior — but nothing in `server.py` itself enforces that; it's a property of the caller, not the wrapper.
- **Usage bills against Bart's personal Pro quota.** Every query spends included usage from Bart's personal claude.ai Pro subscription — it isn't unmetered and isn't billed to any company account. There's no rate limiter in this project (see Out of scope), so heavy or looping use could drain his personal quota.

## Out of scope

- No support for multiple search-provider backends — this wrapper is specifically about routing through Bart's Pro subscription via Claude Code CLI.
- No caching, rate limiting, or usage tracking beyond what gridctl's own `limits:` block could add later if desired.
- No configurable model or result count — whatever Claude Code's own CLI defaults to for the logged-in Pro account.
- No handling for the Pro-account login expiring/needing re-auth — if `claude /login` inside the container ever needs to be redone, that's a manual step, same as the first time.
