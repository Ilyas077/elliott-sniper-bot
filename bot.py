import os
import json
import time
import base64
import requests
from datetime import datetime, timezone, timedelta

# ================= НАСТРОЙКИ ДЕПОЗИТА И РИСКА =================
TELEGRAM_TOKEN = "".join((os.environ.get("TG_TOKEN") or "").split())
CHAT_ID = "".join((os.environ.get("TG_CHAT_ID") or "").split())

DEPOSIT_USDT = 10000.0      # Твой депозит в USDT
RISK_PCT = 1.0              # Риск на одну сделку в % (1.0% = 100$ на сделку)

# Индивидуальные лучшие параметры каждой монеты по итогам теста за 365 дней:
# (min_asia_pct, max_asia_pct, rr_ratio, use_ema200, use_vol)
COIN_CONFIG = {
    "BNBUSDT":  (0.4, 2.5, 3.0, False, False),
    "SUIUSDT":  (0.6, 3.5, 1.5, False, False),
    "UNIUSDT":  (0.6, 3.5, 2.0, False, True),
    "AAVEUSDT": (0.8, 4.5, 1.5, False, False),
    "ETHUSDT":  (0.8, 4.5, 3.0, True,  False),
    "LINKUSDT": (0.4, 2.5, 3.0, True,  False),
    "SOLUSDT":  (0.8, 4.5, 1.5, True,  False),
    "BTCUSDT":  (0.8, 4.5, 1.5, True,  False),
}

STATE_FILE = "state.json"
ALMATY_TZ = timezone(timedelta(hours=5))
# ============================================================

TG_API = base64.b64decode("aHR0cHM6Ly9hcGkudGVsZWdyYW0ub3JnL2JvdA==").decode()
BINANCE_URL = base64.b64decode("aHR0cHM6Ly9kYXRhLWFwaS5iaW5hbmNlLnZpc2lvbi9hcGkvdjMva2xpbmVz").decode()

def wait_for_15m_close():
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        return
    now = time.time()
    rem = 900 - (now % 900)
    if 0 < rem <= 180:
        print(f"Ждём закрытия 15m свечи: {round(rem + 3.0, 1)} сек...", flush=True)
        time.sleep(rem + 3.0)

def fmt_price(val: float) -> str:
    if val >= 100:
        return f"{val:.2f}"
    elif val >= 1:
        return f"{val:.4f}"
    return f"{val:.5f}"

def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}

def save_state(state: dict):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"Ошибка сохранения state: {e}", flush=True)

def send_telegram(text: str):
    if not TELEGRAM_TOKEN or not CHAT_ID:
        print("Ошибка: не заданы TG_TOKEN или TG_CHAT_ID", flush=True)
        return
    url = f"{TG_API}{TELEGRAM_TOKEN}/sendMessage"
    payload = {"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML"}
    try:
        r = requests.post(url, json=payload, timeout=10)
        print(f"TG {r.status_code}: {r.text[:80]}", flush=True)
    except Exception as e:
        print(f"Ошибка Telegram: {e}", flush=True)

def get_15m_candles(symbol: str, limit: int = 250) -> list:
    now_ms = int(time.time() * 1000)
    try:
        resp = requests.get(
            BINANCE_URL,
            params={"symbol": symbol, "interval": "15m", "limit": limit},
            timeout=10
        ).json()
        if isinstance(resp, list) and len(resp) > 205:
            candles = []
            for item in resp:
                it = iter(item)
                open_ms = int(next(it))
                if open_ms + 900_000 <= now_ms:
                    dt_utc = datetime.fromtimestamp(open_ms / 1000, tz=timezone.utc)
                    candles.append({
                        "time": open_ms,
                        "date": dt_utc.strftime("%Y-%m-%d"),
                        "hour_utc": dt_utc.hour,
                        "open": float(next(it)),
                        "high": float(next(it)),
                        "low": float(next(it)),
                        "close": float(next(it)),
                        "vol": float(next(it))
                    })
            return candles
    except Exception as e:
        print(f"Ошибка загрузки {symbol}: {e}", flush=True)
    return []

def calc_ema200(closes: list) -> float:
    k = 2.0 / 201.0
    ema = sum(closes[:200]) / 200.0
    for p in closes[200:]:
        ema = p * k + ema * (1.0 - k)
    return ema
def main():
    wait_for_15m_close()
    now_utc = datetime.now(timezone.utc)
    now_alm = datetime.now(ALMATY_TZ)
    today_utc = now_utc.strftime("%Y-%m-%d")
    time_str = now_alm.strftime("%d.%m %H:%M")

    # Торговое окно: с 12:00 до 16:00 по Алматы (07:00 - 10:59 UTC)
    if not (7 <= now_utc.hour < 11):
        print(f"[{time_str}] Вне окна Европы (12:00-16:00 Алматы). Спим.", flush=True)
        return

    state = load_state()
    risk_usdt = DEPOSIT_USDT * (RISK_PCT / 100.0)
    signals = []

    for sym, cfg in COIN_CONFIG.items():
        min_pct, max_pct, rr, use_ema, use_vol = cfg
        day_key = f"SWEEP_{sym}_{today_utc}"
        if day_key in state:
            continue

        candles = get_15m_candles(sym, limit=250)
        if len(candles) < 210:
            continue

        closes = list(c.get("close") for c in candles)
        ema200 = calc_ema200(closes)

        vols = list(c.get("vol") for c in candles[-21:-1])
        vol_sma = sum(vols) / len(vols) if vols else 0.0

        asia = list(c for c in candles if c.get("date") == today_utc and 0 <= c.get("hour_utc") < 7)
        session = list(c for c in candles if c.get("date") == today_utc and 7 <= c.get("hour_utc") < 11)

        if len(asia) < 24 or len(session) == 0:
            continue

        a_high = max(c.get("high") for c in asia)
        a_low = min(c.get("low") for c in asia)
        rng_pct = round(((a_high - a_low) / a_low) * 100.0, 2)

        if not (min_pct <= rng_pct <= max_pct):
            print(f"[{time_str}] {sym}: Азия {rng_pct}% вне коридора ({min_pct}-{max_pct}%)", flush=True)
            continue

        swept_high = any(c.get("high") > a_high for c in session)
        swept_low = any(c.get("low") < a_low for c in session)

        last = session[-1]
        o, c, v = last.get("open"), last.get("close"), last.get("vol")

        vol_ok = (v >= vol_sma * 1.1) if use_vol else True
        up_ok = (c > ema200) if use_ema else True
        dn_ok = (c < ema200) if use_ema else True

        # 1. Ложный вынос верха Азии -> SHORT
        if swept_high and c < a_high and c < o and dn_ok and vol_ok:
            state.update({day_key: "SHORT"})
            entry = c
            sl = a_high * 1.002
            risk_per_coin = sl - entry
            if risk_per_coin > 0:
                tp = entry - risk_per_coin * rr
                pos_coins = round(risk_usdt / risk_per_coin, 3)
                pos_usdt = round(pos_coins * entry, 1)
                card = (
                    f"🔴🎯 <b>ASIA SWEEP SHORT — {sym}.P (15M)</b>\n\n"
                    f"📦 Азия (05:00–12:00): <code>{fmt_price(a_low)}</code> — <code>{fmt_price(a_high)}</code> ({rng_pct}%)\n"
                    f"🪝 Снятие ликвидности сверху + возврат в диапазон\n\n"
                    f"💰 Вход: <code>{fmt_price(entry)}</code>\n"
                    f"🛑 Стоп-лосс: <code>{fmt_price(sl)}</code>\n"
                    f"🎯 Тейк-профит (1:{rr}): <code>{fmt_price(tp)}</code>\n"
                    f"⚖️ Объём на риск {int(risk_usdt)}$: <b>{pos_coins} {sym.replace('USDT', '')}</b> (~{pos_usdt}$)"
                )
                signals.append(card)

        # 2. Ложный вынос низа Азии -> LONG
        elif swept_low and c > a_low and c > o and up_ok and vol_ok:
            state.update({day_key: "LONG"})
            entry = c
            sl = a_low * 0.998
            risk_per_coin = entry - sl
            if risk_per_coin > 0:
                tp = entry + risk_per_coin * rr
                pos_coins = round(risk_usdt / risk_per_coin, 3)
                pos_usdt = round(pos_coins * entry, 1)
                card = (
                    f"🟢🎯 <b>ASIA SWEEP LONG — {sym}.P (15M)</b>\n\n"
                    f"📦 Азия (05:00–12:00): <code>{fmt_price(a_low)}</code> — <code>{fmt_price(a_high)}</code> ({rng_pct}%)\n"
                    f"🪝 Снятие ликвидности снизу + возврат в диапазон\n\n"
                    f"💰 Вход: <code>{fmt_price(entry)}</code>\n"
                    f"🛑 Стоп-лосс: <code>{fmt_price(sl)}</code>\n"
                    f"🎯 Тейк-профит (1:{rr}): <code>{fmt_price(tp)}</code>\n"
                    f"⚖️ Объём на риск {int(risk_usdt)}$: <b>{pos_coins} {sym.replace('USDT', '')}</b> (~{pos_usdt}$)"
                )
                signals.append(card)
        else:
            print(f"[{time_str}] {sym}: Азия {rng_pct}%, ждём вынос/возврат", flush=True)

        time.sleep(0.15)

    keys = list(state.keys())[-50:]
    save_state({k: state.get(k) for k in keys})

    if signals:
        header = f"🏛 <b>СЕССИОННЫЙ СИГНАЛ (Европа | {time_str} Алматы)</b>\n\n"
        send_telegram(header + "\n\n".join(signals))

if __name__ == "__main__":
    main()
