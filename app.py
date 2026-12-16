import gzip
import io
import json
import time
from datetime import datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st

IST = ZoneInfo("Asia/Kolkata")
BASE = "https://api.upstox.com"
INSTRUMENTS_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"

st.set_page_config(page_title="ATM Option Sheet - Upstox", layout="wide")
st.title("ATM CE/PE Sheet Automation (Upstox)")


# ----------------------------- Upstox helpers -----------------------------
class UpstoxError(Exception):
    pass


def api_get(path: str, token: str):
    r = requests.get(
        BASE + path,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        timeout=30,
    )
    time.sleep(0.25)  # stay under rate limits
    if r.status_code != 200:
        raise UpstoxError(f"{r.status_code}: {r.text[:200]}")
    return r.json()


def day_of(expiry) -> str:
    """Contracts may return expiry as 'YYYY-MM-DD' or epoch milliseconds."""
    if isinstance(expiry, (int, float)):
        return datetime.fromtimestamp(expiry / 1000, IST).strftime("%Y-%m-%d")
    return str(expiry)[:10]


@st.cache_data(ttl=24 * 3600, show_spinner="Downloading Upstox instrument list...")
def load_equity_keys() -> dict:
    """Map NSE equity trading symbol -> instrument_key."""
    raw = requests.get(INSTRUMENTS_URL, timeout=120).content
    data = json.loads(gzip.decompress(raw))
    return {
        d["trading_symbol"].upper(): d["instrument_key"]
        for d in data
        if d.get("segment") == "NSE_EQ" and d.get("instrument_type") == "EQ"
    }


def first_5min_candle(key: str, token: str, today: str):
    """Return [time, open, high, low, close, vol, oi] for the 09:15 candle."""
    path = f"/v3/historical-candle/intraday/{quote(key, safe='')}/minutes/5"
    candles = api_get(path, token)["data"]["candles"]
    for c in candles:
        if c[0].startswith(f"{today}T09:15"):
            return c
    return None


def prev_day_high_low(inst_key: str, token: str, today: str):
    to_d = (datetime.now(IST) - timedelta(days=1)).strftime("%Y-%m-%d")
    from_d = (datetime.now(IST) - timedelta(days=12)).strftime("%Y-%m-%d")
    path = f"/v3/historical-candle/{quote(inst_key, safe='')}/days/1/{to_d}/{from_d}"
    candles = api_get(path, token)["data"]["candles"]  # newest first
    candles = [c for c in candles if c[0][:10] < today]
    if not candles:
        return None, None
    return candles[0][2], candles[0][3]


def process_stock(symbol: str, key: str, token: str, today: str) -> dict:
    row = {"Stock": symbol, "Instrument Key": key}
    c = first_5min_candle(key, token, today)
    if c is None:
        raise UpstoxError("No 09:15 five-minute candle found for today (holiday / not traded yet).")
    close, high = c[4], c[2]
    row["Open Price (1st 5m Close)"] = close
    row["1st 5m High (info)"] = high

    contracts = api_get(f"/v2/option/contract?instrument_key={quote(key, safe='')}", token)["data"]
    expiries = sorted({day_of(x["expiry"]) for x in contracts if day_of(x["expiry"]) >= today})
    if not expiries:
        raise UpstoxError("No active option contracts found.")
    expiry = expiries[0]
    chain = [x for x in contracts if day_of(x["expiry"]) == expiry]
    strikes = sorted({x["strike_price"] for x in chain})
    # nearest strike to the first 5-min CLOSE (ties -> lower strike)
    strike = min(strikes, key=lambda s: (abs(s - close), s))
    row["ATM Strike"] = strike
    row["Expiry"] = expiry

    for side in ("CE", "PE"):
        opt = next(
            (x for x in chain if x["instrument_type"] == side and x["strike_price"] == strike),
            None,
        )
        if opt is None:
            row[f"{side} Symbol"] = None
            row[f"{side} Prev Day High"] = None
            row[f"{side} Prev Day Low"] = None
            continue
        hi, lo = prev_day_high_low(opt["instrument_key"], token, today)
        row[f"{side} Symbol"] = opt.get("trading_symbol")
        row[f"{side} Prev Day High"] = hi
        row[f"{side} Prev Day Low"] = lo
    return row


# --------------------------------- UI -------------------------------------
now = datetime.now(IST)
today = now.strftime("%Y-%m-%d")

with st.sidebar:
    st.header("Settings")
    token = st.secrets.get("UPSTOX_TOKEN", "") if hasattr(st, "secrets") else ""
    token = st.text_input(
        "Upstox access token (expires daily)",
        value=token,
        type="password",
        help="Generate a fresh token every morning. Optionally store as UPSTOX_TOKEN in Streamlit secrets.",
    )
    st.caption(f"IST now: {now:%d-%b-%Y %H:%M:%S}")
    if now.strftime("%H%M") < "0921":
        st.warning("First 5-min candle completes at 09:20 IST. Run after 09:21.")

st.markdown(
    "Enter NSE stock symbols (e.g. `RELIANCE`, `TCS`). The app fetches the **first 5-minute close** "
    "(Open Price), picks the **ATM strike nearest that close**, then gets the **previous-day high/low** "
    "of that strike's **CE** and **PE**."
)

default = pd.DataFrame({"Stock": ["RELIANCE", "TCS", "INFY"], "Instrument Key (optional override)": ["", "", ""]})
stocks_df = st.data_editor(default, num_rows="dynamic", use_container_width=True)

if st.button("Fetch data", type="primary"):
    if not token:
        st.error("Please enter your Upstox access token in the sidebar.")
        st.stop()

    try:
        key_map = load_equity_keys()
    except Exception as e:
        key_map = {}
        st.warning(f"Could not load instrument list ({e}). Provide instrument keys manually.")

    results, errors = [], []
    items = stocks_df.dropna(subset=["Stock"]).to_dict("records")
    bar = st.progress(0.0)
    for i, it in enumerate(items, 1):
        sym = str(it["Stock"]).strip().upper()
        if not sym:
            continue
        key = str(it.get("Instrument Key (optional override)") or "").strip() or key_map.get(sym)
        try:
            if not key:
                raise UpstoxError("Instrument key not found; type it in the override column.")
            results.append(process_stock(sym, key, token, today))
        except Exception as e:
            errors.append({"Stock": sym, "Error": str(e)})
        bar.progress(i / max(len(items), 1))

    if results:
        out = pd.DataFrame(results)
        st.success(f"Done: {len(results)} stock(s).")
        st.dataframe(out, use_container_width=True)
        buf = io.BytesIO()
        out.to_excel(buf, index=False, sheet_name="ATM Data")
        c1, c2 = st.columns(2)
        c1.download_button("Download Excel", buf.getvalue(), f"atm_data_{today}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        c2.download_button("Download CSV", out.to_csv(index=False), f"atm_data_{today}.csv", "text/csv")
    if errors:
        st.error("Some stocks failed:")
        st.dataframe(pd.DataFrame(errors), use_container_width=True)
