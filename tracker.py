import csv, os, time, requests
from datetime import datetime, timezone, timedelta

URL = "https://api2.bybit.com/fiat/otc/item/online"
HEADERS = {"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"}
LAGOS = timezone(timedelta(hours=1))
LOG = "p2p_log.csv"          # original log: 50,000 NGN only (format unchanged)
SIZES_LOG = "p2p_sizes.csv"  # several trade sizes + best-ad details
BASE_AMOUNT = 50000
EXTRA_SIZES = [200000, 500000, 1000000]

# Alert rule: tell me on Telegram when buying is cheaper than selling (negative gap).
ALERT_BELOW_GAP_NGN = 0.0
MIN_ALERT_PROFIT_NGN = 100   # skip windows that would not even pay for the bank charge

# Daily summary: sent once a day, the first run at or after this Lagos hour.
SUMMARY_HOUR = 21
SUMMARY_STATE = "summary_state.txt"      # remembers the last day a summary was sent
SUMMARY_FROM = "2026-12-04 22:30:00"     # ignore older rows (they included fixed-size ads)
BANK_CHARGE_NGN = 50
CAPTURE = 0.5                            # assume we keep half of the gap


def lagos_now():
    return datetime.now(LAGOS)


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


def usable_ads(items, amount, skip_fixed=False):
    """Keep only reliable ads that can really fill `amount` NGN.
    skip_fixed=True also drops fixed-size ads (min limit == max limit), which only
    serve one exact order size and distort the best price."""
    ads = []
    for i in items:
        price = float(i["price"])
        mn, mx = float(i["minAmount"]), float(i["maxAmount"])
        if skip_fixed and mn == mx:
            continue
        if (i["recentExecuteRate"] >= 95 and i["recentOrderNum"] >= 100
                and i["isOnline"]
                and mn <= amount <= mx
                and float(i["lastQuantity"]) * price >= amount):
            ads.append({
                "price": price,
                "ad_id": i["id"],
                "usdt_left": float(i["lastQuantity"]),
                "min_ngn": mn,
                "max_ngn": mx,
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


def send_telegram(text):
    """Send a Telegram message. Never raises, never prints the token. Returns True if sent."""
    token = os.environ.get("TELEGRAM_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("telegram not configured, skipping")
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": text}, timeout=20)
        print("telegram status", r.status_code)
        if r.status_code != 200:
            print(r.text[:150])
            return False
        return True
    except Exception as e:
        print("telegram failed:", type(e).__name__)
        return False


def build_summary(now):
    """Text summary of the last 24 hours from the sizes log, or None if there is no data."""
    since = max(now - timedelta(hours=24),
                datetime.strptime(SUMMARY_FROM, "%Y-%m-%d %H:%M:%S").replace(tzinfo=LAGOS))
    by_size, stamps = {}, set()
    with open(SIZES_LOG, newline="") as f:
        for r in csv.DictReader(f):
            t = datetime.strptime(r["time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=LAGOS)
            if t < since:
                continue
            stamps.add(r["time"])
            if r["gap_ngn"] == "":
                continue
            by_size.setdefault(int(r["size_ngn"]), []).append(
                (float(r["gap_ngn"]), float(r["best_buy"])))
    if not by_size:
        return None
    lines = ["P2P daily summary (" + now.strftime("%Y-%m-%d %H:%M") + " Lagos)",
             f"Checks logged in the window: {len(stamps)} (about 96 expected per 24h)", ""]
    for size in sorted(by_size):
        gaps = sorted(g for g, _ in by_size[size])
        price = sum(p for _, p in by_size[size]) / len(by_size[size])
        n = len(gaps)
        median = gaps[n // 2] if n % 2 else (gaps[n // 2 - 1] + gaps[n // 2]) / 2
        est = median * CAPTURE * (size / price) - BANK_CHARGE_NGN
        negs = sum(g < 0 for g in gaps)
        lines.append(f"{size:,} NGN: median gap {median:.2f} | widest {gaps[-1]:.2f} | "
                     f"crossed (buy cheaper than sell) {negs} | est. {est:+,.0f} NGN per round trip")
    lines += ["", f"Estimates assume you keep {int(CAPTURE * 100)}% of the median gap and pay one "
                  f"{BANK_CHARGE_NGN} NGN bank charge per round trip. They are not results."]
    return "\n".join(lines)


def maybe_send_summary(now):
    """Send the daily summary once per day (or on demand when SUMMARY_NOW=true)."""
    manual = os.environ.get("SUMMARY_NOW") == "true"
    today = now.strftime("%Y-%m-%d")
    last = open(SUMMARY_STATE).read().strip() if os.path.exists(SUMMARY_STATE) else ""
    if not manual and (now.hour < SUMMARY_HOUR or last == today):
        return
    text = build_summary(now)
    if text is None:
        print("summary: no data in window")
        return
    if send_telegram(text) and not manual:
        with open(SUMMARY_STATE, "w") as f:
            f.write(today)


def main():
    now_dt = lagos_now()
    now = now_dt.strftime("%Y-%m-%d %H:%M:%S")

    if os.environ.get("TELEGRAM_TEST") == "true":
        send_telegram("P2P tracker is connected. Alerts will arrive here (Lagos time: " + now + ").")

    # 1) Original 50,000 NGN log (unchanged behaviour: any error here fails the run loudly)
    raw = {BASE_AMOUNT: (fetch_ads("1", BASE_AMOUNT), fetch_ads("0", BASE_AMOUNT))}
    buy = usable_ads(raw[BASE_AMOUNT][0], BASE_AMOUNT)
    sell = usable_ads(raw[BASE_AMOUNT][1], BASE_AMOUNT)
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

    # 2) Multi-size log. Wrapped so a problem here can never break the original log.
    for size in EXTRA_SIZES:
        try:
            time.sleep(0.5)
            raw[size] = (fetch_ads("1", size), fetch_ads("0", size))
        except Exception as e:
            print("size", size, "failed:", e)

    header = ["time", "size_ngn", "best_buy", "best_sell", "gap_ngn", "gap_pct",
              "ads_buy", "ads_sell",
              "buy_ad_id", "buy_usdt_left", "buy_min", "buy_max", "buy_orders_30d", "buy_payments",
              "sell_ad_id", "sell_usdt_left", "sell_min", "sell_max", "sell_orders_30d", "sell_payments"]
    alerts = []
    for size, (raw_buy, raw_sell) in raw.items():
        try:
            # From 2026-12-04 onward the sizes log ignores fixed-size ads (min == max).
            b = usable_ads(raw_buy, size, skip_fixed=True)
            s = usable_ads(raw_sell, size, skip_fixed=True)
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
            if gap != "" and gap < ALERT_BELOW_GAP_NGN:
                # Crossed market: the cheapest ad to BUY from is priced below the best ad to SELL to.
                usdt = size / bb["price"]
                profit = (bs["price"] - bb["price"]) * usdt - BANK_CHARGE_NGN
                if profit >= MIN_ALERT_PROFIT_NGN:
                    alerts.append(
                        f"{size:,} NGN: BUY at {bb['price']}, then SELL at {bs['price']} "
                        f"= about {profit:+,.0f} NGN after the {BANK_CHARGE_NGN} NGN bank charge.\n"
                        f"  Buy ad: {bb['usdt_left']:.0f} USDT left, payment ids {bb['payments']}\n"
                        f"  Sell ad: {bs['usdt_left']:.0f} USDT left, payment ids {bs['payments']}")
        except Exception as e:
            print("size", size, "log failed:", e)

    if alerts:
        send_telegram("P2P opportunity window (" + now + " Lagos time)\n"
                      "You can currently buy USDT cheaper than you can sell it (the log calls "
                      "this a negative gap).\n\n"
                      + "\n".join(alerts)
                      + "\n\nThese windows are rare and usually last one check. Open the ads in the "
                        "Bybit app and read their terms first. Crossed prices can be traps, "
                        "mispriced ads, or ads with special conditions.")

    # 3) Daily summary (never allowed to break the run)
    try:
        maybe_send_summary(now_dt)
    except Exception as e:
        print("summary failed:", type(e).__name__, e)


if __name__ == "__main__":
    main()
