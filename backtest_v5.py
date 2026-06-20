"""
============================================================================
ORB_Zarattini — Backtest v5 (Portfolio diario + Relative Volume)
============================================================================
Cambios vs v4:
  - Relative Volume: filtra por ORB volume vs media 14d (paper Sección 3-4)
  - Portfolio diario: asigna capital al inicio del día a todos los trades
    que caben, en orden de mayor RelVol. Ya no es secuencial.
  - CLI configurable: --min-relvol, --top-n, --no-relvol

Modelo fiel al paper: todos los trades elegibles se abren simultáneamente
con el capital disponible al inicio del día. Sin margen (1x).

USO:
    cd C:\\ORB_Zarattini

    # Paper: RelVol >= 1.0, Top 20
    python backtest_v5.py --start 2024-07-01 --end 2024-12-31

    # Sin filtro RelVol (modo base, como v4 pero con portfolio diario)
    python backtest_v5.py --start 2024-07-01 --end 2024-12-31 --no-relvol

    # Custom: RelVol >= 2.0, Top 10
    python backtest_v5.py --start 2024-07-01 --end 2024-12-31 --min-relvol 2.0 --top-n 10

    # Periodo completo
    python backtest_v5.py --start 2021-04-01 --end 2024-12-31
============================================================================
"""

import os
import sys
import json
import time
import argparse
from collections import defaultdict

import duckdb
import pandas as pd
import numpy as np

DB_PATH = r"C:\OBR\data\market_data.duckdb"
INITIAL_CAPITAL = 10_000_000
COMMISSION_PER_SHARE = 0.005
SLIPPAGE_PCT = 0.0005
RISK_PER_TRADE = 0.01

MIN_PRICE = 5.0
MIN_AVG_VOLUME_14D = 1_000_000
MIN_ATR_14D = 0.50

ORB_START = 570     # 09:30 ET
ORB_END = 575       # 09:35 ET
EOD_CLOSE = 960     # 16:00 ET


# =====================================================================
# PASO 1: Preparar datos (SQL) — filtros base + ORB + RelVol
# =====================================================================
def prepare_data(start_date=None, end_date=None, min_relvol=None, top_n=None):
    """
    Calcula filtros base, ORB ranges y Relative Volume en SQL.
    Aplica filtros de RelVol y top N si se especifican.
    Carga barras post-ORB por día en batch.
    
    Retorna dict {date_str: [list of setup dicts]} agrupado por día.
    """
    con = duckdb.connect(DB_PATH, read_only=True)
    t0 = time.time()

    print(f"[PREP] Calculando filtros, ORB ranges y RelVol en SQL...", flush=True)

    date_filter = ""
    if start_date:
        date_filter += f" AND date >= '{start_date}'"
    if end_date:
        date_filter += f" AND date <= '{end_date}'"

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
        ),
        -- ORB volume por ticker/día (para TODOS los días, necesario para media 14d)
        orb_volume_all AS (
            SELECT
                p.ticker,
                p.date_et as date,
                SUM(p.volume) as orb_vol
            FROM prices_1min p
            WHERE p.time_min_et >= {ORB_START} AND p.time_min_et < {ORB_END}
            GROUP BY p.ticker, p.date_et
            HAVING SUM(p.volume) > 0
        ),
        -- Media ORB Volume 14 días previos
        orb_vol_with_avg AS (
            SELECT
                ov.ticker,
                ov.date,
                ov.orb_vol,
                AVG(ov.orb_vol) OVER (
                    PARTITION BY ov.ticker ORDER BY ov.date
                    ROWS BETWEEN 14 PRECEDING AND 1 PRECEDING
                ) as avg_orb_vol_14d
            FROM orb_volume_all ov
        ),
        -- ORB candlestick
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
            ova.orb_vol,
            ova.avg_orb_vol_14d,
            CASE WHEN ova.avg_orb_vol_14d > 0
                 THEN ova.orb_vol / ova.avg_orb_vol_14d
                 ELSE NULL END as rel_vol,
            CASE WHEN o.orb_close > o.orb_open THEN 'LONG'
                 WHEN o.orb_close < o.orb_open THEN 'SHORT'
                 ELSE 'SKIP' END as direction
        FROM orb_bars o
        INNER JOIN eligible e ON o.ticker = e.ticker AND o.date_et = e.date
        INNER JOIN orb_vol_with_avg ova ON o.ticker = ova.ticker AND o.date_et = ova.date
        WHERE o.orb_close != o.orb_open
          AND (o.orb_high - o.orb_low) > 0.01
          AND ova.avg_orb_vol_14d IS NOT NULL
          AND ova.avg_orb_vol_14d > 0
          AND e.date >= '{start_date or "1900-01-01"}' AND e.date <= '{end_date or "2099-12-31"}'
        ORDER BY o.date_et, o.ticker
    """).fetchdf()

    total_before_filter = len(orb_df)
    print(f"[PREP] {total_before_filter} setups antes de filtro RelVol", flush=True)

    if orb_df.empty:
        con.close()
        return {}, con

    # Aplicar filtro de RelVol (en Python, más flexible)
    if min_relvol is not None:
        orb_df = orb_df[orb_df['rel_vol'] >= min_relvol]
        print(f"[PREP] {len(orb_df)} setups con RelVol >= {min_relvol}", flush=True)

    if top_n is not None:
        orb_df = orb_df.groupby('date', group_keys=False).apply(
            lambda x: x.nlargest(top_n, 'rel_vol')
        ).reset_index(drop=True)
        print(f"[PREP] {len(orb_df)} setups tras Top {top_n} por día", flush=True)

    if orb_df.empty:
        con.close()
        return {}, con

    # Cargar barras post-ORB por día en batch (mucho más rápido que 1 por 1)
    print(f"[PREP] Cargando barras post-ORB por día...", flush=True)
    dates = sorted(orb_df['date'].unique())
    setups_by_day = {}

    for i, date in enumerate(dates):
        if (i + 1) % 50 == 0 or i == 0:
            print(f"[PREP] Día {i+1}/{len(dates)}", flush=True)

        date_str = str(date)
        day_df = orb_df[orb_df['date'] == date]
        tickers = day_df['ticker'].tolist()

        # Batch load: todas las barras post-ORB de estos tickers en este día
        tickers_sql = "','".join(tickers)
        bars = con.execute(f"""
            SELECT ticker, time_min_et, high, low, close, ts
            FROM prices_1min
            WHERE ticker IN ('{tickers_sql}')
              AND date_et = '{date_str}'
              AND time_min_et >= {ORB_END}
              AND time_min_et <= {EOD_CLOSE}
            ORDER BY ticker, ts
        """).fetchall()

        # Agrupar por ticker
        bars_by_ticker = defaultdict(list)
        for ticker, tm, h, l, c, ts in bars:
            bars_by_ticker[ticker].append((tm, h, l, c, ts))

        # Construir setups del día, ordenados por RelVol desc
        day_setups = []
        for _, row in day_df.sort_values('rel_vol', ascending=False).iterrows():
            ticker = row['ticker']
            post_bars = bars_by_ticker.get(ticker, [])
            if not post_bars:
                continue

            day_setups.append({
                'ticker': ticker,
                'date': date_str,
                'direction': row['direction'],
                'orb_high': float(row['orb_high']),
                'orb_low': float(row['orb_low']),
                'atr_14d': float(row['atr_14d']),
                'rel_vol': float(row['rel_vol']),
                'post_bars': post_bars,
            })

        if day_setups:
            setups_by_day[date_str] = day_setups

    con.close()
    elapsed = time.time() - t0
    total_setups = sum(len(v) for v in setups_by_day.values())
    print(f"[PREP] {total_setups} setups en {len(setups_by_day)} días, listo en {elapsed:.1f}s", flush=True)
    return setups_by_day


# =====================================================================
# PASO 2: Simular portfolio diario
# =====================================================================
def simulate_trade(setup):
    """
    Simula un trade individual. Retorna dict con resultado o None si no hay breakout.
    Incluye slippage en entry. No incluye position sizing (eso se hace en portfolio).
    """
    direction = setup['direction']
    sl_distance = setup['atr_14d'] * 0.10
    if sl_distance <= 0:
        return None

    breakout_level = setup['orb_high'] if direction == "LONG" else setup['orb_low']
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
            pnl_per_share = (exit_p - entry) if direction == "LONG" else (entry - exit_p)
            return {
                'ticker': setup['ticker'],
                'direction': direction,
                'entry_price': entry,
                'exit_price': exit_p,
                'entry_time': entry_time,
                'exit_time': ts,
                'breakout_level': breakout_level,
                'stop_loss': stop,
                'sl_distance': sl_distance,
                'atr_14d': setup['atr_14d'],
                'rel_vol': setup['rel_vol'],
                'pnl_per_share': pnl_per_share,
                'reason': reason,
            }

    return None  # No breakout


def simulate_portfolio(setups_by_day):
    """
    Modelo de portfolio diario:
    - Al inicio de cada día, se calculan todos los trades del día
    - Se asigna capital en orden de mayor RelVol
    - Position sizing: shares = (capital * RISK_PER_TRADE) / sl_distance
    - Cap: posición no puede superar el capital restante
    - Todos los trades se liquidan al final del día
    - Capital se actualiza con el P&L neto del día
    """
    capital = INITIAL_CAPITAL
    all_trades = []
    daily_results = []
    trade_id = 0

    dates = sorted(setups_by_day.keys())

    for date_str in dates:
        day_setups = setups_by_day[date_str]  # ya ordenados por RelVol desc
        buying_power = capital

        # Primero: simular todos los trades del día (sin sizing)
        trade_results = []
        for setup in day_setups:
            result = simulate_trade(setup)
            if result is not None:
                trade_results.append(result)

        # Asignar capital a cada trade en orden de RelVol (ya ordenados)
        capital_used = 0
        day_pnl_net = 0
        day_trades = 0

        for tr in trade_results:
            sl_dist = tr['sl_distance']
            entry_p = tr['entry_price']

            # Position sizing: riesgo 1% del capital del inicio del día
            shares = int(capital * RISK_PER_TRADE / sl_dist)
            if shares <= 0:
                continue

            # Cap: posición no supera el buying power restante
            position_cost = shares * entry_p
            remaining = buying_power - capital_used
            if position_cost > remaining * 0.95:
                shares = int((remaining * 0.95) / entry_p)
                if shares <= 0:
                    continue
                position_cost = shares * entry_p

            capital_used += position_cost

            # P&L
            pnl_gross = tr['pnl_per_share'] * shares
            comm = shares * COMMISSION_PER_SHARE * 2
            pnl_net = pnl_gross - comm

            day_pnl_net += pnl_net
            day_trades += 1
            trade_id += 1

            all_trades.append({
                'trade_id': trade_id,
                'date': date_str,
                'ticker': tr['ticker'],
                'direction': tr['direction'],
                'entry_time': tr['entry_time'],
                'exit_time': tr['exit_time'],
                'entry_price': round(tr['entry_price'], 4),
                'exit_price': round(tr['exit_price'], 4),
                'breakout_level': round(tr['breakout_level'], 4),
                'stop_loss': round(tr['stop_loss'], 4),
                'shares': shares,
                'pnl_gross': round(pnl_gross, 2),
                'pnl_net': round(pnl_net, 2),
                'commission': round(comm, 2),
                'pnl_R': round(tr['pnl_per_share'] / tr['sl_distance'], 3),
                'atr_14d': round(tr['atr_14d'], 4),
                'rel_vol': round(tr['rel_vol'], 2),
                'reason_exit': tr['reason'],
            })

        capital += day_pnl_net

        daily_results.append({
            'date': date_str,
            'capital_start': round(capital - day_pnl_net, 2),
            'capital_end': round(capital, 2),
            'trades_eligible': len(day_setups),
            'trades_triggered': len(trade_results),
            'trades_executed': day_trades,
            'pnl_net': round(day_pnl_net, 2),
            'capital_used_pct': round(capital_used / max(1, buying_power) * 100, 1),
        })

    return all_trades, daily_results, capital


# =====================================================================
# PASO 3: Métricas
# =====================================================================
def calculate_metrics(all_trades, daily_results, capital_final):
    if not all_trades:
        return None

    df = pd.DataFrame(all_trades)
    ddf = pd.DataFrame(daily_results)

    total = len(df)
    wins = df[df['pnl_net'] > 0]
    losses = df[df['pnl_net'] <= 0]
    n_w, n_l = len(wins), len(losses)

    wr = n_w / total * 100 if total > 0 else 0
    gw = wins['pnl_net'].sum() if n_w > 0 else 0
    gl = abs(losses['pnl_net'].sum()) if n_l > 0 else 0
    pf = gw / gl if gl > 0 else 999
    total_pnl = df['pnl_net'].sum()

    # Equity curve basada en P&L diario
    daily_pnl = ddf['pnl_net']
    equity = INITIAL_CAPITAL + daily_pnl.cumsum()
    equity = pd.concat([pd.Series([INITIAL_CAPITAL]), equity]).reset_index(drop=True)
    max_dd = ((equity - equity.cummax()) / equity.cummax() * 100).min()

    sharpe = (daily_pnl.mean() / daily_pnl.std()) * np.sqrt(252) if len(daily_pnl) > 1 and daily_pnl.std() > 0 else 0

    hit_ratio = (daily_pnl > 0).mean() * 100

    df['entry_time'] = pd.to_datetime(df['entry_time'])
    df['exit_time'] = pd.to_datetime(df['exit_time'])
    durations = (df['exit_time'] - df['entry_time']).dt.total_seconds() / 60

    exit_reasons = df['reason_exit'].value_counts().to_dict()
    ticker_pnl = df.groupby('ticker').agg(
        trades=('pnl_net', 'count'),
        pnl=('pnl_net', 'sum'),
        avg_relvol=('rel_vol', 'mean'),
    ).sort_values('pnl', ascending=False)

    return {
        'total_trades': total,
        'winning_trades': n_w,
        'losing_trades': n_l,
        'win_rate': round(wr, 2),
        'hit_ratio_daily': round(hit_ratio, 2),
        'avg_win': round(wins['pnl_net'].mean(), 2) if n_w > 0 else 0,
        'avg_loss': round(losses['pnl_net'].mean(), 2) if n_l > 0 else 0,
        'profit_factor': round(pf, 2),
        'total_pnl_net': round(total_pnl, 2),
        'max_drawdown_pct': round(max_dd, 2),
        'sharpe_ratio': round(sharpe, 3),
        'avg_trade_duration_min': round(durations.mean(), 1),
        'avg_trades_per_day': round(ddf['trades_executed'].mean(), 1),
        'max_trades_per_day': int(ddf['trades_executed'].max()),
        'avg_R_per_trade': round(df['pnl_R'].mean(), 4),
        'total_R': round(df['pnl_R'].sum(), 1),
        'unique_tickers': df['ticker'].nunique(),
        'long_trades': len(df[df['direction'] == 'LONG']),
        'short_trades': len(df[df['direction'] == 'SHORT']),
        'exit_reasons': exit_reasons,
        'avg_capital_used_pct': round(ddf['capital_used_pct'].mean(), 1),
        'total_days': len(ddf),
        'top_winners': ticker_pnl.head(10).to_dict('index'),
        'top_losers': ticker_pnl.tail(10).to_dict('index'),
    }


# =====================================================================
# PASO 4: Imprimir resultados
# =====================================================================
def print_results(metrics, capital, args):
    m = metrics
    ret_pct = (capital - INITIAL_CAPITAL) / INITIAL_CAPITAL * 100

    mode = "Stocks in Play" if args.min_relvol else "BASE (sin filtro RelVol)"
    relvol_str = f"RelVol >= {args.min_relvol}" if args.min_relvol else "N/A"
    topn_str = f"Top {args.top_n}" if args.top_n else "N/A"

    print()
    print("=" * 70)
    print(f"  ORB ZARATTINI — BACKTEST v5 ({mode})")
    print("=" * 70)
    print(f"  {'Periodo':<30} {args.start or 'inicio'} -> {args.end or 'fin'}")
    print(f"  {'Capital inicial':<30} ${INITIAL_CAPITAL:>10,.0f}")
    print(f"  {'Filtro RelVol':<30} {relvol_str:>10}")
    print(f"  {'Top N':<30} {topn_str:>10}")
    print(f"  {'Margen':<30} {'NO (1x)':>10}")
    print("-" * 70)
    print(f"  {'P&L neto':<30} ${m['total_pnl_net']:>+10,.2f} ({ret_pct:+.1f}%)")
    print(f"  {'Trades':<30} {m['total_trades']:>10}")
    print(f"  {'Win Rate (por trade)':<30} {m['win_rate']:>10.1f}%")
    print(f"  {'Hit Ratio (por día)':<30} {m['hit_ratio_daily']:>10.1f}%")
    print(f"  {'Profit Factor':<30} {m['profit_factor']:>10.2f}")
    print(f"  {'Sharpe Ratio':<30} {m['sharpe_ratio']:>10.3f}")
    print(f"  {'Max Drawdown':<30} {m['max_drawdown_pct']:>10.1f}%")
    print(f"  {'R medio por trade':<30} {m['avg_R_per_trade']:>+10.4f}")
    print(f"  {'R total acumulado':<30} {m['total_R']:>+10.1f}")
    print(f"  {'Duración media (min)':<30} {m['avg_trade_duration_min']:>10.1f}")
    print(f"  {'Trades/día (media)':<30} {m['avg_trades_per_day']:>10.1f}")
    print(f"  {'Trades/día (máximo)':<30} {m['max_trades_per_day']:>10}")
    print(f"  {'Días operados':<30} {m['total_days']:>10}")
    print(f"  {'Tickers únicos':<30} {m['unique_tickers']:>10}")
    print(f"  {'Long / Short':<30} {m['long_trades']:>4} / {m['short_trades']}")
    print(f"  {'Capital usado (media)':<30} {m['avg_capital_used_pct']:>9.1f}%")

    print(f"\n  --- Razones de Salida ---")
    for reason, count in sorted(m['exit_reasons'].items(), key=lambda x: x[1], reverse=True):
        pct = count / m['total_trades'] * 100
        print(f"  {reason:<30} {count:>6} ({pct:.1f}%)")

    print(f"\n  --- Top 10 Ganadores ---")
    for ticker, data in m['top_winners'].items():
        print(f"  {ticker:<10} {data['trades']:>4} trades  ${data['pnl']:>+10,.2f}  (RelVol avg: {data['avg_relvol']:.1f}x)")

    print(f"\n  --- Top 10 Perdedores ---")
    for ticker, data in m['top_losers'].items():
        print(f"  {ticker:<10} {data['trades']:>4} trades  ${data['pnl']:>+10,.2f}  (RelVol avg: {data['avg_relvol']:.1f}x)")

    print("=" * 70)


# =====================================================================
# MAIN
# =====================================================================
def main():
    parser = argparse.ArgumentParser(description="ORB Zarattini Backtest v5")
    parser.add_argument("--start", type=str, default=None)
    parser.add_argument("--end", type=str, default=None)
    parser.add_argument("--min-relvol", type=float, default=1.0,
                        help="Filtro mínimo de Relative Volume (default: 1.0)")
    parser.add_argument("--top-n", type=int, default=20,
                        help="Top N tickers por RelVol cada día (default: 20)")
    parser.add_argument("--no-relvol", action="store_true",
                        help="Desactivar filtro de Relative Volume (modo base)")
    args = parser.parse_args()

    # Si --no-relvol, desactivar filtros
    min_rv = None if args.no_relvol else args.min_relvol
    top_n = None if args.no_relvol else args.top_n

    mode = "BASE" if args.no_relvol else f"RelVol >= {min_rv}, Top {top_n}"
    print(f"\n[START] ORB Zarattini — Backtest v5 ({mode})", flush=True)
    print(f"[START] Periodo: {args.start or 'inicio'} -> {args.end or 'fin'}", flush=True)
    print(f"[START] Capital: ${INITIAL_CAPITAL:,.0f} | Margen: NO", flush=True)

    os.chdir(r"C:\OBR\data")  # Para temporales de DuckDB
    t0 = time.time()

    setups_by_day = prepare_data(args.start, args.end, min_rv, top_n)

    if not setups_by_day:
        print("[ERROR] No se generaron setups.")
        return

    print(f"\n[SIM] Simulando portfolio diario...", flush=True)
    all_trades, daily_results, capital = simulate_portfolio(setups_by_day)

    elapsed = time.time() - t0
    print(f"[SIM] {len(all_trades)} trades en {elapsed:.1f}s", flush=True)

    metrics = calculate_metrics(all_trades, daily_results, capital)
    if metrics is None:
        print("[ERROR] No se generaron trades.")
        return

    print_results(metrics, capital, args)

    # Guardar resultados
    output = {
        'params': {
            'start': args.start,
            'end': args.end,
            'min_relvol': min_rv,
            'top_n': top_n,
            'capital': INITIAL_CAPITAL,
            'margin': False,
        },
        'metrics': metrics,
    }

    suffix = "base" if args.no_relvol else f"rv{min_rv}_top{top_n}"
    output_file = f'backtest_v5_{suffix}_results.json'
    with open(output_file, 'w') as f:
        json.dump(output, f, indent=2, default=str)
    print(f"\n[OK] Guardado en {output_file}")


if __name__ == "__main__":
    main()
