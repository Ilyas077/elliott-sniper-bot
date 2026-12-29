import os
import json
import time
import base64
import requests
from datetime import datetime, timezone, timedelta

# ================= НАСТРОЙКИ ПОД ПРОП-СЧЁТ HASH HEDGE ($10 000) =================
TELEGRAM_TOKEN = "".join((os.environ.get("TG_TOKEN") or "").split())
CHAT_ID = "".join((os.environ.get("TG_CHAT_ID") or "").split())

DEPOSIT_USDT = 10000.0          # Размер счёта Hash Hedge ($10 000)
RISK_PCT = 0.25                 # Безопасный риск $25 на сделку
MAX_SIGNALS_PER_SESSION = 3     # Максимум 3 сделки на Европу и 3 на Америку

# Победитель годового теста — фильтр ширины стопа (макс. просадка всего -$466.2):
MIN_SL_PCT = 0.45               # Отсекает тиковый шум (< 0.45%)
MAX_SL_PCT = 1.60               # Отсекает зависание сделок (> 1.60%)

# None = каждая монета использует свой индивидуальный RR из таблицы ниже
FORCE_RR = None

HOLIDAYS = (
    (12, 25),  # Рождество
    (1, 1),    # Новый год
)

# 1. Дневное окно ЕВРОПА (12:00 - 16:00 Алматы) -> вынос Азии (05:00 - 12:00)
# (min_pct, max_pct, rr, use_ema200, use_vol)
EU_CONFIG = {
    "ENAUSDT":  (0.8, 4.5, 2.5, False, False),
    "BNBUSDT":  (0.4, 2.5, 2.5, False, False),
    "SUIUSDT":  (0.6, 3.5, 1.5, False, False),
    "UNIUSDT":  (0.6, 3.5, 2.0, False, True),
    "AAVEUSDT": (0.8, 4.5, 1.5, False, False),
    "ETHUSDT":  (0.8, 4.5, 2.5, True,  False),
    "LDOUSDT":  (0.6, 3.5, 2.0, False, True),
    "ICPUSDT":  (0.6, 3.5, 2.5, True,  False),
    "INJUSDT":  (0.6, 3.5, 2.5, False, True),
    "SOLUSDT":  (0.8, 4.5, 1.5, True,  False),
    "BTCUSDT":  (0.8, 4.5, 1.5, True,  False),
    "JTOUSDT":  (0.6, 3.5, 1.5, False, True),
}

# 2. Вечернее окно АМЕРИКА (18:00 - 22:00 Алматы) -> вынос Европы (12:00 - 18:00)
US_CONFIG = {
    "LDOUSDT":  (0.4, 2.5, 2.5, False, True),
    "ZECUSDT":  (0.8, 4.5, 2.5, False, True),
    "JTOUSDT":  (0.6, 3.5, 2.0, True,  False),
    "SOLUSDT":  (0.4, 2.5, 1.5, True,  True),
    "LTCUSDT":  (0.4, 2.5, 2.5, True,  True),
    "TIAUSDT":  (0.6, 3.5, 2.0, False, True),
    "DASHUSDT": (0.8, 4.5, 1.5, True,  False),
    "JUPUSDT":  (0.8, 4.5, 2.0, True,  True),
    "SUIUSDT":  (0.4, 2.5, 2.5, True,  True),
    "TAOUSDT":  (0.8, 4.5, 2.5, True,  True),
    "ICPUSDT":  (0.4, 2.5, 2.0, True,  False),
}

STATE_FILE = "state.json"
ALMATY_TZ = timezone(timedelta(hours=5))
# ==============================================================================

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

    if now_alm.weekday() >= 5:
        print(f"[{time_str}] Выходной день. Спим до понедельника.", flush=True)
        return
    if (now_alm.month, now_alm.day) in HOLIDAYS:
        print(f"[{time_str}] Праздничный день на западных биржах. Пропускаем.", flush=True)
        return

    hr_utc = now_utc.hour

    if 7 <= hr_utc < 11:
        sess_tag = "EU"
        sess_title = "ЕВРОПА (вынос Азии)"
        range_label = "Азия (05:00–12:00)"
        cfg_map = EU_CONFIG
        base_start, base_end = 0, 7
        trade_start, trade_end = 7, 11
    elif 13 <= hr_utc < 17:
        sess_tag = "US"
        sess_title = "АМЕРИКА (вынос Европы)"
        range_label = "Европа (12:00–18:00)"
        cfg_map = US_CONFIG
        base_start, base_end = 7, 13
        trade_start, trade_end = 13, 17
    else:
        print(f"[{time_str}] Вне торговых окон (12:00-16:00 и 18:00-22:00 Алматы). Спим.", flush=True)
        return

    state = load_state()
    sess_prefix = f"{sess_tag}_"
    already_sent_today = sum(1 for k in state.keys() if k.startswith(sess_prefix) and k.endswith(today_utc))

    if already_sent_today >= MAX_SIGNALS_PER_SESSION:
        print(f"[{time_str}] Достигнут дневной лимит сессии ({MAX_SIGNALS_PER_SESSION} сигнала). Защита Hash Hedge.", flush=True)
        return

    risk_usdt = DEPOSIT_USDT * (RISK_PCT / 100.0)
    signals = []

    for sym, cfg in cfg_map.items():
        if already_sent_today + len(signals) >= MAX_SIGNALS_PER_SESSION:
            break

        min_pct, max_pct, best_rr, use_ema, use_vol = cfg
        rr = float(FORCE_RR) if FORCE_RR is not None else float(best_rr)

        day_key = f"{sess_tag}_{sym}_{today_utc}"
        if day_key in state:
            continue

        candles = get_15m_candles(sym, limit=250)
        if len(candles) < 210:
            continue

        closes = list(c.get("close") for c in candles)
        ema200 = calc_ema200(closes)

        vols = list(c.get("vol") for c in candles[-21:-1])
        vol_sma = sum(vols) / len(vols) if vols else 0.0

        base_box = list(c for c in candles if c.get("date") == today_utc and base_start <= c.get("hour_utc") < base_end)
        trade_box = list(c for c in candles if c.get("date") == today_utc and trade_start <= c.get("hour_utc") < trade_end)

        if len(base_box) < 20 or len(trade_box) == 0:
            continue

        box_high = max(c.get("high") for c in base_box)
        box_low = min(c.get("low") for c in base_box)
        rng_pct = round(((box_high - box_low) / box_low) * 100.0, 2)

        if not (min_pct <= rng_pct <= max_pct):
            continue

        swept_high = any(c.get("high") > box_high for c in trade_box)
        swept_low = any(c.get("low") < box_low for c in trade_box)

        last = trade_box[-1]
        o, c, v = last.get("open"), last.get("close"), last.get("vol")

        vol_ok = (v >= vol_sma * 1.1) if use_vol else True
        up_ok = (c > ema200) if use_ema else True
        dn_ok = (c < ema200) if use_ema else True

        if swept_high and c < box_high and c < o and dn_ok and vol_ok:
            entry = c
            sl = box_high * 1.002
            risk_per_coin = sl - entry
            sl_pct = round((risk_per_coin / entry) * 100.0, 2)

            if not (MIN_SL_PCT <= sl_pct <= MAX_SL_PCT):
                print(f"[{time_str}] {sym}: SHORT отклонён из-за стопа {sl_pct}% (норма {MIN_SL_PCT}-{MAX_SL_PCT}%)", flush=True)
                continue

            state.update({day_key: "SHORT"})
            tp = entry - risk_per_coin * rr
            pos_coins = round(risk_usdt / risk_per_coin, 3)
            pos_usdt = round(pos_coins * entry, 1)
            profit_usdt = round(risk_usdt * rr, 1)
            card = (
                f"🔴🎯 <b>{sess_tag} SWEEP SHORT — {sym}.P (15M)</b>\n\n"
                f"📦 {range_label}: <code>{fmt_price(box_low)}</code> — <code>{fmt_price(box_high)}</code> ({rng_pct}%)\n"
                f"🪝 Снятие ликвидности сверху + возврат в диапазон\n\n"
                f"💰 Вход: <code>{fmt_price(entry)}</code>\n"
                f"🛑 Стоп-лосс: <code>{fmt_price(sl)}</code> (-{risk_usdt}$ | {sl_pct}%)\n"
                f"🎯 Тейк-профит (1:{rr}): <code>{fmt_price(tp)}</code> (+{profit_usdt}$)\n"
                f"⚖️ Объём: <b>{pos_coins} {sym.replace('USDT', '')}</b> (~{pos_usdt}$)"
            )
            signals.append(card)

        elif swept_low and c > box_low and c > o and up_ok and vol_ok:
            entry = c
            sl = box_low * 0.998
            risk_per_coin = entry - sl
            sl_pct = round((risk_per_coin / entry) * 100.0, 2)

            if not (MIN_SL_PCT <= sl_pct <= MAX_SL_PCT):
                print(f"[{time_str}] {sym}: LONG отклонён из-за стопа {sl_pct}% (норма {MIN_SL_PCT}-{MAX_SL_PCT}%)", flush=True)
                continue

            state.update({day_key: "LONG"})
            tp = entry + risk_per_coin * rr
            pos_coins = round(risk_usdt / risk_per_coin, 3)
            pos_usdt = round(pos_coins * entry, 1)
            profit_usdt = round(risk_usdt * rr, 1)
            card = (
                f"🟢🎯 <b>{sess_tag} SWEEP LONG — {sym}.P (15M)</b>\n\n"
                f"📦 {range_label}: <code>{fmt_price(box_low)}</code> — <code>{fmt_price(box_high)}</code> ({rng_pct}%)\n"
                f"🪝 Снятие ликвидности снизу + возврат в диапазон\n\n"
                f"💰 Вход: <code>{fmt_price(entry)}</code>\n"
                f"🛑 Стоп-лосс: <code>{fmt_price(sl)}</code> (-{risk_usdt}$ | {sl_pct}%)\n"
                f"🎯 Тейк-профит (1:{rr}): <code>{fmt_price(tp)}</code> (+{profit_usdt}$)\n"
                f"⚖️ Объём: <b>{pos_coins} {sym.replace('USDT', '')}</b> (~{pos_usdt}$)"
            )
            signals.append(card)

        time.sleep(0.15)

    keys = list(state.keys())[-80:]
    save_state({k: state.get(k) for k in keys})

    if signals:
        header = f"🎯 <b>БОТ №1: РАЗВОРОТ СЕССИИ ({sess_title}) | {time_str}</b>\n👉 <i>Действие: вход по рынку в разворот диапазона</i>\n\n"

        send_telegram(header + "\n\n".join(signals))

if __name__ == "__main__":
    main()
