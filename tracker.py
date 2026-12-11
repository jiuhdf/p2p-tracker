import csv, os, requests
from datetime import datetime, timezone, timedelta

URL = "https://api2.bybit.com/fiat/otc/item/online"
HEADERS = {"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"}
LAGOS = timezone(timedelta(hours=1))

# Logs
LOG = "p2p_log.csv"              # original log: 50,000 NGN raw best prices (kept for history, format unchanged)
MARKET_LOG = "p2p_market.csv"    # MERCHANT VIEW (main log): confirmed competitor prices, no size or stock logic
# Older logs kept for history, no longer written: p2p_sizes.csv, p2p_confirmed.csv

# Terms, from the advertiser's (merchant's) point of view:
#   Sell ad = an advertiser SELLS USDT. These are the competitors' ASKS. Our own Sell ad must sit just BELOW the lowest one.
#   Buy ad  = an advertiser BUYS USDT.  These are the competitors' BIDS. Our own Buy ad must sit just ABOVE the highest one.
#   spread  = lowest Sell-ad price - highest Buy-ad price = the room a merchant has to work in.
# Bybit side "1" = Sell ads, side "0" = Buy ads.
BANK_TRANSFER_ID = "823"          # Bybit payment id for "Bank Transfer (Africa)"
REF_AMOUNT = 200000             # a real trade size (your starting size): ads must accept it
TICK = 0.01                      # smallest price step when we undercut / outbid
CAPITALS = [200000, 500000, 1000000]   # trade sizes used for the profit examples
BANK_CHARGE_NGN = 50

# Price confirmation: a best price only counts when at least SUPPORT_NEEDED of the next
# LOOKAHEAD other advertisers are within TOL_PCT percent of it. Otherwise it is skipped as an outlier.
LOOKAHEAD = 3
SUPPORT_NEEDED = 2
TOL_PCT = 0.15
REF_TOP = 10         # the best REF_TOP advertisers set the reference price
REF_TOL_PCT = 0.30   # a price further than this from that reference is an outlier, however many others sit at it

# "Good time to enter" alert, two levels. The spread must reach the level in two checks in a row.
GOOD_SPREAD_NGN = 4.5
VERY_GOOD_SPREAD_NGN = 7.0
ALERT_COOLDOWN_HOURS = 2         # a higher level (good -> very good) is sent even inside the cooldown
ALERT_STATE = "alert_state.txt"
VOL_WINDOW = 4                   # volatility = average move of the mid price per check over the last 4 checks (~1 hour)

# Daily summary: sent once a day, the first run at or after this Lagos hour.
SUMMARY_HOUR = 21
SUMMARY_STATE = "summary_state.txt"

BUCKETS = [("morning 06-12", 6, 12), ("afternoon 12-17", 12, 17),
           ("evening 17-22", 17, 22), ("night 22-06", 22, 6)]


def lagos_now():
    return datetime.now(LAGOS)


def fetch_ads(side, amount, pages=3):
    """Fetch raw ads for one side. Bybit returns them best price first."""
    items = []
    for p in range(1, pages + 1):
        body = {"tokenId": "USDT", "currencyId": "NGN", "payment": [],
                "side": side, "size": "20", "page": str(p), "amount": str(amount)}
        r = requests.post(URL, json=body, headers=HEADERS, timeout=30)
        r.raise_for_status()
        items += r.json()["result"]["items"]
    return items


def usable_ads(items, amount):
    """Used only by the original 50k log: reliable ads that fit `amount` NGN."""
    prices = []
    for i in items:
        price = float(i["price"])
        if (i["recentExecuteRate"] >= 95 and i["recentOrderNum"] >= 100
                and i["isOnline"]
                and float(i["minAmount"]) <= amount <= float(i["maxAmount"])
                and float(i["lastQuantity"]) * price >= amount):
            prices.append(price)
    return prices


def credible_ads(items, amount):
    """Merchant view: online advertisers with a good track record whose order limits accept a
    real trade of `amount` NGN. Ads that only take tiny or fixed-size orders are not real competitors
    (they pulled the spread negative). Only advertisers offering Bank Transfer (Africa) count, because
    that is the payment method we trade on. Remaining stock is deliberately NOT used."""
    ads = []
    for i in items:
        lo, hi = float(i["minAmount"]), float(i["maxAmount"])
        if (i["recentExecuteRate"] >= 95 and i["recentOrderNum"] >= 100 and i["isOnline"]
                and lo != hi and lo <= amount <= hi
                and BANK_TRANSFER_ID in (i.get("payments") or [])):
            ads.append({"price": float(i["price"]), "ad_id": i["id"],
                        "nick": i.get("nickName") or i["id"]})   # nick is used in memory only
    return ads


def one_per_advertiser(ads, want_high):
    """Keep each advertiser's best ad only, best price first."""
    best = {}
    for a in ads:
        k = a["nick"]
        better = k not in best or (a["price"] > best[k]["price"] if want_high
                                   else a["price"] < best[k]["price"])
        if better:
            best[k] = a
    return sorted(best.values(), key=lambda a: a["price"], reverse=want_high)


def confirmed_best(ads, want_high):
    """Return (ad, skipped, advertisers). Walks down from the best price and returns the first
    ad that at least SUPPORT_NEEDED of the next LOOKAHEAD *different* advertisers agree with
    (within TOL_PCT). `skipped` is how many better-priced advertisers were rejected as outliers.
    Returns ad=None when no price can be confirmed."""
    ordered = one_per_advertiser(ads, want_high)
    top = [a["price"] for a in ordered[:REF_TOP]]
    ref = sorted(top)[len(top) // 2] if top else 0
    for idx, ad in enumerate(ordered):
        if abs(ad["price"] - ref) > ref * REF_TOL_PCT / 100:
            continue   # far from the pack's reference price: a far-off cluster cannot confirm itself
        following = ordered[idx + 1: idx + 1 + LOOKAHEAD]
        tol = ad["price"] * TOL_PCT / 100
        support = sum(abs(n["price"] - ad["price"]) <= tol for n in following)
        if support >= SUPPORT_NEEDED:
            return ad, idx, len(ordered)
    return None, len(ordered), len(ordered)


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


# ---------- merchant market snapshot ----------

MARKET_HEADER = ["time", "hour", "best_sell_ad", "best_buy_ad", "spread_ngn", "spread_pct", "mid",
                 "raw_best_sell_ad", "raw_best_buy_ad", "sell_skipped", "buy_skipped",
                 "advertisers_selling", "advertisers_buying"]


def market_snapshot(now_dt):
    """One reading of the market. Returns a dict, or None when no price can be confirmed."""
    sell_ads = credible_ads(fetch_ads("1", REF_AMOUNT, pages=4), REF_AMOUNT)   # competitors' asks
    buy_ads = credible_ads(fetch_ads("0", REF_AMOUNT, pages=4), REF_AMOUNT)    # competitors' bids
    cs, s_skip, s_adv = confirmed_best(sell_ads, want_high=False)   # lowest confirmed Sell ad
    cb, b_skip, b_adv = confirmed_best(buy_ads, want_high=True)     # highest confirmed Buy ad
    if not cs or not cb:
        print("market: no confirmed price this round", "sell ads", s_adv, "buy ads", b_adv)
        return None
    spread = round(cs["price"] - cb["price"], 2)
    return {
        "time": now_dt.strftime("%Y-%m-%d %H:%M:%S"), "hour": now_dt.hour,
        "best_sell_ad": cs["price"], "best_buy_ad": cb["price"],
        "spread_ngn": spread, "spread_pct": round(spread / cs["price"] * 100, 3),
        "mid": round((cs["price"] + cb["price"]) / 2, 2),
        "raw_best_sell_ad": min(a["price"] for a in sell_ads),
        "raw_best_buy_ad": max(a["price"] for a in buy_ads),
        "sell_skipped": s_skip, "buy_skipped": b_skip,
        "advertisers_selling": s_adv, "advertisers_buying": b_adv,
    }


def load_market_rows():
    if not os.path.exists(MARKET_LOG):
        return []
    with open(MARKET_LOG, newline="") as f:
        return list(csv.DictReader(f))


def profit_per_round_trip(capital, spread, buy_price):
    """If both our ads fill: we buy at (highest bid + tick) and sell at (lowest ask - tick)."""
    margin = spread - 2 * TICK
    return capital * (margin / buy_price) - BANK_CHARGE_NGN


def recent_volatility(rows, window=VOL_WINDOW):
    """Average absolute move of the mid price per check over the last `window` checks."""
    mids = [float(r["mid"]) for r in rows[-(window + 1):]]
    if len(mids) < 3:
        return None
    return sum(abs(b - a) for a, b in zip(mids, mids[1:])) / (len(mids) - 1)


def volatility_label(rows):
    """Compare the last hour's volatility with the history: Active (top 30%), Normal, Quiet (bottom 30%)."""
    now_v = recent_volatility(rows)
    hist = []
    for i in range(VOL_WINDOW + 1, len(rows)):
        v = recent_volatility(rows[:i])
        if v is not None:
            hist.append(v)
    if now_v is None or len(hist) < 20:
        return now_v, "not enough history yet"
    hist.sort()
    if now_v >= hist[int(len(hist) * 0.7)]:
        return now_v, "Active"
    if now_v <= hist[int(len(hist) * 0.3)]:
        return now_v, "Quiet"
    return now_v, "Normal"


def read_alert_state():
    if not os.path.exists(ALERT_STATE):
        return None, 0
    raw = open(ALERT_STATE).read().strip()
    t, _, lvl = raw.partition("|")
    return datetime.strptime(t, "%Y-%m-%d %H:%M:%S").replace(tzinfo=LAGOS), int(lvl or 1)


def maybe_alert(now_dt, snap, rows):
    """Alert when the spread is good in two checks in a row. `rows` = earlier readings from the log."""
    if snap is None or not rows:
        return
    level_of = lambda x: 2 if x >= VERY_GOOD_SPREAD_NGN else (1 if x >= GOOD_SPREAD_NGN else 0)
    level = min(level_of(snap["spread_ngn"]), level_of(float(rows[-1]["spread_ngn"])))
    if level == 0:
        return
    last_t, last_lvl = read_alert_state()
    if last_t and now_dt - last_t < timedelta(hours=ALERT_COOLDOWN_HOURS) and level <= last_lvl:
        return
    vol, label = volatility_label(rows + [{"mid": snap["mid"]}])
    vol_txt = f"{vol:.2f} NGN per check" if vol is not None else "n/a"
    if level == 2:
        head = "VERY GOOD time to enter"
    else:
        head = "Good time to enter"
    if label == "Active":
        verdict = "The market is moving, so there should be demand and supply. Ads are likely to fill."
    elif label == "Quiet":
        verdict = "The market is quiet. The margin is there, but ads may fill slowly."
    else:
        verdict = "Market activity is normal."
    lines = [f"{head} - P2P spread alert ({snap['time']} Lagos)",
             f"Spread {snap['spread_ngn']} NGN ({snap['spread_pct']}%), at this level in two checks in a row.",
             f"Volatility over the last hour: {label} ({vol_txt}).", verdict, "",
             f"Post your Buy ad just above {snap['best_buy_ad']} and your Sell ad just below {snap['best_sell_ad']}.",
             "If both ads fill, one round trip would make about:"]
    for cap in CAPITALS:
        p = profit_per_round_trip(cap, snap["spread_ngn"], snap["best_buy_ad"])
        lines.append(f"  {cap:,} NGN: {p:+,.0f} NGN (after the {BANK_CHARGE_NGN} NGN bank charge)")
    lines.append("A wide spread shows the margin, not how fast ads fill. Check the app before posting.")
    if send_telegram("\n".join(lines)):
        with open(ALERT_STATE, "w") as f:
            f.write(now_dt.strftime("%Y-%m-%d %H:%M:%S") + "|" + str(level))


# ---------- daily summary ----------

def load_market():
    rows = []
    with open(MARKET_LOG, newline="") as f:
        for r in csv.DictReader(f):
            r["t"] = datetime.strptime(r["time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=LAGOS)
            r["spread"] = float(r["spread_ngn"])
            r["mid_f"] = float(r["mid"])
            rows.append(r)
    return rows


def median(xs):
    xs = sorted(xs)
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def in_bucket(hour, start, end):
    return start <= hour < end if start < end else (hour >= start or hour < end)


def biggest_outlier(rows):
    """Largest raw best price that other advertisers did NOT confirm (3 NGN or more)."""
    events = []
    for r in rows:
        if r["raw_best_sell_ad"] and abs(float(r["raw_best_sell_ad"]) - float(r["best_sell_ad"])) >= 3:
            d = float(r["best_sell_ad"]) - float(r["raw_best_sell_ad"])
            if d > 0:
                events.append((d, "Sell ad", float(r["raw_best_sell_ad"]), r["time"]))
        if r["raw_best_buy_ad"] and abs(float(r["raw_best_buy_ad"]) - float(r["best_buy_ad"])) >= 3:
            d = float(r["raw_best_buy_ad"]) - float(r["best_buy_ad"])
            if d > 0:
                events.append((d, "Buy ad", float(r["raw_best_buy_ad"]), r["time"]))
    if not events:
        return None
    diff, side, price, _ = max(events)
    times = sorted(e[3] for e in events if e[1] == side and e[2] == price)
    where = "below" if side == "Sell ad" else "above"
    return (f"Biggest unconfirmed outlier: a {side} at {price:g}, {diff:.0f} NGN {where} the confirmed price, "
            f"in {len(times)} check(s) from {times[0][5:16]} to {times[-1][5:16]}. "
            f"Nobody else priced near it, so it is ignored.")


def build_summary(now):
    """Merchant summary: last 24h, plus the time-of-day pattern over everything logged so far."""
    rows = load_market()
    day = [r for r in rows if r["t"] >= now - timedelta(hours=24)]
    if not day:
        return None
    sp = [r["spread"] for r in day]
    widest = max(day, key=lambda r: r["spread"])
    price = sum(float(r["best_buy_ad"]) for r in day) / len(day)
    med = median(sp)
    lines = ["P2P daily summary (" + now.strftime("%Y-%m-%d %H:%M") + " Lagos)",
             f"Checks in the last 24h: {len(day)} (about 96 expected)",
             "Spread = lowest confirmed Sell-ad price minus highest confirmed Buy-ad price.", "",
             f"Last 24h spread: median {med:.2f} NGN, widest {widest['spread']:.2f} at {widest['time'][11:16]}, "
             f"narrowest {min(sp):.2f}",
             "Profit per round trip at the median spread (both ads fill, minus 50 NGN bank charge):"]
    for cap in CAPITALS:
        full = profit_per_round_trip(cap, med, price)
        half = cap * ((med - 2 * TICK) * 0.5 / price) - BANK_CHARGE_NGN
        lines.append(f"  {cap:,} NGN: {full:+,.0f} NGN if you keep the full margin, {half:+,.0f} NGN if you keep half")

    # time-of-day pattern across all days logged so far
    days = len({r["time"][:10] for r in rows})
    lines += ["", f"Time of day, all {len(rows)} readings so far ({days} day(s)). Volatility = average price move per 15 min:"]
    best_name, best_med = None, -1
    for name, a, b in BUCKETS:
        sel = [r for r in rows if in_bucket(r["t"].hour, a, b)]
        if not sel:
            continue
        moves = []
        for prev, cur in zip(rows, rows[1:]):
            if in_bucket(cur["t"].hour, a, b) and 0 < (cur["t"] - prev["t"]).total_seconds() <= 1500:
                moves.append(abs(cur["mid_f"] - prev["mid_f"]))
        m = median([r["spread"] for r in sel])
        vol = f"{sum(moves) / len(moves):.2f}" if moves else "n/a"
        lines.append(f"  {name}: median spread {m:.2f} | volatility {vol} | {len(sel)} readings")
        if m > best_med and len(sel) >= 8:
            best_name, best_med = name, m
    by_hour = {}
    for r in rows:
        by_hour.setdefault(r["t"].hour, []).append(r["spread"])
    ranked = sorted(((median(v), h) for h, v in by_hour.items() if len(v) >= 4), reverse=True)
    if ranked:
        top = ", ".join(f"{h:02d}:00 ({m:.1f})" for m, h in ranked[:3])
        lines.append(f"  Widest hours so far (median spread): {top}")
    if best_name:
        lines.append(f"  Widest period so far: {best_name}")
    out = biggest_outlier(day)
    lines += ["", out or "No large unconfirmed outliers in the last 24h.",
              "Spread shows the margin, not how fast ads fill. With few days logged, treat the pattern as a first guess."]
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
    buy = usable_ads(fetch_ads("1", BASE_AMOUNT), BASE_AMOUNT)
    sell = usable_ads(fetch_ads("0", BASE_AMOUNT), BASE_AMOUNT)
    if not buy or not sell:
        print("no usable ads this round (50k)")
    else:
        best_buy, best_sell = min(buy), max(sell)
        gap = best_buy - best_sell
        row = [now, BASE_AMOUNT, best_buy, best_sell, round(gap, 2),
               round(gap / best_buy * 100, 3), len(buy), len(sell)]
        write_row(LOG, ["time", "amount_ngn", "best_buy", "best_sell",
                        "gap_ngn", "gap_pct", "ads_buy", "ads_sell"], row)
        print(row)

    # 2) Merchant market log + alert. Wrapped so a problem here can never break the original log.
    try:
        earlier = load_market_rows()
        snap = market_snapshot(now_dt)
        if snap:
            write_row(MARKET_LOG, MARKET_HEADER, [snap[k] for k in MARKET_HEADER])
            print("market spread", snap["spread_ngn"], "sell", snap["best_sell_ad"], "buy", snap["best_buy_ad"],
                  "skipped", snap["sell_skipped"], snap["buy_skipped"])
        maybe_alert(now_dt, snap, earlier)
    except Exception as e:
        print("market log failed:", type(e).__name__, e)

    # 3) Daily summary (never allowed to break the run)
    try:
        maybe_send_summary(now_dt)
    except Exception as e:
        print("summary failed:", type(e).__name__, e)


BASE_AMOUNT = 50000

if __name__ == "__main__":
    main()
