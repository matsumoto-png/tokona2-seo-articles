"""県データ → 記事HTMLの組み立てと、公開前チェック。

  python scripts/article.py data/prefs/mie-hotelcleaning.json        # 組み立て＋チェック
  python scripts/article.py --data-only data/prefs/mie-hotelcleaning.json  # 県データだけチェック

チェックに1つでも落ちたら終了コード1。WordPressには一切触らない。
"""
from __future__ import annotations

import argparse
import html as htmlmod
import json
import re
import sys
from pathlib import Path

from common import FIXED_DIR, OUT_DIR, PREFECTURES, ROOT, load_json, short_name

CONFIG = load_json(ROOT / "config.json")

# 県庁所在地（対応エリアの先頭チェック用）
CAPITALS = {
    "北海道": "札幌市", "青森県": "青森市", "岩手県": "盛岡市", "宮城県": "仙台市", "秋田県": "秋田市",
    "山形県": "山形市", "福島県": "福島市", "茨城県": "水戸市", "栃木県": "宇都宮市", "群馬県": "前橋市",
    "埼玉県": "さいたま市", "千葉県": "千葉市", "東京都": "新宿区", "神奈川県": "横浜市", "新潟県": "新潟市",
    "富山県": "富山市", "石川県": "金沢市", "福井県": "福井市", "山梨県": "甲府市", "長野県": "長野市",
    "岐阜県": "岐阜市", "静岡県": "静岡市", "愛知県": "名古屋市", "三重県": "津市", "滋賀県": "大津市",
    "京都府": "京都市", "大阪府": "大阪市", "兵庫県": "神戸市", "奈良県": "奈良市", "和歌山県": "和歌山市",
    "鳥取県": "鳥取市", "島根県": "松江市", "岡山県": "岡山市", "広島県": "広島市", "山口県": "山口市",
    "徳島県": "徳島市", "香川県": "高松市", "愛媛県": "松山市", "高知県": "高知市", "福岡県": "福岡市",
    "佐賀県": "佐賀市", "長崎県": "長崎市", "熊本県": "熊本市", "大分県": "大分市", "宮崎県": "宮崎市",
    "鹿児島県": "鹿児島市", "沖縄県": "那覇市",
}

FORBIDDEN = ["No.1", "No1", "ナンバーワン", "日本一", "業界最安", "最安値", "業界No", "絶対", "100%", "１００％",
             "地域密着", "拠点を構え", "支店"]

REQUIRED_KEYS = ["pref", "slug", "facts", "spots", "trend_topics", "market_types",
                 "intro", "trends", "areas", "summary_lead", "allowed_other_prefs"]


class Problems(list):
    def add(self, msg: str):
        self.append(msg)


def plain_len(paragraphs: list[str]) -> int:
    return sum(len(p) for p in paragraphs)


def strip_tags(s: str) -> str:
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = re.sub(r"<[^>]+>", "", s)
    return htmlmod.unescape(s)


def other_prefs_in(text: str, own: str, allowed: list[str]) -> list[str]:
    """本文に自県以外の都道府県名が出ていないか。長い名前から順に消して誤検知を防ぐ。"""
    found = []
    t = text
    for p in sorted(PREFECTURES, key=len, reverse=True):
        for name in {p, short_name(p)}:
            if len(name) < 2:
                continue
            if name in t:
                if p != own and p not in allowed:
                    found.append(p)
                t = t.replace(name, "　" * len(name))
    return sorted(set(found))


def check_data(d: dict) -> Problems:
    pr = Problems()
    c, L = CONFIG["counts"], CONFIG["length"]
    for k in REQUIRED_KEYS:
        if k not in d:
            pr.add(f"項目がありません: {k}")
    if pr:
        return pr
    pref = d["pref"]
    if pref not in PREFECTURES:
        pr.add(f"都道府県名が正式名称ではありません: {pref}")
        return pr
    if not re.fullmatch(r"[a-z]+-hotelcleaning", d["slug"]):
        pr.add(f"スラッグの形式が違います: {d['slug']}（ローマ字小文字-hotelcleaning）")

    # 数値と出典
    facts = d["facts"]
    for key in ("population", "lodging"):
        f = facts.get(key)
        if not f:
            pr.add(f"必須の数値がありません: {key}")
    for key, f in facts.items():
        if not f:
            continue
        for sub in ("text", "source", "year", "url"):
            if not str(f.get(sub, "")).strip():
                pr.add(f"{key} の {sub} が空です")
        if not str(f.get("url", "")).startswith("https://"):
            pr.add(f"{key} の出典URLが https:// で始まっていません")
        if key == "lodging" and "宿泊旅行統計" not in f.get("source", ""):
            pr.add("延べ宿泊者数の出典は観光庁「宿泊旅行統計調査」にしてください")
        if f.get("text") and f["text"] not in "".join(d["intro"]) + "".join(d["trends"]):
            pr.add(f"{key} の数値「{f.get('text')}」が導入・業界動向の本文にありません")

    def count(name, lo, hi):
        n = len(d[name])
        if not lo <= n <= hi:
            pr.add(f"{name} の数が {n} 個です（{lo}〜{hi}個）")
        if len(set(d[name])) != n:
            pr.add(f"{name} に重複があります")

    count("spots", c["spots_min"], c["spots_max"])
    count("trend_topics", c["trend_topics_min"], c["trend_topics_max"])
    count("market_types", c["market_types_min"], c["market_types_max"])
    count("areas", c["areas_min"], c["areas_max"])

    intro_text = "".join(d["intro"])
    for s in d["spots"]:
        if s not in intro_text:
            pr.add(f"観光地「{s}」が導入の本文にありません")
    trends_text = "".join(d["trends"])
    for m in d["market_types"]:
        if m not in trends_text:
            pr.add(f"市場の分類「{m}」が業界動向の本文にありません")

    n = plain_len(d["intro"])
    if not L["intro_min"] <= n <= L["intro_max"]:
        pr.add(f"導入の文字数が {n} 字です（{L['intro_min']}〜{L['intro_max']}字）")
    n = plain_len(d["trends"])
    if not L["trends_min"] <= n <= L["trends_max"]:
        pr.add(f"業界動向の文字数が {n} 字です（{L['trends_min']}〜{L['trends_max']}字）")
    if not L["summary_lead_min"] <= len(d["summary_lead"]) <= L["summary_lead_max"]:
        pr.add(f"まとめの冒頭段落が {len(d['summary_lead'])} 字です（{L['summary_lead_min']}〜{L['summary_lead_max']}字）")

    # 対応エリア：先頭は県庁所在地、市町村の重複なし
    if d["areas"] and not d["areas"][0].startswith(CAPITALS[pref]):
        pr.add(f"対応エリアの先頭は県庁所在地（{CAPITALS[pref]}）にしてください")
    towns = [t for a in d["areas"] for t in area_towns(a)]
    dup = sorted({t for t in towns if towns.count(t) > 1})
    if dup:
        pr.add(f"対応エリアで市町村が重複しています: {'、'.join(dup)}")

    variable = "".join(d["intro"]) + trends_text + d["summary_lead"] + "".join(d["areas"])
    others = other_prefs_in(variable, pref, d["allowed_other_prefs"])
    if others:
        pr.add(f"他の都道府県名が本文にあります: {'、'.join(others)}（必要なら allowed_other_prefs に理由付きで追加）")
    for w in FORBIDDEN:
        if w in variable:
            pr.add(f"使ってはいけない表現があります: {w}")
    url = d.get("eyecatch_url")
    if url is not None and not str(url).startswith("https://export-download.canva.com/"):
        pr.add("eyecatch_url は Canva から書き出したURL（https://export-download.canva.com/...）にしてください")
    if re.search(r"<[a-zA-Z/]", variable):
        pr.add("県データにHTMLタグが含まれています（文章だけにしてください）")
    return pr


def fill(skel: str, text: str) -> str:
    return skel.replace("{{TEXT}}", htmlmod.escape(text, quote=False))


def source_line(d: dict) -> str:
    """業界動向の最後に置く出典の行（静岡県版の「参照：…」と同じ形）。"""
    seen, items = set(), []
    for f in d["facts"].values():
        if f and f["source"] not in seen:
            seen.add(f["source"])
            items.append(f"{f['source']}（{f['year']}）")
    return "参照：" + "、".join(items)


def area_towns(area: str) -> list[str]:
    """『鳥羽市・志摩市（伊勢志摩・答志島）』→ ['鳥羽市', '志摩市']（かっこ内の見どころは除く）"""
    head = re.split(r"[（(]", area, maxsplit=1)[0]
    return [t.strip() for t in head.split("・") if t.strip()]


def build(d: dict) -> dict:
    fmt = json.loads((FIXED_DIR / "blocks.json").read_text(encoding="utf-8"))
    pref = d["pref"]
    H = CONFIG["headings"]

    def fixed(name: str) -> str:
        return (FIXED_DIR / name).read_text(encoding="utf-8").replace("{{PREF}}", pref)

    parts = []
    parts += [fill(fmt["p"], p) for p in d["intro"]]
    parts.append(fixed("intro_tail.html"))
    parts.append(fill(fmt["h2"], H["h2_trends"].format(pref=pref)))
    parts += [fill(fmt["p"], p) for p in d["trends"]]
    parts.append(fill(fmt["p"], source_line(d)))
    parts.append(fill(fmt["h2"], H["h2_reasons"].format(pref=pref)))
    parts.append(fixed("reasons.html"))
    parts.append(fill(fmt["h2"], H["h2_areas"].format(pref=pref)))
    parts.append(fill(fmt["h3"], H["h3_areas"].format(pref=pref)))
    items = "".join(fill(fmt["li"], a) for a in d["areas"])
    parts.append(fmt["list"].replace("{{ITEMS}}", items))
    parts.append(fill(fmt["h3"], H["h3_types"].format(pref=pref)))
    parts.append(fixed("types.html"))
    parts.append(fill(fmt["h2"], H["h2_summary"].format(pref=pref)))
    parts.append(fill(fmt["p"], d["summary_lead"]))
    parts.append(fixed("summary_tail.html"))
    content = "\n\n".join(parts)
    return {
        "title": CONFIG["title_format"].format(pref=pref),
        "slug": d["slug"],
        "excerpt": CONFIG["meta_description_format"].format(pref=pref),
        "content": content,
    }


def check_article(d: dict, art: dict) -> Problems:
    pr = Problems()
    pref = d["pref"]
    H = CONFIG["headings"]
    expected = [
        ("h2", H["h2_trends"]), ("h2", H["h2_reasons"]),
        *[("h3", x) for x in H["h3_reasons"]],
        ("h2", H["h2_areas"]), ("h3", H["h3_areas"]), ("h3", H["h3_types"]),
        ("h2", H["h2_summary"]),
    ]
    expected = [(lv, t.format(pref=pref)) for lv, t in expected]
    found = [(m.group(1).lower(), strip_tags(m.group(2)).strip())
             for m in re.finditer(r"<(h[1-6])[^>]*>(.*?)</\1>", art["content"], re.S)]
    if found != expected:
        pr.add("見出しが型と一致しません")
        for i in range(max(len(found), len(expected))):
            e = expected[i] if i < len(expected) else None
            f = found[i] if i < len(found) else None
            if e != f:
                pr.add(f"  {i + 1}番目: 型={e} / 記事={f}")
    text = strip_tags(art["content"])
    n = len(re.sub(r"\s", "", text))
    # 基準記事（静岡県版）の文字数 ±15% を合格範囲にする
    ref_len = json.loads((FIXED_DIR / "blocks.json").read_text(encoding="utf-8")).get("reference_length")
    lo, hi = (int(ref_len * 0.85), int(ref_len * 1.15)) if ref_len else (
        CONFIG["length"]["total_min"], CONFIG["length"]["total_max"])
    if not lo <= n <= hi:
        pr.add(f"本文の文字数が {n} 字です（{lo}〜{hi}字）")
    pos = -1
    for t in CONFIG["business_types"]:
        p = text.find(t, pos + 1)
        if p < 0:
            pr.add(f"業態「{t}」が無いか、順番が違います")
        else:
            pos = p
    for fig in CONFIG["company_figures"]:
        if fig not in text:
            pr.add(f"実績の数字「{fig}」がありません")
    if CONFIG["cta_text"] not in text:
        pr.add("CTA文がありません")
    ref = CONFIG["reference_pref"]
    if pref != ref and short_name(ref) in text:
        pr.add(f"基準記事の県名「{short_name(ref)}」が残っています")
    if "{{" in art["content"]:
        pr.add("置き換え漏れ（{{ }}）があります")
    if art["title"] != CONFIG["title_format"].format(pref=pref):
        pr.add("タイトルが型と違います")
    return pr


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--data-only", action="store_true")
    args = ap.parse_args()
    ok = True
    for f in args.files:
        d = load_json(Path(f))
        pr = check_data(d)
        if not pr and not args.data_only:
            if not (FIXED_DIR / "blocks.json").exists():
                pr.add("固定ブロックがまだありません（extract_fixed を先に実行）")
            else:
                art = build(d)
                pr += check_article(d, art)
                OUT_DIR.mkdir(exist_ok=True)
                (OUT_DIR / f"{d['slug']}.html").write_text(art["content"], encoding="utf-8")
                (OUT_DIR / f"{d['slug']}.json").write_text(
                    json.dumps(art, ensure_ascii=False, indent=2), encoding="utf-8")
        if pr:
            ok = False
            print(f"NG {f}")
            for p in pr:
                print("  -", p)
        else:
            print(f"OK {f}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
