import csv, os, requests
from datetime import datetime, timezone, timedelta

URL = "https://api2.bybit.com/fiat/otc/item/online"
HEADERS = {"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"}
LAGOS = timezone(timedelta(hours=1))
LOG = "p2p_log.csv"


def get_prices(side, amount, pages=3):
    """Fetch ads for one side and keep only the reliable ones that fit `amount` NGN."""
    ads = []
    for p in range(1, pages + 1):
        body = {"tokenId": "USDT", "currencyId": "NGN", "payment": [],
                "side": side, "size": "20", "page": str(p), "amount": str(amount)}
        r = requests.post(URL, json=body, headers=HEADERS, timeout=30)
        r.raise_for_status()
        ads += r.json()["result"]["items"]
    prices = []
    for i in ads:
        price = float(i["price"])
        if (i["recentExecuteRate"] >= 95 and i["recentOrderNum"] >= 100
                and i["isOnline"]
                and float(i["minAmount"]) <= amount <= float(i["maxAmount"])
                and float(i["lastQuantity"]) * price >= amount):
            prices.append(price)
    return prices


amount = 50000
buy = get_prices("1", amount)    # advertisers selling USDT: you BUY from these
sell = get_prices("0", amount)   # advertisers buying USDT: you SELL to these

if not buy or not sell:
    print("no usable ads this round")
else:
    best_buy, best_sell = min(buy), max(sell)
    gap = best_buy - best_sell
    row = [datetime.now(LAGOS).strftime("%Y-%m-%d %H:%M:%S"), amount,
           best_buy, best_sell, round(gap, 2), round(gap / best_buy * 100, 3),
           len(buy), len(sell)]
    new = not os.path.exists(LOG)
    with open(LOG, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time", "amount_ngn", "best_buy", "best_sell",
                        "gap_ngn", "gap_pct", "ads_buy", "ads_sell"])
        w.writerow(row)
    print(row)
