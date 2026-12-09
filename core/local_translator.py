# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 100% 本機免費防跑版 LLM 字幕翻譯模組（零額外套件依賴）。
參考 SmartSub 核心管線設計：
  1. 時間軸與純文本完全分離：只送出 [{"id": int, "text": str}] JSON 陣列，絕不破壞時間戳
  2. 滑動視窗分塊（預設 20 句/批）＋ 前後 2 句只讀上下文（Context），確保人稱與語氣連貫
  3. 嚴格 ID 與數量校驗 ＋ 自動對半拆批重試（Binary-Split Fallback），對本機 7B/8B 小模型防呆
  4. 標準 OpenAI /v1/chat/completions 協議：原生直連本機免費 Ollama / LM Studio，無須付費 API
"""

import json
import re
import urllib.error
import urllib.request
from typing import Callable, Dict, List, Optional, Tuple

from core.logging_utils import get_logger

logger = get_logger("local_translator")

LOCAL_ENDPOINT_PRESETS: Dict[str, str] = {
    "Ollama (本機免費 11434)": "http://localhost:11434/v1",
    "LM Studio (本機免費 1234)": "http://localhost:1234/v1",
    "自訂 OpenAI 相容端點": "",
}

TARGET_LANGUAGES: Dict[str, str] = {
    "繁體中文（台灣慣用語）": "繁體中文（台灣慣用語，自然流暢且貼合歌詞意境）",
    "英文 (English)": "natural, poetic English suitable for song lyrics",
    "日文 (日本語)": "自然で詩的な日本語（歌詞向け）",
    "韓文 (한국어)": "자연스럽고 시적인 한국어 (가사 스타일)",
}

class TranslatorTransportError(RuntimeError):
    """LLM 端點連線失敗、逾時或 HTTP 錯誤（不應做對半拆批重試風暴）。"""


_TS_PREFIX_RE = re.compile(
    r"^(\s*(?:(?:\[\d{1,2}:\d{2}(?:[.:]\d{1,3})?\])+|"
    r"\d{1,2}:\d{2}(?:[.:]\d{1,3})?(?:\s*[-~]\s*\d{1,2}:\d{2}(?:[.:]\d{1,3})?)?\s*[,，]\s*)\s*)(.*)$"
)


def split_timestamp_prefix(line: str) -> Tuple[str, str]:
    """分離歌詞行的時間戳前綴與純文字本體（保留空白與原格式）。"""
    m = _TS_PREFIX_RE.match(line)
    if m:
        return m.group(1), m.group(2).strip()
    return "", line.strip()


def _normalize_base_url(base_url: str) -> str:
    u = (base_url or "").strip().rstrip("/")
    if not u:
        return "http://localhost:11434/v1"
    return u


def list_local_models(
    base_url: str = "http://localhost:11434/v1",
    api_key: str = "",
    timeout: float = 4.0,
) -> List[str]:
    """查詢本機 Ollama / LM Studio / OpenAI 相容端點已載入的模型清單。"""
    u = _normalize_base_url(base_url)
    headers = {"Accept": "application/json"}
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    # 1. 標準 OpenAI /v1/models
    try:
        req = urllib.request.Request(f"{u}/models", headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        items = data.get("data") if isinstance(data, dict) else []
        models = [str(it.get("id", "")).strip() for it in (items or []) if isinstance(it, dict) and it.get("id")]
        if models:
            return sorted(dict.fromkeys(models))
    except Exception:
        pass

    # 2. Ollama 原生 /api/tags 備援
    if "11434" in u:
        root = u[:-3] if u.endswith("/v1") else u
        try:
            req = urllib.request.Request(f"{root}/api/tags", headers={"Accept": "application/json"}, method="GET")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            models = [str(m.get("name", "")).strip() for m in (data.get("models") or []) if isinstance(m, dict) and m.get("name")]
            if models:
                return sorted(dict.fromkeys(models))
        except Exception:
            pass

    return []


def test_local_connection(
    base_url: str = "http://localhost:11434/v1",
    api_key: str = "",
    timeout: float = 4.0,
) -> Tuple[bool, str, List[str]]:
    """測試本機端點連線並回傳 (是否成功, 狀態說明, 模型清單)。"""
    models = list_local_models(base_url, api_key=api_key, timeout=timeout)
    if models:
        return True, f"連線成功！偵測到 {len(models)} 個本機模型", models
    return False, "無法連線或未偵測到已安裝模型（請確認 Ollama / LM Studio 已啟動）", []


def _extract_json_array(raw_text: str) -> Optional[List[Dict]]:
    """容錯解析 LLM 回傳的 JSON 陣列（支援 markdown code fence 或 {"items": [...]} 物件包裝）。"""
    txt = (raw_text or "").strip()
    if not txt:
        return None
    # 去除 ```json ... ``` 包裝
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", txt, re.IGNORECASE)
    if fence:
        txt = fence.group(1).strip()

    candidates = [txt]
    lb = txt.find("[")
    rb = txt.rfind("]")
    if lb != -1 and rb > lb:
        candidates.append(txt[lb : rb + 1])

    for cand in candidates:
        try:
            obj = json.loads(cand)
        except Exception:
            continue
        if isinstance(obj, list):
            return obj
        if isinstance(obj, dict):
            for key in ("items", "translations", "results", "lines", "data"):
                val = obj.get(key)
                if isinstance(val, list):
                    return val
    return None


def _call_chat_completion(
    base_url: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    api_key: str = "",
    timeout: float = 150.0,
) -> str:
    """呼叫標準 OpenAI /v1/chat/completions 端點（純 stdlib，免裝 openai 套件；預設關閉思考模式避免 Gemma4/Qwen3 逾時）。"""
    u = _normalize_base_url(base_url)
    url = f"{u}/chat/completions"
    payload = {
        "model": model,
        "temperature": 0.2,
        "reasoning_effort": "none",
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    def _send_once(pl: dict) -> str:
        body = json.dumps(pl, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")

    try:
        raw = _send_once(payload)
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 422) and ("reasoning_effort" in payload or "chat_template_kwargs" in payload):
            # 部分嚴格 OpenAI 相容端點拒絕非標準欄位，移除後重試一次
            fallback_payload = {k: v for k, v in payload.items() if k not in ("reasoning_effort", "chat_template_kwargs")}
            try:
                raw = _send_once(fallback_payload)
            except urllib.error.HTTPError as exc2:
                detail2 = ""
                try:
                    detail2 = exc2.read().decode("utf-8", errors="replace")[:300]
                except Exception:
                    pass
                raise TranslatorTransportError(f"LLM 端點 HTTP {exc2.code}：{detail2 or exc2.reason}") from exc2
            except Exception as exc2:
                raise TranslatorTransportError(f"無法連線至本機 LLM 端點 ({url})：{exc2}") from exc2
        else:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                pass
            raise TranslatorTransportError(f"LLM 端點 HTTP {exc.code}：{detail or exc.reason}") from exc
    except Exception as exc:
        raise TranslatorTransportError(f"無法連線至本機 LLM 端點 ({url})：{exc}") from exc

    try:
        data = json.loads(raw)
    except Exception as exc:
        raise TranslatorTransportError(f"LLM 端點回傳非 JSON 內容：{raw[:160]!r}") from exc
    if not isinstance(data, dict):
        raise TranslatorTransportError(f"LLM 端點回傳非物件 JSON：{type(data).__name__}")
    choices = data.get("choices") or []
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise TranslatorTransportError("LLM 端點回傳空或無效的 choices")
    msg = choices[0].get("message") or {}
    if not isinstance(msg, dict):
        raise TranslatorTransportError("LLM 端點回傳無效的 message 結構")
    return str(msg.get("content") or "").strip()


def _validate_translated_batch(
    input_items: List[Dict],
    parsed: Optional[List[Dict]],
) -> Optional[Dict[int, str]]:
    """嚴格校驗回傳 JSON 陣列的長度與每個 id 是否 100% 吻合。"""
    if not isinstance(parsed, list) or len(parsed) != len(input_items):
        return None
    expected_ids = [int(it["id"]) for it in input_items]
    result: Dict[int, str] = {}
    for row in parsed:
        if not isinstance(row, dict) or "id" not in row:
            return None
        try:
            rid = int(row["id"])
        except (TypeError, ValueError):
            return None
        text_val = row.get("text")
        if text_val is None:
            text_val = row.get("translation") or row.get("translated")
        t_str = str(text_val or "").strip()
        if not t_str:
            return None
        result[rid] = t_str
    if set(result.keys()) != set(expected_ids):
        return None
    return result


def _translate_chunk_with_fallback(
    chunk: List[Dict],
    ctx_before: List[str],
    ctx_after: List[str],
    *,
    base_url: str,
    model: str,
    target_lang_desc: str,
    song_title: str,
    api_key: str,
    chat_fn: Callable = _call_chat_completion,
) -> Dict[int, str]:
    """
    翻譯單一批次；若本機模型回傳數量或 ID 不符，自動對半拆批重試（Binary-Split Fallback），
    確保 100% ID 對齊、絕不跑版。
    """
    system_prompt = (
        "你是一位專業歌詞翻譯師。\n"
        f"請將輸入 JSON 陣列中的每句歌詞翻譯為「{target_lang_desc}」。\n"
        "鐵律限制：\n"
        "1. 嚴格保持輸入的 id 數量與順序，絕對禁止合併、拆分或遺漏任何一個 id。\n"
        "2. 僅翻譯 items 中的句子；context_before 與 context_after 僅供理解前後文語氣，不可放進輸出。\n"
        '3. 僅輸出合法的 JSON 陣列，格式為 [{"id": 1, "text": "譯文"}, ...]，不要附加任何解釋、標題或額外文字。'
    )
    user_payload = {
        "song_title": song_title or "",
        "context_before": ctx_before,
        "items": chunk,
        "context_after": ctx_after,
    }
    user_prompt = json.dumps(user_payload, ensure_ascii=False)

    last_err: Optional[Exception] = None
    for _attempt in range(2):
        try:
            raw = chat_fn(
                base_url=base_url,
                model=model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                api_key=api_key,
            )
            parsed = _extract_json_array(raw)
            validated = _validate_translated_batch(chunk, parsed)
            if validated is not None:
                return validated
        except TranslatorTransportError:
            # 連線失敗 / HTTP 錯誤 / 逾時直接中斷，絕不遞迴對半拆批造成請求風暴
            raise
        except Exception as exc:
            last_err = exc

    # 自動對半拆批降級重試（Binary-Split Fallback）
    if len(chunk) > 1:
        mid = len(chunk) // 2
        left_chunk = chunk[:mid]
        right_chunk = chunk[mid:]
        logger.warning("翻譯批次 (size=%d) 校驗未通過，自動對半拆批重試 (%d + %d)", len(chunk), len(left_chunk), len(right_chunk))
        left_res = _translate_chunk_with_fallback(
            left_chunk,
            ctx_before=ctx_before,
            ctx_after=[it["text"] for it in right_chunk[:2]],
            base_url=base_url,
            model=model,
            target_lang_desc=target_lang_desc,
            song_title=song_title,
            api_key=api_key,
            chat_fn=chat_fn,
        )
        right_res = _translate_chunk_with_fallback(
            right_chunk,
            ctx_before=[it["text"] for it in left_chunk[-2:]],
            ctx_after=ctx_after,
            base_url=base_url,
            model=model,
            target_lang_desc=target_lang_desc,
            song_title=song_title,
            api_key=api_key,
            chat_fn=chat_fn,
        )
        merged = dict(left_res)
        merged.update(right_res)
        return merged

    # 單句最後兜底：回傳原文不中斷整首翻譯
    if last_err is not None:
        logger.warning("單句 id=%s 翻譯失敗 (%s)，保留原文", chunk[0]["id"], last_err)
    return {int(chunk[0]["id"]): str(chunk[0]["text"])}


def translate_lyrics_text(
    raw_lyrics: str,
    *,
    target_lang_label: str = "繁體中文（台灣慣用語）",
    bilingual: bool = True,
    base_url: str = "http://localhost:11434/v1",
    model: str = "",
    api_key: str = "",
    song_title: str = "",
    chunk_size: int = 20,
    context_window: int = 2,
    progress_callback: Optional[Callable[[str], None]] = None,
    chat_fn: Callable = _call_chat_completion,
) -> Tuple[str, int]:
    """
    對歌詞全文執行防跑版批次翻譯：
      - 完整保留每行原始時間戳前綴（支援 [mm:ss.xx] 與 mm:ss.xx, 格式）
      - 若原本已有雙語 "原文 || 舊譯文"，自動只取原文重翻
      - 回傳 (翻譯後完整歌詞文字, 成功翻譯句數)
    """
    if not (model or "").strip():
        raise ValueError("請先選擇或輸入本機模型名稱（例如 qwen2.5:7b、gemma3:4b）")

    lines = (raw_lyrics or "").splitlines()
    _srt_time_re = re.compile(r"^\s*\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}.*$")
    _srt_idx_re = re.compile(r"^\s*\d+\s*$")
    _lrc_meta_re = re.compile(r"^\s*\[(?:ti|ar|al|by|offset|re|ve|length|tool):[^\]]*\]\s*$", re.IGNORECASE)
    has_srt_times = any(_srt_time_re.match(ln) for ln in lines)

    parsed_rows: List[Tuple[str, str, Optional[int]]] = []  # (prefix, orig_text, item_id)
    translatable: List[Dict] = []

    for ln in lines:
        if _srt_time_re.match(ln) or _lrc_meta_re.match(ln) or (has_srt_times and _srt_idx_re.match(ln)):
            parsed_rows.append((ln, "", None))
            continue
        prefix, body = split_timestamp_prefix(ln)
        if not body:
            parsed_rows.append((ln, "", None))
            continue
        orig = body.split("||", 1)[0].strip()
        if not orig:
            parsed_rows.append((ln, "", None))
            continue
        item_id = len(translatable) + 1
        translatable.append({"id": item_id, "text": orig})
        parsed_rows.append((prefix, orig, item_id))

    if not translatable:
        return raw_lyrics, 0

    lang_desc = TARGET_LANGUAGES.get(target_lang_label, target_lang_label)
    c_size = max(1, min(40, int(chunk_size)))
    ctx_w = max(0, min(5, int(context_window)))
    all_translations: Dict[int, str] = {}
    total_chunks = (len(translatable) + c_size - 1) // c_size

    for ci, start_idx in enumerate(range(0, len(translatable), c_size), start=1):
        chunk = translatable[start_idx : start_idx + c_size]
        ctx_before = [it["text"] for it in translatable[max(0, start_idx - ctx_w) : start_idx]]
        ctx_after = [it["text"] for it in translatable[start_idx + c_size : start_idx + c_size + ctx_w]]
        if progress_callback:
            progress_callback(f"🌐 本機翻譯中... 第 {ci}/{total_chunks} 批（共 {len(translatable)} 句）")
        batch_res = _translate_chunk_with_fallback(
            chunk,
            ctx_before=ctx_before,
            ctx_after=ctx_after,
            base_url=base_url,
            model=model.strip(),
            target_lang_desc=lang_desc,
            song_title=song_title,
            api_key=api_key,
            chat_fn=chat_fn,
        )
        all_translations.update(batch_res)

    out_lines: List[str] = []
    translated_cnt = 0
    for prefix, orig, item_id in parsed_rows:
        if item_id is None:
            out_lines.append(prefix)
            continue
        tr = all_translations.get(item_id, orig)
        if tr and tr != orig:
            translated_cnt += 1
        if bilingual and tr and tr != orig:
            safe_tr = tr.replace("||", "／").strip()
            out_lines.append(f"{prefix}{orig} || {safe_tr}")
        else:
            out_lines.append(f"{prefix}{tr}")

    return "\n".join(out_lines), translated_cnt
