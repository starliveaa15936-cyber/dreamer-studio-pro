"""Google-only media generation. No automatic retries on billable calls."""

import base64
from dataclasses import dataclass
from datetime import datetime
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time
import uuid

import requests
from PIL import Image
from core.credential_guard import TOKEN, public_data

ROOT = Path(os.getenv("LOCALAPPDATA", Path.home())) / "DreamerStudio" / "GenAI"
STUDIO = "https://generativelanguage.googleapis.com/v1beta"
IMAGE = "gemini-3.1-flash-image"
PRICES = {"1K": 0.067, "2K": 0.101, "4K": 0.151}


class Problem(Exception):
    pass


class PaymentRejected(Problem):
    """A billing rejection before Google accepted a generation request."""


@dataclass(frozen=True)
class Job:
    provider: str
    prompt: str
    ratio: str = "16:9"
    size: str = "1K"
    seconds: int = 0

    def __post_init__(self):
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
        if not self.prompt.strip() or len(self.prompt) > 4000:
            raise Problem("請輸入 1 至 4000 字提示詞")
        if TOKEN.search(self.prompt):
            raise Problem("提示詞疑似含有憑證，已停止儲存與傳送。")

    @property
    def model(self):
        if not self.seconds:
            return IMAGE
        return (
            "gemini-omni-1.2-flash"
            if self.provider == "studio"
            else "veo-3.1-fast-generate-001"
        )

    @property
    def estimate(self):
        return round(
            (
                self.seconds * (0.07 if self.provider == "studio" else 0.10)
                if self.seconds
                else PRICES[self.size]
            ),
            3,
        )

    @property
    def required_credit(self):
        return round(self.estimate * 1.10 + 0.001, 4)

    @property
    def endpoint(self):
        if self.provider == "studio":
            return STUDIO + (
                "/interactions"
                if self.seconds
                else "/models/" + IMAGE + ":generateContent"
            )
        loc = "us-central1" if self.seconds else "global"
        host = "us-central1-" if self.seconds else ""
        return (
            f"https://{host}aiplatform.googleapis.com/v1/projects/{{project}}/locations/{loc}/publishers/google/models/{self.model}"
            + (":predictLongRunning" if self.seconds else ":generateContent")
        )

    def body(self):
        if not self.seconds:
            return {
                "contents": [{"role": "user", "parts": [{"text": self.prompt}]}],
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
            "instances": [{"prompt": self.prompt}],
            "parameters": {
                "sampleCount": 1,
                "durationSeconds": self.seconds,
                "aspectRatio": self.ratio,
                "generateAudio": True,
                "resolution": "720p",
            },
        }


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
    hosts = ("https://aiplatform.googleapis.com/v1/", "https://us-central1-aiplatform.googleapis.com/v1/")
    allowed = (STUDIO + "/",) if "x-goog-api-key" in headers else hosts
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
            raise Problem(
                f"Google API HTTP {r.status_code}，請核對權限、模型、提示詞及配額"
            )
        return r.json()
    except (requests.RequestException, ValueError):
        raise Problem("連線或回應異常，請核對帳單後再嘗試") from None


PERSONAL_PROJECT = "@personal-gemini"


def validate_personal_key(value):
    key = value.strip() if isinstance(value, str) else ""
    if not re.fullmatch(r"[A-Za-z0-9._-]{20,512}", key):
        raise Problem("請貼上完整 Gemini API 金鑰，不要包含引號、空格或 Bearer。")
    return key


def connect_personal(job, value):
    if job.provider != "studio":
        raise Problem("個人金鑰只適用於 Gemini API。")
    key = validate_personal_key(value)
    if key in job.prompt:
        raise Problem("提示詞包含金鑰，已停止。")
    headers = {"x-goog-api-key": key}
    if not request(STUDIO + "/models/" + job.model, headers).get("name"):
        raise Problem("無法確認模型，請核對這把金鑰的模型權限。")
    return headers


def connect(job, cfg):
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
        url = STUDIO + "/models/" + job.model
    else:
        headers = {
            "Authorization": "Bearer " + cloud("auth", "print-access-token"),
            "x-goog-user-project": project,
        }
        url = (
            "https://"
            + ("us-central1-" if job.seconds else "")
            + "aiplatform.googleapis.com/v1/publishers/google/models/"
            + job.model
        )
    if not request(url, headers).get("name"):
        raise Problem("無法確認模型")
    return headers


def unpack(job, result):
    if not job.seconds:
        for c in result.get("candidates", []):
            for p in c.get("content", {}).get("parts", []):
                if "inlineData" in p and not p.get("thought"):
                    return base64.b64decode(p["inlineData"]["data"], validate=True)
    elif job.provider == "studio":
        for step in result.get("steps", []):
            if step.get("type") == "model_output":
                for p in step.get("content", []):
                    if p.get("type") == "video":
                        return base64.b64decode(p["data"], validate=True)
    else:
        for v in result.get("response", {}).get("videos", []):
            return base64.b64decode(v["bytesBase64Encoded"], validate=True)
    raise Problem("未取得媒體，請檢查內容限制及帳單")


class Library:
    def __init__(self, root=ROOT):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(root / "usage.sqlite", timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("""CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY, created TEXT, project TEXT, model TEXT, spec TEXT,
            estimate REAL, status TEXT, operation TEXT, path TEXT, usage TEXT)""")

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
                "SELECT coalesce(sum(estimate),0) FROM jobs WHERE status != '付款遭拒' AND created LIKE ?",
                (datetime.now().strftime("%Y-%m") + "%",),
            ).fetchone()[0],
            3,
        )

    def recent(self):
        return self.db.execute(
            "SELECT * FROM jobs ORDER BY rowid DESC LIMIT 100"
        ).fetchall()

    def reserve(self, job, project, limit, available, expected_total=None):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            spent = self.total()
            if expected_total is not None and expected_total != spent:
                raise Problem("其他生成任務已變更本月費用，請重新核對餘額。")
            if not (job.required_credit <= available and round(spent + job.required_credit, 4) <= limit):
                raise Problem("超出可用抵免額或本機月預算，已停止")
            uid = uuid.uuid4().hex
            self.db.execute(
                "INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    uid,
                    datetime.now().isoformat(timespec="seconds"),
                    project,
                    job.model,
                    json.dumps(vars(job), ensure_ascii=False),
                    job.estimate,
                    "處理中",
                    "",
                    "",
                    "",
                ),
            )
        return uid

    def update(self, uid, status, operation="", path="", usage=None):
        with self.db:
            self.db.execute(
                "UPDATE jobs SET status=?,operation=?,path=?,usage=? WHERE id=?",
                (status, operation, path, json.dumps(public_data(usage or {})), uid),
            )

    def run(self, job, limit, available, confirmed=False, resume=None,
            expected_total=None, expected_profile=None, personal_key=None):
        if not confirmed and not resume:
            raise Problem("請先核對抵免資格與可用額度")
        personal = personal_key is not None
        if personal:
            if resume or job.provider != "studio":
                raise Problem("不可將 Gemini 個人金鑰用於 Vertex AI。")
            cfg = {"account": PERSONAL_PROJECT, "studio": PERSONAL_PROJECT}
        else:
            cfg = profile(self.root)
        project = cfg[job.provider]
        if not resume:
            if expected_profile is not None and (cfg.get("account"), project) != expected_profile:
                raise Problem("計費帳戶或專案已變更，請關閉並重新開啟生成中心。")
            if not (job.required_credit <= available and round(self.total() + job.required_credit, 4) <= limit):
                raise Problem("餘額或月預算不足，未送出生成要求。")
        op = ""
        if resume:
            row = self.db.execute("SELECT * FROM jobs WHERE id=?", (resume,)).fetchone()
            if (
                not row
                or not row["operation"]
                or row["project"] != project
                or json.loads(row["spec"]) != vars(job)
            ):
                raise Problem("無可續查的任務")
            op = row["operation"]
        headers = connect_personal(job, personal_key) if personal else connect(job, cfg)
        url = job.endpoint.format(project=project)
        uid = resume or self.reserve(job, project, limit, available, expected_total)
        try:
            if not resume:
                result = request(url, headers, job.body())
                if job.seconds and job.provider == "vertex":
                    op = result["name"]
                    self.update(uid, "等待影片", op)
            if op:
                for _ in range(90):
                    result = request(
                        url.split(":predict")[0] + ":fetchPredictOperation",
                        headers,
                        {"operationName": op},
                    )
                    if result.get("done"):
                        break
                    time.sleep(10)
                else:
                    raise Problem("影片仍在處理，稍後從歷史紀錄續查")
            data = unpack(job, result)
            path = self.root / (uid + (".mp4" if job.seconds else ".png"))
            tmp = path.with_suffix(".part")
            try:
                if job.seconds:
                    if (
                        data[4:8] != b"ftyp"
                        or b"moov" not in data
                        or b"mdat" not in data
                    ):
                        raise Problem("影片檔案不完整")
                    tmp.write_bytes(data)
                else:
                    with Image.open(io.BytesIO(data)) as image:
                        image.convert("RGB").save(tmp, "PNG")
                tmp.replace(path)
            finally:
                tmp.unlink(missing_ok=True)
            self.update(
                uid,
                "完成",
                path=str(path),
                usage=None if personal else result.get("usageMetadata", result.get("usage")),
            )
            return str(path)
        except PaymentRejected:
            self.update(uid, "付款遭拒", usage={"httpStatus": 402})
            raise
        except Exception:
            self.update(uid, "可續查" if op else "待核帳", op)
            raise
