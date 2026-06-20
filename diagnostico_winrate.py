"""
============================================================================
Diagnóstico Win Rate — ORB Zarattini
============================================================================
Este script NO modifica nada. Solo ejecuta queries y análisis para
entender por qué el Win Rate es 14.3% en vez de ~41.4%.

Ejecutar desde C:\ORB_Zarattini:
    python diagnostico_winrate.py --start 2024-07-01 --end 2024-12-31

Requiere que backtest_base.py ya haya corrido y exista backtest_base_results.json
(para el diagnóstico 5). Si no existe, los demás diagnósticos funcionan igual.
============================================================================
"""

import os
import sys
import json
import time
import argparse

import duckdb
import pandas as pd
import numpy as np

DB_PATH = r"C:\OBR\data\market_data.duckdb"

# Mismos parámetros que backtest_base.py para reproducibilidad
INITIAL_CAPITAL = 10_000
COMMISSION_PER_SHARE = 0.005
SLIPPAGE_PCT = 0.0005
RISK_PER_TRADE = 0.01
MIN_PRICE = 5.0
MIN_AVG_VOLUME_14D = 1_000_000
MIN_ATR_14D = 0.50
ORB_START = 570
ORB_END = 575
EOD_CLOSE = 960


def diag1_sl_distance_vs_intraday(con, start_date, end_date):
    """
    DIAGNÓSTICO 1: ¿Cuán grande es el SL (10% ATR) comparado con el
    movimiento intradía real post-ORB?
    
    Si sl_distance es muy pequeño comparado con el rango post-ORB,
    el stop se activa por ruido normal del precio.
    """
    print("\n" + "="*70)
    print("  DIAGNÓSTICO 1: SL distance vs movimiento intradía post-ORB")
    print("="*70)

    date_filter = ""
    if start_date:
        date_filter += f" AND d.date >= '{start_date}'"
    if end_date:
        date_filter += f" AND d.date <= '{end_date}'"

    # Obtener ATR de los tickers elegibles y su rango intradía post-ORB
    df = con.execute(f"""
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
            SELECT d.ticker, d.date, d.atr_14d, d.close as prev_close
            FROM filters d
            WHERE d.close > {MIN_PRICE}
              AND d.avg_vol_14d >= {MIN_AVG_VOLUME_14D}
              AND d.atr_14d >= {MIN_ATR_14D}
              AND d.avg_vol_14d IS NOT NULL
              AND d.atr_14d IS NOT NULL
              {date_filter}
        ),
        post_orb_range AS (
            SELECT
                p.ticker,
                p.date_et,
                MAX(p.high) - MIN(p.low) as post_orb_range,
                MAX(p.high) as post_high,
                MIN(p.low) as post_low
            FROM prices_1min p
            INNER JOIN eligible e ON p.ticker = e.ticker AND p.date_et = e.date
            WHERE p.time_min_et >= {ORB_END} AND p.time_min_et <= {EOD_CLOSE}
            GROUP BY p.ticker, p.date_et
        )
        SELECT
            e.atr_14d,
            e.atr_14d * 0.10 as sl_distance,
            r.post_orb_range,
            e.prev_close
        FROM eligible e
        INNER JOIN post_orb_range r ON e.ticker = r.ticker AND e.date = r.date_et
    """).fetchdf()

    if df.empty:
        print("  [ERROR] No se encontraron datos.")
        return

    sl = df['sl_distance']
    rng = df['post_orb_range']
    atr = df['atr_14d']
    price = df['prev_close']

    # Ratio: cuántas veces el rango post-ORB supera al SL
    ratio = rng / sl
    sl_pct_of_price = (sl / price) * 100

    print(f"\n  Observaciones: {len(df):,}")
    print(f"\n  --- ATR 14d ---")
    print(f"  Media:    ${atr.mean():.2f}")
    print(f"  Mediana:  ${atr.median():.2f}")
    print(f"  P25:      ${atr.quantile(0.25):.2f}")
    print(f"  P75:      ${atr.quantile(0.75):.2f}")

    print(f"\n  --- SL distance (10% ATR) ---")
    print(f"  Media:    ${sl.mean():.3f}")
    print(f"  Mediana:  ${sl.median():.3f}")
    print(f"  P25:      ${sl.quantile(0.25):.3f}")
    print(f"  P75:      ${sl.quantile(0.75):.3f}")

    print(f"\n  --- SL como % del precio ---")
    print(f"  Media:    {sl_pct_of_price.mean():.3f}%")
    print(f"  Mediana:  {sl_pct_of_price.median():.3f}%")

    print(f"\n  --- Rango post-ORB (09:35-16:00) ---")
    print(f"  Media:    ${rng.mean():.2f}")
    print(f"  Mediana:  ${rng.median():.2f}")

    print(f"\n  --- Ratio: rango post-ORB / SL distance ---")
    print(f"  Media:    {ratio.mean():.1f}x")
    print(f"  Mediana:  {ratio.median():.1f}x")
    print(f"  (Si mediana >> 1, el SL es pequeño comparado con el movimiento normal)")

    # ¿En qué % de casos el rango post-ORB supera el SL?
    pct_exceeded = (rng > sl).mean() * 100
    print(f"\n  % de días donde rango post-ORB > SL: {pct_exceeded:.1f}%")
    print(f"  (Si es ~100%, el SL se activa casi seguro en algún momento del día)")


def diag2_capital_depletion(con, start_date, end_date):
    """
    DIAGNÓSTICO 2: Simulación de capital trade-por-trade.
    ¿Cuántos trades se ejecutan con shares=1? ¿Cuántos se saltan por
    falta de capital? ¿Cómo evoluciona el capital intradía?
    
    Re-ejecuta la simulación del backtest con logging adicional.
    NO modifica el backtest original.
    """
    print("\n" + "="*70)
    print("  DIAGNÓSTICO 2: Depleción de capital y position sizing")
    print("="*70)

    # Importar prepare_data del backtest original
    # En vez de importar, replicamos la lógica de simulación con logging
    sys.path.insert(0, os.getcwd())
    try:
        from backtest_base import prepare_data
    except ImportError:
        print("  [ERROR] No se pudo importar backtest_base.py")
        print("  Asegúrate de ejecutar desde C:\\ORB_Zarattini")
        return

    print("  Cargando setups (esto puede tardar)...", flush=True)
    day_setups = prepare_data(start_date, end_date)

    if not day_setups:
        print("  [ERROR] No se generaron setups")
        return

    # Simulación con logging detallado
    capital = INITIAL_CAPITAL
    total_setups = len(day_setups)
    trades_1_share = 0
    trades_capped = 0  # recortados por 95% cap
    trades_skipped_capital = 0
    trades_executed = 0
    trades_no_breakout = 0
    trades_stopped = 0
    trades_eod = 0
    capital_by_trade = []
    shares_distribution = []
    sl_distances = []

    current_date = None
    trades_today = 0
    capital_start_of_day = capital

    daily_stats = []

    for setup in day_setups:
        # Tracking por día
        if setup['date'] != current_date:
            if current_date is not None:
                daily_stats.append({
                    'date': current_date,
                    'capital_start': capital_start_of_day,
                    'capital_end': capital,
                    'trades': trades_today,
                })
            current_date = setup['date']
            trades_today = 0
            capital_start_of_day = capital

        direction = setup['direction']
        orb_high = setup['orb_high']
        orb_low = setup['orb_low']
        sl_distance = setup['atr_14d'] * 0.10

        if sl_distance <= 0:
            continue

        shares = int(capital * RISK_PER_TRADE / sl_distance)
        if shares <= 0:
            trades_skipped_capital += 1
            continue

        breakout_level = orb_high if direction == "LONG" else orb_low

        original_shares = shares
        if shares * breakout_level > capital * 0.95:
            shares = int((capital * 0.95) / breakout_level)
            if shares <= 0:
                trades_skipped_capital += 1
                continue
            trades_capped += 1

        if shares == 1:
            trades_1_share += 1

        shares_distribution.append(shares)
        sl_distances.append(sl_distance)

        in_trade = False
        trade_closed = False

        for time_min, h, l, c, ts in setup['post_bars']:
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
                pnl_gross = (exit_p - entry) * shares if direction == "LONG" else (entry - exit_p) * shares
                comm = shares * COMMISSION_PER_SHARE * 2
                pnl_net = pnl_gross - comm
                capital += pnl_net
                trades_executed += 1
                trades_today += 1
                trade_closed = True

                if reason == "stop":
                    trades_stopped += 1
                else:
                    trades_eod += 1

                capital_by_trade.append(capital)
                break

        if not trade_closed and not in_trade:
            trades_no_breakout += 1

    # Último día
    if current_date is not None:
        daily_stats.append({
            'date': current_date,
            'capital_start': capital_start_of_day,
            'capital_end': capital,
            'trades': trades_today,
        })

    shares_arr = np.array(shares_distribution) if shares_distribution else np.array([0])
    sl_arr = np.array(sl_distances) if sl_distances else np.array([0])
    cap_arr = np.array(capital_by_trade) if capital_by_trade else np.array([INITIAL_CAPITAL])

    print(f"\n  --- Setups y ejecución ---")
    print(f"  Total setups:               {total_setups:>8,}")
    print(f"  Trades ejecutados:          {trades_executed:>8,}")
    print(f"  Sin breakout (no entry):    {trades_no_breakout:>8,}")
    print(f"  Saltados (sin capital):     {trades_skipped_capital:>8,}")

    print(f"\n  --- Position sizing ---")
    print(f"  Trades con 1 share:         {trades_1_share:>8,} ({trades_1_share/max(1,len(shares_arr))*100:.1f}%)")
    print(f"  Trades recortados (95%cap): {trades_capped:>8,} ({trades_capped/max(1,len(shares_arr))*100:.1f}%)")
    print(f"  Shares media:               {shares_arr.mean():>8.1f}")
    print(f"  Shares mediana:             {np.median(shares_arr):>8.1f}")
    print(f"  Shares P25:                 {np.percentile(shares_arr, 25):>8.1f}")
    print(f"  Shares P75:                 {np.percentile(shares_arr, 75):>8.1f}")

    print(f"\n  --- Evolución de capital ---")
    print(f"  Capital inicial:            ${INITIAL_CAPITAL:>10,.2f}")
    print(f"  Capital final:              ${capital:>10,.2f}")
    if len(cap_arr) >= 10:
        print(f"  Capital tras trade #100:    ${cap_arr[min(99,len(cap_arr)-1)]:>10,.2f}")
        print(f"  Capital tras trade #500:    ${cap_arr[min(499,len(cap_arr)-1)]:>10,.2f}")
        print(f"  Capital tras trade #1000:   ${cap_arr[min(999,len(cap_arr)-1)]:>10,.2f}")
    print(f"  Capital mínimo alcanzado:   ${cap_arr.min():>10,.2f}")

    print(f"\n  --- SL distances ---")
    print(f"  SL media:                   ${sl_arr.mean():>8.3f}")
    print(f"  SL mediana:                 ${np.median(sl_arr):>8.3f}")

    print(f"\n  --- Salidas ---")
    print(f"  Stop loss:                  {trades_stopped:>8,} ({trades_stopped/max(1,trades_executed)*100:.1f}%)")
    print(f"  EOD:                        {trades_eod:>8,} ({trades_eod/max(1,trades_executed)*100:.1f}%)")

    # Análisis por día
    if daily_stats:
        ddf = pd.DataFrame(daily_stats)
        print(f"\n  --- Trades por día ---")
        print(f"  Media:                      {ddf['trades'].mean():>8.1f}")
        print(f"  Máximo:                     {ddf['trades'].max():>8}")
        print(f"  Días con 0 trades:          {(ddf['trades']==0).sum():>8}")


def diag3_daily_hit_ratio(start_date, end_date):
    """
    DIAGNÓSTICO 3: Hit Ratio a nivel de DÍA (como lo mide el paper)
    vs Win Rate a nivel de TRADE (como lo mide el backtest).
    
    Lee los resultados del backtest desde backtest_base_results.json
    o re-simula si no existe.
    """
    print("\n" + "="*70)
    print("  DIAGNÓSTICO 3: Hit Ratio diario vs Win Rate por trade")
    print("="*70)

    # Intentar cargar trades del JSON si existe
    results_file = 'backtest_base_results.json'
    
    # Necesitamos los trades individuales, no solo las métricas.
    # El JSON solo guarda métricas. Necesitamos re-simular.
    sys.path.insert(0, os.getcwd())
    try:
        from backtest_base import prepare_data, simulate_trades
    except ImportError:
        print("  [ERROR] No se pudo importar backtest_base.py")
        return

    print("  Cargando setups y simulando (esto puede tardar)...", flush=True)
    day_setups = prepare_data(start_date, end_date)
    if not day_setups:
        print("  [ERROR] No se generaron setups")
        return

    all_trades, capital = simulate_trades(day_setups)
    if not all_trades:
        print("  [ERROR] No se generaron trades")
        return

    df = pd.DataFrame(all_trades)
    total_trades = len(df)
    win_rate_trade = (df['pnl_net'] > 0).mean() * 100

    # Hit Ratio diario: % de días con P&L neto positivo
    daily_pnl = df.groupby('date')['pnl_net'].sum()
    hit_ratio_daily = (daily_pnl > 0).mean() * 100
    total_days = len(daily_pnl)

    print(f"\n  Total trades:               {total_trades:,}")
    print(f"  Total días:                 {total_days}")
    print(f"\n  Win Rate (por trade):       {win_rate_trade:.1f}%")
    print(f"  Hit Ratio (por día):        {hit_ratio_daily:.1f}%")
    print(f"  (El paper reporta Hit Ratio 41.4% - esto es por DÍA)")

    print(f"\n  --- P&L diario ---")
    print(f"  Media:                      ${daily_pnl.mean():>+10.2f}")
    print(f"  Mediana:                    ${daily_pnl.median():>+10.2f}")
    print(f"  Mejor día:                  ${daily_pnl.max():>+10.2f}")
    print(f"  Peor día:                   ${daily_pnl.min():>+10.2f}")
    print(f"  Días positivos:             {(daily_pnl > 0).sum()}")
    print(f"  Días negativos:             {(daily_pnl <= 0).sum()}")


def diag4_win_rate_sin_capital(con, start_date, end_date):
    """
    DIAGNÓSTICO 4: Win Rate TEÓRICO sin restricciones de capital.
    
    Para cada setup, simula el trade individualmente (1 share, sin capital)
    y determina si gana o pierde. Esto aísla el efecto del SL
    del efecto de la depleción de capital.
    
    Si el Win Rate teórico es ~41%, el problema es el capital/sizing.
    Si el Win Rate teórico es ~14%, el problema es el SL o la lógica.
    """
    print("\n" + "="*70)
    print("  DIAGNÓSTICO 4: Win Rate teórico (sin restricción de capital)")
    print("="*70)

    sys.path.insert(0, os.getcwd())
    try:
        from backtest_base import prepare_data
    except ImportError:
        print("  [ERROR] No se pudo importar backtest_base.py")
        return

    print("  Cargando setups...", flush=True)
    day_setups = prepare_data(start_date, end_date)
    if not day_setups:
        print("  [ERROR] No se generaron setups")
        return

    wins = 0
    losses = 0
    no_entry = 0
    stopped = 0
    eod_win = 0
    eod_loss = 0
    pnl_R_list = []  # PnL en unidades de R (como el paper)

    for setup in day_setups:
        direction = setup['direction']
        orb_high = setup['orb_high']
        orb_low = setup['orb_low']
        sl_distance = setup['atr_14d'] * 0.10

        if sl_distance <= 0:
            continue

        breakout_level = orb_high if direction == "LONG" else orb_low
        in_trade = False
        trade_done = False

        for time_min, h, l, c, ts in setup['post_bars']:
            if not in_trade:
                if direction == "LONG" and h >= breakout_level:
                    entry = breakout_level  # Sin slippage para test teórico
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
                if direction == "LONG":
                    pnl_per_share = exit_p - entry
                else:
                    pnl_per_share = entry - exit_p

                pnl_R = pnl_per_share / sl_distance  # En unidades de R
                pnl_R_list.append(pnl_R)

                if pnl_per_share > 0:
                    wins += 1
                    if reason == "eod":
                        eod_win += 1
                else:
                    losses += 1
                    if reason == "stop":
                        stopped += 1
                    if reason == "eod":
                        eod_loss += 1

                trade_done = True
                break

        if not trade_done:
            no_entry += 1

    total = wins + losses
    wr = wins / total * 100 if total > 0 else 0
    pnl_R_arr = np.array(pnl_R_list)

    print(f"\n  Total setups:               {len(day_setups):,}")
    print(f"  Sin entrada (no breakout):  {no_entry:,}")
    print(f"  Trades ejecutados:          {total:,}")
    print(f"\n  WIN RATE TEÓRICO:           {wr:.1f}%")
    print(f"  (Sin slippage, sin comisiones, sin restricción de capital)")

    print(f"\n  Ganadores:                  {wins:,} ({wins/total*100:.1f}%)")
    print(f"  Perdedores:                 {losses:,} ({losses/total*100:.1f}%)")
    print(f"  Cerrados por stop:          {stopped:,} ({stopped/total*100:.1f}%)")
    print(f"  EOD ganadores:              {eod_win:,}")
    print(f"  EOD perdedores:             {eod_loss:,}")

    if len(pnl_R_arr) > 0:
        print(f"\n  --- PnL en unidades de R ---")
        print(f"  Media:                      {pnl_R_arr.mean():>+8.3f} R")
        print(f"  Mediana:                    {np.median(pnl_R_arr):>+8.3f} R")
        print(f"  Si stop: PnL = -1R (verificar): {pnl_R_arr[pnl_R_arr < -0.99].mean():.3f} R" if len(pnl_R_arr[pnl_R_arr < -0.99]) > 0 else "")

    # Hit Ratio diario teórico (en R)
    # Necesitamos las fechas
    dates_for_trades = []
    idx = 0
    for setup in day_setups:
        sl_distance = setup['atr_14d'] * 0.10
        if sl_distance <= 0:
            continue
        breakout_level = setup['orb_high'] if setup['direction'] == "LONG" else setup['orb_low']
        in_trade = False
        for time_min, h, l, c, ts in setup['post_bars']:
            if not in_trade:
                if setup['direction'] == "LONG" and h >= breakout_level:
                    in_trade = True
                elif setup['direction'] == "SHORT" and l <= breakout_level:
                    in_trade = True
                continue
            exit_p = None
            if setup['direction'] == "LONG":
                if l <= (breakout_level - sl_distance):
                    exit_p = breakout_level - sl_distance
                elif time_min >= EOD_CLOSE:
                    exit_p = c
            else:
                if h >= (breakout_level + sl_distance):
                    exit_p = breakout_level + sl_distance
                elif time_min >= EOD_CLOSE:
                    exit_p = c
            if exit_p is not None:
                dates_for_trades.append(setup['date'])
                break

    if dates_for_trades and len(pnl_R_list) == len(dates_for_trades):
        daily_R = pd.DataFrame({'date': dates_for_trades, 'pnl_R': pnl_R_list})
        daily_R_sum = daily_R.groupby('date')['pnl_R'].sum()
        hit_ratio_R = (daily_R_sum > 0).mean() * 100
        print(f"\n  Hit Ratio diario (teórico, en R): {hit_ratio_R:.1f}%")
        print(f"  (Comparable al 41.4% del paper)")


def diag5_barras_post_orb(con, start_date, end_date):
    """
    DIAGNÓSTICO 5: Verificar que las barras post-ORB son correctas.
    ¿Hay barras fuera de horario regular? ¿Hay gaps?
    """
    print("\n" + "="*70)
    print("  DIAGNÓSTICO 5: Verificación de barras post-ORB")
    print("="*70)

    date_filter_p = ""
    if start_date:
        date_filter_p += f" AND date_et >= '{start_date}'"
    if end_date:
        date_filter_p += f" AND date_et <= '{end_date}'"

    # Verificar distribución de time_min_et en barras post-ORB
    df = con.execute(f"""
        SELECT 
            time_min_et,
            COUNT(*) as n
        FROM prices_1min
        WHERE time_min_et >= {ORB_END} AND time_min_et <= {EOD_CLOSE}
          {date_filter_p}
        GROUP BY time_min_et
        ORDER BY time_min_et
    """).fetchdf()

    if df.empty:
        print("  [ERROR] No se encontraron barras")
        return

    print(f"\n  Rango de time_min_et: {df['time_min_et'].min()} - {df['time_min_et'].max()}")
    print(f"  Valores únicos de time_min_et: {len(df)}")
    print(f"  Esperados (575 a 960, 1 por minuto): {960 - 575 + 1}")

    # ¿Hay valores fuera del rango esperado?
    unexpected = df[(df['time_min_et'] < 575) | (df['time_min_et'] > 960)]
    if not unexpected.empty:
        print(f"\n  [ALERTA] Barras FUERA de horario regular:")
        print(unexpected.to_string(index=False))
    else:
        print(f"  No hay barras fuera del rango 575-960. ✓")

    # Verificar si hay barras a time_min_et=960 (16:00)
    bar_960 = df[df['time_min_et'] == 960]
    if not bar_960.empty:
        print(f"\n  Barras a time_min_et=960 (16:00): {bar_960['n'].values[0]:,}")
    else:
        print(f"\n  [ALERTA] NO hay barras a time_min_et=960 (16:00)")
        print(f"  Esto significa que los trades EOD no se cierran correctamente")

    # Verificar: ¿la última barra del día es 959 o 960?
    last_bars = con.execute(f"""
        SELECT 
            MAX(time_min_et) as last_bar,
            COUNT(*) as n
        FROM prices_1min
        WHERE time_min_et >= {ORB_END} AND time_min_et <= {EOD_CLOSE}
          {date_filter_p}
        GROUP BY ticker, date_et
    """).fetchdf()

    print(f"\n  Última barra del día (distribución):")
    print(last_bars['last_bar'].value_counts().sort_index().to_string())


def diag6_ejemplo_concreto(con, start_date, end_date):
    """
    DIAGNÓSTICO 6: Mostrar 5 trades concretos para inspección manual.
    Permite verificar visualmente si la lógica es correcta.
    """
    print("\n" + "="*70)
    print("  DIAGNÓSTICO 6: Ejemplos concretos de trades")
    print("="*70)

    sys.path.insert(0, os.getcwd())
    try:
        from backtest_base import prepare_data
    except ImportError:
        print("  [ERROR] No se pudo importar backtest_base.py")
        return

    day_setups = prepare_data(start_date, end_date)
    if not day_setups:
        return

    # Tomar los primeros 5 setups que generan trade
    count = 0
    for setup in day_setups[:200]:  # buscar en los primeros 200
        direction = setup['direction']
        sl_distance = setup['atr_14d'] * 0.10
        if sl_distance <= 0:
            continue
        breakout_level = setup['orb_high'] if direction == "LONG" else setup['orb_low']
        in_trade = False

        for time_min, h, l, c, ts in setup['post_bars']:
            if not in_trade:
                if direction == "LONG" and h >= breakout_level:
                    entry = breakout_level * (1 + SLIPPAGE_PCT)
                    stop = entry - sl_distance
                    in_trade = True
                    entry_bar = (time_min, h, l, c, ts)
                elif direction == "SHORT" and l <= breakout_level:
                    entry = breakout_level * (1 - SLIPPAGE_PCT)
                    stop = entry + sl_distance
                    in_trade = True
                    entry_bar = (time_min, h, l, c, ts)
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
                count += 1
                print(f"\n  --- Trade #{count}: {setup['ticker']} {setup['date']} {direction} ---")
                print(f"  ORB high/low:     ${setup['orb_high']:.2f} / ${setup['orb_low']:.2f}")
                print(f"  ATR 14d:          ${setup['atr_14d']:.2f}")
                print(f"  SL distance:      ${sl_distance:.3f}")
                print(f"  Breakout level:   ${breakout_level:.2f}")
                print(f"  Entry price:      ${entry:.4f} (con slippage)")
                print(f"  Stop loss:        ${stop:.4f}")
                print(f"  Entry bar:        time_min={entry_bar[0]} H={entry_bar[1]:.2f} L={entry_bar[2]:.2f}")
                print(f"  Exit bar:         time_min={time_min} H={h:.2f} L={l:.2f} C={c:.2f}")
                print(f"  Exit price:       ${exit_p:.4f}")
                print(f"  Razón:            {reason}")
                print(f"  PnL/share:        ${pnl:+.4f}")
                print(f"  PnL en R:         {pnl/sl_distance:+.2f}R")

                # Distancia entre entry y exit en minutos
                entry_min = entry_bar[0]
                exit_min = time_min
                print(f"  Duración:         {exit_min - entry_min} minutos")
                break

        if count >= 5:
            break


def main():
    parser = argparse.ArgumentParser(description="Diagnóstico Win Rate ORB Zarattini")
    parser.add_argument("--start", type=str, default="2024-07-01")
    parser.add_argument("--end", type=str, default="2024-12-31")
    parser.add_argument("--diag", type=str, default="all",
                        help="Qué diagnósticos ejecutar: 1,2,3,4,5,6 o 'all'")
    args = parser.parse_args()

    print(f"\n{'='*70}")
    print(f"  DIAGNÓSTICO WIN RATE — ORB ZARATTINI")
    print(f"  Periodo: {args.start} -> {args.end}")
    print(f"{'='*70}")

    os.chdir(r"C:\OBR\data")  # Para temporales de DuckDB
    con = duckdb.connect(DB_PATH, read_only=True)

    diags = args.diag.split(",") if args.diag != "all" else ["1","2","3","4","5","6"]

    t0 = time.time()

    if "1" in diags:
        diag1_sl_distance_vs_intraday(con, args.start, args.end)

    if "5" in diags:
        diag5_barras_post_orb(con, args.start, args.end)

    if "6" in diags:
        diag6_ejemplo_concreto(con, args.start, args.end)

    if "4" in diags:
        diag4_win_rate_sin_capital(con, args.start, args.end)

    if "2" in diags:
        diag2_capital_depletion(con, args.start, args.end)

    if "3" in diags:
        diag3_daily_hit_ratio(args.start, args.end)

    con.close()
    elapsed = time.time() - t0
    print(f"\n{'='*70}")
    print(f"  DIAGNÓSTICO COMPLETADO en {elapsed:.1f}s")
    print(f"{'='*70}")


if __name__ == "__main__":
    main()
