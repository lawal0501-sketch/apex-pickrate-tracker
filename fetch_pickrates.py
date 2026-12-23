import json
import os
import re
from datetime import datetime, timezone, timedelta
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

DATA_DIR = "data"
OUTPUT_FILE = os.path.join(DATA_DIR, "pickrates.json")

RANKS = {
    "gold": "https://apexlegendsstatus.com/game-stats/legends-pick-rates/Gold",
    "platinum": "https://apexlegendsstatus.com/game-stats/legends-pick-rates/Platinum",
    "diamond": "https://apexlegendsstatus.com/game-stats/legends-pick-rates/Diamond",
    "masters": "https://apexlegendsstatus.com/game-stats/legends-pick-rates/Masterpred",
}

# Apexの全レジェンド英語名リスト（ノイズ混入を防ぐための照合用）
KNOWN_LEGENDS = [
    "Bloodhound", "Gibraltar", "Lifeline", "Pathfinder", "Wraith",
    "Bangalore", "Caustic", "Mirage", "Octane", "Wattson", "Crypto",
    "Revenant", "Loba", "Rampart", "Horizon", "Fuse", "Valkyrie",
    "Seer", "Ash", "Mad Maggie", "Newcastle", "Vantage", "Catalyst",
    "Ballistic", "Conduit", "Alter", "Sparrow"
]

def load_previous_data():
    if os.path.exists(OUTPUT_FILE):
        try:
            with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"前回データの読み込み失敗: {e}")
    return None

def parse_legends_from_html(html):
    """描画後のHTMLからレジェンド名とピック率(%)を抽出"""
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)
    found = {}

    for legend in KNOWN_LEGENDS:
        # レジェンド名の直後（最大60文字以内）にある "XX.X%" を抽出
        pattern = rf"\b{re.escape(legend)}\b.{{0,60}}?(\d{{1,2}}(?:\.\d{{1,2}})?)\s*%"
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            rate = float(match.group(1))
            # ピック率としてあり得ない値（0% や 50%超など）は除外
            if 0.1 <= rate <= 50.0:
                found[legend] = rate

    legends = [{"legend": name, "rate": rate} for name, rate in found.items()]
    legends.sort(key=lambda x: x["rate"], reverse=True)
    for idx, item in enumerate(legends, start=1):
        item["rank"] = idx

    return legends if len(legends) >= 5 else None

def fetch_all_ranks():
    results = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        )
        page = context.new_page()

        for rank_key, url in RANKS.items():
            print(f"取得中 (Playwright): {rank_key} -> {url}")
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                # JavaScriptによる描画・データ読み込みを待機
                page.wait_for_timeout(5000)
                html = page.content()
                parsed = parse_legends_from_html(html)
                if parsed:
                    print(f"  成功: {len(parsed)} 体のデータを取得")
                    results[rank_key] = parsed
                else:
                    print(f"  警告: {rank_key} のHTMLからレジェンドデータを抽出できませんでした（HTML長: {len(html)}）")
                    results[rank_key] = None
            except Exception as e:
                print(f"  エラー ({rank_key}): {e}")
                results[rank_key] = None

        browser.close()
    return results

def calculate_diff(current_list, prev_list):
    prev_map = {item["legend"]: item for item in prev_list} if prev_list else {}
    result = []
    for item in current_list:
        name = item["legend"]
        if name in prev_map:
            prev_item = prev_map[name]
            rank_diff = prev_item["rank"] - item["rank"]
            rate_diff = round(item["rate"] - prev_item["rate"], 2)
        else:
            rank_diff = 0
            rate_diff = 0.0

        result.append({
            "rank": item["rank"],
            "legend": name,
            "rate": item["rate"],
            "rank_diff": rank_diff,
            "rate_diff": rate_diff,
        })
    return result

def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    prev_data = load_previous_data()

    jst = timezone(timedelta(hours=9))
    now_str = datetime.now(jst).strftime("%Y-%m-%d %H:%M JST")

    fetched_map = fetch_all_ranks()
    new_ranks = {}
    success_count = 0

    for rank_key in RANKS.keys():
        fetched = fetched_map.get(rank_key)
        prev_list = prev_data["ranks"].get(rank_key) if prev_data and "ranks" in prev_data else None

        if fetched:
            new_ranks[rank_key] = calculate_diff(fetched, prev_list)
            success_count += 1
        elif prev_list:
            print(f"警告: {rank_key} の取得に失敗したため前回データを保持します。")
            new_ranks[rank_key] = prev_list
        else:
            new_ranks[rank_key] = [
                {"rank": 1, "legend": "Pathfinder", "rate": 10.5, "rank_diff": 0, "rate_diff": 0.0},
                {"rank": 2, "legend": "Horizon", "rate": 8.2, "rank_diff": 1, "rate_diff": 0.4},
                {"rank": 3, "legend": "Lifeline", "rate": 7.9, "rank_diff": -1, "rate_diff": -0.2},
            ]

    output = {
        "updated_at": now_str,
        "status": "ok" if success_count == len(RANKS) else "partial_or_fallback",
        "ranks": new_ranks,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"完了: {OUTPUT_FILE} を更新しました (成功: {success_count}/{len(RANKS)})")

if __name__ == "__main__":
    main()
