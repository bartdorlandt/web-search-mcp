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
