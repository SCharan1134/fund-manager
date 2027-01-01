# AI paper fund

An AI-assisted fund manager for NSE stocks, running on **paper money only**. It has no code that can place a real order.

## Run it
1. Install Python 3.11 or newer, then `pip install -r requirements.txt`
2. Get a free key from Google AI Studio, copy `.env.example` to `.env`, and put the key in it. The app reads the key only from `.env`, never from system environment variables
3. After 7 pm IST on trading days: `python run.py`
4. Open `docs/index.html`

`python run.py --check` makes one small request each to Yahoo, Google News, NSE and Gemini and says which are working. It does not run the fund. The Gemini call is charged to the AI wallet.

Missed days are caught up on the next run. `python -m pytest tests` checks the code (`pip install pytest` first).

## Run it free without your laptop
Push this folder to a GitHub repo and add the secret `GEMINI_API_KEY` (Settings, Secrets and variables, Actions).
`.github/workflows/daily.yml` then runs it at about 8:17 pm IST, Monday to Friday, and saves the new dashboard in the repo.
It then publishes the dashboards with GitHub Pages (`.github/workflows/pages.yml`): this fund on the front page, and the separate project in `intraday-agent` at `/intraday.html`. Turn that on once: Settings, Pages, Source, GitHub Actions. On a free GitHub account the repo must be public. Anyone with the link can see the page.

## How it decides
| Step | Who | What |
|---|---|---|
| Shortlist | Fixed rules | Strongest 6 and 12-month price trend for its risk, above the 200-day average, from the 500 most-traded stocks |
| Review | AI | Reads headlines and company numbers, vetoes red flags, gives a chance of beating the Nifty 500 |
| News scan | Plain code, then AI, daily | Reads NSE announcements for the 500 ranked stocks. Red flags block new buys for 90 days |
| Buy | Fixed rules | Up to 2 large, 2 mid, 2 small, equal money, filled at the next day's open with costs |
| Watch | AI, daily | Can ask to sell on a serious red flag |
| Sell | Fixed rules | 25% fall from the high, below the 200-day average, or trend fades |

A second book runs the same rules without the AI, so you can see if the AI earns its cost.

## Daily news scan
`fm/scan.py` reads NSE's free corporate announcements feed on each run and matches companies to symbols by exact name, using NSE's official equity list. No match means the filing is skipped.

- **Red** (auditor resignation, qualified accounts, default, downgrade, fraud, regulator action, insolvency, promoter pledge): closes the stock to new buys in the AI book for 90 days. A held stock is sold only if the AI also confirms the red flag.
- **Good** (results, order wins, rating upgrade, promoter buying): goes on a watchlist. The AI sees it only if the fixed rules shortlist that stock at the next monthly review. It never causes a buy or changes the ranking.
- At most 10 filings a day go to the AI, in one call. The rest, and any day the AI is off, are marked "not checked by AI". Those can block a buy but never cause a sale.
- The book without AI ignores all of this. Settings are under `[scan]` in `config.toml`.

Limits to know:
- The feed only holds the current calendar day. Filings made after your run, on weekends, or on days you skip are not seen.
- Many filings say only "Credit Rating" or "Action(s) taken or orders passed", with the detail inside an attachment. The scan does not open attachments, so it ignores these instead of guessing.

## If data is missing
- Stocks Yahoo drops are asked for again in smaller groups. With no prices or no Nifty 500 index, the run stops and nothing is changed.
- A held stock with no price today is kept, never sold for that reason.
- If under 90% of stocks have a price on a review day, the monthly review waits for the next run.

## AI wallet
Starts with ₹100. Every call is charged at list price, even on the free tier. After that, only booked profit refills it.
At zero the AI is switched off and buys stop. The fixed stops and exits keep working.

## Files
`config.toml` settings, `MANDATE.md` the note the AI works under, `state/state.json` the full record, `fm/` the code.

## Good to know
- Cap groups are by traded value, not the official large/mid/small lists.
- Prices are adjusted for splits and bonuses. Dividends are left out of the fund and the index alike. A company split-off can look like a loss.
- `universe.csv` is the 800 most-traded stocks in December 2026. Refresh it about twice a year.
- Yahoo and Google News are free and unofficial. NSE's feed is official, but NSE may refuse requests from cloud servers such as GitHub's. The run then notes it in the diary and carries on.
- If Yahoo stops working, set `source = "github"` in `config.toml`.
- This is a test tool, not financial advice.
