"""組み立てとチェックの試験（合成データのみ。WordPressには触らない）。

  python tests/test_pipeline.py
"""
import copy
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import article  # noqa: E402
import common  # noqa: E402
import extract_fixed  # noqa: E402

# 試験用の県データ（数値・URLは架空）
SAMPLE = {
    "pref": "三重県",
    "slug": "mie-hotelcleaning",
    "facts": {
        "population": {"text": "約170万人", "source": "試験用", "year": "2025年", "url": "https://example.com/pop"},
        "lodging": {"text": "約900万人泊", "source": "観光庁「宿泊旅行統計調査」", "year": "2024年",
                    "url": "https://example.com/lodging"},
        "tourists": None,
    },
    "spots": ["伊勢神宮", "鳥羽", "志摩", "熊野古道", "鈴鹿"],
    "trend_topics": ["a", "b", "c"],
    "market_types": ["都市型ビジネス", "観光リゾート", "温泉旅館"],
    "intro": ["三重県は人口約170万人、延べ宿泊者数は約900万人泊。伊勢神宮、鳥羽、志摩、熊野古道、鈴鹿などがあります。" + "あ" * 180],
    "trends": ["市場は都市型ビジネス、観光リゾート、温泉旅館に分かれます。" + "い" * 470],
    "areas": ["津市", "四日市市", "伊勢市", "鳥羽市・志摩市", "鈴鹿市・亀山市", "松阪市", "名張市・伊賀市"],
    "summary_lead": "三重県は近畿・中部の結節点にある宿泊市場です。" + "う" * 90,
    "allowed_other_prefs": [],
}

fails = 0


def expect(name, cond):
    global fails
    print(("OK  " if cond else "NG  ") + name)
    if not cond:
        fails += 1


with tempfile.TemporaryDirectory() as tmp:
    fixed = Path(tmp) / "fixed"
    for mod in (common, article, extract_fixed):
        mod.FIXED_DIR = fixed
    sys.argv = ["x", "--file", str(ROOT / "tests/fixtures/sample_reference_raw.html")]
    expect("固定ブロックの抽出", extract_fixed.main() == 0)
    expect("静岡県名の置き換え", "静岡" not in (fixed / "reasons.html").read_text())

    d = copy.deepcopy(SAMPLE)
    expect("県データのチェック（正常）", not article.check_data(d))
    art = article.build(d)
    pr = article.check_article(d, art)
    print("    ", list(pr))
    expect("記事のチェック（正常）", not pr)

    bad = copy.deepcopy(SAMPLE); bad["areas"][3] = "鳥羽市・津市"
    expect("エリア重複を検出", any("重複" in p for p in article.check_data(bad)))
    bad = copy.deepcopy(SAMPLE); bad["trends"][0] += "愛知県からも近い"
    expect("他県名の混入を検出", any("他の都道府県" in p for p in article.check_data(bad)))
    bad = copy.deepcopy(SAMPLE); bad["facts"]["population"]["url"] = ""
    expect("出典URL無しを検出", any("url" in p for p in article.check_data(bad)))
    bad = copy.deepcopy(SAMPLE); bad["intro"][0] = bad["intro"][0].replace("約900万人泊", "多く")
    expect("本文に無い数値を検出", any("本文にありません" in p for p in article.check_data(bad)))
    bad = copy.deepcopy(SAMPLE); bad["intro"][0] += "日本一"
    expect("禁止表現を検出", any("使ってはいけない" in p for p in article.check_data(bad)))
    art2 = dict(art); art2["content"] = art["content"].replace("<h3", "<h4", 1).replace("</h3>", "</h4>", 1)
    expect("見出しのずれを検出", any("見出し" in p for p in article.check_article(d, art2)))
    bad = copy.deepcopy(SAMPLE); bad["areas"][3] = "鳥羽市（津市寄りの海岸）"
    expect("かっこ内の地名は重複扱いしない", not any("重複" in p for p in article.check_data(bad)))
    expect("出典の行を自動で作る", "参照：試験用（2025年）、観光庁「宿泊旅行統計調査」（2024年）" in art["content"])
    expect("東京都の『京都』誤検知なし",
           article.other_prefs_in("東京都から", "東京都", []) == [])

print("失敗", fails)
sys.exit(1 if fails else 0)
