import os
import re
import logging
import threading
from tavily import TavilyClient
from dotenv import load_dotenv

load_dotenv()

_tavily_logger = logging.getLogger("jarvis.tavily_search")
if not _tavily_logger.handlers:
    try:
        os.makedirs("Data", exist_ok=True)
        _fh = logging.FileHandler("Data/tavily_search.log", encoding="utf-8")
        _fh.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))
        _tavily_logger.addHandler(_fh)
        _tavily_logger.setLevel(logging.INFO)
        _tavily_logger.propagate = False
    except Exception:
        pass

_MISSING_KEY_MSG = "Observation: Error -> TAVILY_API_KEY missing in .env. ACTION_REQUIRED: User must add TAVILY_API_KEY to .env file. Get a free key from https://tavily.com. Do NOT retry this tool."

_client_lock = threading.Lock()
_cached_api_key = ""
_cached_client = None


def _get_tavily_client():
    global _cached_api_key, _cached_client
    api_key = (os.getenv("TAVILY_API_KEY") or "").strip()
    if not api_key:
        return None
    with _client_lock:
        if _cached_client is None or _cached_api_key != api_key:
            _cached_client = TavilyClient(api_key=api_key)
            _cached_api_key = api_key
        return _cached_client


def _trim_snippet(text: str, max_chars: int = 360) -> str:
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    cut = cleaned[:max_chars].rsplit(" ", 1)[0].strip()
    return (cut or cleaned[:max_chars]).rstrip(".,;:") + "..."


def search_web(query, max_results=5):
    try:
        if not query:
            return "Observation: Error -> Empty search query."

        client = _get_tavily_client()
        if not client:
            _tavily_logger.error("TAVILY_API_KEY not set in .env")
            return _MISSING_KEY_MSG

        response = client.search(
            query=query,
            search_depth="advanced",
            max_results=max_results,
            include_answer=False,
            include_raw_content=True
        )

        results = response.get("results", [])
        if not results:
            return f'<web_search_results query="{query}"><message>No web results found.</message></web_search_results>'

        xml_output = f'<web_search_results query="{query}">\n'
        xml_output += '  <detailed_sources>\n'

        for i, r in enumerate(results, 1):
            title = r.get('title', 'N/A')
            url = r.get('url', 'N/A')
            raw_content = r.get('raw_content', '')
            snippet = r.get('content', '')
            content_to_use = raw_content if raw_content else snippet
            clean_content = content_to_use.strip()[:20000]

            xml_output += f'    <source id="{i}">\n'
            xml_output += f'      <title>{title}</title>\n'
            xml_output += f'      <url>{url}</url>\n'
            xml_output += f'      <content>\n{clean_content}\n      </content>\n'
            xml_output += f'    </source>\n'

        xml_output += '  </detailed_sources>\n'
        xml_output += '</web_search_results>'

        return xml_output

    except Exception as e:
        _tavily_logger.error(f"Error in Tavily search_web: {e}")
        return f"Observation: Error -> Web search failed: {str(e)}. Do NOT retry."


def quick_snippet_search(query: str, max_results: int = 2) -> str:
    try:
        clean_query = str(query or "").strip()
        if not clean_query:
            return "Observation: Error -> No query provided."

        client = _get_tavily_client()
        if not client:
            _tavily_logger.error("TAVILY_API_KEY not set in .env")
            return _MISSING_KEY_MSG

        response = client.search(
            query=clean_query,
            search_depth="basic",
            max_results=max_results,
            include_answer=False,
            include_raw_content=False
        )

        results = response.get("results", [])
        if not results:
            return "Observation: Info -> No real-time facts found for this query."

        output_lines = []
        for i, r in enumerate(results[:max_results], 1):
            title = _trim_snippet(r.get("title", "Source"), max_chars=90)
            snippet = _trim_snippet(r.get("content", ""), max_chars=360)
            if snippet:
                output_lines.append(f"[{i}] {title}: {snippet}")

        if not output_lines:
            return "Observation: Info -> No real-time facts found for this query."

        return "\n".join(output_lines)[:1000]

    except Exception as e:
        _tavily_logger.error(f"Quick search error: {e}")
        return f"Observation: Error -> Real-time search failed: {str(e)}. Do NOT retry."