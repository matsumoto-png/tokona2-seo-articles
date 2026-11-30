"""WordPress への操作（GitHub Actions から実行）。

  python scripts/wp_ops.py ping      # 接続確認（読み取りのみ）
  python scripts/wp_ops.py drafts    # 県データ → 下書き登録（公開済み・予約済みの記事には触らない）
  python scripts/wp_ops.py schedule  # 「レビュー待ち」にした下書き → 毎朝9:00の予約投稿に
  python scripts/wp_ops.py verify    # 予約時刻を過ぎた記事が公開されたか確認し、漏れていれば公開

安全のための決まり:
  - このシステムが作った記事（queue.json に post_id がある記事）以外は変更しない
  - 公開済みの記事は変更しない
  - 削除は一切しない
  - 問題があれば終了コード1（GitHub からメールで通知が届く）
"""
from __future__ import annotations

import sys
import urllib.request
from datetime import datetime, timedelta, timezone

from article import build, check_article, check_data
from common import PREFS_DIR, QUEUE, ROOT, WP, WPError, load_json, save_json

CONFIG = load_json(ROOT / "config.json")
JST = timezone(timedelta(hours=9))
OWNER = "matsumoto-png"


def now_jst() -> datetime:
    return datetime.now(JST)


def load_queue() -> dict:
    return load_json(QUEUE)


def entry_for(q: dict, slug: str) -> dict | None:
    return next((e for e in q["items"] if e.get("slug") == slug), None)


def cmd_ping(wp: WP) -> int:
    ref = wp.public_post(CONFIG["reference_slug"])
    print("基準記事（公開側）:", ref["id"] if ref else "見つかりません",
          "カテゴリ:", ref.get("categories") if ref else "-")
    if not (wp.user and wp.app_password):
        print("認証情報が未設定のため、ここまで（読み取りのみ）")
        return 0
    me = wp.me()
    print("認証OK:", me.get("slug"), "権限:", ",".join(me.get("roles", [])))
    raw = wp.find_post_by_slug(CONFIG["reference_slug"])
    print("基準記事の原文:", "取得できる" if raw and raw.get("content", {}).get("raw") else "取得できない（権限不足）")
    return 0


def cmd_drafts(wp: WP) -> int:
    q = load_queue()
    if not any(e["status"] == "ready" for e in q["items"]):
        print("登録待ち（ready）の県はありません")
        return 0
    cats = wp.reference_categories(CONFIG["reference_slug"])
    author = wp.reference_author(CONFIG["reference_slug"])
    problems, done, created = [], 0, []
    for e in q["items"]:
        if done >= CONFIG["max_drafts_per_run"]:
            break
        # ready だけを扱う（登録済みの下書きを勝手に上書きしないため。
        # 修正して出し直すときは status を ready に戻す）
        if e["status"] != "ready":
            continue
        path = PREFS_DIR / f"{e['slug']}.json"
        if not path.exists():
            continue
        d = load_json(path)
        pr = check_data(d)
        art = None
        if not pr:
            art = build(d)
            pr += check_article(d, art)
        if pr:
            problems.append(f"{e['pref']}: " + " / ".join(pr))
            e["status"], e["note"] = "blocked", "チェック不合格: " + " / ".join(pr)[:300]
            continue
        # アイキャッチ（Canvaから書き出した画像のURLがあれば、メディアに上げて設定）
        media_id = e.get("eyecatch_media_id")
        if d.get("eyecatch_url") and not media_id:
            try:
                req = urllib.request.Request(d["eyecatch_url"], headers={"User-Agent": "tokona2-seo-articles/1.0"})
                with urllib.request.urlopen(req, timeout=120) as r:
                    img = r.read()
                if len(img) < 10_000 or not (img[:8] == b"\x89PNG\r\n\x1a\n" or img[:3] == b"\xff\xd8\xff"):
                    raise ValueError("画像ではないファイルです")
                ext = "png" if img[:4] == b"\x89PNG" else "jpg"
                media = wp.upload_media(img, f"{e['slug']}.{ext}",
                                        alt=f"{d['pref']}のホテル清掃はtokonatsuにお任せください",
                                        title=f"アイキャッチ {d['pref']}")
                media_id = media["id"]
                e["eyecatch_media_id"] = media_id
            except Exception as ex:  # 画像は無くても下書きは作る（確認時に気づける）
                problems.append(f"{e['pref']}: アイキャッチを設定できませんでした（{ex}）")
        existing = wp.find_post_by_slug(e["slug"])
        body = {"title": art["title"], "slug": art["slug"], "content": art["content"],
                "excerpt": art["excerpt"], "status": "draft", "categories": cats,
                "author": author}
        if media_id:
            body["featured_media"] = media_id
        if existing:
            if existing["id"] != e.get("post_id") or existing["status"] not in ("draft", "pending"):
                problems.append(f"{e['pref']}: 同じスラッグの記事が既にあります（ID {existing['id']}、"
                                f"状態 {existing['status']}）。触りません")
                e["status"], e["note"] = "blocked", "スラッグ重複"
                continue
            if existing["status"] == "pending":
                continue  # 承認済み。schedule に任せる
            post = wp.update_post(existing["id"], body)
        else:
            post = wp.create_post(body)
        e.update(status="draft", post_id=post["id"], note="",
                 preview=f"{wp.base}/?p={post['id']}&preview=true",
                 edit=f"{wp.base}/wp-admin/post.php?post={post['id']}&action=edit")
        done += 1
        created.append({"pref": e["pref"], "id": post["id"], "edit": e["edit"], "preview": e["preview"],
                        "eyecatch": bool(media_id)})
        print(f"下書き登録: {e['pref']} (ID {post['id']})")
    save_json(QUEUE, q)
    write_notice(created, problems)
    for p in problems:
        print("NG", p)
    return 1 if problems else 0


def write_notice(created: list[dict], problems: list[str]) -> None:
    """確認依頼の文面を build/notice.md に書く（ワークフローがGitHubのIssueにし、メールで届く）。"""
    if not created:
        return
    names = "・".join(c["pref"] for c in created)
    lines = [
        f"@{OWNER} 様",
        "",
        f"下書きを{len(created)}本登録しました。内容を確認して、問題がなければ **「レビュー待ち」にして保存** してください。",
        "（毎日8:00と20:00に、レビュー待ちの記事を空いている日の朝9:00の予約投稿にします）",
        "",
        "| 県 | 確認（プレビュー） | 編集画面（ここでレビュー待ちに） | アイキャッチ |",
        "|---|---|---|---|",
    ]
    for c in created:
        lines.append(f"| {c['pref']} | [プレビュー]({c['preview']}) | [編集画面]({c['edit']}) | "
                     f"{'あり' if c['eyecatch'] else '**なし（要確認）**'} |")
    lines += ["", "**レビュー待ちにする手順**",
              "1. 編集画面を開く",
              "2. 右側の「投稿」タブ →「ステータス」の「下書き」を押す",
              "3. 「レビュー待ち」を選び、右上の保存ボタンを押す（「公開」は押さない）",
              "",
              "直してほしいところがあれば、このIssueにコメントするか、Claudeに伝えてください。"]
    if problems:
        lines += ["", "**登録できなかった県**"] + [f"- {p}" for p in problems]
    (ROOT / "build").mkdir(exist_ok=True)
    (ROOT / "build" / "notice_title.txt").write_text(
        f"【確認のお願い】下書き{len(created)}本（{names}）", encoding="utf-8")
    (ROOT / "build" / "notice.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def next_free_slot(q: dict, now: datetime) -> datetime:
    hh, mm = map(int, CONFIG["publish_time_jst"].split(":"))
    taken = {e["publish_date"] for e in q["items"] if e.get("publish_date")}
    day = now.date()
    slot = datetime(day.year, day.month, day.day, hh, mm, tzinfo=JST)
    if slot - now < timedelta(minutes=20):
        slot += timedelta(days=1)
    while slot.strftime("%Y-%m-%d") in taken:
        slot += timedelta(days=1)
    return slot


def cmd_schedule(wp: WP) -> int:
    q = load_queue()
    problems = []
    for e in q["items"]:
        if e["status"] != "draft" or not e.get("post_id"):
            continue
        post = wp.get_post(e["post_id"])
        if post["status"] != "pending":
            continue  # まだ承認されていない
        slot = next_free_slot(q, now_jst())
        res = wp.update_post(e["post_id"], {
            "status": "future",
            "date": slot.strftime("%Y-%m-%dT%H:%M:%S"),
            "date_gmt": slot.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")})
        if res["status"] != "future":
            problems.append(f"{e['pref']}: 予約にできませんでした（状態 {res['status']}）")
            continue
        e.update(status="scheduled", publish_date=slot.strftime("%Y-%m-%d"))
        print(f"予約: {e['pref']} → {slot:%Y-%m-%d %H:%M}")
    save_json(QUEUE, q)
    for p in problems:
        print("NG", p)
    return 1 if problems else 0


def is_public(url: str) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "tokona2-seo-articles/1.0"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status == 200
    except Exception:
        return False


def cmd_verify(wp: WP) -> int:
    q = load_queue()
    hh, mm = map(int, CONFIG["publish_time_jst"].split(":"))
    now = now_jst()
    problems = []
    for e in q["items"]:
        if e["status"] != "scheduled":
            continue
        y, m, d = map(int, e["publish_date"].split("-"))
        due = datetime(y, m, d, hh, mm, tzinfo=JST)
        if now < due + timedelta(minutes=10):
            continue
        post = wp.get_post(e["post_id"])
        if post["status"] == "future":
            post = wp.update_post(e["post_id"], {"status": "publish"})
            e["note"] = "予約が実行されなかったため自動で公開"
            print(f"予約漏れを公開: {e['pref']}")
        if post["status"] != "publish":
            problems.append(f"{e['pref']}: 公開されていません（状態 {post['status']}）")
            continue
        if not is_public(post["link"]):
            problems.append(f"{e['pref']}: 公開URLが表示できません {post['link']}")
            continue
        e.update(status="published", url=post["link"])
        print(f"公開確認: {e['pref']} {post['link']}")
    save_json(QUEUE, q)
    for p in problems:
        print("NG", p)
    return 1 if problems else 0


def cmd_fix_author(wp: WP) -> int:
    """このシステムが作った未公開の記事（下書き・予約）の投稿者を、基準記事と同じにする。"""
    q = load_queue()
    author = wp.reference_author(CONFIG["reference_slug"])
    for e in q["items"]:
        if e.get("post_id") and e["status"] in ("draft", "scheduled"):
            post = wp.get_post(e["post_id"])
            if post["status"] in ("draft", "pending", "future") and post["author"] != author:
                wp.update_post(e["post_id"], {"author": author})
                print(f"投稿者を変更: {e['pref']} (ID {e['post_id']})")
    return 0


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    fn = {"ping": cmd_ping, "drafts": cmd_drafts, "schedule": cmd_schedule,
          "verify": cmd_verify, "fix-author": cmd_fix_author}.get(cmd)
    if not fn:
        print(__doc__)
        return 2
    try:
        return fn(WP())
    except WPError as ex:
        print("NG WordPressエラー:", ex)
        return 1


if __name__ == "__main__":
    sys.exit(main())
