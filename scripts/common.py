"""共通: 都道府県マスター、パス、WordPress REST クライアント。

外部ライブラリは使わない（GitHub Actions でも手元でも同じ動きにするため）。
"""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PREFS_DIR = DATA / "prefs"          # 県データ（Claudeが作る）
QUEUE = DATA / "queue.json"         # 投稿の状態管理（このファイルが正）
TEMPLATE_DIR = ROOT / "template"
FIXED_DIR = TEMPLATE_DIR / "fixed"  # 固定ブロック（静岡県版から抽出）
OUT_DIR = ROOT / "build"            # 組み立てた記事（コミットしない）

# 47都道府県（JIS順）
PREFECTURES = [
    "北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県",
    "茨城県", "栃木県", "群馬県", "埼玉県", "千葉県", "東京都", "神奈川県",
    "新潟県", "富山県", "石川県", "福井県", "山梨県", "長野県", "岐阜県",
    "静岡県", "愛知県", "三重県", "滋賀県", "京都府", "大阪府", "兵庫県",
    "奈良県", "和歌山県", "鳥取県", "島根県", "岡山県", "広島県", "山口県",
    "徳島県", "香川県", "愛媛県", "高知県", "福岡県", "佐賀県", "長崎県",
    "熊本県", "大分県", "宮崎県", "鹿児島県", "沖縄県",
]


def short_name(pref: str) -> str:
    """『三重県』→『三重』。北海道はそのまま。本文の混入チェックに使う。"""
    if pref == "北海道":
        return pref
    return pref[:-1]


def load_json(path: Path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


class WPError(RuntimeError):
    pass


class WP:
    """WordPress REST API。

    tokona2.com では /wp-json/ が外部から塞がれているため、
    必ず ?rest_route= 形式で呼ぶ。
    """

    def __init__(self, base: str | None = None, user: str | None = None,
                 app_password: str | None = None):
        self.base = (base or os.environ.get("WP_BASE_URL", "https://tokona2.com")).rstrip("/")
        self.user = user or os.environ.get("WP_USER", "")
        self.app_password = app_password or os.environ.get("WP_APP_PASSWORD", "")

    def _url(self, route: str, params: dict | None = None) -> str:
        q = {"rest_route": route}
        if params:
            q.update(params)
        return f"{self.base}/?{urllib.parse.urlencode(q)}"

    def request(self, method: str, route: str, params: dict | None = None,
                body: dict | None = None, auth: bool = True):
        data = None
        headers = {"Accept": "application/json",
                   "User-Agent": "tokona2-seo-articles/1.0"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        if auth:
            if not (self.user and self.app_password):
                raise WPError("WP_USER / WP_APP_PASSWORD が設定されていません")
            token = base64.b64encode(f"{self.user}:{self.app_password}".encode()).decode()
            headers["Authorization"] = f"Basic {token}"
        req = urllib.request.Request(self._url(route, params), data=data,
                                     headers=headers, method=method)
        # 読み取り（GET）は通信の一時的な失敗に備えて3回まで試す。
        # 書き込みは二重登録を避けるため1回だけ（失敗したら次回の実行で拾う）。
        attempts = 3 if method == "GET" else 1
        for i in range(attempts):
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")[:500]
                raise WPError(f"{method} {route} -> HTTP {e.code}: {detail}") from None
            except (urllib.error.URLError, TimeoutError) as e:
                if i == attempts - 1:
                    raise WPError(f"{method} {route} -> 通信エラー: {e}") from None
                time.sleep(20 * (i + 1))

    # --- よく使う操作 ---
    def me(self):
        return self.request("GET", "/wp/v2/users/me", {"context": "edit"})

    def find_post_by_slug(self, slug: str):
        """全ステータス（下書き・予約・公開）から slug で探す。"""
        res = self.request("GET", "/wp/v2/posts", {
            "slug": slug, "status": "publish,future,draft,pending,private",
            "context": "edit"})
        return res[0] if res else None

    def get_post(self, post_id: int):
        return self.request("GET", f"/wp/v2/posts/{post_id}", {"context": "edit"})

    def create_post(self, body: dict):
        return self.request("POST", "/wp/v2/posts", body=body)

    def update_post(self, post_id: int, body: dict):
        return self.request("POST", f"/wp/v2/posts/{post_id}", body=body)

    def upload_media(self, data: bytes, filename: str, alt: str, title: str) -> dict:
        """画像をメディアライブラリに上げる。"""
        if not (self.user and self.app_password):
            raise WPError("WP_USER / WP_APP_PASSWORD が設定されていません")
        token = base64.b64encode(f"{self.user}:{self.app_password}".encode()).decode()
        ctype = "image/png" if filename.endswith(".png") else "image/jpeg"
        req = urllib.request.Request(self._url("/wp/v2/media"), data=data, method="POST", headers={
            "Authorization": f"Basic {token}", "Content-Type": ctype,
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Accept": "application/json", "User-Agent": "tokona2-seo-articles/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                media = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise WPError(f"画像のアップロード失敗 HTTP {e.code}: {e.read().decode('utf-8','replace')[:300]}") from None
        self.request("POST", f"/wp/v2/media/{media['id']}", body={"alt_text": alt, "title": title})
        return media

    def public_post(self, slug: str):
        res = self.request("GET", "/wp/v2/posts", {"slug": slug}, auth=False)
        return res[0] if res else None

    def reference_author(self, slug: str) -> int:
        """基準記事（静岡県版）と同じ投稿者（松本様）にする。「この記事を書いた人」に出るため。"""
        post = self.public_post(slug)
        if not post or not post.get("author"):
            raise WPError(f"基準記事 {slug} の投稿者が取得できません")
        return post["author"]

    def reference_categories(self, slug: str) -> list[int]:
        """基準記事（静岡県版）と同じカテゴリを使う。"""
        post = self.public_post(slug)
        if not post or not post.get("categories"):
            raise WPError(f"基準記事 {slug} のカテゴリが取得できません")
        return post["categories"]
