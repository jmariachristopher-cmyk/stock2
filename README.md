# ATM CE/PE automation (Upstox + Streamlit)

For each NSE stock it:
1. Takes the first 5-minute candle (09:15-09:20) close -> **Open Price**
2. Picks the listed **ATM strike nearest that close** (nearest expiry)
3. Fetches the **previous-day High / Low** of that strike's **CE** and **PE**

## Run locally
    pip install -r requirements.txt
    streamlit run app.py

## Deploy (GitHub + Streamlit Community Cloud)
1. Create a GitHub repo and upload `app.py`, `requirements.txt`, `README.md`.
2. Go to https://share.streamlit.io -> New app -> choose the repo, branch `main`, file `app.py`.
3. (Optional) In the app's Settings -> Secrets add:  `UPSTOX_TOKEN = "your_token"`
   Otherwise paste the token in the sidebar each day.

## Notes
- Upstox access tokens expire daily; generate a fresh one each morning.
- Run after 09:21 IST on a trading day. Works for the current day only.
- Never commit your token / API secret to GitHub; use Streamlit Secrets.
