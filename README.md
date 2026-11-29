> 🚀 **free trading signals — daily picks** — [start here](https://194-242-56-10.sslip.io/m/gh)

# Agentic Trading Kit for Robinhood

**Start here:** [What you need](#what-you-need) · [Setup](#setup) · [Free 24/7 server](docs/ORACLE_SETUP.md) · [Plug in your own strategy](#plug-in-your-own-strategy)

**Use your own strategy.** This kit connects an AI trading agent to your Robinhood agent account, runs your rules on every trading day, and sends each order to your phone for approval. You get a Robinhood-style dashboard showing your P/L, positions, the daily scan, and every trade.

It comes with one example strategy, **Momentum Shift**, so you can watch the whole flow in action before plugging in your own. Using it is optional.

> **This is real money. Read this first.** The kit places real orders in a real brokerage account. Strategies lose money, backtests are hypothetical, and none of this is financial advice. Leave trade approvals on, start small, and only trade money you can afford to lose.

---

## How it works

```
 1. BUILD          2. RUN                 3. SEND                    4. ASK              5. YOU
 IDE + AI    -->   Your server      -->   Robinhood agent      -->   Robinhood app  -->  Tap approve
 (Claude Code      (Oracle Cloud free     connection (official       on your phone       (then it executes;
  or Codex)         or your PC):          MCP) into your                                  decline = nothing
 clone the kit,     scan, plan,           agent account                                   happens)
 write your         guardrails,
 strategy           dashboard
```

You're the human in the loop: the agent does the work, and nothing executes until you tap.

Every trading day:
- **4:45 PM ET:** scan. Closes are pulled in, your strategy runs, and tomorrow's plan is shown.
- **9:40 AM ET:** orders go out. Sells run first; buys wait until the sells fill, and only settled cash is used.
- **You** tap approve in the Robinhood app. A 10:30 AM retry catches anything that was still waiting on you.
- **Every 5 minutes** while the market is open, the dashboard refreshes.

---

## Plug in your own strategy

1. Copy `strategies/template/` to `strategies/my_strategy/`.
2. Edit `strategy.py`: set `UNIVERSE` (the tickers you'll trade) and write `decide()` — given the prices and your account, decide what you sell, what you buy, how much, and why.
3. Edit `strategy.json`: the name, rules, and limits for the dashboard.
4. In `config.json`, set `"strategy": "my_strategy"`.
5. Run `./run_local.sh test`, then `./run_local.sh scan`, and check the plan on the dashboard.

The exact inputs and outputs are in [docs/STRATEGY_CONTRACT.md](docs/STRATEGY_CONTRACT.md). The kit takes care of Robinhood, scheduling, approvals, and the hard limits; your file only makes the decisions.

A strategy is only as good as the rules you give it. If you can't trade it by hand, an agent won't fix that.

---

## What you need

| Account / tool | Why | Cost |
|---|---|---|
| **Robinhood** account in good standing | Your brokerage. While connecting, you'll open a separate **agent account** for the kit ([how Robinhood onboards an external agent](https://robinhood.com/us/en/support/articles/onboarding-an-external-agent/)). | Free |
| **Robinhood app** on your phone | Trade approvals: every order waits for your tap. Turn approvals **on** for the agent account. | Free |
| **Oracle Cloud** account *(optional, recommended)* | A free server that runs the kit 24/7. Needs a card for identity checks. Step by step: [docs/ORACLE_SETUP.md](docs/ORACLE_SETUP.md). | Always Free tier |
| An **IDE + AI coding assistant** *(recommended)* | Claude Code or Codex to clone the kit, read the code with you, and write your own strategy file. | Your AI subscription |
| A **terminal** | Mac: Terminal. Windows: PowerShell. | Free |
| **Python 3.10+** *(only if you run it on your own computer)* | Runs the kit locally. | Free |
| **GitHub** account *(optional)* | Fork the repo to keep your own strategy in version control. | Free |
| **Claude or ChatGPT** with the Robinhood connector *(optional)* | Talk to your agent account directly. Not needed for the kit. | Varies |

The kit only ever trades the agent account. Your other Robinhood accounts stay separate.

---

## Setup

### 1. Get the code

```sh
git clone https://github.com/aabrole/agentic-trading-kit.git
cd agentic-trading-kit
```

### 2. Run it

**On your computer** (easiest to try; it only trades while your computer is awake):

```sh
./run_local.sh
```

Open http://127.0.0.1:8780.

**On a free cloud server** (runs 24/7): follow **[docs/ORACLE_SETUP.md](docs/ORACLE_SETUP.md)**: create the free account and server, open ports 80 and 443, log in, clone the repo, then:

```sh
bash deploy/install.sh
```

It prints your dashboard address (`https://<your-ip-with-dashes>.sslip.io`) and a password, once. Save it.

### 3. Connect Robinhood

1. On the dashboard, tap **Connect Robinhood**. Robinhood opens in a new tab.
2. Sign in, finish the agent account setup and verification Robinhood asks for, then tap **Allow**.
3. You'll land on a page that **won't load**. Its address starts with `http://localhost`. That's expected.
4. Copy that whole address, paste it into the dashboard, and tap **Finish connecting**.

The address carries a one-time code. Your server checks it and trades it for a secure token. Your password never touches the kit.

### 4. Check the plan

Tap **Refresh scan**. "Next session plan" shows exactly what the agent would do. Run a dry run to test the whole path without placing orders:

```sh
./run_local.sh dry-run
```

### 5. Turn on trading

- **Computer:** schedule `./run_local.sh trade` for 9:40 AM ET on weekdays (`deploy/launchd/` has a Mac example), or run it by hand.
- **Server:** `sudo systemctl enable --now agent-trade.timer`

Orders arrive in the Robinhood app. Approve or decline each one.

### 6. Pause anytime

The **Pause agent** button on the dashboard stops all trading until you resume.

---

## Troubleshooting

| You see | Do this |
|---|---|
| "That address is from an earlier try" | Tap **Reopen**, Allow again, paste the newest address. |
| "Reconnect required" | Robinhood ended the session. Tap **Reconnect**. |
| Buys say "deferred" | They wait for your sell approvals to fill. Approve the sells; the 10:30 retry places the buys. |
| A buy is skipped for cash | Money from a recent sale hasn't settled yet. It's usable the next business day. |
| "stale data" | Yahoo hadn't published yesterday's close yet. The retry usually fixes it. |

---

## The example strategy: Momentum Shift

Daily ETF momentum across SPY, QQQ, IWM, EFA, EEM, IEF, TLT, GLD and VNQ: hold the top two by 12-month return that are above their 200-day average, 45% each, with an 8% trailing exit. Rules and the honest backtest are in [strategies/momentum_shift/STRATEGY.md](strategies/momentum_shift/STRATEGY.md). In its 2023-2025 backtest it trailed the S&P 500 (with much smaller drawdowns). It's here to show the flow, not as a recommendation.

---

## Files

```
app/          dashboard, Robinhood connection, daily runner, strategy loader
strategies/   momentum_shift/ (example), template/ (start here)
deploy/       install.sh for a cloud server, systemd units, Caddy, Mac launchd example
docs/         STRATEGY_CONTRACT.md, ORACLE_SETUP.md
state/        created at runtime: your tokens, logs and history (never commit it)
```

Not financial advice. You are responsible for every order you approve.


---

### 📡 Follow

free trading signals — daily picks → https://194-242-56-10.sslip.io/m/gh
