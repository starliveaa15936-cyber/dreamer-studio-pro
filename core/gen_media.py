"""Google-only media generation. No automatic retries on billable calls."""

import base64
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime, timedelta
import io
from itertools import count
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time
from urllib.parse import quote
import uuid

import requests
from PIL import Image
from urllib3.exceptions import ConnectTimeoutError
from core.credential_guard import TOKEN, public_data
from core.lyric_match import line_keys
from core.lyrics_ops import clean_filename, strip_climax_marker
from core.still import open_still

ROOT = Path(os.getenv("LOCALAPPDATA", Path.home())) / "DreamerStudio" / "GenAI"
STUDIO = "https://generativelanguage.googleapis.com/v1beta"
CLOUD = "https://aiplatform.googleapis.com/"
VEO = "https://us-central1-aiplatform.googleapis.com/v1/"  # Only for videos started before the move to Omni.
IMAGE = "gemini-nano-banana-3"
VIDEO = "gemini-omni-1.2-flash"
# US dollars per token, the same on both services. https://ai.google.dev/gemini-api/docs/pricing as of 2026-12-23.
INPUT, OUTPUT, DRAWN = 1.5e-6, 7.5e-6, 30e-6
PRICES = {"1K": 1120 * DRAWN, "2K": 1680 * DRAWN, "4K": 3780 * DRAWN}
# The model thinks before it draws and Google bills that as output, without saying how much to expect. Others measured
# medians of 830 tokens at 1K and 1,660 at 2K, but the first real picture here, with a reference, took 2,740.
THINKING = 3000 * OUTPUT
REFERENCE = 1120 * INPUT  # Each reference picture is paid for again with every picture.
SECOND = 0.07  # 720p video with sound.
MAX_REFS = 14
AT_ONCE = 3  # Pictures of one batch that are being drawn at the same time.
GIVE_UP = 3  # Failures in a row that end a batch. The rest would most likely fail as well.
UNBILLED = ("付款遭拒", "未計費")


class Problem(Exception):
    pass


class NotBilled(Problem):
    """Google never accepted the generation request, so it costs nothing."""


class PaymentRejected(NotBilled):
    """A billing rejection before Google accepted a generation request."""


@dataclass(frozen=True)
class Job:
    provider: str
    prompt: str
    ratio: str = "16:9"
    size: str = "1K"
    seconds: int = 0
    refs: tuple = ()  # Paths of pictures that show the character or the style.
    name: str = ""  # The lyric this picture is for. It becomes the file name.

    def __post_init__(self):
        object.__setattr__(self, "refs", tuple(self.refs))  # The ledger returns a list.
        if self.provider not in ("studio", "vertex") or self.ratio not in (
            "16:9",
            "9:16",
            "1:1",
        ):
            raise Problem("來源或比例不支援")
        if (
            self.size not in PRICES
            or self.seconds not in (0, 4, 6, 8)
            or (self.seconds and self.ratio == "1:1")
        ):
            raise Problem("不支援此輸出規格")
        if len(self.refs) > MAX_REFS or (self.refs and self.seconds):
            raise Problem(f"參考圖只能用在圖片，最多 {MAX_REFS} 張")
        if not self.prompt.strip() or len(self.prompt) > 4000:
            raise Problem("請輸入 1 至 4000 字提示詞")
        if TOKEN.search(self.prompt) or TOKEN.search(self.name):
            raise Problem("提示詞疑似含有憑證，已停止儲存與傳送。")

    @property
    def model(self):
        return VIDEO if self.seconds else IMAGE

    @property
    def estimate(self):
        if self.seconds:
            return round(self.seconds * SECOND, 4)
        return round(PRICES[self.size] + THINKING + len(self.refs) * REFERENCE, 4)

    @property
    def required_credit(self):
        return round(self.estimate * 1.10 + 0.001, 4)

    @property
    def endpoint(self):
        if self.provider == "studio":
            return STUDIO + ("/interactions" if self.seconds else f"/models/{IMAGE}:generateContent")
        # Google serves both models from the location "global" only.
        if self.seconds:
            return CLOUD + "v1beta1/projects/{project}/locations/global/interactions"
        return CLOUD + "v1/projects/{project}/locations/global/publishers/google/models/" + IMAGE + ":generateContent"

    def body(self, pictures=()):
        """The request. ``pictures`` are the reference pictures as reference_parts() returns them."""
        if not self.seconds:
            return {
                "contents": [{"role": "user", "parts": [{"text": self.prompt}, *pictures]}],
                "generationConfig": {
                    "responseModalities": ["IMAGE"],
                    "imageConfig": {"aspectRatio": self.ratio, "imageSize": self.size},
                },
            }
        if self.provider == "studio":
            return {
                "model": self.model,
                "input": self.prompt,
                "response_format": {
                    "type": "video",
                    "duration": f"{self.seconds}s",
                    "aspect_ratio": self.ratio,
                },
            }
        return {
            "model": self.model,
            "background": True,
            "input": [{"type": "text", "text": self.prompt}],
            "response_format": [{
                "type": "video",
                "delivery": "inline",
                "aspect_ratio": self.ratio,
                "resolution": "720p",
                "duration": f"{self.seconds}s",
            }],
            "generation_config": {"video_config": {"task": "text_to_video"}},
        }


def credit(jobs):
    """What the budget must still have room for, with a margin for input fees and exchange rates."""
    return round(sum(job.required_credit for job in jobs), 4)


def lyric_lines(texts):
    """[(key, lyric)] of the lines that need a picture, in song order. A line that is sung again counts once."""
    found = {}
    for text in texts:
        keys = line_keys(text)
        if keys:
            found.setdefault(keys[0], strip_climax_marker(text)[0].strip())
    return list(found.items())


def lyric_prompt(style, line, refs=()):
    """The shared style first and the line last, which is what the default style refers to."""
    look = "人物和畫風照附上的參考圖，場景和構圖重新安排。" if refs else ""
    return "\n".join(part.strip() for part in (style, look, line) if part.strip())


def file_name(text, limit=150):
    """A name that Windows accepts and core.lyric_match still recognises as this lyric."""
    text = " ".join(strip_climax_marker(text)[0].split())[:limit]
    # The second try is for names that Windows keeps for itself, such as CON.
    return clean_filename(text, fallback="") or clean_filename(text + "_")


def reference_parts(paths):
    """Reference pictures for a request: upright, small, and without extras such as where a photo was taken."""
    parts = []
    for path in paths:
        try:
            image = open_still(path, 1024)
            image.thumbnail((1024, 1024))
            image.info.clear()
            data = io.BytesIO()
            image.save(data, "JPEG", quality=90)
        except Exception:  # noqa: BLE001 - a damaged picture can raise almost anything
            raise Problem(f"無法讀取參考圖「{os.path.basename(path)}」") from None
        parts.append({"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(data.getvalue()).decode()}})
    return parts


def cloud(*args):
    # On Windows shutil.which can implicitly search the current project first.
    paths = [p for p in os.get_exec_path() if os.path.isabs(p) and Path(p).resolve() != Path.cwd().resolve()]
    name = "gcloud.cmd" if os.name == "nt" else "gcloud"
    exe = next((str(Path(p) / name) for p in paths if (Path(p) / name).is_file()), None)
    if not exe:
        raise Problem("請先安裝 Google Cloud CLI 並登入")
    result = subprocess.run(
        [exe, *args, "--quiet", "--no-log-http", "--verbosity=error"],
        capture_output=True,
        timeout=45,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise Problem("Google Cloud 驗證失敗，請檢查 gcloud 登入、專案權限與 API 設定")
    return result.stdout.decode("utf8").strip()


def profile(root=ROOT):
    try:
        cfg = json.loads((root / "projects.json").read_text("utf-8-sig"))
        if not re.fullmatch(r"billingAccounts/[A-Z0-9-]+", cfg["account"]):
            raise ValueError
        for key in ("studio", "vertex"):
            if not re.fullmatch("[a-z][a-z0-9-]{4,28}[a-z0-9]", cfg[key]):
                raise ValueError
        return cfg
    except (OSError, KeyError, ValueError, TypeError):
        raise Problem(f"請先設定專案與計費帳戶 {root/'projects.json'}") from None


def request(url, headers, body=None):
    # Never forward credentials to a URL supplied by a project or API response.
    allowed = (STUDIO + "/",) if "x-goog-api-key" in headers else (CLOUD + "v1/", CLOUD + "v1beta1/", VEO)
    if not url.startswith(allowed):
        raise Problem("已拒絕將憑證送往非指定 Google API")
    try:
        r = requests.request(
            "GET" if body is None else "POST",
            url,
            headers=headers,
            json=body,
            timeout=(12, 600),
            allow_redirects=False,
        )
        if r.status_code == 402 and body is not None and url.startswith(STUDIO + "/"):
            raise PaymentRejected(
                "AI Studio 拒絕付款（HTTP 402）。請檢查預付餘額及計費狀態，未自動切換來源。"
            )
        if r.status_code != 200:
            hint = ("要求太頻繁或超過配額，請過一分鐘再試" if r.status_code == 429
                    else "Google 暫時無法處理，請稍後再試" if r.status_code >= 500 else "請核對權限、模型、提示詞及配額")
            # Google only bills requests that it answers with 200.
            raise (Problem if body is None else NotBilled)(f"Google API HTTP {r.status_code}，{hint}")
        return r.json()
    except (requests.RequestException, ValueError) as exc:
        cause = getattr(next(iter(exc.args), None), "reason", None)
        if body is not None and isinstance(cause, ConnectTimeoutError):  # Also covers a refused connection.
            raise NotBilled("連不上 Google，要求沒有送出，請檢查網路") from None
        raise Problem("連線或回應異常，請核對帳單後再嘗試") from None


PERSONAL_PROJECT = "@personal-gemini"


def validate_personal_key(value):
    key = value.strip() if isinstance(value, str) else ""
    if not re.fullmatch(r"[A-Za-z0-9._-]{20,512}", key):
        raise Problem("請貼上完整 Gemini API 金鑰，不要包含引號、空格或 Bearer。")
    return key


def connect_personal(jobs, value):
    if any(job.provider != "studio" for job in jobs):
        raise Problem("個人金鑰只適用於 Gemini API。")
    key = validate_personal_key(value)
    if any(key in job.prompt or key in job.name for job in jobs):
        raise Problem("提示詞包含金鑰，已停止。")
    headers = {"x-goog-api-key": key}
    if not request(STUDIO + "/models/" + jobs[0].model, headers).get("name"):
        raise Problem("無法確認模型，請核對這把金鑰的模型權限。")
    return headers


def connect(job, cfg, model=""):
    """``model`` is the one the job was started with, which for a video in progress can be an older one."""
    model = model or job.model
    project = cfg[job.provider]
    b = json.loads(cloud("billing", "projects", "describe", project, "--format=json"))
    if not b.get("billingEnabled") or b.get("billingAccountName") != cfg["account"]:
        raise Problem("專案未啟用計費或不屬於指定抵免帳戶，已停止")
    if job.provider == "studio":
        keys = json.loads(
            cloud(
                "services", "api-keys", "list", "--project=" + project, "--format=json"
            )
        )
        names = [
            k["name"]
            for k in keys
            if k.get("displayName") == "Gemini API Key"
            and any(
                t["service"] == "generativelanguage.googleapis.com"
                for t in k.get("restrictions", {}).get("apiTargets", [])
            )
        ]
        if len(names) != 1 or not re.fullmatch(
            r"projects/\d+/locations/global/keys/[a-zA-Z0-9_-]+", names[0]
        ):
            raise Problem("需在指定專案設定唯一的 Gemini API Key 並限制 Gemini API")
        key = cloud(
            "services",
            "api-keys",
            "get-key-string",
            names[0],
            "--format=value(keyString)",
        )
        headers = {"x-goog-api-key": key}
        url = STUDIO + "/models/" + model
    else:
        headers = {
            "Authorization": "Bearer " + cloud("auth", "print-access-token"),
            "x-goog-user-project": project,
        }
        url = (VEO if model.startswith("veo") else CLOUD + "v1/") + "publishers/google/models/" + model
    if not request(url, headers).get("name"):
        raise Problem("無法確認模型")
    return headers


def look_up(job, model, op, project, headers):
    """Ask once for a video that Google makes in the background. None while it is still being made."""
    if model.startswith("veo"):
        url = f"{VEO}projects/{project}/locations/us-central1/publishers/google/models/{model}:fetchPredictOperation"
        result = request(url, headers, {"operationName": op})
        return result if result.get("done") else None
    result = request(job.endpoint.format(project=project) + "/" + quote(op, safe=""), headers)
    ended = ("completed", "failed", "cancelled", "incomplete", "requires_action")
    return result if result.get("status") in ended else None


def unpack(job, result):
    reasons = [result.get("promptFeedback", {}).get("blockReason"), *(e.get("code") for e in result.get("errors", []))]
    if not job.seconds:
        for c in result.get("candidates", []):
            for p in c.get("content", {}).get("parts", []):
                if "inlineData" in p and not p.get("thought"):
                    return base64.b64decode(p["inlineData"]["data"], validate=True)
            reasons.append(c.get("finishReason"))
    elif "response" in result:  # Veo
        for v in result["response"].get("videos", []):
            return base64.b64decode(v["bytesBase64Encoded"], validate=True)
    else:
        for step in result.get("steps", []):
            if step.get("type") == "model_output":
                for p in step.get("content", []):
                    if p.get("type") == "video":
                        return base64.b64decode(p["data"], validate=True)
    # Google's own word for it, such as IMAGE_SAFETY, says whether other wording may help.
    reason = next((f"（{r}）" for r in reasons if re.fullmatch("(?!STOP$)[A-Z_]{2,40}", str(r))), "")
    raise Problem(f"Google 沒有給出{'影片' if job.seconds else '圖片'}{reason}，請換個說法，並留意帳單")


def billed(result):
    """US dollars for the tokens that Google counted for a picture, or None if the answer does not say."""
    used = result.get("usageMetadata") or {}
    parts = used.get("candidatesTokensDetails") or []
    drawn = sum(part.get("tokenCount", 0) for part in parts if part.get("modality") == "IMAGE")
    words = used.get("candidatesTokenCount", 0) - drawn + used.get("thoughtsTokenCount", 0)
    return round(used.get("promptTokenCount", 0) * INPUT + words * OUTPUT + drawn * DRAWN, 4) if drawn else None


class Library:
    def __init__(self, root=ROOT):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(root / "usage.sqlite", timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("""CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY, created TEXT, project TEXT, model TEXT, spec TEXT,
            estimate REAL, status TEXT, operation TEXT, path TEXT, usage TEXT)""")
        # Earlier versions open the same file, and one more field in jobs.spec would keep their window from opening.
        self.db.execute("CREATE TABLE IF NOT EXISTS extras (id TEXT PRIMARY KEY, spec TEXT)")
        # Booked for a batch but never sent, because the app was closed in the middle of it.
        old = (datetime.now() - timedelta(hours=12)).isoformat(timespec="seconds")
        with self.db:
            self.db.execute("DELETE FROM jobs WHERE status='排隊中' AND created < ?", (old,))
            self.db.execute("DELETE FROM extras WHERE id NOT IN (SELECT id FROM jobs)")

    def prompts(self):
        self.db.execute("CREATE TABLE IF NOT EXISTS prompts (name TEXT PRIMARY KEY, text TEXT NOT NULL)")
        return dict(self.db.execute("SELECT name,text FROM prompts ORDER BY name COLLATE NOCASE"))

    def save_prompt(self, name, text):
        self.prompts()
        name, text = name.strip(), text.strip()
        if not name or len(name) > 60 or TOKEN.search(name):
            raise Problem("請輸入不含憑證的名稱，最多 60 字。")
        Job("studio", text)
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO prompts VALUES (?,?)", (name, text))

    def delete_prompt(self, name):
        self.db.execute("CREATE TABLE IF NOT EXISTS prompts (name TEXT PRIMARY KEY, text TEXT NOT NULL)")
        with self.db:
            self.db.execute("DELETE FROM prompts WHERE name=?", (name,))

    def total(self):
        return round(
            self.db.execute(
                "SELECT coalesce(sum(estimate),0) FROM jobs WHERE status NOT IN (?,?) AND created LIKE ?",
                (*UNBILLED, datetime.now().strftime("%Y-%m") + "%"),
            ).fetchone()[0],
            4,
        )

    def recent(self):
        """The latest 100, and every video that can still be fetched, however many pictures came after it."""
        return self.db.execute("""
            SELECT jobs.*, extras.spec AS extra FROM jobs LEFT JOIN extras USING (id)
            WHERE operation != '' OR jobs.rowid IN (SELECT rowid FROM jobs ORDER BY rowid DESC LIMIT 100)
            ORDER BY jobs.rowid DESC""").fetchall()

    @staticmethod
    def job(row):
        """The job of a row from recent()."""
        return Job(**json.loads(row["spec"]), **json.loads(row["extra"] or "{}"))

    def affordable(self, jobs, limit, available):
        need = credit(jobs)
        return need <= available and round(self.total() + need, 4) <= limit

    def reserve(self, job, project, limit, available, expected_total=None):
        return self.reserve_all([job], project, limit, available, expected_total, "處理中")[0]

    def reserve_all(self, jobs, project, limit, available, expected_total=None, status="排隊中"):
        """Book every job, or none of them when the budget does not cover all."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if expected_total is not None and expected_total != self.total():
                raise Problem("其他生成任務已變更本月費用，請重新核對餘額。")
            if not self.affordable(jobs, limit, available):
                raise Problem("超出可用抵免額或本機月預算，已停止")
            now, uids = datetime.now().isoformat(timespec="seconds"), []
            for job in jobs:
                spec, uid = dict(vars(job)), uuid.uuid4().hex
                extra = {name: spec.pop(name) for name in ("refs", "name")}
                self.db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)", (
                    uid, now, project, job.model, json.dumps(spec, ensure_ascii=False), job.estimate, status, "", "", ""))
                if any(extra.values()):
                    self.db.execute("INSERT INTO extras VALUES(?,?)", (uid, json.dumps(extra, ensure_ascii=False)))
                uids.append(uid)
        return uids

    def update(self, uid, status, operation="", path="", usage=None, spent=None):
        with self.db:
            self.db.execute(
                "UPDATE jobs SET status=?,operation=?,path=?,usage=?,estimate=coalesce(?,estimate) WHERE id=?",
                (status, operation, path, json.dumps(public_data(usage or {})), spent, uid),
            )

    def payer(self, jobs, personal_key, expected=None):
        """(settings, project) of the account that pays."""
        provider = jobs[0].provider
        if personal_key is None:
            cfg = profile(self.root)
        elif provider == "studio":
            cfg = {"account": PERSONAL_PROJECT, "studio": PERSONAL_PROJECT}
        else:
            raise Problem("不可將 Gemini 個人金鑰用於 Vertex AI。")
        if expected is not None and (cfg.get("account"), cfg[provider]) != expected:
            raise Problem("計費帳戶或專案已變更，請關閉並重新開啟生成中心。")
        return cfg, cfg[provider]

    def finish(self, uid, job, result, personal):
        """Save what Google sent. The lyric is the file name, the id only if Windows refuses that name."""
        data = unpack(job, result)
        ext = ".mp4" if job.seconds else ".png"
        tmp = self.root / (uid + ".part")
        try:
            if job.seconds:
                if data[4:8] != b"ftyp" or b"moov" not in data or b"mdat" not in data:
                    raise Problem("影片檔案不完整")
                tmp.write_bytes(data)
            else:
                with Image.open(io.BytesIO(data)) as image:
                    image.convert("RGB").save(tmp, "PNG")
            name = file_name(job.name or job.prompt, 150 if job.name else 40)
            # Numbered like a copy in Windows, which core.lyric_match ignores. "_2" would mean the second time it is sung.
            names = (name + (f" ({n})" if n > 1 else "") + ext for n in count(1))
            path = next(p for p in (self.root / n for n in names) if not p.exists())
            try:
                tmp.rename(path)
            except OSError:
                path = tmp.replace(self.root / (uid + ext))
        finally:
            tmp.unlink(missing_ok=True)
        usage = None if personal else result.get("usageMetadata", result.get("usage"))
        self.update(uid, "完成", path=str(path), usage=usage, spent=billed(result))
        return str(path)

    def failed(self, uid, exc, op=""):
        """Note whether this may show up on the bill. Returns the status."""
        if op:
            status = "可續查"
        elif isinstance(exc, PaymentRejected):
            status = "付款遭拒"
        else:
            status = "未計費" if isinstance(exc, NotBilled) else "待核帳"
        self.update(uid, status, op)
        return status

    def run(self, job, limit, available, confirmed=False, resume=None,
            expected_total=None, expected_profile=None, personal_key=None):
        if not confirmed and not resume:
            raise Problem("請先核對抵免資格與可用額度")
        personal = personal_key is not None
        if personal and resume:
            raise Problem("個人金鑰沒有可續查的任務")
        cfg, project = self.payer([job], personal_key, None if resume else expected_profile)
        op, model = "", job.model
        if resume:
            row = self.db.execute("SELECT * FROM jobs WHERE id=?", (resume,)).fetchone()
            if (
                not row
                or not row["operation"]
                or row["project"] != project
                or Job(**json.loads(row["spec"])) != job
            ):
                raise Problem("無可續查的任務")
            op, model = row["operation"], row["model"]
        elif not self.affordable([job], limit, available):
            raise Problem("餘額或月預算不足，未送出生成要求。")
        pictures = reference_parts(job.refs)
        headers = connect_personal([job], personal_key) if personal else connect(job, cfg, model)
        uid = resume or self.reserve(job, project, limit, available, expected_total)
        try:
            if not resume:
                result = request(job.endpoint.format(project=project), headers, job.body(pictures))
                if job.seconds and job.provider == "vertex":
                    op = result["id"]
                    self.update(uid, "等待影片", op)
            if op:
                for _ in range(90):
                    result = look_up(job, model, op, project, headers)
                    if result:
                        break
                    time.sleep(10)
                else:
                    raise Problem("影片仍在處理，稍後從歷史紀錄續查")
                if result.get("status") in ("failed", "cancelled"):
                    op = ""  # There is no video to come back for.
            return self.finish(uid, job, result, personal)
        except Exception as exc:
            self.failed(uid, exc, op)
            raise

    def run_all(self, jobs, limit, available, confirmed=False, expected_total=None, expected_profile=None,
                personal_key=None, stop=lambda: False, report=lambda index, status, detail: None):
        """Draw one picture for every job, or send nothing at all if the budget does not cover them.

        ``stop`` is asked before each picture is sent. Pictures already sent are still collected, because they
        are paid for. ``report`` hears the index of a job, its status, and the saved file or what went wrong.
        The bill says what a picture really cost. The batch ends when the next one may no longer fit the budget.
        """
        if not confirmed:
            raise Problem("請先確認張數與費用")
        if not jobs or jobs[0].seconds or len({(job.provider, job.seconds, job.refs) for job in jobs}) > 1:
            raise Problem("整批圖片必須使用相同的來源和參考圖")
        personal = personal_key is not None
        cfg, project = self.payer(jobs, personal_key, expected_profile)
        if not self.affordable(jobs, limit, available):
            raise Problem("餘額或月預算不足，一張都沒有送出。")
        pictures = reference_parts(jobs[0].refs)
        headers = connect_personal(jobs, personal_key) if personal else connect(jobs[0], cfg)
        room, price = min(limit, self.total() + available), max(job.estimate for job in jobs)
        uids = self.reserve_all(jobs, project, limit, available, expected_total)
        url = jobs[0].endpoint.format(project=project)
        waiting, running, missed = deque(range(len(jobs))), {}, 0

        def fits():
            """One more is affordable, even if all that are on their way cost as much as the dearest so far."""
            settled = self.total() - sum(jobs[i].estimate for i in (*waiting, *running.values()))
            return settled + (len(running) + 1) * price <= room

        try:
            with ThreadPoolExecutor(AT_ONCE) as pool:
                while True:
                    while waiting and len(running) < AT_ONCE and missed < GIVE_UP and fits() and not stop():
                        i = waiting.popleft()
                        self.update(uids[i], "處理中")
                        running[pool.submit(request, url, headers, jobs[i].body(pictures))] = i
                        report(i, "處理中", "")
                    if not running:
                        break
                    for reply in wait(running, return_when=FIRST_COMPLETED).done:
                        i = running.pop(reply)
                        try:
                            result = reply.result()
                            price = max(price, billed(result) or 0)
                            status, detail = "完成", self.finish(uids[i], jobs[i], result, personal)
                            missed = 0
                        except Exception as exc:  # noqa: BLE001 - one bad picture must not lose the others
                            status = self.failed(uids[i], exc)
                            detail = str(exc) if isinstance(exc, Problem) else "無法儲存這張圖片，請檢查磁碟空間並留意帳單"
                            missed += 1
                        report(i, status, detail)
            if waiting and missed < GIVE_UP and not fits() and not stop():
                raise Problem(f"實際費用比估計高，再生成可能超過上限，所以先停下來。{len(waiting)} 張沒有送出、不計費。")
        finally:
            with self.db:  # Never sent, so there is nothing to account for.
                self.db.executemany("DELETE FROM jobs WHERE id=? AND status='排隊中'", [(uids[i],) for i in waiting])
