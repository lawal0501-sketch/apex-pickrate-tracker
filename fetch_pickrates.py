import json
import os
import re
from datetime import datetime, timezone, timedelta
import requests
from bs4 import BeautifulSoup

# 保存先パス
DATA_DIR = "data"
OUTPUT_FILE = os.path.join(DATA_DIR, "pickrates.json")

# 取得対象ランク帯（Apex Legends Statusのフィルタパラメータ想定）
RANKS = {
    "gold": "https://apexlegendsstatus.com/game-stats/legends-pick-rates/Gold",
    "platinum": "https://apexlegendsstatus.com/game-stats/legends-pick-rates/Platinum",
    "diamond": "https://apexlegendsstatus.com/game-stats/legends-pick-rates/Diamond",
    "masters": "https://apexlegendsstatus.com/game-stats/legends-pick-rates/Masterpred",
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

def load_previous_data():
    """前回のJSONデータを読み込む（前日比の計算・エラー時保持用）"""
    if os.path.exists(OUTPUT_FILE):
        try:
            with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"前回データの読み込み失敗: {e}")
    return None

def fetch_rank_data(url):
    """指定URLからレジェンド名とピック率を抽出する"""
    try:
        res = requests.get(url, headers=HEADERS, timeout=15)
        res.raise_for_status()
        soup = BeautifulSoup(res.text, "html.parser")

        # ページ内のレジェンド名とピック率(%)を抽出
        # ※サイトのHTML構造が変わった場合はここを調整します
        legends = []
        rows = soup.select("div.legend-card, tr")
        for row in rows:
            text = row.get_text(" ", strip=True)
            match = re.search(r"([A-Za-z0-9\s\-]+?)\s+(\d+\.\d+)%", text)
            if match:
                name = match.group(1).strip()
                rate = float(match.group(2))
                # 重複やノイズを除外
                if len(name) < 20 and not any(x["legend"] == name for x in legends):
                    legends.append({"legend": name, "rate": rate})

        # ピック率の高い順にソートして順位を付与
        legends.sort(key=lambda x: x["rate"], reverse=True)
        for idx, item in enumerate(legends, start=1):
            item["rank"] = idx

        return legends if len(legends) >= 5 else None
    except Exception as e:
        print(f"取得エラー ({url}): {e}")
        return None

def calculate_diff(current_list, prev_list):
    """前日データと比較して順位差・ピック率差を付与する"""
    prev_map = {}
    if prev_list:
        for item in prev_list:
            prev_map[item["legend"]] = item

    result = []
    for item in current_list:
        name = item["legend"]
        if name in prev_map:
            prev_item = prev_map[name]
            # 順位は数字が小さいほど上位なので (前回順位 - 今回順位)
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

    new_ranks = {}
    success_count = 0

    for rank_key, url in RANKS.items():
        print(f"取得中: {rank_key} ...")
        fetched = fetch_rank_data(url)
        prev_list = prev_data["ranks"].get(rank_key) if prev_data and "ranks" in prev_data else None

        if fetched:
            new_ranks[rank_key] = calculate_diff(fetched, prev_list)
            success_count += 1
        elif prev_list:
            print(f"警告: {rank_key} の取得に失敗したため前回データを保持します。")
            new_ranks[rank_key] = prev_list
        else:
            # 初回テストで取得できなかった場合のダミーデータ（動作確認用）
            print(f"初回取得失敗のためサンプルデータを生成します: {rank_key}")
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
