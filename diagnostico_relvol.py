"""
============================================================================
Diagnóstico Relative Volume (Stocks in Play) — ORB Zarattini
============================================================================
Verifica que podemos calcular el Relative Volume del paper y simula
los trades con el filtro de Stocks in Play.

Paper (Sección 3-4):
  RelativeVolume_t,j = ORVolume_t,j / AVG(ORVolume de los 14 días previos)
  Donde ORVolume = volumen en los primeros 5 minutos (09:30-09:35 ET)

  Filtro: RelativeVolume >= 100% (es decir, >= 1.0)
  Selección: Top 20 por RelativeVolume cada día

USO:
    cd C:\ORB_Zarattini
    python diagnostico_relvol.py --start 2024-07-01 --end 2024-12-31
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


# =====================================================================
# PASO 1: Verificar datos de volumen en barras ORB
# =====================================================================
def verify_orb_volume(con, start_date, end_date):
    """Verifica que las barras 1min tienen volumen en el rango ORB."""
    print("\n" + "="*70)
    print("  PASO 1: Verificación de volumen en barras ORB")
    print("="*70)

    df = con.execute(f"""
        SELECT
            COUNT(*) as total_bars,
            SUM(CASE WHEN volume > 0 THEN 1 ELSE 0 END) as bars_with_vol,
            SUM(CASE WHEN volume IS NULL THEN 1 ELSE 0 END) as bars_null_vol,
            SUM(CASE WHEN volume = 0 THEN 1 ELSE 0 END) as bars_zero_vol,
            AVG(volume) as avg_vol,
            MEDIAN(volume) as median_vol
        FROM prices_1min
        WHERE time_min_et >= {ORB_START} AND time_min_et < {ORB_END}
          AND date_et >= '{start_date}' AND date_et <= '{end_date}'
    """).fetchdf()

    row = df.iloc[0]
    total = int(row['total_bars'])
    with_vol = int(row['bars_with_vol'])
    null_vol = int(row['bars_null_vol'])
    zero_vol = int(row['bars_zero_vol'])

    print(f"\n  Barras ORB (09:30-09:35) en el periodo:")
    print(f"  Total barras:               {total:,}")
    print(f"  Con volumen > 0:            {with_vol:,} ({with_vol/total*100:.1f}%)")
    print(f"  Con volumen = 0:            {zero_vol:,} ({zero_vol/total*100:.1f}%)")
    print(f"  Con volumen NULL:           {null_vol:,}")
    print(f"  Volumen medio por barra:    {row['avg_vol']:,.0f}")
    print(f"  Volumen mediana por barra:  {row['median_vol']:,.0f}")

    ok = with_vol / total > 0.90 if total > 0 else False
    if ok:
        print(f"\n  ✓ Datos de volumen disponibles para calcular Relative Volume")
    else:
        print(f"\n  ✗ PROBLEMA: Demasiadas barras sin volumen")
    return ok


# =====================================================================
# PASO 2: Calcular Relative Volume y distribución
# =====================================================================
def calculate_relvol_distribution(con, start_date, end_date):
    """
    Calcula RelativeVolume para todos los tickers elegibles cada día.
    Muestra distribución y cuántos pasan el filtro.
    """
    print("\n" + "="*70)
    print("  PASO 2: Distribución del Relative Volume")
    print("="*70)

    # Necesitamos calcular:
    # 1. ORB Volume de hoy (09:30-09:35)
    # 2. Media de ORB Volume de los 14 días previos
    # Todo con los filtros base del paper aplicados

    df = con.execute(f"""
        -- Filtros base (precio, volumen diario, ATR)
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
        -- Volumen ORB por ticker/día (para TODOS los días, no solo el periodo)
        orb_volume AS (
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
            FROM orb_volume ov
        ),
        -- ORB shape (para dirección)
        orb_bars AS (
            SELECT
                p.ticker,
                p.date_et as date,
                FIRST(p.open ORDER BY p.ts) as orb_open,
                MAX(p.high) as orb_high,
                MIN(p.low) as orb_low,
                LAST(p.close ORDER BY p.ts) as orb_close
            FROM prices_1min p
            WHERE p.time_min_et >= {ORB_START} AND p.time_min_et < {ORB_END}
            GROUP BY p.ticker, p.date_et
            HAVING COUNT(*) >= 1
        )
        SELECT
            e.ticker,
            e.date,
            ob.orb_open,
            ob.orb_high,
            ob.orb_low,
            ob.orb_close,
            e.atr_14d,
            ova.orb_vol,
            ova.avg_orb_vol_14d,
            CASE WHEN ova.avg_orb_vol_14d > 0
                 THEN ova.orb_vol / ova.avg_orb_vol_14d
                 ELSE NULL END as rel_vol,
            CASE WHEN ob.orb_close > ob.orb_open THEN 'LONG'
                 WHEN ob.orb_close < ob.orb_open THEN 'SHORT'
                 ELSE 'SKIP' END as direction
        FROM eligible e
        INNER JOIN orb_bars ob ON e.ticker = ob.ticker AND e.date = ob.date
        INNER JOIN orb_vol_with_avg ova ON e.ticker = ova.ticker AND e.date = ova.date
        WHERE ob.orb_close != ob.orb_open
          AND (ob.orb_high - ob.orb_low) > 0.01
          AND ova.avg_orb_vol_14d IS NOT NULL
          AND ova.avg_orb_vol_14d > 0
          AND e.date >= '{start_date}' AND e.date <= '{end_date}'
        ORDER BY e.date, e.ticker
    """).fetchdf()

    if df.empty:
        print("  [ERROR] No se generaron datos de Relative Volume")
        return None

    print(f"\n  Total setups con RelVol calculado: {len(df):,}")
    print(f"  Días únicos: {df['date'].nunique()}")
    print(f"  Tickers únicos: {df['ticker'].nunique()}")

    rv = df['rel_vol']
    print(f"\n  --- Distribución Relative Volume ---")
    print(f"  Media:                      {rv.mean():.2f}x")
    print(f"  Mediana:                    {rv.median():.2f}x")
    print(f"  P25:                        {rv.quantile(0.25):.2f}x")
    print(f"  P75:                        {rv.quantile(0.75):.2f}x")
    print(f"  P95:                        {rv.quantile(0.95):.2f}x")
    print(f"  Max:                        {rv.max():.1f}x")

    # ¿Cuántos pasan el filtro de RelVol >= 1.0 (100%)?
    above_1 = df[df['rel_vol'] >= 1.0]
    print(f"\n  --- Filtro RelVol >= 1.0 (100%) ---")
    print(f"  Setups que pasan:           {len(above_1):,} ({len(above_1)/len(df)*100:.1f}%)")

    # Por día: ¿cuántos pasan?
    daily_above = above_1.groupby('date').size()
    print(f"  Por día (media):            {daily_above.mean():.1f} tickers")
    print(f"  Por día (mediana):          {daily_above.median():.1f}")
    print(f"  Por día (mínimo):           {daily_above.min()}")
    print(f"  Por día (máximo):           {daily_above.max()}")

    # Top 20 por día
    top20_per_day = above_1.groupby('date').apply(
        lambda x: x.nlargest(20, 'rel_vol')
    ).reset_index(drop=True)
    daily_top20 = top20_per_day.groupby('date').size()
    print(f"\n  --- Top 20 por RelVol cada día ---")
    print(f"  Tickers/día (media):        {daily_top20.mean():.1f}")
    print(f"  Tickers/día (mediana):      {daily_top20.median():.1f}")
    print(f"  Tickers/día (mínimo):       {daily_top20.min()}")

    # Distribución de dirección en top 20
    n_long = (top20_per_day['direction'] == 'LONG').sum()
    n_short = (top20_per_day['direction'] == 'SHORT').sum()
    print(f"  Long / Short:               {n_long} / {n_short}")

    return df


# =====================================================================
# PASO 3: Simular trades en R con diferentes niveles de filtro
# =====================================================================
def simulate_relvol_trades(con, relvol_df, start_date, end_date):
    """
    Simula trades en R para diferentes configuraciones:
    - Sin filtro RelVol (base)
    - RelVol >= 1.0 (paper)
    - Top 20 por RelVol (paper)
    - Top 10 por RelVol
    - Top 5 por RelVol

    Cada trade se simula barra a barra. Sin position sizing.
    """
    print("\n" + "="*70)
    print("  PASO 3: Simulación en R por nivel de filtro RelVol")
    print("="*70)

    if relvol_df is None or relvol_df.empty:
        print("  [ERROR] No hay datos de RelVol")
        return

    # Preparar post-ORB bars para cada setup
    print("\n  Cargando barras post-ORB (esto puede tardar)...", flush=True)
    t0 = time.time()

    # Construir lista de (ticker, date) que necesitamos
    setups_needed = relvol_df[['ticker', 'date', 'direction', 'orb_high', 'orb_low',
                                'atr_14d', 'rel_vol']].to_dict('records')

    # Cargar barras en batch por fecha para mayor velocidad
    dates = sorted(relvol_df['date'].unique())
    post_bars_cache = {}

    for i, date in enumerate(dates):
        if (i + 1) % 20 == 0 or i == 0:
            print(f"  Cargando día {i+1}/{len(dates)}...", flush=True)

        date_str = str(date)
        # Tickers de este día
        day_tickers = relvol_df[relvol_df['date'] == date]['ticker'].tolist()

        # Cargar todas las barras post-ORB de este día para estos tickers
        tickers_sql = "','".join(day_tickers)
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
        by_ticker = defaultdict(list)
        for ticker, tm, h, l, c, ts in bars:
            by_ticker[ticker].append((tm, h, l, c, ts))

        for ticker in day_tickers:
            post_bars_cache[(ticker, date_str)] = by_ticker.get(ticker, [])

    elapsed = time.time() - t0
    print(f"  Barras cargadas en {elapsed:.1f}s")

    # Función de simulación individual
    def sim_trade(setup_row, post_bars):
        direction = setup_row['direction']
        sl_distance = setup_row['atr_14d'] * 0.10
        if sl_distance <= 0:
            return None

        breakout_level = setup_row['orb_high'] if direction == "LONG" else setup_row['orb_low']
        in_trade = False

        for time_min, h, l, c, ts in post_bars:
            if not in_trade:
                if direction == "LONG" and h >= breakout_level:
                    # Sin slippage para medición teórica en R
                    entry = breakout_level
                    stop = entry - sl_distance
                    in_trade = True
                elif direction == "SHORT" and l <= breakout_level:
                    entry = breakout_level
                    stop = entry + sl_distance
                    in_trade = True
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
                pnl = (exit_p - entry) if direction == "LONG" else (entry - exit_p)
                return {
                    'pnl_R': pnl / sl_distance,
                    'reason': reason,
                    'ticker': setup_row['ticker'],
                }

        return None

    # Configuraciones a probar
    configs = [
        ("Base (sin filtro RelVol)", None, None),
        ("RelVol >= 1.0", 1.0, None),
        ("RelVol >= 1.0, Top 20", 1.0, 20),
        ("RelVol >= 1.0, Top 10", 1.0, 10),
        ("RelVol >= 1.0, Top 5", 1.0, 5),
        ("RelVol >= 2.0, Top 20", 2.0, 20),
        ("RelVol >= 3.0, Top 20", 3.0, 20),
    ]

    results_summary = []

    for config_name, min_rv, top_n in configs:
        # Filtrar setups
        filtered = relvol_df.copy()
        if min_rv is not None:
            filtered = filtered[filtered['rel_vol'] >= min_rv]

        # Top N por día
        if top_n is not None:
            filtered = filtered.groupby('date').apply(
                lambda x: x.nlargest(top_n, 'rel_vol')
            ).reset_index(drop=True)

        # Simular cada trade
        all_R = []
        R_by_date = defaultdict(float)
        trades_by_date = defaultdict(int)

        for _, row in filtered.iterrows():
            key = (row['ticker'], str(row['date']))
            post_bars = post_bars_cache.get(key, [])
            if not post_bars:
                continue

            result = sim_trade(row, post_bars)
            if result is not None:
                all_R.append(result['pnl_R'])
                R_by_date[str(row['date'])] += result['pnl_R']
                trades_by_date[str(row['date'])] += 1

        if not all_R:
            print(f"\n  {config_name}: Sin trades")
            continue

        all_R = np.array(all_R)
        daily_R = np.array(list(R_by_date.values()))
        daily_trades = np.array(list(trades_by_date.values()))

        wr = (all_R > 0).mean() * 100
        hr = (daily_R > 0).mean() * 100
        r_mean = all_R.mean()
        r_total = all_R.sum()
        sharpe_R = (daily_R.mean() / daily_R.std()) * np.sqrt(252) if daily_R.std() > 0 else 0

        results_summary.append({
            'config': config_name,
            'trades': len(all_R),
            'trades_per_day': daily_trades.mean(),
            'win_rate': wr,
            'hit_ratio': hr,
            'R_mean': r_mean,
            'R_total': r_total,
            'sharpe_R': sharpe_R,
        })

        print(f"\n  --- {config_name} ---")
        print(f"  Trades:          {len(all_R):,}")
        print(f"  Trades/día:      {daily_trades.mean():.1f}")
        print(f"  Win Rate:        {wr:.1f}%")
        print(f"  Hit Ratio:       {hr:.1f}%")
        print(f"  R medio/trade:   {r_mean:+.4f}")
        print(f"  R total:         {r_total:+.1f}")
        print(f"  Sharpe (R):      {sharpe_R:.3f}")

    # Tabla comparativa
    if results_summary:
        print(f"\n{'='*70}")
        print(f"  COMPARACIÓN DE CONFIGURACIONES")
        print(f"{'='*70}")
        print(f"  {'Config':<30} {'Trades':>7} {'T/día':>6} {'WR%':>6} {'HR%':>6} {'R/trade':>8} {'Sharpe':>7}")
        print(f"  {'-'*30} {'-'*7} {'-'*6} {'-'*6} {'-'*6} {'-'*8} {'-'*7}")
        for r in results_summary:
            print(f"  {r['config']:<30} {r['trades']:>7,} {r['trades_per_day']:>6.1f} "
                  f"{r['win_rate']:>5.1f}% {r['hit_ratio']:>5.1f}% "
                  f"{r['R_mean']:>+7.3f} {r['sharpe_R']:>7.3f}")

    return results_summary


# =====================================================================
# PASO 4: Simular con capital real ($10K, sin margen)
# =====================================================================
def simulate_portfolio_relvol(con, relvol_df, start_date, end_date,
                               min_rv=1.0, top_n=20, capital_init=10_000):
    """
    Simula portfolio diario con filtro RelVol y capital real.
    """
    print(f"\n{'='*70}")
    print(f"  PASO 4: Portfolio diario con RelVol >= {min_rv}, Top {top_n}")
    print(f"  Capital: ${capital_init:,.0f} | Sin margen")
    print(f"{'='*70}")

    if relvol_df is None:
        return

    # Filtrar
    filtered = relvol_df[relvol_df['rel_vol'] >= min_rv].copy()
    filtered = filtered.groupby('date').apply(
        lambda x: x.nlargest(top_n, 'rel_vol')
    ).reset_index(drop=True)

    dates = sorted(filtered['date'].unique())
    capital = capital_init
    all_daily = []
    all_trades = []
    trade_id = 0

    # Necesitamos post_bars — cargar
    print("  Cargando barras post-ORB...", flush=True)
    post_bars_cache = {}
    for i, date in enumerate(dates):
        date_str = str(date)
        day_tickers = filtered[filtered['date'] == date]['ticker'].tolist()
        tickers_sql = "','".join(day_tickers)
        bars = con.execute(f"""
            SELECT ticker, time_min_et, high, low, close, ts
            FROM prices_1min
            WHERE ticker IN ('{tickers_sql}')
              AND date_et = '{date_str}'
              AND time_min_et >= {ORB_END}
              AND time_min_et <= {EOD_CLOSE}
            ORDER BY ticker, ts
        """).fetchall()
        by_ticker = defaultdict(list)
        for ticker, tm, h, l, c, ts in bars:
            by_ticker[ticker].append((tm, h, l, c, ts))
        for ticker in day_tickers:
            post_bars_cache[(ticker, date_str)] = by_ticker.get(ticker, [])

    print("  Simulando portfolio...", flush=True)

    for date in dates:
        date_str = str(date)
        day_setups = filtered[filtered['date'] == date].sort_values('rel_vol', ascending=False)
        buying_power = capital

        # Primero: simular cada trade para saber resultado
        trade_results = []
        for _, row in day_setups.iterrows():
            post_bars = post_bars_cache.get((row['ticker'], date_str), [])
            if not post_bars:
                continue

            direction = row['direction']
            sl_distance = row['atr_14d'] * 0.10
            if sl_distance <= 0:
                continue

            breakout_level = row['orb_high'] if direction == "LONG" else row['orb_low']
            in_trade = False
            trade_result = None

            for time_min, h, l, c, ts in post_bars:
                if not in_trade:
                    if direction == "LONG" and h >= breakout_level:
                        entry = breakout_level * (1 + SLIPPAGE_PCT)
                        stop = entry - sl_distance
                        in_trade = True
                    elif direction == "SHORT" and l <= breakout_level:
                        entry = breakout_level * (1 - SLIPPAGE_PCT)
                        stop = entry + sl_distance
                        in_trade = True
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
                    pnl_ps = (exit_p - entry) if direction == "LONG" else (entry - exit_p)
                    trade_result = {
                        'ticker': row['ticker'],
                        'direction': direction,
                        'entry': entry,
                        'exit': exit_p,
                        'sl_distance': sl_distance,
                        'pnl_per_share': pnl_ps,
                        'reason': reason,
                        'rel_vol': row['rel_vol'],
                    }
                    break

            if trade_result is not None:
                trade_results.append(trade_result)

        # Asignar capital
        capital_used = 0
        day_pnl = 0
        day_trades = 0

        for tr in trade_results:
            sl_dist = tr['sl_distance']
            entry_p = tr['entry']

            shares = int(capital * RISK_PER_TRADE / sl_dist)
            if shares <= 0:
                continue

            position_cost = shares * entry_p
            remaining = buying_power - capital_used
            if position_cost > remaining:
                shares = int(remaining / entry_p)
                if shares <= 0:
                    continue
                position_cost = shares * entry_p

            capital_used += position_cost
            pnl_gross = tr['pnl_per_share'] * shares
            comm = shares * COMMISSION_PER_SHARE * 2
            pnl_net = pnl_gross - comm
            day_pnl += pnl_net
            day_trades += 1
            trade_id += 1

            all_trades.append({
                'trade_id': trade_id,
                'date': date_str,
                'ticker': tr['ticker'],
                'direction': tr['direction'],
                'shares': shares,
                'pnl_net': round(pnl_net, 2),
                'pnl_R': round(tr['pnl_per_share'] / tr['sl_distance'], 3),
                'reason': tr['reason'],
                'rel_vol': round(tr['rel_vol'], 2),
            })

        capital += day_pnl
        all_daily.append({
            'date': date_str,
            'trades': day_trades,
            'pnl_net': round(day_pnl, 2),
            'capital': round(capital, 2),
            'capital_used_pct': round(capital_used / max(1, buying_power) * 100, 1),
        })

    # Resultados
    tdf = pd.DataFrame(all_trades) if all_trades else pd.DataFrame()
    ddf = pd.DataFrame(all_daily)

    ret_pct = (capital - capital_init) / capital_init * 100

    print(f"\n  --- Capital ---")
    print(f"  Inicial:                    ${capital_init:>12,.2f}")
    print(f"  Final:                      ${capital:>12,.2f}")
    print(f"  Retorno:                    {ret_pct:>+11.1f}%")

    if not tdf.empty:
        total_trades = len(tdf)
        wins = tdf[tdf['pnl_net'] > 0]
        print(f"\n  --- Trades ---")
        print(f"  Total:                      {total_trades:>8,}")
        print(f"  Win Rate:                   {len(wins)/total_trades*100:>8.1f}%")
        print(f"  Cerrados por stop:          {(tdf['reason']=='stop').sum():>8,}")
        print(f"  Cerrados EOD:               {(tdf['reason']=='eod').sum():>8,}")
        print(f"  Shares medio:               {tdf['shares'].mean():>8.1f}")
        print(f"  Trades con 1 share:         {(tdf['shares']==1).sum():>8,}")

    print(f"\n  --- Portfolio diario ---")
    print(f"  Hit Ratio:                  {(ddf['pnl_net'] > 0).mean()*100:>8.1f}%")
    print(f"  Trades/día (media):         {ddf['trades'].mean():>8.1f}")
    print(f"  Trades/día (máximo):        {ddf['trades'].max():>8}")
    print(f"  P&L diario medio:           ${ddf['pnl_net'].mean():>+10.2f}")
    print(f"  Mejor día:                  ${ddf['pnl_net'].max():>+10.2f}")
    print(f"  Peor día:                   ${ddf['pnl_net'].min():>+10.2f}")
    print(f"  % capital usado (media):    {ddf['capital_used_pct'].mean():>8.1f}%")

    daily_pnl = ddf['pnl_net']
    if len(daily_pnl) > 1 and daily_pnl.std() > 0:
        sharpe = (daily_pnl.mean() / daily_pnl.std()) * np.sqrt(252)
        print(f"  Sharpe Ratio:               {sharpe:>8.3f}")

    equity = capital_init + daily_pnl.cumsum()
    equity = pd.concat([pd.Series([capital_init]), equity]).reset_index(drop=True)
    max_dd = ((equity - equity.cummax()) / equity.cummax() * 100).min()
    print(f"  Max Drawdown:               {max_dd:>8.1f}%")

    print(f"{'='*70}")


def main():
    parser = argparse.ArgumentParser(description="Diagnóstico Relative Volume ORB")
    parser.add_argument("--start", type=str, default="2024-07-01")
    parser.add_argument("--end", type=str, default="2024-12-31")
    args = parser.parse_args()

    os.chdir(r"C:\OBR\data")
    con = duckdb.connect(DB_PATH, read_only=True)

    print(f"\n{'='*70}")
    print(f"  DIAGNÓSTICO RELATIVE VOLUME — ORB ZARATTINI")
    print(f"  Periodo: {args.start} -> {args.end}")
    print(f"{'='*70}")

    t0 = time.time()

    # Paso 1: Verificar datos
    vol_ok = verify_orb_volume(con, args.start, args.end)
    if not vol_ok:
        print("\n  [STOP] Los datos de volumen no son suficientes.")
        con.close()
        return

    # Paso 2: Distribución RelVol
    relvol_df = calculate_relvol_distribution(con, args.start, args.end)

    # Paso 3: Simulación en R por configuración
    results = simulate_relvol_trades(con, relvol_df, args.start, args.end)

    # Paso 4: Portfolio real con $10K
    simulate_portfolio_relvol(con, relvol_df, args.start, args.end,
                              min_rv=1.0, top_n=20, capital_init=INITIAL_CAPITAL)

    con.close()
    elapsed = time.time() - t0
    print(f"\n  Completado en {elapsed:.1f}s")

    # Guardar resumen
    if results:
        with open('diagnostico_relvol_results.json', 'w') as f:
            json.dump(results, f, indent=2, default=str)
        print(f"  Resultados guardados en diagnostico_relvol_results.json")


if __name__ == "__main__":
    main()
