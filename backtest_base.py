"""
============================================================================
ORB_Zarattini — Backtest Base v4 (SQL-first, rápido)
============================================================================
Calcula ORB ranges y filtros en SQL. Python solo simula trades.

USO:
    cd C:\\ORB_Zarattini
    python backtest_base.py --start 2024-07-01 --end 2024-12-31
============================================================================
"""

import sys
import json
import time
import argparse

import duckdb
import pandas as pd
import numpy as np

DB_PATH = r"C:\OBR\data\market_data.duckdb"
INITIAL_CAPITAL = 10_000
COMMISSION_PER_SHARE = 0.005
SLIPPAGE_PCT = 0.0005
RISK_PER_TRADE = 0.01

MIN_PRICE = 5.0
MIN_AVG_VOLUME_14D = 1_000_000
MIN_ATR_14D = 0.50

ORB_START = 570     # 09:30 ET
ORB_END = 575       # 09:35 ET
EOD_CLOSE = 960     # 16:00 ET


def prepare_data(start_date=None, end_date=None):
    con = duckdb.connect(DB_PATH, read_only=True)
    t0 = time.time()

    # 1. Calcular ORB ranges y filtros TODO en SQL
    print(f"[PREP] Calculando filtros y ORB ranges en SQL...", flush=True)

    date_filter = ""
    if start_date:
        date_filter += f" AND date >= '{start_date}'"
    if end_date:
        date_filter += f" AND date <= '{end_date}'"

    # ORB de cada ticker/día + filtros base, todo en una query
    orb_df = con.execute(f"""
        WITH daily_with_tr AS (
            SELECT
                ticker, date, open, high, low, close, volume,
                GREATEST(
                    high - low,
                    ABS(high - LAG(close) OVER (PARTITION BY ticker ORDER BY date)),
                    ABS(low - LAG(close) OVER (PARTITION BY ticker ORDER BY date))
                ) as true_range
            FROM prices_daily
            WHERE volume > 0 AND close > 0
        ),
        filters AS (
            SELECT
                ticker, date, close,
                AVG(volume) OVER (
                    PARTITION BY ticker ORDER BY date
                    ROWS BETWEEN 14 PRECEDING AND 1 PRECEDING
                ) as avg_vol_14d,
                AVG(true_range) OVER (
                    PARTITION BY ticker ORDER BY date
                    ROWS BETWEEN 14 PRECEDING AND 1 PRECEDING
                ) as atr_14d
            FROM daily_with_tr
        ),
        eligible AS (
            SELECT ticker, date, atr_14d
            FROM filters
            WHERE close > {MIN_PRICE}
              AND avg_vol_14d >= {MIN_AVG_VOLUME_14D}
              AND atr_14d >= {MIN_ATR_14D}
              AND avg_vol_14d IS NOT NULL
              AND atr_14d IS NOT NULL
              {date_filter}
        ),
        orb_bars AS (
            SELECT
                p.ticker,
                p.date_et,
                FIRST(p.open ORDER BY p.ts) as orb_open,
                MAX(p.high) as orb_high,
                MIN(p.low) as orb_low,
                LAST(p.close ORDER BY p.ts) as orb_close
            FROM prices_1min p
            INNER JOIN eligible e ON p.ticker = e.ticker AND p.date_et = e.date
            WHERE p.time_min_et >= {ORB_START} AND p.time_min_et < {ORB_END}
            GROUP BY p.ticker, p.date_et
            HAVING COUNT(*) >= 1
        )
        SELECT
            o.ticker,
            o.date_et as date,
            o.orb_open,
            o.orb_high,
            o.orb_low,
            o.orb_close,
            e.atr_14d,
            CASE WHEN o.orb_close > o.orb_open THEN 'LONG'
                 WHEN o.orb_close < o.orb_open THEN 'SHORT'
                 ELSE 'SKIP' END as direction
        FROM orb_bars o
        INNER JOIN eligible e ON o.ticker = e.ticker AND o.date_et = e.date
        WHERE o.orb_close != o.orb_open
          AND (o.orb_high - o.orb_low) > 0.01
        ORDER BY o.date_et, o.ticker
    """).fetchdf()

    print(f"[PREP] {len(orb_df)} setups de ORB calculados en SQL", flush=True)

    if orb_df.empty:
        con.close()
        return []

    # 2. Cargar barras post-ORB para cada setup
    print(f"[PREP] Cargando barras post-ORB...", flush=True)

    day_setups = []
    total = len(orb_df)

    for i, row in orb_df.iterrows():
        if (i + 1) % 5000 == 0 or i == 0:
            pct = int((i + 1) / total * 100)
            print(f"[PREP] {i+1}/{total} ({pct}%)", flush=True)

        ticker = row['ticker']
        date_str = str(row['date'])

        post = con.execute(f"""
            SELECT time_min_et, high, low, close, ts
            FROM prices_1min
            WHERE ticker = '{ticker}'
              AND date_et = '{date_str}'
              AND time_min_et >= {ORB_END}
              AND time_min_et <= {EOD_CLOSE}
            ORDER BY ts
        """).fetchall()

        if not post:
            continue

        day_setups.append({
            'date': date_str,
            'ticker': ticker,
            'direction': row['direction'],
            'orb_high': float(row['orb_high']),
            'orb_low': float(row['orb_low']),
            'atr_14d': float(row['atr_14d']),
            'post_bars': post,  # ya son tuples
        })

    con.close()
    elapsed = time.time() - t0
    print(f"[PREP] {len(day_setups)} setups listos en {elapsed:.1f}s", flush=True)
    return day_setups


def simulate_trades(day_setups):
    all_trades = []
    capital = INITIAL_CAPITAL
    trade_id = 0

    for setup in day_setups:
        direction = setup['direction']
        orb_high = setup['orb_high']
        orb_low = setup['orb_low']
        sl_distance = setup['atr_14d'] * 0.10

        if sl_distance <= 0:
            continue

        shares = int(capital * RISK_PER_TRADE / sl_distance)
        if shares <= 0:
            continue

        breakout_level = orb_high if direction == "LONG" else orb_low

        if shares * breakout_level > capital * 0.95:
            shares = int((capital * 0.95) / breakout_level)
            if shares <= 0:
                continue

        in_trade = False

        for time_min, h, l, c, ts in setup['post_bars']:
            if not in_trade:
                if direction == "LONG" and h >= breakout_level:
                    entry = breakout_level * (1 + SLIPPAGE_PCT)
                    stop = entry - sl_distance
                    in_trade = True
                    entry_time = ts
                elif direction == "SHORT" and l <= breakout_level:
                    entry = breakout_level * (1 - SLIPPAGE_PCT)
                    stop = entry + sl_distance
                    in_trade = True
                    entry_time = ts
                continue

            exit_p = None
            reason = None

            if direction == "LONG":
                if l <= stop:
                    exit_p, reason = stop, "stop"
                elif time_min >= EOD_CLOSE:
                    exit_p, reason = c, "eod"
            else:
                if h >= stop:
                    exit_p, reason = stop, "stop"
                elif time_min >= EOD_CLOSE:
                    exit_p, reason = c, "eod"

            if exit_p is not None:
                pnl_gross = (exit_p - entry) * shares if direction == "LONG" else (entry - exit_p) * shares
                comm = shares * COMMISSION_PER_SHARE * 2
                pnl_net = pnl_gross - comm
                capital += pnl_net
                trade_id += 1

                all_trades.append({
                    'trade_id': trade_id,
                    'ticker': setup['ticker'],
                    'date': setup['date'],
                    'direction': direction,
                    'entry_time': entry_time,
                    'exit_time': ts,
                    'entry_price': round(entry, 4),
                    'exit_price': round(exit_p, 4),
                    'shares': shares,
                    'pnl_gross': round(pnl_gross, 2),
                    'pnl_net': round(pnl_net, 2),
                    'commission': round(comm, 2),
                    'orb_high': round(orb_high, 4),
                    'orb_low': round(orb_low, 4),
                    'stop_loss': round(stop, 4),
                    'atr_14d': round(setup['atr_14d'], 4),
                    'reason_exit': reason,
                })
                break

    return all_trades, capital


def calculate_metrics(all_trades):
    if not all_trades:
        return None

    df = pd.DataFrame(all_trades)
    df['date'] = pd.to_datetime(df['date'])
    df['entry_time'] = pd.to_datetime(df['entry_time'])
    df['exit_time'] = pd.to_datetime(df['exit_time'])

    total = len(df)
    wins = df[df['pnl_net'] > 0]
    losses = df[df['pnl_net'] <= 0]
    n_w, n_l = len(wins), len(losses)

    wr = n_w / total * 100 if total > 0 else 0
    gw = wins['pnl_net'].sum() if n_w > 0 else 0
    gl = abs(losses['pnl_net'].sum()) if n_l > 0 else 0
    pf = gw / gl if gl > 0 else 999
    total_pnl = df['pnl_net'].sum()

    eq = INITIAL_CAPITAL + df['pnl_net'].cumsum()
    eq = pd.concat([pd.Series([INITIAL_CAPITAL]), eq]).reset_index(drop=True)
    max_dd = ((eq - eq.cummax()) / eq.cummax() * 100).min()

    daily_pnl = df.groupby('date')['pnl_net'].sum()
    sharpe = (daily_pnl.mean() / daily_pnl.std()) * np.sqrt(252) if len(daily_pnl) > 1 and daily_pnl.std() > 0 else 0

    durations = (df['exit_time'] - df['entry_time']).dt.total_seconds() / 60
    trades_per_day = df.groupby('date').size()
    exit_reasons = df['reason_exit'].value_counts().to_dict()
    ticker_pnl = df.groupby('ticker').agg(trades=('pnl_net', 'count'), pnl=('pnl_net', 'sum')).sort_values('pnl', ascending=False)

    return {
        'total_trades': total, 'winning_trades': n_w, 'losing_trades': n_l,
        'win_rate': round(wr, 2),
        'avg_win': round(wins['pnl_net'].mean(), 2) if n_w > 0 else 0,
        'avg_loss': round(losses['pnl_net'].mean(), 2) if n_l > 0 else 0,
        'profit_factor': round(pf, 2), 'total_pnl_net': round(total_pnl, 2),
        'max_drawdown_pct': round(max_dd, 2), 'sharpe_ratio': round(sharpe, 3),
        'avg_trade_duration_min': round(durations.mean(), 1),
        'avg_trades_per_day': round(trades_per_day.mean(), 1),
        'max_trades_per_day': int(trades_per_day.max()),
        'unique_tickers': df['ticker'].nunique(),
        'long_trades': len(df[df['direction'] == 'LONG']),
        'short_trades': len(df[df['direction'] == 'SHORT']),
        'exit_reasons': exit_reasons,
        'top_winners': ticker_pnl.head(10).to_dict('index'),
        'top_losers': ticker_pnl.tail(10).to_dict('index'),
    }


def print_results(metrics, capital):
    m = metrics
    ret_pct = (capital - INITIAL_CAPITAL) / INITIAL_CAPITAL * 100

    print()
    print("=" * 70)
    print("  ORB ZARATTINI — BACKTEST BASE (sin Stocks in Play)")
    print("=" * 70)
    print(f"  {'P&L':<30} ${m['total_pnl_net']:>+10,.2f} ({ret_pct:+.1f}%)")
    print(f"  {'Trades':<30} {m['total_trades']:>10}")
    print(f"  {'Win Rate':<30} {m['win_rate']:>10.1f}%")
    print(f"  {'Profit Factor':<30} {m['profit_factor']:>10.2f}")
    print(f"  {'Sharpe Ratio':<30} {m['sharpe_ratio']:>10.3f}")
    print(f"  {'Max Drawdown':<30} {m['max_drawdown_pct']:>10.1f}%")
    print(f"  {'Duracion media (min)':<30} {m['avg_trade_duration_min']:>10.1f}")
    print(f"  {'Trades/dia (media)':<30} {m['avg_trades_per_day']:>10.1f}")
    print(f"  {'Trades/dia (maximo)':<30} {m['max_trades_per_day']:>10}")
    print(f"  {'Tickers unicos':<30} {m['unique_tickers']:>10}")
    print(f"  {'Long / Short':<30} {m['long_trades']:>4} / {m['short_trades']}")

    print(f"\n  --- Razones de Salida ---")
    for reason, count in sorted(m['exit_reasons'].items(), key=lambda x: x[1], reverse=True):
        pct = count / m['total_trades'] * 100
        print(f"  {reason:<30} {count:>6} ({pct:.1f}%)")

    print(f"\n  --- Top 10 Ganadores ---")
    for ticker, data in m['top_winners'].items():
        print(f"  {ticker:<10} {data['trades']:>4} trades  ${data['pnl']:>+10,.2f}")

    print(f"\n  --- Top 10 Perdedores ---")
    for ticker, data in m['top_losers'].items():
        print(f"  {ticker:<10} {data['trades']:>4} trades  ${data['pnl']:>+10,.2f}")

    print("=" * 70)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", type=str, default=None)
    parser.add_argument("--end", type=str, default=None)
    args = parser.parse_args()

    print(f"\n[START] ORB Zarattini — Backtest Base v4", flush=True)
    print(f"[START] Periodo: {args.start or 'inicio'} -> {args.end or 'fin'}", flush=True)

    t0 = time.time()
    day_setups = prepare_data(args.start, args.end)

    if not day_setups:
        print("[ERROR] No se generaron setups.")
        return

    print(f"\n[SIM] Simulando...", flush=True)
    all_trades, capital = simulate_trades(day_setups)

    elapsed = time.time() - t0
    print(f"[SIM] {len(all_trades)} trades en {elapsed:.1f}s", flush=True)

    metrics = calculate_metrics(all_trades)
    print_results(metrics, capital)

    with open('backtest_base_results.json', 'w') as f:
        json.dump({'metrics': metrics}, f, indent=2, default=str)
    print(f"\n[OK] Guardado en backtest_base_results.json")


if __name__ == "__main__":
    main()
