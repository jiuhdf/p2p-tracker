import csv, os, time, requests
from datetime import datetime, timezone, timedelta

URL = "https://api2.bybit.com/fiat/otc/item/online"
HEADERS = {"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"}
LAGOS = timezone(timedelta(hours=1))
LOG = "p2p_log.csv"          # original log: 50,000 NGN only (format unchanged)
SIZES_LOG = "p2p_sizes.csv"  # new log: several trade sizes + best-ad details
BASE_AMOUNT = 50000
EXTRA_SIZES = [200000, 500000, 1000000]


def fetch_ads(side, amount, pages=3):
    """Fetch raw ads for one side, asking Bybit for ads that fit `amount` NGN."""
    items = []
    for p in range(1, pages + 1):
        body = {"tokenId": "USDT", "currencyId": "NGN", "payment": [],
                "side": side, "size": "20", "page": str(p), "amount": str(amount)}
        r = requests.post(URL, json=body, headers=HEADERS, timeout=30)
        r.raise_for_status()
        items += r.json()["result"]["items"]
    return items


def usable_ads(items, amount):
    """Keep only reliable ads that can really fill `amount` NGN."""
    ads = []
    for i in items:
        price = float(i["price"])
        if (i["recentExecuteRate"] >= 95 and i["recentOrderNum"] >= 100
                and i["isOnline"]
                and float(i["minAmount"]) <= amount <= float(i["maxAmount"])
                and float(i["lastQuantity"]) * price >= amount):
            ads.append({
                "price": price,
                "ad_id": i["id"],
                "usdt_left": float(i["lastQuantity"]),
                "min_ngn": float(i["minAmount"]),
                "max_ngn": float(i["maxAmount"]),
                "orders_30d": i["recentOrderNum"],
                "success": i["recentExecuteRate"],
                "payments": "|".join(str(x) for x in i.get("payments", [])),
            })
    return ads


def write_row(path, header, row):
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(header)
        w.writerow(row)


def run_size(amount):
    buy = usable_ads(fetch_ads("1", amount), amount)    # you BUY from these (lowest is best)
    sell = usable_ads(fetch_ads("0", amount), amount)   # you SELL to these (highest is best)
    return buy, sell


def main():
    now = datetime.now(LAGOS).strftime("%Y-%m-%d %H:%M:%S")

    # 1) Original 50,000 NGN log (unchanged behaviour: any error here fails the run loudly)
    buy, sell = run_size(BASE_AMOUNT)
    results = {BASE_AMOUNT: (buy, sell)}
    if not buy or not sell:
        print("no usable ads this round (50k)")
    else:
        best_buy = min(a["price"] for a in buy)
        best_sell = max(a["price"] for a in sell)
        gap = best_buy - best_sell
        row = [now, BASE_AMOUNT, best_buy, best_sell, round(gap, 2),
               round(gap / best_buy * 100, 3), len(buy), len(sell)]
        write_row(LOG, ["time", "amount_ngn", "best_buy", "best_sell",
                        "gap_ngn", "gap_pct", "ads_buy", "ads_sell"], row)
        print(row)

    # 2) New multi-size log. Wrapped so a problem here can never break the original log.
    for size in EXTRA_SIZES:
        try:
            time.sleep(0.5)
            results[size] = run_size(size)
        except Exception as e:
            print("size", size, "failed:", e)

    header = ["time", "size_ngn", "best_buy", "best_sell", "gap_ngn", "gap_pct",
              "ads_buy", "ads_sell",
              "buy_ad_id", "buy_usdt_left", "buy_min", "buy_max", "buy_orders_30d", "buy_payments",
              "sell_ad_id", "sell_usdt_left", "sell_min", "sell_max", "sell_orders_30d", "sell_payments"]
    for size, (b, s) in results.items():
        try:
            bb = min(b, key=lambda a: a["price"]) if b else None
            bs = max(s, key=lambda a: a["price"]) if s else None
            gap = round(bb["price"] - bs["price"], 2) if bb and bs else ""
            gap_pct = round(gap / bb["price"] * 100, 3) if bb and bs else ""
            row = [now, size,
                   bb["price"] if bb else "", bs["price"] if bs else "", gap, gap_pct,
                   len(b), len(s)]
            for ad in (bb, bs):
                row += ([ad["ad_id"], ad["usdt_left"], ad["min_ngn"], ad["max_ngn"],
                         ad["orders_30d"], ad["payments"]] if ad else [""] * 6)
            write_row(SIZES_LOG, header, row)
            print("size", size, "gap", gap, "ads", len(b), len(s))
        except Exception as e:
            print("size", size, "log failed:", e)


if __name__ == "__main__":
    main()
