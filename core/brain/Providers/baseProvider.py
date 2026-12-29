from abc import ABC, abstractmethod
import json
import re
import time
from typing import Any, Dict, Generator, List, Optional, Set, Tuple
import requests

from core.logger.logger import logger


class BaseLLMProvider(ABC):

    @abstractmethod
    def generate(
        self,
        messages: List[Dict[str, str]],
        tools: Optional[List[Any]] = None,
        tool_choice: str = "auto",
        temperature: float = 0.7,
        max_tokens: int = 8192,
        stream: bool = False,
        **kwargs,
    ) -> Dict[str, Any]:
        pass

    @abstractmethod
    def generate_stream(
        self,
        messages: List[Dict[str, str]],
        tools: Optional[List[Any]] = None,
        tool_choice: str = "auto",
        temperature: float = 0.7,
        max_tokens: int = 8192,
        **kwargs,
    ) -> Generator[Dict[str, Any], None, None]:
        pass

    def supports_vision(self) -> bool:
        return True

    def mark_non_vision(self, ttl_seconds: Optional[float] = None) -> None:
        pass

    @classmethod
    def is_vision_unsupported_error(cls, error_msg: str) -> bool:
        return False


class _ReasoningTagSplitter:
    _OPEN_TO_CLOSE = (
        ("<think>", "</think>"),
        ("<thinking>", "</thinking>"),
        ("<thought>", "</thought>"),
        ("<reasoning>", "</reasoning>"),
        ("<|channel>thought", "<channel|>"),
        ("<|thought|>", "<|/thought|>"),
    )
    _CLOSE_LOOKUP = {open_tag: close_tag for open_tag, close_tag in _OPEN_TO_CLOSE}
    _OPEN_TAGS = tuple(open_tag for open_tag, _ in _OPEN_TO_CLOSE)
    _CLOSE_TAGS = tuple(close_tag for _, close_tag in _OPEN_TO_CLOSE)
    _ALL_TAGS = _OPEN_TAGS + _CLOSE_TAGS
    _OPEN_OR_STRAY_CLOSE_RE = re.compile(
        r"<\|channel>thought|<channel\|>|<\|thought\|>|<\|/thought\|>"
        r"|<thinking>|</thinking>|<think>|</think>|<thought>|</thought>"
        r"|<reasoning>|</reasoning>",
        re.IGNORECASE,
    )
    _CLOSE_RES = {
        close_tag: re.compile(re.escape(close_tag), re.IGNORECASE)
        for _, close_tag in _OPEN_TO_CLOSE
    }

    def __init__(self):
        self._buf = ""
        self._close_tag: Optional[str] = None

    @staticmethod
    def _partial_prefix_len(buf: str, candidates: Tuple[str, ...]) -> int:
        if not buf:
            return 0
        max_len = max(len(c) for c in candidates)
        start = max(0, len(buf) - max_len + 1)
        pos = buf.find("<", start)
        while pos != -1:
            tail = buf[pos:].lower()
            for cand in candidates:
                if cand.startswith(tail):
                    return len(buf) - pos
            pos = buf.find("<", pos + 1)
        return 0

    def feed(self, text: str) -> Tuple[str, str]:
        if not text:
            return "", ""
        self._buf += text
        reasoning_parts: List[str] = []
        content_parts: List[str] = []

        while self._buf:
            if self._close_tag is None:
                m = self._OPEN_OR_STRAY_CLOSE_RE.search(self._buf)
                if m:
                    if m.start() > 0:
                        content_parts.append(self._buf[: m.start()])
                    matched = m.group(0).lower()
                    if matched in self._CLOSE_LOOKUP:
                        self._close_tag = self._CLOSE_LOOKUP[matched]
                    self._buf = self._buf[m.end() :]
                    continue
                keep = self._partial_prefix_len(self._buf, self._ALL_TAGS)
                emit_len = len(self._buf) - keep
                if emit_len > 0:
                    content_parts.append(self._buf[:emit_len])
                    self._buf = self._buf[emit_len:]
                break
            else:
                m = self._CLOSE_RES[self._close_tag].search(self._buf)
                if m:
                    if m.start() > 0:
                        reasoning_parts.append(self._buf[: m.start()])
                    self._close_tag = None
                    self._buf = self._buf[m.end() :]
                    continue
                keep = self._partial_prefix_len(self._buf, (self._close_tag,))
                emit_len = len(self._buf) - keep
                if emit_len > 0:
                    reasoning_parts.append(self._buf[:emit_len])
                    self._buf = self._buf[emit_len:]
                break

        return "".join(reasoning_parts), "".join(content_parts)

    def flush(self) -> Tuple[str, str]:
        if not self._buf:
            return "", ""
        rem = self._buf
        self._buf = ""
        if self._close_tag is not None:
            return rem, ""
        return "", rem


class OpenAICompatibleProvider(BaseLLMProvider):
    _plain_payload_cache: Set[Tuple[str, str]] = set()
    _non_vision_cache: Dict[Tuple[str, str], float] = {}
    _NON_VISION_TTL_SECONDS = 1800.0
    _VISION_EXPLICIT_MARKERS = (
        "image_url",
        "image input",
        "images are not supported",
        "does not support image",
        "does not support vision",
        "not support vision",
        "not a vision model",
        "vision is not supported",
        "multimodal",
        "cannot read image",
        "unsupported image",
        "no endpoints found that support image",
    )
    _VISION_FORMAT_MARKERS = (
        "invalid content type",
        "expected a string",
        "must be a string",
        "content must be string",
        "unsupported content type",
    )
    _REASONING_KEYS = (
        "reasoning_content",
        "reasoning",
        "thinking",
        "thought",
        "reasoning_text",
    )
    _TEMPLATE_THINKING_HINTS = (
        "gemma",
        "deepseek",
        "qwen",
        "glm",
        "minicpm",
        "kimi",
        "step",
        "qwq",
    )

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        thinking_enabled: bool = True,
        provider_label: str = "openai_compat",
    ):
        self.api_key = api_key
        self.base_url = (base_url or "https://api.openai.com/v1").rstrip("/")
        self.model = model or "gpt-4o-mini"
        self.thinking_enabled = bool(thinking_enabled)
        self.provider_label = provider_label
        self._session = requests.Session()
        self._converted_tools_cache: Optional[List[Dict[str, Any]]] = None
        self._converted_tools_sig: Optional[Tuple[str, ...]] = None

    def supports_vision(self) -> bool:
        key = (self.base_url, self.model)
        expires_at = self._non_vision_cache.get(key)
        if expires_at is None:
            return True
        if time.monotonic() >= expires_at:
            self._non_vision_cache.pop(key, None)
            return True
        return False

    def mark_non_vision(self, ttl_seconds: Optional[float] = None) -> None:
        key = (self.base_url, self.model)
        ttl = self._NON_VISION_TTL_SECONDS if ttl_seconds is None else float(ttl_seconds)
        now = time.monotonic()
        already_active = key in self._non_vision_cache and now < self._non_vision_cache[key]
        self._non_vision_cache[key] = now + max(60.0, ttl)
        if not already_active:
            logger.warning(
                f"{self.__class__.__name__} marked model '{self.model}' as text-only (non-vision) for {int(ttl // 60)}m."
            )

    @classmethod
    def is_vision_unsupported_error(cls, error_msg: str) -> bool:
        lower = str(error_msg or "").lower()
        if not lower:
            return False
        if any(marker in lower for marker in cls._VISION_EXPLICIT_MARKERS):
            return True
        has_status = any(
            code in lower
            for code in (
                "http 400",
                "http 422",
                " 400",
                " 422",
                "bad request",
                "unprocessable",
            )
        )
        if not has_status:
            return False
        if any(marker in lower for marker in cls._VISION_FORMAT_MARKERS) and (
            "content" in lower or "messages" in lower or "image" in lower
        ):
            return True
        if ("messages" in lower and "content" in lower) and (
            "string" in lower or "array" in lower or "list" in lower
        ):
            return True
        return False

    def _endpoint(self) -> str:
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        return f"{self.base_url}/chat/completions"

    def _build_thinking_extras(self) -> Dict[str, Any]:
        if not self.thinking_enabled:
            return {}
        if (self.base_url, self.model) in self._plain_payload_cache:
            return {}

        base_lower = self.base_url.lower()
        model_lower = self.model.lower()

        if "generativelanguage.googleapis.com" in base_lower:
            return {
                "extra_body": {
                    "google": {
                        "thinking_config": {
                            "include_thoughts": True,
                        }
                    }
                }
            }

        if "openrouter.ai" in base_lower:
            return {"reasoning": {"enabled": True}}

        if "api.openai.com" in base_lower or "api.groq.com" in base_lower:
            return {}

        if (
            any(hint in model_lower for hint in self._TEMPLATE_THINKING_HINTS)
            or "tokenlab" in base_lower
            or "amd" in base_lower
        ):
            return {"chat_template_kwargs": {"enable_thinking": True}}

        return {}

    def _convert_schema(self, schema: Any) -> Dict[str, Any]:
        if schema is None:
            return {"type": "string"}
        if isinstance(schema, dict):
            return schema

        prop_type = "string"
        if hasattr(schema, "type") and schema.type is not None:
            type_str = str(schema.type).upper()
            if "STRING" in type_str:
                prop_type = "string"
            elif "INTEGER" in type_str:
                prop_type = "integer"
            elif "NUMBER" in type_str:
                prop_type = "number"
            elif "BOOLEAN" in type_str:
                prop_type = "boolean"
            elif "ARRAY" in type_str:
                prop_type = "array"
            elif "OBJECT" in type_str:
                prop_type = "object"

        result: Dict[str, Any] = {"type": prop_type}

        if hasattr(schema, "description") and schema.description:
            result["description"] = schema.description

        if hasattr(schema, "enum") and schema.enum:
            result["enum"] = list(schema.enum)

        if prop_type == "array":
            if hasattr(schema, "items") and schema.items is not None:
                result["items"] = self._convert_schema(schema.items)
            else:
                result["items"] = {"type": "string"}
        elif prop_type == "object":
            props_out: Dict[str, Any] = {}
            if hasattr(schema, "properties") and schema.properties:
                for prop_name, prop_schema in schema.properties.items():
                    props_out[prop_name] = self._convert_schema(prop_schema)
            result["properties"] = props_out
            if hasattr(schema, "required") and schema.required:
                result["required"] = list(schema.required)

        return result

    def _convert_tools_to_openai(self, tools_list: List[Any]) -> List[Dict[str, Any]]:
        if not tools_list:
            return []

        builtin_funcs: List[Any] = []
        mcp_funcs: List[Any] = []
        for tool_wrapper in tools_list:
            if hasattr(tool_wrapper, "function_declarations") and tool_wrapper.function_declarations:
                for func in tool_wrapper.function_declarations:
                    fname = str(getattr(func, "name", "") or "")
                    if not fname:
                        continue
                    if fname.startswith("mcp__"):
                        mcp_funcs.append(func)
                    else:
                        builtin_funcs.append(func)

        builtin_funcs.sort(key=lambda f: str(getattr(f, "name", "")))
        mcp_funcs.sort(key=lambda f: str(getattr(f, "name", "")))
        ordered_funcs = builtin_funcs + mcp_funcs
        sig = tuple(str(getattr(f, "name", "")) for f in ordered_funcs)

        if self._converted_tools_cache is not None and self._converted_tools_sig == sig:
            return self._converted_tools_cache

        openai_tools: List[Dict[str, Any]] = []
        try:
            for func in ordered_funcs:
                params = getattr(func, "parameters", None)
                if params is not None:
                    openai_params = self._convert_schema(params)
                    openai_params.setdefault("type", "object")
                    openai_params.setdefault("properties", {})
                    openai_params.setdefault("required", [])
                else:
                    openai_params = {
                        "type": "object",
                        "properties": {},
                        "required": [],
                    }

                openai_tools.append(
                    {
                        "type": "function",
                        "function": {
                            "name": func.name,
                            "description": func.description or "",
                            "parameters": openai_params,
                        },
                    }
                )

            self._converted_tools_cache = openai_tools
            self._converted_tools_sig = sig
            return openai_tools
        except Exception as e:
            logger.error(f"❌ Error converting tools for {self.__class__.__name__}: {e}")
            return []

    def _safe_parse_arguments(self, raw_args: Any) -> Any:
        if isinstance(raw_args, dict):
            return raw_args
        if not isinstance(raw_args, str) or not raw_args.strip():
            return raw_args if isinstance(raw_args, str) else ""
        try:
            return json.loads(raw_args)
        except Exception as e:
            logger.warning(f"⚠️ Tool arguments JSON decode failed, attempting safe cleanup: {e}")
            try:
                cleaned = raw_args.replace("\n", "\\n").replace("\r", "")
                return json.loads(cleaned)
            except Exception:
                try:
                    repaired = raw_args.rstrip()
                    if not repaired.endswith('"'):
                        repaired += '"'
                    if not repaired.endswith("}"):
                        repaired += "}"
                    return json.loads(repaired)
                except Exception:
                    logger.error(
                        f"❌ Failed to parse tool arguments after all repairs. "
                        f"Returning RAW string (len={len(raw_args)}) so AgenticBrain can detect truncation."
                    )
                    return raw_args

    @staticmethod
    def _coerce_text(value: Any) -> str:
        if not value:
            return ""
        if isinstance(value, str):
            return value
        if isinstance(value, list):
            parts: List[str] = []
            for item in value:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict):
                    txt = (
                        item.get("text")
                        or item.get("thinking")
                        or item.get("reasoning")
                        or item.get("summary")
                        or item.get("content")
                    )
                    if isinstance(txt, str) and txt:
                        parts.append(txt)
            return "".join(parts)
        if isinstance(value, dict):
            txt = (
                value.get("text")
                or value.get("thinking")
                or value.get("reasoning")
                or value.get("summary")
                or value.get("content")
            )
            return txt if isinstance(txt, str) else ""
        return ""

    def _extract_delta_parts(self, obj: Dict[str, Any]) -> Tuple[str, str]:
        if not isinstance(obj, dict):
            return "", ""

        rc_text = ""
        for key in self._REASONING_KEYS:
            val = obj.get(key)
            if val:
                extracted = self._coerce_text(val)
                if extracted:
                    rc_text = extracted
                    break

        if not rc_text and obj.get("reasoning_details"):
            rc_text = self._coerce_text(obj.get("reasoning_details"))

        if not rc_text and isinstance(obj.get("extra_content"), dict):
            extra = obj["extra_content"]
            google_extra = extra.get("google") if isinstance(extra.get("google"), dict) else {}
            rc_text = self._coerce_text(
                google_extra.get("thought")
                or google_extra.get("thinking")
                or extra.get("thought")
                or extra.get("reasoning")
            )

        raw_content = obj.get("content")
        content_text = ""
        if isinstance(raw_content, str):
            content_text = raw_content
        elif isinstance(raw_content, list):
            rc_blocks: List[str] = []
            ct_blocks: List[str] = []
            for block in raw_content:
                if isinstance(block, str):
                    ct_blocks.append(block)
                elif isinstance(block, dict):
                    btype = str(block.get("type") or "").lower()
                    if btype in ("thinking", "reasoning", "thought", "reasoning_content"):
                        txt = self._coerce_text(block)
                        if txt:
                            rc_blocks.append(txt)
                    else:
                        txt = block.get("text") or block.get("content")
                        if isinstance(txt, str) and txt:
                            ct_blocks.append(txt)
            content_text = "".join(ct_blocks)
            if not rc_text and rc_blocks:
                rc_text = "".join(rc_blocks)

        return rc_text, content_text

    def _build_base_payload(
        self,
        messages: List[Dict[str, str]],
        openai_tools: List[Dict[str, Any]],
        tool_choice: str,
        temperature: float,
        max_tokens: int,
        stream: bool,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": stream,
        }
        if openai_tools:
            payload["tools"] = openai_tools
            payload["tool_choice"] = tool_choice
        return payload

    def _post_with_thinking_fallback(
        self,
        headers: Dict[str, str],
        base_payload: Dict[str, Any],
        stream: bool,
        req_timeout: Any = None,
    ) -> requests.Response:
        thinking_extras = self._build_thinking_extras()
        payload = dict(base_payload)
        if thinking_extras:
            payload.update(thinking_extras)

        effective_timeout = req_timeout if req_timeout is not None else ((15.0, 60.0) if stream else (15.0, 120.0))

        response = self._session.post(
            self._endpoint(),
            headers=headers,
            json=payload,
            stream=stream,
            timeout=effective_timeout,
        )

        if response.status_code in (400, 422) and thinking_extras:
            if self.is_vision_unsupported_error(response.text):
                return response
            response.close()
            retry_response = self._session.post(
                self._endpoint(),
                headers=headers,
                json=base_payload,
                stream=stream,
                timeout=effective_timeout,
            )
            if retry_response.status_code == 200:
                self._plain_payload_cache.add((self.base_url, self.model))
                logger.info(
                    f"ℹ️ {self.__class__.__name__} switched to plain payload mode for {self.model}"
                )
            return retry_response

        return response

    def _format_complete_tool_calls(self, raw_tool_calls: List[Any]) -> List[Dict[str, Any]]:
        formatted: List[Dict[str, Any]] = []
        for idx, tc in enumerate(raw_tool_calls or []):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function")
            if not isinstance(fn, dict):
                continue
            name = fn.get("name") or ""
            if not name:
                continue
            raw_args = fn.get("arguments", "")
            raw_str = (
                json.dumps(raw_args, ensure_ascii=False)
                if isinstance(raw_args, dict)
                else str(raw_args if raw_args is not None else "")
            )
            tc_id = str(tc.get("id") or f"call_{idx}_{int(time.time() * 1000) % 100000}")
            formatted.append(
                {
                    "id": tc_id,
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": self._safe_parse_arguments(raw_args),
                        "raw_arguments": raw_str,
                    },
                }
            )
        return formatted

    def generate(
        self,
        messages: List[Dict[str, str]],
        tools: Optional[List[Any]] = None,
        tool_choice: str = "auto",
        temperature: float = 0.7,
        max_tokens: int = 8192,
        stream: bool = False,
        **kwargs,
    ) -> Dict[str, Any]:
        response = None
        try:
            openai_tools = self._convert_tools_to_openai(tools) if tools else []
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
            base_payload = self._build_base_payload(
                messages=messages,
                openai_tools=openai_tools,
                tool_choice=tool_choice,
                temperature=temperature,
                max_tokens=max_tokens,
                stream=stream,
            )
            response = self._post_with_thinking_fallback(
                headers=headers,
                base_payload=base_payload,
                stream=False,
            )

            if response.status_code == 200:
                data = response.json()
                choices = data.get("choices") or []
                if not choices:
                    return {
                        "content": "",
                        "reasoning_content": "",
                        "tool_calls": [],
                        "provider": self.provider_label,
                        "error": "Empty choices returned by provider",
                    }

                choice = choices[0]
                message = choice.get("message") or {}
                rc_raw, ct_raw = self._extract_delta_parts(message)

                splitter = _ReasoningTagSplitter()
                tag_rc1, clean_ct1 = splitter.feed(ct_raw)
                tag_rc2, clean_ct2 = splitter.flush()

                reasoning_content = rc_raw + tag_rc1 + tag_rc2
                content = clean_ct1 + clean_ct2
                formatted_tool_calls = self._format_complete_tool_calls(
                    message.get("tool_calls") or []
                )
                finish_reason = str(choice.get("finish_reason") or "")

                return {
                    "content": content,
                    "reasoning_content": reasoning_content,
                    "tool_calls": formatted_tool_calls,
                    "provider": self.provider_label,
                    "error": None,
                    "finish_reason": finish_reason,
                }
            else:
                error_text = response.text
                logger.error(
                    f"❌ {self.__class__.__name__} API Error: {response.status_code} - {error_text}"
                )
                return {
                    "content": "",
                    "reasoning_content": "",
                    "tool_calls": [],
                    "provider": self.provider_label,
                    "error": f"HTTP {response.status_code}: {error_text}",
                }
        except Exception as e:
            logger.error(f"❌ {self.__class__.__name__} error: {e}")
            return {
                "content": "",
                "reasoning_content": "",
                "tool_calls": [],
                "provider": self.provider_label,
                "error": str(e),
            }
        finally:
            if response is not None:
                response.close()

    def generate_stream(
        self,
        messages: List[Dict[str, str]],
        tools: Optional[List[Any]] = None,
        tool_choice: str = "auto",
        temperature: float = 0.7,
        max_tokens: int = 8192,
        wall_timeout: float = 120.0,
        **kwargs,
    ) -> Generator[Dict[str, Any], None, None]:
        response = None
        stream_start = time.monotonic()
        try:
            openai_tools = self._convert_tools_to_openai(tools) if tools else []
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                "Accept-Encoding": "identity",
            }
            base_payload = self._build_base_payload(
                messages=messages,
                openai_tools=openai_tools,
                tool_choice=tool_choice,
                temperature=temperature,
                max_tokens=max_tokens,
                stream=True,
            )
            response = self._post_with_thinking_fallback(
                headers=headers,
                base_payload=base_payload,
                stream=True,
                req_timeout=(15.0, min(60.0, max(20.0, float(wall_timeout or 120.0)))),
            )

            if response.status_code != 200:
                yield {
                    "content": "",
                    "reasoning_content": "",
                    "tool_calls": [],
                    "provider": self.provider_label,
                    "error": f"HTTP {response.status_code}: {response.text}",
                }
                return

            content_type = (response.headers.get("Content-Type") or "").lower()
            if "application/json" in content_type and "text/event-stream" not in content_type:
                data = response.json()
                choices = data.get("choices") or []
                if choices:
                    choice = choices[0]
                    message = choice.get("message") or {}
                    rc_raw, ct_raw = self._extract_delta_parts(message)
                    splitter = _ReasoningTagSplitter()
                    tag_rc1, clean_ct1 = splitter.feed(ct_raw)
                    tag_rc2, clean_ct2 = splitter.flush()
                    combined_rc = rc_raw + tag_rc1 + tag_rc2
                    clean_ct = clean_ct1 + clean_ct2
                    if combined_rc:
                        yield {
                            "content": "",
                            "reasoning_content": combined_rc,
                            "tool_calls": [],
                            "provider": self.provider_label,
                            "error": None,
                        }
                    if clean_ct:
                        yield {
                            "content": clean_ct,
                            "reasoning_content": "",
                            "tool_calls": [],
                            "provider": self.provider_label,
                            "error": None,
                        }
                    formatted_tcs = self._format_complete_tool_calls(
                        message.get("tool_calls") or []
                    )
                    yield {
                        "content": "",
                        "reasoning_content": "",
                        "tool_calls": formatted_tcs,
                        "provider": self.provider_label,
                        "error": None,
                        "finish_reason": str(choice.get("finish_reason") or ""),
                    }
                    return

            accumulated_tool_calls: Dict[int, Dict[str, str]] = {}
            id_to_idx: Dict[str, int] = {}
            last_finish_reason = ""
            splitter = _ReasoningTagSplitter()
            debug_chunks_logged = 0

            for raw_bytes in response.iter_lines(chunk_size=128):
                if wall_timeout and (time.monotonic() - stream_start) > float(wall_timeout):
                    raise TimeoutError(f"Stream wall-clock timeout exceeded ({int(wall_timeout)}s)")
                if not raw_bytes:
                    continue
                line = raw_bytes.decode("utf-8", errors="replace").strip()
                if not line or line.startswith(":"):
                    continue
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if not data_str:
                    continue
                if data_str == "[DONE]":
                    break

                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue

                choices = chunk.get("choices")
                if not choices:
                    continue

                choice = choices[0]
                fr = choice.get("finish_reason")
                if fr:
                    last_finish_reason = str(fr)

                delta = choice.get("delta")
                if not isinstance(delta, dict):
                    delta = choice.get("message")
                if not isinstance(delta, dict) or not delta:
                    continue

                if debug_chunks_logged < 3:
                    logger.debug(
                        f"[{self.__class__.__name__}] stream delta keys={sorted(delta.keys())}"
                    )
                    debug_chunks_logged += 1

                rc_direct, ct_raw = self._extract_delta_parts(delta)
                tag_rc, clean_ct = splitter.feed(ct_raw) if ct_raw else ("", "")
                combined_rc = rc_direct + tag_rc

                if combined_rc:
                    yield {
                        "content": "",
                        "reasoning_content": combined_rc,
                        "tool_calls": [],
                        "provider": self.provider_label,
                        "error": None,
                    }

                if clean_ct:
                    yield {
                        "content": clean_ct,
                        "reasoning_content": "",
                        "tool_calls": [],
                        "provider": self.provider_label,
                        "error": None,
                    }

                tool_calls_delta = delta.get("tool_calls")
                if isinstance(tool_calls_delta, list) and tool_calls_delta:
                    tc_delta_parts: List[str] = []
                    for tc in tool_calls_delta:
                        if not isinstance(tc, dict):
                            continue
                        tc_id = tc.get("id")
                        raw_idx = tc.get("index")
                        if isinstance(raw_idx, int):
                            idx = raw_idx
                            if (
                                tc_id
                                and idx in accumulated_tool_calls
                                and accumulated_tool_calls[idx]["id"]
                                and accumulated_tool_calls[idx]["id"] != tc_id
                            ):
                                if tc_id in id_to_idx:
                                    idx = id_to_idx[tc_id]
                                else:
                                    idx = max(accumulated_tool_calls.keys()) + 1
                                    id_to_idx[tc_id] = idx
                            elif tc_id:
                                id_to_idx[tc_id] = idx
                        else:
                            if tc_id and tc_id in id_to_idx:
                                idx = id_to_idx[tc_id]
                            elif tc_id:
                                idx = (
                                    (max(accumulated_tool_calls.keys()) + 1)
                                    if accumulated_tool_calls
                                    else 0
                                )
                                id_to_idx[tc_id] = idx
                            else:
                                idx = 0

                        if idx not in accumulated_tool_calls:
                            accumulated_tool_calls[idx] = {
                                "id": str(tc_id) if tc_id else "",
                                "name": "",
                                "arguments": "",
                            }
                        elif tc_id and not accumulated_tool_calls[idx]["id"]:
                            accumulated_tool_calls[idx]["id"] = str(tc_id)

                        fn = tc.get("function") or {}
                        if not isinstance(fn, dict):
                            continue

                        name_part = fn.get("name")
                        if isinstance(name_part, str) and name_part:
                            if not (
                                len(name_part) >= 2
                                and accumulated_tool_calls[idx]["name"] == name_part
                            ):
                                accumulated_tool_calls[idx]["name"] += name_part
                                tc_delta_parts.append(name_part)

                        args_part = fn.get("arguments")
                        if isinstance(args_part, dict):
                            args_str = json.dumps(args_part)
                            accumulated_tool_calls[idx]["arguments"] += args_str
                            tc_delta_parts.append(args_str)
                        elif isinstance(args_part, str) and args_part:
                            accumulated_tool_calls[idx]["arguments"] += args_part
                            tc_delta_parts.append(args_part)

                    if tc_delta_parts:
                        active_tools = [
                            accumulated_tool_calls[k]["name"]
                            for k in sorted(accumulated_tool_calls.keys())
                            if accumulated_tool_calls[k]["name"]
                        ]
                        yield {
                            "content": "",
                            "reasoning_content": "",
                            "tool_calls": [],
                            "tool_call_delta": "".join(tc_delta_parts),
                            "active_tools": active_tools,
                            "provider": self.provider_label,
                            "error": None,
                        }

            rem_rc, rem_ct = splitter.flush()
            if rem_rc:
                yield {
                    "content": "",
                    "reasoning_content": rem_rc,
                    "tool_calls": [],
                    "provider": self.provider_label,
                    "error": None,
                }
            if rem_ct:
                yield {
                    "content": rem_ct,
                    "reasoning_content": "",
                    "tool_calls": [],
                    "provider": self.provider_label,
                    "error": None,
                }

            if accumulated_tool_calls:
                formatted_tool_calls = []
                for idx in sorted(accumulated_tool_calls.keys()):
                    tc_data = accumulated_tool_calls[idx]
                    if not tc_data["name"]:
                        continue
                    tc_id = str(tc_data.get("id") or f"call_{idx}_{int(time.time() * 1000) % 100000}")
                    formatted_tool_calls.append(
                        {
                            "id": tc_id,
                            "type": "function",
                            "function": {
                                "name": tc_data["name"],
                                "arguments": self._safe_parse_arguments(
                                    tc_data["arguments"]
                                ),
                                "raw_arguments": tc_data["arguments"],
                            },
                        }
                    )
                yield {
                    "content": "",
                    "reasoning_content": "",
                    "tool_calls": formatted_tool_calls,
                    "provider": self.provider_label,
                    "error": None,
                    "finish_reason": last_finish_reason,
                }
            else:
                yield {
                    "content": "",
                    "reasoning_content": "",
                    "tool_calls": [],
                    "provider": self.provider_label,
                    "error": None,
                    "finish_reason": last_finish_reason,
                }

        except Exception as e:
            logger.error(f"❌ {self.__class__.__name__} stream error: {e}")
            yield {
                "content": "",
                "reasoning_content": "",
                "tool_calls": [],
                "provider": self.provider_label,
                "error": str(e),
            }
        finally:
            if response is not None:
                response.close()