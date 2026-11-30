"""静岡県版（基準記事）の本文から固定ブロックを取り出す。

最初に1回だけ実行し、結果を人が確認してからコミットする。
  python scripts/extract_fixed.py                 # WordPress から取得（要認証）
  python scripts/extract_fixed.py --file raw.html # 手元のファイルから

出力: template/fixed/
  intro_tail.html    導入の2段落目以降（読者への呼びかけ）
  reasons.html       「選ばれる理由」H2の本文〜H3×4（見出しH2は含めない）
  types.html         「業態・部屋数」H3の本文（見出しH3は含めない）
  summary_tail.html  「まとめ」の2段落目以降（CTA・バナー含む）
  blocks.json        見出し・段落・リストのブロックの書式（見た目を揃えるため）
  reference_raw.html 取得した原文（確認用）
県名は {{PREF}} に置き換える。
"""
from __future__ import annotations

import argparse
import json
import re
import sys

from common import FIXED_DIR, PREFECTURES, ROOT, WP, load_json

CONFIG = load_json(ROOT / "config.json")

BLOCK_RE = re.compile(r"<!-- wp:(?P<name>[a-z0-9/-]+)(?P<attrs> \{.*?\})? (?P<self>/)?-->", re.S)


def split_top_blocks(raw: str) -> list[dict]:
    """Gutenberg のトップレベルブロックに分割する（入れ子は外側ごと1つ）。"""
    blocks, pos, depth, start, name = [], 0, 0, None, None
    token = re.compile(r"<!-- (/)?wp:([a-z0-9/-]+)(?: \{.*?\})? ?(/)?-->", re.S)
    for m in token.finditer(raw):
        closing, bname, selfclose = m.group(1), m.group(2), m.group(3)
        if depth == 0:
            if closing:
                continue
            if selfclose:
                blocks.append({"name": bname, "html": raw[m.start():m.end()]})
                continue
            start, name, depth = m.start(), bname, 1
        else:
            if selfclose:
                continue
            if closing:
                depth -= 1
                if depth == 0:
                    blocks.append({"name": name, "html": raw[start:m.end()]})
            else:
                depth += 1
    return blocks


def heading_level(block: dict) -> int | None:
    if block["name"] != "heading":
        return None
    m = re.search(r"<h([1-6])", block["html"])
    return int(m.group(1)) if m else None


def text_of(html: str) -> str:
    return re.sub(r"<[^>]+>", "", re.sub(r"<!--.*?-->", "", html, flags=re.S)).strip()


def to_template(html: str, pref: str) -> str:
    return html.replace(pref, "{{PREF}}")


def skeleton(block_html: str, inner_text: str) -> str:
    """ブロックの文字部分を {{TEXT}} に置き換えて書式だけ残す。"""
    i = block_html.find(inner_text)
    if i < 0:
        raise ValueError("書式の抽出に失敗: " + inner_text[:30])
    return block_html[:i] + "{{TEXT}}" + block_html[i + len(inner_text):]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file")
    args = ap.parse_args()

    pref = CONFIG["reference_pref"]
    if args.file:
        raw = open(args.file, encoding="utf-8").read()
    else:
        post = WP().find_post_by_slug(CONFIG["reference_slug"])
        if not post:
            print("基準記事が見つかりません", file=sys.stderr)
            return 1
        raw = post["content"]["raw"]

    blocks = split_top_blocks(raw)
    h = {k: v.format(pref=pref) for k, v in CONFIG["headings"].items() if isinstance(v, str)}

    def find_heading(text: str, level: int) -> int:
        for i, b in enumerate(blocks):
            if heading_level(b) == level and text_of(b["html"]) == text:
                return i
        raise SystemExit(f"見出しが見つかりません: H{level}「{text}」")

    i_trends = find_heading(h["h2_trends"], 2)
    i_reasons = find_heading(h["h2_reasons"], 2)
    i_areas = find_heading(h["h2_areas"], 2)
    i_areas_h3 = find_heading(h["h3_areas"], 3)
    i_types = find_heading(h["h3_types"], 3)
    i_summary = find_heading(h["h2_summary"], 2)
    order = [i_trends, i_reasons, i_areas, i_areas_h3, i_types, i_summary]
    if order != sorted(order):
        raise SystemExit("見出しの順番が想定と違います")

    def join(a: int, b: int) -> str:
        return "\n\n".join(x["html"] for x in blocks[a:b])

    # 導入：1段落目は県ごと、2段落目以降（読者への呼びかけ）は固定
    intro_blocks = blocks[:i_trends]
    if len(intro_blocks) < 2:
        raise SystemExit("導入の段落が想定より少ないです")
    intro_tail = "\n\n".join(x["html"] for x in intro_blocks[1:])
    reasons = join(i_reasons + 1, i_areas)
    types = join(i_types + 1, i_summary)
    summary_blocks = blocks[i_summary + 1:]
    if not summary_blocks or summary_blocks[0]["name"] != "paragraph":
        raise SystemExit("まとめの1段落目が段落ではありません")
    summary_tail = "\n\n".join(x["html"] for x in summary_blocks[1:])

    # 書式（見出し・段落・リスト）
    h2 = blocks[i_trends]
    h3 = blocks[i_areas_h3]
    para = next(b for b in blocks[i_trends + 1:i_reasons] if b["name"] == "paragraph")
    lst = next((b for b in blocks[i_areas_h3 + 1:i_types] if b["name"] == "list"), None)
    if lst is None:
        raise SystemExit("対応エリアのリストが見つかりません")
    li = re.search(r"<!-- wp:list-item.*?<!-- /wp:list-item -->", lst["html"], re.S)
    if li:  # WordPress 6.1以降の形式
        li_html = li.group(0)
        li_text = text_of(li_html)
        list_skel = lst["html"][:li.start()] + "{{ITEMS}}" + lst["html"][
            lst["html"].rfind("<!-- /wp:list-item -->") + len("<!-- /wp:list-item -->"):]
    else:   # 古い形式（<li>のみ）
        m = re.search(r"<li>(.*?)</li>", lst["html"], re.S)
        li_html, li_text = m.group(0), m.group(1)
        last = lst["html"].rfind("</li>") + len("</li>")
        list_skel = lst["html"][:m.start()] + "{{ITEMS}}" + lst["html"][last:]

    fmt = {
        "h2": skeleton(h2["html"], text_of(h2["html"])),
        "h3": skeleton(h3["html"], text_of(h3["html"])),
        "p": skeleton(para["html"], text_of(para["html"])),
        "list": list_skel,
        "li": skeleton(li_html, li_text),
        "reference_length": len(re.sub(r"\s", "", text_of(raw))),
    }

    FIXED_DIR.mkdir(parents=True, exist_ok=True)
    (FIXED_DIR / "reference_raw.html").write_text(raw, encoding="utf-8")
    (FIXED_DIR / "intro_tail.html").write_text(to_template(intro_tail, pref), encoding="utf-8")
    (FIXED_DIR / "reasons.html").write_text(to_template(reasons, pref), encoding="utf-8")
    (FIXED_DIR / "types.html").write_text(to_template(types, pref), encoding="utf-8")
    (FIXED_DIR / "summary_tail.html").write_text(to_template(summary_tail, pref), encoding="utf-8")
    (FIXED_DIR / "blocks.json").write_text(json.dumps(fmt, ensure_ascii=False, indent=2) + "\n",
                                           encoding="utf-8")

    # 固定ブロックに他県名・基準県の地名が残っていないか（人の確認用に表示）
    leftovers = []
    for name in ("intro_tail.html", "reasons.html", "types.html", "summary_tail.html"):
        txt = text_of((FIXED_DIR / name).read_text(encoding="utf-8"))
        for p in PREFECTURES:
            if p[:-1] in txt and p != "北海道":
                leftovers.append(f"{name}: 「{p[:-1]}」")
    print("固定ブロックを書き出しました:", FIXED_DIR)
    if leftovers:
        print("要確認（県名らしき語が残っています）:")
        for x in leftovers:
            print("  -", x)
    return 0


if __name__ == "__main__":
    sys.exit(main())
