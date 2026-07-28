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
