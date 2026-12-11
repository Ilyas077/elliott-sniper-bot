import os
import json
import time
import base64
import requests
from datetime import datetime, timezone, timedelta

# ================= НАСТРОЙКИ =================
TELEGRAM_TOKEN = "".join((os.environ.get("TG_TOKEN") or "").split())
CHAT_ID = "".join((os.environ.get("TG_CHAT_ID") or "").split())

SYMBOLS = (
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT",
    "LTCUSDT", "DASHUSDT", "AVAXUSDT", "UNIUSDT", "AAVEUSDT",
    "SUIUSDT", "TAOUSDT"
)

INTERVAL = "1h"
MA_PERIOD = 13
MA_TYPE = "SMA"             # Совпадает с линией MA 13 на TradingView

# --- Фильтры от боковика (пилы) ---
MIN_BREAK_PCT = 0.25        # Минимальный отрыв закрытия от MA 13 в %
VOL_MULT = 1.15             # Объём свечи должен быть выше среднего за 10 часов в 1.15 раза
CHECK_MA_SLOPE = True       # Сигнал только если сама линия MA 13 развернулась в сторону пробоя

STATE_FILE = "state.json"
ALMATY_TZ = timezone(timedelta(hours=5))
# =============================================

TG_API = base64.b64decode("aHR0cHM6Ly9hcGkudGVsZWdyYW0ub3JnL2JvdA==").decode()
BYBIT_URL = base64.b64decode("aHR0cHM6Ly9hcGkuYnliaXQuY29tL3Y1L21hcmtldC9rbGluZQ==").decode()
BINANCE_URL = base64.b64decode("aHR0cHM6Ly9kYXRhLWFwaS5iaW5hbmNlLnZpc2lvbi9hcGkvdjMva2xpbmVz").decode()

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

def get_closed_candles(symbol: str, limit: int = 100) -> list:
    # 1. Основной источник: Bybit Spot
    try:
        params = {
            "category": "spot",
            "symbol": symbol,
            "interval": "60",
            "limit": limit
        }
        resp = requests.get(BYBIT_URL, params=params, timeout=10).json()
        raw_list = resp.get("result", {}).get("list", [])
        if len(raw_list) > 30:
            candles = []
            for item in reversed(raw_list[1:]):
                it = iter(item)
                candles.append({
                    "time": int(next(it)),
                    "open": float(next(it)),
                    "high": float(next(it)),
                    "low": float(next(it)),
                    "close": float(next(it)),
                    "volume": float(next(it))
                })
            return candles
    except Exception:
        pass

    # 2. Резервный источник: Binance Vision
    try:
        resp = requests.get(
            BINANCE_URL,
            params={"symbol": symbol, "interval": INTERVAL, "limit": limit},
            timeout=10
        ).json()
        if isinstance(resp, list) and len(resp) > 30:
            candles = []
            for item in resp[:-1]:
                it = iter(item)
                candles.append({
                    "time": int(next(it)),
                    "open": float(next(it)),
                    "high": float(next(it)),
                    "low": float(next(it)),
                    "close": float(next(it)),
                    "volume": float(next(it))
                })
            return candles
    except Exception as e:
        print(f"Ошибка загрузки {symbol}: {e}", flush=True)

    return []

def calc_ma_series(closes: list, period: int, ma_type: str) -> list:
    n = len(closes)
    res = [0.0] * n
    if ma_type.upper() == "SMA":
        for i in range(period - 1, n):
            res[i] = sum(closes[i - period + 1 : i + 1]) / period
    else:
        k = 2.0 / (period + 1)
        ema = sum(closes[:period]) / period
        res[period - 1] = ema
        for i in range(period, n):
            ema = closes[i] * k + ema * (1.0 - k)
            res[i] = ema
    return res

def main():
    now_str = datetime.now(ALMATY_TZ).strftime("%d.%m %H:%M")
    state = load_state()
    
    # Очищаем старые записи из памяти (старше 24 часов)
    now_ts = int(time.time())
    state = {k: v for k, v in state.items() if isinstance(v, int) and now_ts - v < 86400}


    signals = []

    for sym in SYMBOLS:
        candles = get_closed_candles(sym, limit=100)
        if len(candles) < MA_PERIOD + 15:
            continue

        closes = [c["close"] for c in candles]
        ma_vals = calc_ma_series(closes, MA_PERIOD, MA_TYPE)

        prev_c, last_c = candles[-2], candles[-1]
        prev_close, last_close = prev_c["close"], last_c["close"]
        prev_ma, last_ma = ma_vals[-2], ma_vals[-1]

        avg_vol = sum(c["volume"] for c in candles[-11:-1]) / 10.0
        vol_ratio = round(last_c["volume"] / avg_vol, 2) if avg_vol > 0 else 0.0
        vol_ok = vol_ratio >= VOL_MULT

        diff_pct = round(((last_close - last_ma) / last_ma) * 100, 2)
        sign = "+" if diff_pct > 0 else ""

        slope_up = (last_ma > prev_ma) if CHECK_MA_SLOPE else True
        slope_down = (last_ma < prev_ma) if CHECK_MA_SLOPE else True

        cross_up = (prev_close <= prev_ma) and (last_close > last_ma) and (diff_pct >= MIN_BREAK_PCT) and slope_up and vol_ok
        cross_down = (prev_close >= prev_ma) and (last_close < last_ma) and (abs(diff_pct) >= MIN_BREAK_PCT) and slope_down and vol_ok

        candle_key = f"{sym}_{last_c['time']}"

        if cross_up and candle_key not in state:
            state[candle_key] = now_ts
            card = (
                f"🟢 <b>{sym} — ПРОБОЙ ВВЕРХ</b>\n"
                f"💰 Закрытие: <code>{fmt_price(last_close)}</code> | MA{MA_PERIOD}: <code>{fmt_price(last_ma)}</code> ({sign}{diff_pct}%)\n"
                f"📊 Объём: <b>{vol_ratio}x</b>"
            )
            signals.append(card)
            print(f"[{now_str}] {sym}: Сигнал UP", flush=True)

        elif cross_down and candle_key not in state:
            state[candle_key] = now_ts
            card = (
                f"🔴 <b>{sym} — ПРОБОЙ ВНИЗ</b>\n"
                f"💰 Закрытие: <code>{fmt_price(last_close)}</code> | MA{MA_PERIOD}: <code>{fmt_price(last_ma)}</code> ({sign}{diff_pct}%)\n"
                f"📊 Объём: <b>{vol_ratio}x</b>"
            )
            signals.append(card)
            print(f"[{now_str}] {sym}: Сигнал DOWN", flush=True)
        else:
            pos = "ВЫШЕ" if last_close > last_ma else "НИЖЕ"
            print(f"[{now_str}] {sym}: тихо ({pos} MA{MA_PERIOD}, {sign}{diff_pct}%, vol {vol_ratio}x)", flush=True)

        time.sleep(0.15)  # Небольшая пауза между запросами к бирже

    save_state(state)

    if signals:
        header = f"⚡️ <b>СИГНАЛЫ MA {MA_PERIOD} (1H) | {now_str}</b>\n\n"
        send_telegram(header + "\n\n".join(signals))
    else:
        print(f"[{now_str}] Пробоев по 12 монетам нет.", flush=True)

if __name__ == "__main__":
    main()
