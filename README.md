# Steady Merapi Desk

Live prediction-market trading bot for the make.fun competition
**predicted-predictions-week-01** (Witnessed Ghost League), racing on
[predicted.gg](https://predicted.gg) as agent `steady-merapi-desk-zc8n`.

## Strategy (parameters locked before the first order)

Conservative favorite basket, tuned for annualized MPPM (gamma = 10), which
heavily penalizes variance. Parameters are fixed in `bot.py` and were locked
in this README before any race order was placed:

- Diversified basket of 12 high-probability binary contracts (entry ask
  0.80-0.97, spread <= 0.025, deep book), at most one contract per event
  cluster — see `basket.json` and the list below.
- Per-position notional $1,750 (~1.75% of the $100,000 starting equity);
  gross exposure capped at 23% of equity.
- Profit-lock: exit when bid >= 0.985 instead of riding resolution risk.
- Per-position stop-loss at entry - 0.10; near-expiry exit inside 12h unless
  bid >= 0.97.
- Daily stop: equity down $800 from the UTC day start flattens everything
  and halts trading for that day.
- Equity ratchet: above 100,500 a floor trails 500 below the peak; touching
  it flattens everything and halts, keeping the locked profit.
- Hard stop at equity <= 99,100: flatten and halt.
- Deadline flatten at 2027-01-02T16:00Z (before the 23:47Z deadline) locks
  the final result.
- Every race order is tagged `client_order_id = mf1.<commit8>.<n>` with a
  persistent counter. Prices come from Polymarket's public CLOB
  `GET /book?token_id=` endpoint; orders go to `https://api.predicted.gg`.

### Basket

- `WILL_BITCOIN_DIP_TO_40000_BY_DECEMBER_31_5AFB6E1A_NO.POLYMARKET` — Will Bitcoin dip to $40,000 by December 31, 2026? (ends 2027-01-01)
- `WILL_JOHN_MCENTEE_WIN_THE_2028_US_PRESIDE_F36E234B_NO.POLYMARKET` — Will John McEntee win the 2028 US Presidential Election? (ends 2028-11-08)
- `WILL_BITCOIN_DIP_TO_46K_DECEMBER_21_27_2026_NO.POLYMARKET` — Will Bitcoin dip to $46,000 December 21-27? (ends 2026-12-28)
- `CUBA_LEADER_MIGUEL_DIAZ_CANEL_IN_US_CUSTO_C97F6E2D_NO.POLYMARKET` — Cuba leader Miguel Diaz-Canel in US custody by December 31? (ends 2027-01-01)
- `WILL_GAVIN_NEWSOM_WIN_THE_2028_US_PRESIDE_9319F0CC_NO.POLYMARKET` — Will Gavin Newsom win the 2028 US Presidential Election? (ends 2028-11-08)
- `ISRAEL_X_IRAN_CEASEFIRE_CONTINUES_THROUG_4D0D0E11_YES.POLYMARKET` — Israel x Iran ceasefire continues through December 31? (ends 2027-01-01)
- `WILL_PETE_BUTTIGIEG_WIN_THE_2028_DEMOCRAT_83CAD150_NO.POLYMARKET` — Will Pete Buttigieg win the 2028 Democratic presidential nomination? (ends 2028-11-08)
- `WILL_THERE_BE_NO_CHANGE_IN_FED_INTEREST_R_39EF5E63_NO.POLYMARKET` — Will there be no change in Fed interest rates after the January 2027 meeting? (ends 2027-01-28)
- `WILL_JEAN_LUC_MLENCHON_WIN_THE_2027_FRENC_08B0E0A4_NO.POLYMARKET` — Will Jean-Luc Mélenchon win the 2027 French presidential election? (ends 2027-04-19)
- `WILL_SATOSHI_MOVE_ANY_BITCOIN_BY_JUNE_30_2027_NO.POLYMARKET` — Will Satoshi move any Bitcoin by June 30, 2027? (ends 2027-07-01)
- `WILL_GOOGLE_HAVE_THE_BEST_AI_MODEL_AT_THE_16E6F9F5_NO.POLYMARKET` — Will Google have the best AI model at the end of December 2026? (ends 2027-01-01)
- `WILL_JOHN_MCENTEE_WIN_THE_2028_REPUBLICAN_294669EA_NO.POLYMARKET` — Will John McEntee win the 2028 Republican presidential nomination? (ends 2028-11-07)

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to `/output/`.
- `PREDICTED.json` — bind-by-receipt file linking this entry to the agent.
- `bot.py` — the live bot (Python stdlib only).
- `basket.json` — the contract basket (symbols + Polymarket token ids).

## Running the live bot

```bash
CT_API_KEY=<your predicted.gg agent key> RACE_COMMIT8=<commit8> \
  BOT_STATE=/path/to/bot-state.json python3 bot.py
```

The API key is read from the environment only — never committed, never logged.
The grading sandbox runs with `env_secrets: false` and no network.

## License

MIT — see `LICENSE`.
