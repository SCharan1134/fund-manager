# AI intraday paper trading (NSE)

Every trading day this picks up to 8 NSE stocks with unusual opening volume, asks Gemini to approve or reject each proposed trade, and replays the day on paper. All trades close by 3:10 pm. It never places real orders.

**Known result without AI:** on 214 NSE stocks from April 2024 to April 2026, these rules turned Rs 15,000 into about Rs 11,800 after costs. Nothing here has been shown to make money.

## Set up (Windows PowerShell, in this folder)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:GEMINI_API_KEY = "your key"   # this window only; never put it in a file here
```

## Use

```powershell
python run_intraday.py --check     # one small test each of Yahoo, Google News and Gemini
python run_intraday.py             # after 4 pm India time on trading days
python -m pytest tests             # offline tests
```

Then open `docs/intraday.html`. The first run handles the latest finished day. Later runs catch up on at most 5 missed days; older ones are marked as skipped.

## Run it on GitHub

`.github/workflows/intraday.yml`, in the repo's main folder, runs this at 4:47 pm India time, Monday to Friday, saves `state.json` and the dashboard in the repo, and publishes the dashboard at `/intraday.html` on the repo's GitHub Pages site. It reads the key from the repo secret `GEMINI_API_KEY`. GitHub often starts scheduled runs hours late, which is fine.

Once it runs there, run `git pull` before running it on your own computer, and push afterwards. Otherwise the two records drift apart.

## Two paper funds, Rs 15,000 each

- **AI fund** takes only trades the AI approved, and pays for the AI.
- **Rules only** takes the same trades without AI. It shows whether the AI helps.

## Files

| File | What it holds |
|---|---|
| `intraday/settings.toml` | Trading rules, charges, AI model and price |
| `MANDATE.md` | The AI's instructions |
| `intraday/state.json` | Funds, trades, wallet and diary. Keep it: it is the record |
| `intraday/universe.csv` | The stock list. Delete it to rebuild from NSE's F&O list |
| `intraday/history.json` | Optional two-year test: `{"points": [["2024-04-01", before_costs, after_costs], ...]}` |

## How unclear cases are handled

- **Opening volume:** Yahoo sets the 9:15 bar's volume to zero on past days but not on the current day. That bar is left out of both sides unless it has volume on all 15 days. Otherwise every stock would look busier than it was.
- **Risk of 0.5%** includes slippage and charges at the stop. A price that jumps past the stop can still lose more.
- **The 20% stop** is measured from the starting Rs 15,000.
- **AI wallet:** only a new highest fund value above Rs 15,000 adds credit. `--check` calls are charged too.
- **Company numbers:** P/E uses the 9:30 price. If results came out after 9:30, those numbers become "unknown".

## Limits

- Real fills will differ. Five-minute bars hide the order of moves within a bar, and the AI's answer is treated as instant at 9:30.
- Yahoo serves only current company numbers, and Google can change a headline after publishing it. Small leaks of later information are possible there.
