# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — Gemini / Vertex AI 雲端創作助理後端（純後端，無 Qt 依賴）。

採用官方 google-genai (>= 3.5.0) Interactions API 與最新模型：
  - 預設走 Vertex AI 端點（vertexai=True + gcloud ADC，直接吃 GCP 抵免額，不走 AI Studio 預付池）
  - 亦保留 AI Studio API Key 模式可自由切換
  - gemini-4-hydrogen：雙語歌詞翻譯、聽歌辨識補詞、上下文智慧校詞、YouTube/Shorts 發布文案與視覺提示詞編撰
  - gemini-nano-banana-2.1：依歌詞意境生成 16:9 / 9:16 MV 背景圖與 1:1 黑膠 CD 封面
"""

import base64
import configparser
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from core.logging_utils import get_logger
from core.lyrics_ops import clean_filename

logger = get_logger("gemini_studio")

DEFAULT_GCP_PROJECT = ""
DEFAULT_GCP_LOCATION = "global"
GCP_LOCATION_CHOICES: Tuple[str, ...] = ("global", "us", "eu")

TEXT_MODEL = "gemini-4-hydrogen"
TEXT_FALLBACK_MODELS: Tuple[str, ...] = (
    "gemini-4-hydrogen",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
)
IMAGE_MODEL = "gemini-nano-banana-2.1"
IMAGE_FALLBACK_MODELS: Tuple[str, ...] = (
    "gemini-nano-banana-2.1",
    "gemini-3.1-flash-lite-image",
)

BILINGUAL_TARGETS: Dict[str, str] = {
    "英文 (English)": "natural, poetic English",
    "繁體中文": "自然優美的台灣繁體中文",
    "日文 (日本語)": "自然で詩的な日本語",
    "韓文 (한국어)": "자연스럽고 시적인 한국어",
}

ART_STYLE_PRESETS: Dict[str, str] = {
    "🎬 電影感寫實夜景": "cinematic photography, dramatic atmospheric lighting, shallow depth of field, subtle film grain, moody night colors, ultra detailed 8k",
    "🌸 日系唯美動漫": "Japanese anime background art, Makoto Shinkai inspired sky and lighting, luminous clouds, rich atmospheric perspective, painterly anime illustration",
    "🌃 賽博龐克霓虹": "cyberpunk neon night cityscape, wet reflective streets, glowing cyan and magenta bokeh lights, futuristic moody atmosphere, cinematic wide shot",
    "🎨 夢幻印象油畫": "dreamy painterly digital oil painting, soft glowing brushstrokes, ethereal lighting, rich emotional color palette, fine art album cover style",
    "🖤 極簡暗黑美學": "minimalist dark luxury editorial visual, subtle volumetric light rays, abstract moody silhouettes, clean negative space for lyrics readability",
}

_LINE_TS_PREFIX_RE = re.compile(
    r"^(\s*(?:\[\d{1,2}:\d{2}(?:\.\d{1,3})?\]|\d{1,2}:\d{2}(?:\.\d{1,3})?(?:\s*[-~]\s*\d{1,2}:\d{2}(?:\.\d{1,3})?)?\s*[,，]?)\s*)(.*)$"
)


def is_gemini_sdk_installed() -> bool:
    try:
        from google import genai  # noqa: F401
        return True
    except Exception:
        return False


def resolve_gemini_api_key(explicit_key: str = "") -> str:
    """依序從 UI 輸入、GEMINI_API_KEY、GOOGLE_API_KEY 取得有效的 API Key。"""
    for cand in (explicit_key, os.environ.get("GEMINI_API_KEY", ""), os.environ.get("GOOGLE_API_KEY", "")):
        val = str(cand or "").strip()
        if val:
            return val
    return ""


def _gcloud_config_dir() -> str:
    cfg = os.environ.get("CLOUDSDK_CONFIG", "").strip()
    if cfg:
        return cfg
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            return os.path.join(appdata, "gcloud")
    return os.path.join(os.path.expanduser("~"), ".config", "gcloud")


def find_gcloud_executable() -> str:
    """尋找本機安裝的 gcloud 執行檔路徑（支援 Windows 尚未重新開啟終端機加入 PATH 的情境）。"""
    exe = shutil.which("gcloud") or shutil.which("gcloud.cmd")
    if exe:
        return exe
    if sys.platform == "win32":
        cands = [
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Cloud SDK", "google-cloud-sdk", "bin", "gcloud.cmd"),
            r"C:\Program Files (x86)\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd",
            r"C:\Program Files\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd",
            os.path.join(os.path.expanduser("~"), "google-cloud-sdk", "bin", "gcloud.cmd"),
        ]
        for p in cands:
            if p and os.path.isfile(p):
                return p
    return ""


def _read_gcloud_active_project() -> str:
    """從 gcloud 設定檔或 gcloud CLI 讀取目前登入的預設專案 ID。"""
    gdir = _gcloud_config_dir()
    active_name = "default"
    active_file = os.path.join(gdir, "active_config")
    if os.path.isfile(active_file):
        try:
            with open(active_file, "r", encoding="utf-8", errors="ignore") as f:
                nm = f.read().strip()
            if nm:
                active_name = nm
        except Exception:
            pass
    cfg_file = os.path.join(gdir, "configurations", f"config_{active_name}")
    if os.path.isfile(cfg_file):
        try:
            cp = configparser.ConfigParser()
            cp.read(cfg_file, encoding="utf-8")
            proj = cp.get("core", "project", fallback="").strip()
            if proj and proj != "(unset)":
                return proj
        except Exception:
            pass

    gcloud_exe = find_gcloud_executable()
    if gcloud_exe:
        try:
            creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            proc = subprocess.run(
                [gcloud_exe, "config", "get-value", "project"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=4,
                creationflags=creationflags,
            )
            val = (proc.stdout or "").strip()
            if val and val != "(unset)":
                return val
        except Exception:
            pass
    return ""


def has_gcp_adc_credentials() -> Tuple[bool, str]:
    """檢查本機是否已存在 GCP Application Default Credentials (ADC) 憑證。"""
    env_cred = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if env_cred and os.path.isfile(env_cred):
        return True, env_cred
    adc_path = os.path.join(_gcloud_config_dir(), "application_default_credentials.json")
    if os.path.isfile(adc_path):
        return True, adc_path
    return False, adc_path


def resolve_gcp_project(explicit_project: str = "") -> str:
    """
    依序自動偵測 GCP 專案 ID：
      1. 使用者明確指定（UI 輸入）
      2. 環境變數 GOOGLE_CLOUD_PROJECT / GCLOUD_PROJECT / GCP_PROJECT
      3. 本機 gcloud 目前登入的預設專案（config_default / gcloud config get-value project）
      4. ADC 憑證內的 quota_project_id / project_id
      5. 若皆偵測不到則回傳空字串（絕不寫死特定專案 ID）
    """
    for cand in (
        explicit_project,
        os.environ.get("GOOGLE_CLOUD_PROJECT", ""),
        os.environ.get("GCLOUD_PROJECT", ""),
        os.environ.get("GCP_PROJECT", ""),
    ):
        val = str(cand or "").strip()
        if val:
            return val

    gcloud_proj = _read_gcloud_active_project()
    if gcloud_proj:
        return gcloud_proj

    has_adc, adc_path = has_gcp_adc_credentials()
    if has_adc and os.path.isfile(adc_path):
        try:
            with open(adc_path, "r", encoding="utf-8") as f:
                adc_data = json.load(f)
            qp = str(adc_data.get("quota_project_id") or adc_data.get("project_id") or "").strip()
            if qp:
                return qp
        except Exception:
            pass

    return DEFAULT_GCP_PROJECT


def resolve_gcp_location(explicit_location: str = "") -> str:
    for cand in (explicit_location, os.environ.get("GOOGLE_CLOUD_LOCATION", "")):
        val = str(cand or "").strip()
        if val:
            return val
    return DEFAULT_GCP_LOCATION


def _is_vertex_client(client) -> bool:
    api_cli = getattr(client, "_api_client", None)
    return bool(getattr(api_cli, "vertexai", False))


def _create_client(
    api_key: str = "",
    *,
    use_vertexai: bool = True,
    gcp_project: str = "",
    gcp_location: str = "",
):
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise RuntimeError(
            "尚未安裝 google-genai 套件！請執行「安裝進階套件.bat」或 `.venv\\Scripts\\python.exe -m pip install -U google-genai`。"
        ) from exc

    http_opts = None
    try:
        # 停用 SDK 內部長時間靜默重試（遇 429/503 才不會卡住數分鐘，由我們的備援鏈秒切備援模型）
        http_opts = types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1))
    except Exception:
        http_opts = None

    if use_vertexai:
        proj = resolve_gcp_project(gcp_project)
        if not proj:
            raise ValueError(
                "尚未偵測到 GCP 專案 ID！請在上方「GCP 專案」欄輸入您的專案 ID，"
                "或在終端機執行 `gcloud config set project <你的專案ID>` 後再重試。"
            )
        loc = resolve_gcp_location(gcp_location)
        # 明確指定 vertexai=True + project + location 且不傳 api_key，
        # 強制走 GCP Vertex AI + ADC 抵免額，徹底繞開本機 GEMINI_API_KEY 的 AI Studio 預付池！
        if http_opts is not None:
            return genai.Client(vertexai=True, project=proj, location=loc, http_options=http_opts)
        return genai.Client(vertexai=True, project=proj, location=loc)

    key = resolve_gemini_api_key(api_key)
    if not key:
        raise ValueError("尚未設定 Gemini API Key！請改用 Vertex AI (GCP 抵免額) 或填入 AI Studio API Key。")
    if http_opts is not None:
        return genai.Client(api_key=key, http_options=http_opts)
    return genai.Client(api_key=key)


def _guess_audio_mime_type(file_path: str) -> str:
    ext = os.path.splitext(file_path)[1].lower()
    known = {
        ".mp3": "audio/mp3",
        ".wav": "audio/wav",
        ".flac": "audio/flac",
        ".m4a": "audio/mp4",
        ".aac": "audio/aac",
        ".ogg": "audio/ogg",
        ".opus": "audio/ogg",
        ".webm": "audio/webm",
        ".mp4": "audio/mp4",
    }
    if ext in known:
        return known[ext]
    mt, _ = mimetypes.guess_type(file_path)
    return mt or "audio/mp3"


def _encode_inline_audio_for_vertex(file_path: str, progress_callback: Optional[Callable[[str], None]] = None) -> Dict:
    """
    Vertex AI 不支援 Gemini Developer Files API，改將音訊轉為 inline base64 AudioContent。
    若原始音訊過大（>12 MB，如無壓縮 WAV/FLAC），自動以 ffmpeg 轉成輕量 128k MP3 再傳送。
    """
    if not file_path or not os.path.exists(file_path):
        raise FileNotFoundError(f"找不到音訊檔案：{file_path}")

    src_path = file_path
    tmp_mp3 = ""
    try:
        fsize = os.path.getsize(file_path)
        ext = os.path.splitext(file_path)[1].lower()
        if fsize > 12 * 1024 * 1024 or ext in (".mp4", ".mov", ".mkv", ".avi"):
            if progress_callback:
                progress_callback("🎚️ 音訊檔較大，正在轉成輕量 MP3 以送往 Vertex AI...")
            try:
                from imageio_ffmpeg import get_ffmpeg_exe
                ffmpeg_exe = get_ffmpeg_exe()
                tmp_mp3 = os.path.join(tempfile.gettempdir(), f"dreamer_vx_aud_{int(time.time() * 1000)}.mp3")
                creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
                proc = subprocess.run(
                    [ffmpeg_exe, "-y", "-nostdin", "-i", file_path, "-vn", "-ac", "1", "-ar", "24000", "-b:a", "96k", tmp_mp3],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=90,
                    creationflags=creationflags,
                )
                if proc.returncode == 0 and os.path.isfile(tmp_mp3) and os.path.getsize(tmp_mp3) > 0:
                    src_path = tmp_mp3
            except Exception:
                logger.warning("Vertex AI 音訊輕量轉檔略過，改用原檔傳送", exc_info=True)

        with open(src_path, "rb") as f:
            raw = f.read()
        mime_t = "audio/mp3" if src_path == tmp_mp3 else _guess_audio_mime_type(src_path)
        return {
            "type": "audio",
            "data": base64.b64encode(raw).decode("ascii"),
            "mime_type": mime_t,
        }
    finally:
        if tmp_mp3 and os.path.exists(tmp_mp3):
            try:
                os.remove(tmp_mp3)
            except Exception:
                pass


def _prepare_audio_input(
    client,
    file_path: str,
    progress_callback: Optional[Callable[[str], None]] = None,
) -> Tuple[Dict, object]:
    """依端點類型自動選擇 Vertex AI inline base64 或 Gemini Developer Files API 上傳。"""
    if _is_vertex_client(client):
        if progress_callback:
            progress_callback("☁️ 正在封裝音訊傳送至 Vertex AI (GCP)...")
        return _encode_inline_audio_for_vertex(file_path, progress_callback=progress_callback), None

    if progress_callback:
        progress_callback("☁️ 正在上傳音樂檔至 Gemini Files API...")
    uploaded = _upload_and_wait_file(client, file_path)
    return {"type": "audio", "uri": uploaded.uri, "mime_type": uploaded.mime_type or "audio/mpeg"}, uploaded


def _split_line_prefix_and_body(line: str) -> Tuple[str, str]:
    """拆分單行歌詞的「時間戳前綴」與「歌詞本體」，確保翻譯與校字 100% 保留原有時間軸。"""
    m = _LINE_TS_PREFIX_RE.match(line)
    if m:
        return m.group(1), m.group(2).strip()
    return "", line.strip()


def _parse_json_output(raw_text: Optional[str]) -> dict:
    txt = str(raw_text or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt)
    return json.loads(txt)


def _upload_and_wait_file(client, file_path: str):
    """透過 Gemini Files API 上傳音訊並等待檔案轉為 ACTIVE 狀態。"""
    if not file_path or not os.path.exists(file_path):
        raise FileNotFoundError(f"找不到音訊檔案：{file_path}")
    uploaded = client.files.upload(file=file_path)
    deadline = time.time() + 90.0
    while getattr(uploaded, "state", None) and str(getattr(uploaded, "state", "")).upper().endswith("PROCESSING"):
        if time.time() > deadline:
            break
        time.sleep(1.0)
        try:
            uploaded = client.files.get(name=uploaded.name)
        except Exception:
            break
    return uploaded


def _safe_delete_remote_file(client, uploaded) -> None:
    if uploaded is None:
        return
    name = getattr(uploaded, "name", None)
    if not name:
        return
    try:
        client.files.delete(name=name)
    except Exception:
        logger.debug("清理遠端暫存檔案略過：%s", name)


def _is_transient_overload_error(exc: Exception) -> bool:
    msg = str(exc or "").lower()
    return any(tok in msg for tok in ("503", "service_unavailable", "high demand", "overloaded", "unavailable", "500", "internal"))


def _is_rate_limit_error(exc: Exception) -> bool:
    msg = str(exc or "").lower()
    return any(tok in msg for tok in ("429", "too_many_requests", "rate limit", "resource_exhausted", "quota"))


def _format_friendly_api_error(exc: Exception) -> str:
    msg = str(exc or "")
    low = msg.lower()
    if "defaultcredentialserror" in low or "could not automatically determine credentials" in low or "reauthentication is needed" in low:
        return "尚未完成 GCP ADC 登入驗證！請在終端機執行 `gcloud auth application-default login` 登入後再重試。"
    if "402" in low or "payment_required" in low or "prepayment credits are depleted" in low:
        return "AI Studio 預付池餘額不足 (402)。建議改用「Vertex AI (GCP 抵免額)」模式，或至 AI Studio 儲值預付金。"
    if "aiplatform.googleapis.com" in low and ("disabled" in low or "not been used" in low or "403" in low):
        return "此 GCP 專案尚未啟用 Vertex AI API！請執行 `gcloud services enable aiplatform.googleapis.com` 後再試。"
    if "api_key_invalid" in low or "invalid api key" in low or "401" in low:
        return "認證憑證或 API Key 無效，請確認已登入 gcloud ADC 或 API Key 複製正確。"
    if "403" in low or "permission_denied" in low:
        return "GCP 專案權限不足、帳單未連結，或該模型尚未開通（請檢查 GCP 專案帳單與 Vertex AI API 啟用狀態）。"
    if _is_rate_limit_error(exc):
        return "已達每分鐘／單日請求額度上限 (429)，請稍候再試。"
    if _is_transient_overload_error(exc):
        return "Google Gemini / Vertex AI 伺服器目前尖峰滿載 (503)，請稍候 10~30 秒後再試一次。"
    return msg


def _create_interaction_with_fallback(
    client,
    models: Sequence[str],
    progress_callback: Optional[Callable[[str], None]] = None,
    **kwargs,
):
    """
    呼叫 client.interactions.create：
      - 遇到 429 免費層單日/頻率額度上限：立刻秒切下一個備援模型（不浪費等待）
      - 遇到 503 伺服器尖峰滿載：短暫退避重試一次後無縫切換備援模型
    """
    last_exc: Optional[Exception] = None
    for idx, mdl in enumerate(models):
        for attempt in range(2):
            try:
                res = client.interactions.create(model=mdl, **kwargs)
                return res, mdl
            except Exception as exc:
                last_exc = exc
                is_rl = _is_rate_limit_error(exc)
                is_ov = _is_transient_overload_error(exc)
                if not (is_rl or is_ov):
                    raise
                if is_ov and attempt == 0:
                    time.sleep(0.8)
                    continue
                if idx + 1 < len(models):
                    nxt = models[idx + 1]
                    reason = "達免費額度上限 (429)" if is_rl else "尖峰滿載 (503)"
                    logger.warning("模型 %s %s，自動切換備援模型 %s", mdl, reason, nxt)
                    if progress_callback:
                        progress_callback(f"⚡ {mdl} {reason}，自動改用備援模型 {nxt}...")
                break
    assert last_exc is not None
    raise last_exc


def test_gemini_connection(
    api_key: str = "",
    *,
    use_vertexai: bool = True,
    gcp_project: str = "",
    gcp_location: str = "",
) -> Tuple[bool, str]:
    """輕量測試 Vertex AI (GCP 抵免額) 或 Gemini API Key 是否可用（遇主模型 429/503 自動秒切備援模型驗證）。"""
    try:
        client = _create_client(
            api_key,
            use_vertexai=use_vertexai,
            gcp_project=gcp_project,
            gcp_location=gcp_location,
        )
        res, used_model = _create_interaction_with_fallback(
            client,
            TEXT_FALLBACK_MODELS,
            input="Reply with OK only.",
            store=False,
        )
        txt = str(getattr(res, "output_text", "") or "").strip()
        ep = f"Vertex AI [{resolve_gcp_project(gcp_project)}/{resolve_gcp_location(gcp_location)}]" if use_vertexai else "AI Studio API Key"
        note = "" if used_model == TEXT_MODEL else f"（{TEXT_MODEL} 滿載／達上限，已自動切換備援）"
        return True, f"連線成功（{ep} · {used_model} 回應：{txt[:24] or 'OK'}）{note}"
    except Exception as exc:
        logger.warning("Gemini / Vertex AI 連線測試失敗：%s", exc)
        return False, f"連線失敗：{_format_friendly_api_error(exc)}"


def translate_lyrics_bilingual(
    raw_lyrics: str,
    target_label: str = "英文 (English)",
    api_key: str = "",
    song_title: str = "",
    progress_callback: Optional[Callable[[str], None]] = None,
    *,
    use_vertexai: bool = True,
    gcp_project: str = "",
    gcp_location: str = "",
) -> Tuple[str, int]:
    """
    保留每一行既有時間軸與高潮標記 [!]/[★]，將歌詞翻譯為「原文 || 譯文」雙語格式。
    回傳 (新歌詞全文, 翻譯句數)。
    """
    lines = raw_lyrics.splitlines()
    indexed_items: List[Tuple[int, str, str]] = []  # (line_idx, prefix, primary_text)
    for idx, ln in enumerate(lines):
        if not ln.strip():
            continue
        prefix, body = _split_line_prefix_and_body(ln)
        if not body:
            continue
        # 若原本已有 || 譯文，只取原文重新翻譯，避免重複疊加 ||
        primary = body.split("||", 1)[0].strip()
        if primary:
            indexed_items.append((idx, prefix, primary))

    if not indexed_items:
        raise ValueError("歌詞欄內沒有可翻譯的歌詞內容！")

    if progress_callback:
        progress_callback(f"🌐 正在使用 {TEXT_MODEL} 翻譯 {len(indexed_items)} 句雙語歌詞...")

    target_desc = BILINGUAL_TARGETS.get(target_label, target_label)
    payload_lines = [{"index": i, "text": primary} for i, (_, _, primary) in enumerate(indexed_items)]
    schema = {
        "type": "object",
        "properties": {
            "translations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "index": {"type": "integer"},
                        "translated": {"type": "string"},
                    },
                    "required": ["index", "translated"],
                },
            }
        },
        "required": ["translations"],
    }
    prompt = (
        f"You are a professional music lyric translator. Song title: {song_title or 'Untitled'}.\n"
        f"Translate each lyric line below into {target_desc}. Keep each translation concise, rhythmic, "
        f"emotionally faithful, and suitable for a music video subtitle (one single line, no explanations).\n"
        f"Do NOT include leading markers like '[!]' or '★' in the translated text.\n"
        f"Input JSON:\n{json.dumps(payload_lines, ensure_ascii=False)}"
    )

    client = _create_client(api_key, use_vertexai=use_vertexai, gcp_project=gcp_project, gcp_location=gcp_location)
    interaction, _ = _create_interaction_with_fallback(
        client,
        TEXT_FALLBACK_MODELS,
        progress_callback=progress_callback,
        input=prompt,
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": schema,
        },
        store=False,
    )
    data = _parse_json_output(interaction.output_text)
    trans_map = {
        int(it["index"]): str(it.get("translated") or "").replace("||", " ").strip()
        for it in (data.get("translations") or [])
        if isinstance(it, dict) and "index" in it
    }

    out_lines = list(lines)
    translated_cnt = 0
    for item_i, (line_idx, prefix, primary) in enumerate(indexed_items):
        tr = trans_map.get(item_i, "")
        if tr:
            out_lines[line_idx] = f"{prefix}{primary} || {tr}"
            translated_cnt += 1
    return "\n".join(out_lines), translated_cnt


def proofread_lyrics_with_gemini(
    raw_lyrics: str,
    api_key: str = "",
    audio_path: str = "",
    song_title: str = "",
    progress_callback: Optional[Callable[[str], None]] = None,
    *,
    use_vertexai: bool = True,
    gcp_project: str = "",
    gcp_location: str = "",
) -> Tuple[str, List[Dict]]:
    """
    以 Gemini 依全曲語境（若提供 audio_path 則連同聽歌）自動修正同音錯字並統一為台灣繁體中文，
    100% 保留時間戳與雙語 || 副詞。回傳 (修正後全文, 變更明細清單)。
    """
    lines = raw_lyrics.splitlines()
    indexed_items: List[Tuple[int, str, str, str]] = []  # (line_idx, prefix, primary, sub_part)
    for idx, ln in enumerate(lines):
        if not ln.strip():
            continue
        prefix, body = _split_line_prefix_and_body(ln)
        if not body:
            continue
        if "||" in body:
            primary, sub_part = [p.strip() for p in body.split("||", 1)]
        else:
            primary, sub_part = body, ""
        if primary:
            indexed_items.append((idx, prefix, primary, sub_part))

    if not indexed_items:
        raise ValueError("歌詞欄內沒有可校對的歌詞內容！")

    client = _create_client(api_key, use_vertexai=use_vertexai, gcp_project=gcp_project, gcp_location=gcp_location)
    uploaded = None
    audio_block = None
    try:
        use_audio = bool(audio_path and os.path.exists(audio_path))
        if use_audio:
            audio_block, uploaded = _prepare_audio_input(client, audio_path, progress_callback=progress_callback)

        if progress_callback:
            mode_txt = "聽歌核對並" if use_audio else "依全曲語境"
            progress_callback(f"✨ Gemini 正在{mode_txt}校對 {len(indexed_items)} 句歌詞...")

        payload_lines = [{"index": i, "text": primary} for i, (_, _, primary, _) in enumerate(indexed_items)]
        schema = {
            "type": "object",
            "properties": {
                "corrections": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "index": {"type": "integer"},
                            "corrected": {"type": "string"},
                            "reason": {"type": "string"},
                        },
                        "required": ["index", "corrected"],
                    },
                }
            },
            "required": ["corrections"],
        }
        audio_hint = (
            "Listen carefully to the attached vocal audio to fix misheard homophones or wrong characters. "
            if use_audio
            else "Use overall song context to fix obvious homophone typos or ASR errors. "
        )
        prompt = (
            f"You are an expert Traditional Chinese (Taiwan) and multilingual song lyric editor. "
            f"Song title: {song_title or 'Untitled'}.\n"
            f"{audio_hint}"
            f"Convert any Simplified Chinese characters to Taiwan Traditional Chinese. "
            f"Keep leading markers like '[!]' or '★' if present. Do NOT change lines that are already accurate; "
            f"only return items in 'corrections' that actually need fixing.\n"
            f"Input JSON:\n{json.dumps(payload_lines, ensure_ascii=False)}"
        )

        if audio_block is not None:
            input_payload = [
                {"type": "text", "text": prompt},
                audio_block,
            ]
        else:
            input_payload = prompt

        interaction, _ = _create_interaction_with_fallback(
            client,
            TEXT_FALLBACK_MODELS,
            progress_callback=progress_callback,
            input=input_payload,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            },
            store=False,
        )
        data = _parse_json_output(interaction.output_text)
        corr_list = data.get("corrections") or []

        out_lines = list(lines)
        changes: List[Dict] = []
        for it in corr_list:
            if not isinstance(it, dict) or "index" not in it:
                continue
            item_i = int(it["index"])
            if not (0 <= item_i < len(indexed_items)):
                continue
            new_primary = str(it.get("corrected") or "").replace("||", " ").strip()
            line_idx, prefix, old_primary, sub_part = indexed_items[item_i]
            if new_primary and new_primary != old_primary:
                out_lines[line_idx] = (
                    f"{prefix}{new_primary} || {sub_part}" if sub_part else f"{prefix}{new_primary}"
                )
                changes.append({
                    "line_no": line_idx + 1,
                    "old": old_primary,
                    "new": new_primary,
                    "reason": str(it.get("reason") or ""),
                })
        return "\n".join(out_lines), changes
    finally:
        _safe_delete_remote_file(client, uploaded)


def transcribe_lyrics_with_gemini(
    audio_path: str,
    api_key: str = "",
    existing_subtitles: Optional[Sequence[Tuple[float, float, str]]] = None,
    song_title: str = "",
    language_hint: str = "auto",
    progress_callback: Optional[Callable[[str], None]] = None,
    *,
    use_vertexai: bool = True,
    gcp_project: str = "",
    gcp_location: str = "",
) -> Dict:
    """
    使用 Gemini 多模態直接聽歌辨識歌詞與時間戳：
      - 若 existing_subtitles 非空：只回傳既有歌詞漏掉的段落（自動對齊時間範圍）。
      - 若 existing_subtitles 為空：整首歌聽寫出帶時間戳的繁體中文／原語系初稿。
    回傳結構與 lyrics_aligner.detect_missing_lyrics 相容，可直接銜接方式 B 青綠審核列！
    """
    client = _create_client(api_key, use_vertexai=use_vertexai, gcp_project=gcp_project, gcp_location=gcp_location)
    uploaded = None
    existing = list(existing_subtitles or [])
    mode = "gaps" if existing else "full"

    try:
        audio_block, uploaded = _prepare_audio_input(client, audio_path, progress_callback=progress_callback)

        if progress_callback:
            msg = "🎙️ Gemini 正在比對既有歌詞並聽寫漏掉的段落..." if existing else "🎙️ Gemini 正在聆聽全曲並聽寫帶時間軸的歌詞..."
            progress_callback(msg)

        schema = {
            "type": "object",
            "properties": {
                "language": {"type": "string"},
                "lines": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "start_sec": {"type": "number"},
                            "end_sec": {"type": "number"},
                            "text": {"type": "string"},
                        },
                        "required": ["start_sec", "end_sec", "text"],
                    },
                },
            },
            "required": ["lines"],
        }

        lang_rule = (
            "If the lyrics are in Chinese, always output Taiwan Traditional Chinese (繁體中文)."
            if language_hint in ("auto", "自動偵測", "", "zh")
            else f"Primary lyric language hint: {language_hint}."
        )
        if existing:
            ex_summary = "\n".join(
                f"{s:.2f}-{e:.2f}: {txt}" for s, e, txt in existing[:120]
            )
            task_desc = (
                "Below are the EXISTING timed lyrics already aligned for this song.\n"
                "Listen carefully to the full song audio and find ONLY the sung lyric lines that are MISSING "
                "(sung in the gaps where no existing lyric covers them, or extra repeated chorus/outro lines not listed).\n"
                "Do NOT repeat lines that are already covered in the existing list.\n"
                f"Existing lyrics:\n{ex_summary}\n"
            )
        else:
            task_desc = (
                "Listen carefully to the full song audio and transcribe ALL sung lyric lines in chronological order "
                "with accurate start_sec and end_sec timestamps in seconds (e.g., 12.40 to 16.10). "
                "Skip pure instrumental sections and do NOT invent placeholder text.\n"
            )

        prompt = (
            f"Song title: {song_title or 'Untitled'}.\n"
            f"{task_desc}"
            f"{lang_rule}\n"
            "Split long phrases into natural single subtitle lines (under ~18 Chinese characters or ~10 English words each)."
        )

        interaction, used_model = _create_interaction_with_fallback(
            client,
            TEXT_FALLBACK_MODELS,
            progress_callback=progress_callback,
            input=[
                {"type": "text", "text": prompt},
                audio_block,
            ],
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            },
            store=False,
        )
        data = _parse_json_output(interaction.output_text)
        # 與 Whisper 路徑共用相同的幻覺過濾、時間區間重疊率與 ±4s 鄰近去重規則，避免重複句混入補詞列表
        try:
            from lyrics_aligner import (
                _interval_overlap_ratio,
                _is_duplicate_of_nearby_line,
                _is_hallucinated_asr_line,
                _normalize_for_match,
            )
        except Exception:
            _interval_overlap_ratio = None
            _is_duplicate_of_nearby_line = None
            _is_hallucinated_asr_line = None
            _normalize_for_match = None

        candidates: List[Dict] = []
        for it in data.get("lines") or []:
            if not isinstance(it, dict):
                continue
            txt = str(it.get("text") or "").strip()
            if not txt:
                continue
            if _is_hallucinated_asr_line is not None and _is_hallucinated_asr_line(txt):
                continue
            s_t = max(0.0, float(it.get("start_sec", 0.0)))
            e_t = max(s_t + 0.35, float(it.get("end_sec", s_t + 2.5)))
            if existing:
                if _interval_overlap_ratio is not None and _interval_overlap_ratio(s_t, e_t, existing) >= 0.45:
                    continue
                if _is_duplicate_of_nearby_line is not None and _is_duplicate_of_nearby_line(txt, s_t, e_t, existing):
                    continue
            candidates.append({
                "start": round(s_t, 2),
                "end": round(e_t, 2),
                "text": txt,
                "words": [],
                "confidence": 0.9,
            })
        candidates.sort(key=lambda x: (x["start"], x["end"]))

        # 過濾 Gemini 自身輸出中的重疊重複句
        deduped: List[Dict] = []
        for c in candidates:
            if deduped:
                prev = deduped[-1]
                same_txt = (
                    _normalize_for_match(c["text"]) == _normalize_for_match(prev["text"])
                    if _normalize_for_match is not None
                    else c["text"] == prev["text"]
                )
                if c["start"] < prev["end"] - 0.15 and same_txt:
                    continue
            deduped.append(c)

        return {
            "mode": mode,
            "candidates": deduped,
            "gaps_scanned": 1,
            "language": str(data.get("language") or language_hint or "auto"),
            "model": used_model,
            "device": "Gemini Cloud API",
        }
    finally:
        _safe_delete_remote_file(client, uploaded)


def generate_mv_artwork(
    song_title: str,
    raw_lyrics: str,
    aspect_ratio: str = "16:9",
    art_style_label: str = "🎬 電影感寫實夜景",
    custom_prompt: str = "",
    output_dir: str = "",
    api_key: str = "",
    progress_callback: Optional[Callable[[str], None]] = None,
    *,
    use_vertexai: bool = True,
    gcp_project: str = "",
    gcp_location: str = "",
) -> Tuple[str, str]:
    """
    先用 gemini-4-hydrogen 依歌名與歌詞意境撰寫視覺 Prompt，再由 gemini-nano-banana-2.1 生成高解析度圖檔。
    回傳 (已儲存 PNG 路徑, 實際使用的英文視覺提示詞)。
    """
    client = _create_client(api_key, use_vertexai=use_vertexai, gcp_project=gcp_project, gcp_location=gcp_location)
    style_desc = ART_STYLE_PRESETS.get(art_style_label, art_style_label)
    ar = aspect_ratio if aspect_ratio in ("16:9", "9:16", "1:1") else "16:9"

    # 1. 整理歌詞文字（移除時間戳）並生成視覺 Prompt
    clean_lines = []
    for ln in (raw_lyrics or "").splitlines():
        _, body = _split_line_prefix_and_body(ln)
        if body:
            clean_lines.append(body.split("||", 1)[0].strip())
    lyric_excerpt = "\n".join(clean_lines[:24])

    if progress_callback:
        progress_callback("🧠 正在依歌名與歌詞意境構思視覺分鏡提示詞...")

    prompt_req = (
        "Write ONE vivid English image-generation prompt (60-95 words) for a music video background / album artwork.\n"
        f"Song title: {song_title or 'Dreamer Song'}\n"
        f"Aspect ratio: {ar}\n"
        f"Visual style direction: {style_desc}\n"
        f"Extra user notes: {custom_prompt.strip() or '(none)'}\n"
        f"Lyrics excerpt:\n{lyric_excerpt or '(instrumental dreamy track)'}\n\n"
        "CRITICAL RULES:\n"
        "- NO text, NO letters, NO logos, NO watermarks anywhere in the image.\n"
        "- Leave balanced darker breathing space in the lower-middle region so white MV lyrics remain highly legible.\n"
        "- Return ONLY the final English image prompt text."
    )
    p_res, _ = _create_interaction_with_fallback(
        client,
        TEXT_FALLBACK_MODELS,
        progress_callback=progress_callback,
        input=prompt_req,
        store=False,
    )
    visual_prompt = str(getattr(p_res, "output_text", "") or "").strip()
    if not visual_prompt:
        visual_prompt = f"Atmospheric music video scene inspired by '{song_title or 'Dreamer'}', {style_desc}, no text, no watermark"

    if progress_callback:
        progress_callback(f"🎨 正在呼叫 {IMAGE_MODEL} 生成 {ar} 高質感視覺圖...")

    img_bytes: Optional[bytes] = None
    if _is_vertex_client(client):
        from google.genai import types
        last_img_exc: Optional[Exception] = None
        for idx_m, mdl in enumerate(IMAGE_FALLBACK_MODELS):
            try:
                img_cfg = types.ImageConfig(aspect_ratio=ar, image_size="2K")
                resp = client.models.generate_content(
                    model=mdl,
                    contents=visual_prompt,
                    config=types.GenerateContentConfig(
                        response_modalities=["IMAGE"],
                        image_config=img_cfg,
                    ),
                )
                cands = getattr(resp, "candidates", None) or []
                parts = getattr(cands[0].content, "parts", None) or [] if (cands and getattr(cands[0], "content", None)) else []
                for p in parts:
                    in_data = getattr(p, "inline_data", None)
                    raw_d = getattr(in_data, "data", None) if in_data is not None else None
                    if raw_d:
                        img_bytes = raw_d if isinstance(raw_d, (bytes, bytearray)) else base64.b64decode(raw_d)
                        break
                if img_bytes:
                    break
            except Exception as exc:
                last_img_exc = exc
                if idx_m + 1 < len(IMAGE_FALLBACK_MODELS):
                    logger.warning("Vertex AI 生圖模型 %s 失敗 (%s)，切換備援模型 %s", mdl, exc, IMAGE_FALLBACK_MODELS[idx_m + 1])
                    continue
                raise
        if not img_bytes:
            if last_img_exc is not None:
                raise last_img_exc
            raise RuntimeError("Vertex AI 未回傳圖片資料，請調整提示詞或稍後再試。")
    else:
        img_res, _ = _create_interaction_with_fallback(
            client,
            IMAGE_FALLBACK_MODELS,
            progress_callback=progress_callback,
            input=visual_prompt,
            response_format={
                "type": "image",
                "aspect_ratio": ar,
                "image_size": "2K",
            },
            store=False,
        )
        out_img = getattr(img_res, "output_image", None)
        if out_img is None or not getattr(out_img, "data", None):
            raise RuntimeError("Gemini 未回傳圖片資料，請調整提示詞或稍後再試。")
        raw_d = out_img.data
        img_bytes = raw_d if isinstance(raw_d, (bytes, bytearray)) else base64.b64decode(raw_d)

    base_dir = output_dir if (output_dir and os.path.isdir(output_dir)) else tempfile.gettempdir()
    assets_dir = os.path.join(base_dir, "Dreamer_Gemini_Assets")
    os.makedirs(assets_dir, exist_ok=True)
    tag = clean_filename(song_title or "MV_Art")
    ar_slug = ar.replace(":", "x")
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out_path = os.path.join(assets_dir, f"{tag}_{ar_slug}_{stamp}.png")
    with open(out_path, "wb") as f:
        f.write(img_bytes)

    return out_path, visual_prompt


def generate_youtube_metadata(
    song_title: str,
    raw_lyrics: str,
    api_key: str = "",
    progress_callback: Optional[Callable[[str], None]] = None,
    *,
    use_vertexai: bool = True,
    gcp_project: str = "",
    gcp_location: str = "",
) -> Dict:
    """依歌名與歌詞生成 YouTube 主片 & Shorts 發布文案（吸睛標題、歌曲簡介、Hashtags、置頂留言鉤子）。"""
    client = _create_client(api_key, use_vertexai=use_vertexai, gcp_project=gcp_project, gcp_location=gcp_location)
    if progress_callback:
        progress_callback("📝 Gemini 正在撰寫 YouTube / Shorts 爆款發布文案...")

    clean_lines = []
    for ln in (raw_lyrics or "").splitlines():
        _, body = _split_line_prefix_and_body(ln)
        if body:
            clean_lines.append(body.split("||", 1)[0].strip())
    lyric_text = "\n".join(clean_lines[:50])

    schema = {
        "type": "object",
        "properties": {
            "titles": {"type": "array", "items": {"type": "string"}},
            "description": {"type": "string"},
            "hashtags": {"type": "array", "items": {"type": "string"}},
            "pinned_comment": {"type": "string"},
        },
        "required": ["titles", "description", "hashtags", "pinned_comment"],
    }
    prompt = (
        "你是一位資深台灣 YouTube 音樂頻道與 Shorts 爆款營運企劃。\n"
        f"請根據以下歌名與歌詞，產出繁體中文（台灣用語）的發布素材：\n"
        f"歌名：{song_title or '(未命名原創歌曲)'}\n"
        f"歌詞：\n{lyric_text or '(尚未提供歌詞)'}\n\n"
        "請回傳 JSON：\n"
        "- titles: 3 個風格不同且吸睛的 YouTube / Shorts 影片標題（含情緒共鳴與關鍵字）\n"
        "- description: 1 段適合放在 YouTube 資訊欄的歌曲介紹（含引導按讚訂閱的收尾）\n"
        "- hashtags: 8~12 個高流量相關標籤（每個以 # 開頭）\n"
        "- pinned_comment: 1 句適合置頂留言引發聽眾互動討論的話"
    )
    res, _ = _create_interaction_with_fallback(
        client,
        TEXT_FALLBACK_MODELS,
        progress_callback=progress_callback,
        input=prompt,
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": schema,
        },
        store=False,
    )
    data = _parse_json_output(res.output_text)
    return {
        "titles": [str(x).strip() for x in (data.get("titles") or []) if str(x).strip()],
        "description": str(data.get("description") or "").strip(),
        "hashtags": [str(x).strip() for x in (data.get("hashtags") or []) if str(x).strip()],
        "pinned_comment": str(data.get("pinned_comment") or "").strip(),
    }
