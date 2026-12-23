import json
import os
import re
import sys
from datetime import datetime, timezone, timedelta

from playwright.sync_api import sync_playwright

DATA_DIR = "data"
OUTPUT_FILE = os.path.join(DATA_DIR, "pickrates.json")
HISTORY_FILE = os.path.join(DATA_DIR, "history.json")
BASE_URL = "https://apexlegendsstatus.com/game-stats/legends-pick-rates/"

RANKS = {
    "gold": BASE_URL + "Gold",
    "platinum": BASE_URL + "Platinum",
    "diamond": BASE_URL + "Diamond",
    "masters": BASE_URL + "Masterpred",
}

# これより少なければ「取得失敗」とみなす（古いサンプル3体もここで除外）
MIN_LEGENDS = 20


def parse_legends(text):
    """画面の文字から「名前の行 → XX.X% の行」の組を抜き出す（新キャラも自動で対応）"""
    lines = [s.strip() for s in text.split("\n") if s.strip()]
    found = {}
    for name, value in zip(lines, lines[1:]):
        m = re.fullmatch(r"(\d{1,2}(?:\.\d{1,2})?)%", value)
        if m and re.fullmatch(r"[A-Z][A-Za-z' .\-]{1,20}", name):
            found.setdefault(name, float(m.group(1)))

    # 数が足りない・合計が100%から大きくズレる場合は、読み取りミスとして捨てる
    total = sum(found.values())
    if len(found) < MIN_LEGENDS or not 90 <= total <= 110:
        print(f"  抽出結果が不自然です（{len(found)}体 / 合計{total:.1f}%）")
        return None

    ordered = sorted(found.items(), key=lambda x: x[1], reverse=True)
    return [{"rank": i, "legend": n, "rate": r} for i, (n, r) in enumerate(ordered, 1)]


def fetch_all_ranks():
    results = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(locale="en-US")

        for key, url in RANKS.items():
            print(f"取得中: {key} -> {url}")
            results[key] = None
            try:
                res = page.goto(url, wait_until="domcontentloaded", timeout=45000)
                status = res.status if res else None
                if status and status >= 400:
                    print(f"  サイト側がアクセスを受け付けませんでした（HTTP {status}）")
                    continue
                # レジェンドのカードが描画されるまで待つ
                page.wait_for_function(
                    "n => (document.body.innerText.match(/^\\s*\\d{1,2}(\\.\\d+)?%\\s*$/gm) || []).length >= n",
                    arg=MIN_LEGENDS,
                    timeout=45000,
                )
                results[key] = parse_legends(page.inner_text("body"))
                if results[key]:
                    print(f"  成功: {len(results[key])}体")
            except Exception as e:
                print(f"  エラー: {e}")
                try:
                    print(f"  ページ名: {page.title()}")
                except Exception:
                    pass
            page.wait_for_timeout(3000)  # 相手サーバーへの配慮で少し間を空ける

        browser.close()

    # 2つのランク帯が完全に同じ数字なら、絞り込みが効いていないので失敗扱い
    seen = {}
    for key, rows in results.items():
        if not rows:
            continue
        signature = tuple((r["legend"], r["rate"]) for r in rows)
        if signature in seen:
            print(f"  {key} と {seen[signature]} が同一データのため {key} を破棄します")
            results[key] = None
        else:
            seen[signature] = key
    return results


def load_previous():
    try:
        with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        print(f"前回データなし: {e}")
        return {}


def build_output(prev, fetched, now):
    """新旧データをまとめる。出せない場合は None（ファイルを書き換えない）"""
    today = now.strftime("%Y-%m-%d")
    out = {
        "updated_at": now.strftime("%Y-%m-%d %H:%M JST"),
        "status": "ok",
        "source": "Apex Legends Status (https://apexlegendsstatus.com)",
        "ranks": {},
        "data_dates": {},
        "baseline": {},
        "baseline_dates": {},
    }

    if not any(fetched.values()):
        return None

    for key in RANKS:
        old = prev.get("ranks", {}).get(key) or []
        if len(old) < MIN_LEGENDS:
            old = []
        old_date = prev.get("data_dates", {}).get(key)
        base = prev.get("baseline", {}).get(key, {})
        base_date = prev.get("baseline_dates", {}).get(key)
        rows = fetched.get(key)

        if rows:
            # 日付が変わったときだけ比較元を入れ替える（同じ日の再実行で前日比が消えない）
            if old and old_date != today:
                base = {r["legend"]: {"rank": r["rank"], "rate": r["rate"]} for r in old}
                base_date = old_date
            for r in rows:
                b = base.get(r["legend"])
                r["rank_diff"] = b["rank"] - r["rank"] if b else 0
                r["rate_diff"] = round(r["rate"] - b["rate"], 2) if b else 0.0
            out["ranks"][key] = rows
            out["data_dates"][key] = today
        elif old:
            print(f"警告: {key} は前回データを保持します")
            out["status"] = "partial_or_fallback"
            out["ranks"][key] = old
            out["data_dates"][key] = old_date
        else:
            print(f"{key} は今回も前回も実データがありません")
            return None

        out["baseline"][key] = base
        out["baseline_dates"][key] = base_date
    return out


def load_history():
    # ファイルが壊れている場合はここで止める（過去の記録を空で上書きしないため）
    if not os.path.exists(HISTORY_FILE):
        return {}
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def add_history(history, out):
    """今日実際に取得できたランク帯だけを「日付 → キャラ → ピック率」で記録する"""
    today = out["updated_at"][:10]
    for key, rows in out["ranks"].items():
        if out["data_dates"][key] == today:
            history.setdefault(key, {})[today] = {r["legend"]: r["rate"] for r in rows}
    return history


def build_highlights(history, out):
    """「今週の注目」用のデータ。材料がそろわない項目は入れない"""
    today = out["updated_at"][:10]
    day = datetime.strptime(today, "%Y-%m-%d")
    result = {"gap": None, "weekly": {}}

    # ゴールドとマスター帯で差が一番大きいキャラ
    if all(out["data_dates"][k] == today for k in ("gold", "masters")):
        gold = history["gold"][today]
        masters = history["masters"][today]
        common = [n for n in gold if n in masters]
        if common:
            name = max(common, key=lambda n: abs(masters[n] - gold[n]))
            result["gap"] = {"legend": name, "gold": gold[name], "masters": masters[name]}

    # 7日前との比較（その日が失敗していたら、最大10日前までさかのぼる）
    for key, days in history.items():
        if today not in days:
            continue
        since = next((d for d in ((day - timedelta(n)).strftime("%Y-%m-%d") for n in range(7, 11)) if d in days), None)
        if since is None:
            continue
        diffs = {n: round(r - days[since][n], 2) for n, r in days[today].items() if n in days[since]}
        if not diffs:
            continue
        week = {"since": since}
        up = max(diffs, key=diffs.get)
        down = min(diffs, key=diffs.get)
        if diffs[up] > 0:
            week["up"] = {"legend": up, "diff": diffs[up]}
        if diffs[down] < 0:
            week["down"] = {"legend": down, "diff": diffs[down]}
        result["weekly"][key] = week
    return result


def save_json(path, data, **options):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, **options)
    os.replace(tmp, path)


def main():
    now = datetime.now(timezone(timedelta(hours=9)))
    fetched = fetch_all_ranks()
    out = build_output(load_previous(), fetched, now)

    if out is None:
        print("取得失敗のため、データは書き換えずに終了します")
        sys.exit(1)  # 赤×にしてGitHubから通知が届くようにする

    history = add_history(load_history(), out)
    out["highlights"] = build_highlights(history, out)
    os.makedirs(DATA_DIR, exist_ok=True)
    save_json(OUTPUT_FILE, out, indent=2)
    save_json(HISTORY_FILE, history, separators=(",", ":"))
    print(f"完了: {OUTPUT_FILE}（{out['status']}）")


if __name__ == "__main__":
    main()
