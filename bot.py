import os
import json
import time
import base64
import requests
import pandas as pd
from datetime import datetime, timezone, timedelta

# ================= НАСТРОЙКИ =================
TELEGRAM_TOKEN = "".join((os.environ.get("TG_TOKEN") or "").split())
CHAT_ID = "".join((os.environ.get("TG_CHAT_ID") or "").split())

SYMBOLS = (
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT",
    "LTCUSDT", "DASHUSDT", "AVAXUSDT", "UNIUSDT", "AAVEUSDT",
    "SUIUSDT", "TAOUSDT"
)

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
        print(f"Ошибка отправки в Telegram: {e}", flush=True)


def get_klines(symbol: str, interval: str, limit: int = 100) -> pd.DataFrame:
    # 1. Основной источник: Bybit Linear Futures
    try:
        params = {
            "category": "linear",
            "symbol": symbol,
            "interval": interval,
            "limit": limit
        }
        resp = requests.get(BYBIT_URL, params=params, timeout=10).json()
        raw_list = resp.get("result", {}).get("list", [])
        if len(raw_list) > 30:
            rows = []
            for item in reversed(raw_list):
                it = iter(item)
                rows.append({
                    "time": int(next(it)),
                    "open": float(next(it)),
                    "high": float(next(it)),
                    "low": float(next(it)),
                    "close": float(next(it)),
                    "volume": float(next(it))
                })
            return pd.DataFrame(rows)
    except Exception as e:
        print(f"Bybit err {symbol} ({interval}): {e}", flush=True)

    # 2. Резервный источник: Binance Vision
    try:
        b_map = {"240": "4h", "60": "1h", "15": "15m"}
        b_int = b_map.get(interval, "15m")
        resp = requests.get(
            BINANCE_URL,
            params={"symbol": symbol, "interval": b_int, "limit": limit},
            timeout=10
        ).json()
        if isinstance(resp, list) and len(resp) > 30:
            rows = []
            for item in resp:
                it = iter(item)
                rows.append({
                    "time": int(next(it)),
                    "open": float(next(it)),
                    "high": float(next(it)),
                    "low": float(next(it)),
                    "close": float(next(it)),
                    "volume": float(next(it))
                })
            return pd.DataFrame(rows)
    except Exception as e:
        print(f"Binance backup err {symbol} ({interval}): {e}", flush=True)

    return pd.DataFrame()
def add_elder_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Рассчитывает EMA 13, EFI 13 и EFI 2 по формулам Элдера."""
    df = df.copy()
    df["ema13"] = df["close"].ewm(span=13, adjust=False).mean()
    raw_force = (df["close"] - df["close"].shift(1)) * df["volume"]
    df["efi13"] = raw_force.ewm(span=13, adjust=False).mean()
    df["efi2"] = raw_force.ewm(span=2, adjust=False).mean()
    return df


def analyze_symbol(symbol: str, state: dict):
    df_4h = get_klines(symbol, "240", limit=100)
    df_1h = get_klines(symbol, "60", limit=100)
    df_15m = get_klines(symbol, "15", limit=100)

    if df_4h.empty or df_1h.empty or df_15m.empty:
        return None, None

    df_4h = add_elder_indicators(df_4h)
    df_1h = add_elder_indicators(df_1h)
    df_15m = add_elder_indicators(df_15m)

    # Берём закрытые свечи (-2 и -3), игнорируя текущую формирующуюся (-1)
    c4_prev, c4_last = df_4h.iloc[-3], df_4h.iloc[-2]
    c1_prev, c1_last = df_1h.iloc[-3], df_1h.iloc[-2]
    m15_prev1, m15_last = df_15m.iloc[-3], df_15m.iloc[-2]

    candle_id = f"{symbol}_{int(m15_last.get('time'))}"

    # --- ЭКРАН 1 (4H) и ЭКРАН 2 (1H): Тренд ---
    trend_4h_up = (c4_last.get("ema13") > c4_prev.get("ema13")) and (c4_last.get("efi13") > 0)
    trend_1h_up = (c1_last.get("ema13") > c1_prev.get("ema13")) and (c1_last.get("efi13") > 0)

    trend_4h_down = (c4_last.get("ema13") < c4_prev.get("ema13")) and (c4_last.get("efi13") < 0)
    trend_1h_down = (c1_last.get("ema13") < c1_prev.get("ema13")) and (c1_last.get("efi13") < 0)

    t4_str = "UP" if trend_4h_up else ("DOWN" if trend_4h_down else "FLAT")
    t1_str = "UP" if trend_1h_up else ("DOWN" if trend_1h_down else "FLAT")
    short_status = f"{symbol.replace('USDT', '')} (4H:{t4_str}, 1H:{t1_str})"

    # --- ЭКРАН 3 (15M): Разворот EFI 2 ---
    efi2_turn_up = (m15_prev1.get("efi2") < 0) and (m15_last.get("efi2") > m15_prev1.get("efi2"))
    efi2_turn_down = (m15_prev1.get("efi2") > 0) and (m15_last.get("efi2") < m15_prev1.get("efi2"))

    if trend_4h_up and trend_1h_up and efi2_turn_up:
        if candle_id in state:
            return None, short_status
        state.update({candle_id: int(time.time())})

        entry = float(m15_last.get("high")) * 1.0005

        msg = (
            f"🟢 <b>СИГНАЛ LONG: {symbol}.P</b>\n\n"
            f"📊 <b>3 Экрана Элдера совпали:</b>\n"
            f"• 4H и 1H: Тренд ВВЕРХ (EMA13 растёт, EFI13 > 0)\n"
            f"• 15M: Откат завершён, EFI 2 развернулся вверх ({round(float(m15_last.get('efi2')), 1)})\n\n"
            f"🎯 <b>Вход (Buy Stop) выше:</b> <code>{fmt_price(entry)}</code>"
        )
        return msg, short_status

    elif trend_4h_down and trend_1h_down and efi2_turn_down:
        if candle_id in state:
            return None, short_status
        state.update({candle_id: int(time.time())})

        entry = float(m15_last.get("low")) * 0.9995

        msg = (
            f"🔴 <b>СИГНАЛ SHORT: {symbol}.P</b>\n\n"
            f"📊 <b>3 Экрана Элдера совпали:</b>\n"
            f"• 4H и 1H: Тренд ВНИЗ (EMA13 падает, EFI13 < 0)\n"
            f"• 15M: Отскок завершён, EFI 2 развернулся вниз ({round(float(m15_last.get('efi2')), 1)})\n\n"
            f"🎯 <b>Вход (Sell Stop) ниже:</b> <code>{fmt_price(entry)}</code>"
        )
        return msg, short_status

    return None, short_status


def main():
    now_str = datetime.now(ALMATY_TZ).strftime("%d.%m %H:%M")
    is_manual = (os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch")

    state = load_state()
    now_ts = int(time.time())
    state = {k: v for k, v in state.items() if now_ts - v < 86400}

    signals = []
    statuses = []

    for sym in SYMBOLS:
        try:
            sig, st_txt = analyze_symbol(sym, state)
            if sig:
                signals.append(sig)
            if st_txt:
                statuses.append(st_txt)
        except Exception as e:
            print(f"Ошибка анализа {sym}: {e}", flush=True)
        time.sleep(0.15)

    save_state(state)

    if signals:
        for s in signals:
            send_telegram(s)
    elif is_manual:
        send_telegram(
            f"ℹ️ <b>Тест «Три экрана Элдера» ({now_str} Алматы)</b>\n"
            f"Активных точек входа сейчас нет.\n\n"
            f"📊 <b>Тренды:</b> {', '.join(statuses)}"
        )
    else:
        print(f"[{now_str}] Сигналов нет. Проверено монет: {len(statuses)}", flush=True)


if __name__ == "__main__":
    main()
