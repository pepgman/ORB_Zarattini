"""
============================================================================
Diagnóstico Portfolio Diario — ORB Zarattini
============================================================================
Simula la estrategia como portfolio diario con capital limitado y sin margen.

Modelo:
- Al inicio de cada día, se tienen N setups elegibles
- Se calcula cuántos caben en el capital disponible (sin margen)
- Se reparte el capital: shares = (capital * RISK_PER_TRADE) / sl_distance
  pero la suma de todas las posiciones no puede superar el capital
- Todos los trades se abren/cierran dentro del día
- Capital se actualiza al final del día con el P&L neto del portfolio

Esto es más fiel al paper que el modelo secuencial del backtest actual.

USO:
    cd C:\ORB_Zarattini
    python diagnostico_portfolio.py --start 2024-07-01 --end 2024-12-31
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

ORB_START = 570
ORB_END = 575
EOD_CLOSE = 960


def load_setups(start_date, end_date):
    """Carga setups usando la misma lógica que backtest_base.py"""
    sys.path.insert(0, os.getcwd())
    try:
        from backtest_base import prepare_data
        return prepare_data(start_date, end_date)
    except ImportError:
        print("[ERROR] No se pudo importar backtest_base.py")
        print("Asegúrate de ejecutar desde C:\\ORB_Zarattini")
        sys.exit(1)


def simulate_single_trade(setup):
    """
    Simula un trade individual sin position sizing.
    Retorna (triggered, pnl_per_share, sl_distance, entry_price, reason, entry_time, exit_time)
    o None si no se activa el breakout.
    """
    direction = setup['direction']
    orb_high = setup['orb_high']
    orb_low = setup['orb_low']
    sl_distance = setup['atr_14d'] * 0.10

    if sl_distance <= 0:
        return None

    breakout_level = orb_high if direction == "LONG" else orb_low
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
            if direction == "LONG":
                pnl_per_share = exit_p - entry
            else:
                pnl_per_share = entry - exit_p

            return {
                'triggered': True,
                'pnl_per_share': pnl_per_share,
                'sl_distance': sl_distance,
                'entry_price': entry,
                'breakout_level': breakout_level,
                'reason': reason,
                'entry_time': entry_time,
                'exit_time': ts,
                'direction': direction,
                'ticker': setup['ticker'],
            }

    return None  # No breakout


def simulate_portfolio_daily(day_setups, capital_init, use_margin=False):
    """
    Modelo de portfolio diario:
    1. Agrupa setups por día
    2. Pre-simula cada trade (sin sizing) para saber resultado
    3. Asigna capital del inicio del día a los trades que se activan
    4. Respeta restricción de capital (sin margen)
    5. Actualiza capital al final del día
    
    IMPORTANTE: El sizing se hace ANTES de saber el resultado.
    El orden de asignación podría importar, así que probamos:
    - Aleatorio (para ver varianza)
    - Alfabético (reproducible, como el backtest actual)
    """
    # Agrupar setups por día
    setups_by_day = defaultdict(list)
    for setup in day_setups:
        setups_by_day[setup['date']].append(setup)

    dates_sorted = sorted(setups_by_day.keys())

    capital = capital_init
    leverage = 4.0 if use_margin else 1.0

    all_daily_results = []
    all_trade_details = []
    trade_id = 0

    for date in dates_sorted:
        day_s = setups_by_day[date]
        buying_power = capital * leverage

        # Pre-simular todos los trades del día (sin sizing)
        trade_results = []
        for setup in day_s:
            result = simulate_single_trade(setup)
            if result is not None:
                trade_results.append((setup, result))

        if not trade_results:
            all_daily_results.append({
                'date': date, 'capital_start': capital, 'capital_end': capital,
                'trades_eligible': len(day_s), 'trades_triggered': 0,
                'trades_executed': 0, 'pnl_net': 0, 'pnl_R': 0,
            })
            continue

        # Asignar capital a cada trade (orden alfabético por ticker)
        trade_results.sort(key=lambda x: x[0]['ticker'])

        # Sizing: para cada trade, calcular shares ideales y capital necesario
        sized_trades = []
        capital_used = 0

        for setup, result in trade_results:
            sl_dist = result['sl_distance']
            entry_p = result['entry_price']

            # Shares ideales por riesgo del 1%
            shares_ideal = int(capital * RISK_PER_TRADE / sl_dist)
            if shares_ideal <= 0:
                continue

            # Capital necesario para esta posición
            position_cost = shares_ideal * entry_p

            # ¿Cabe en el buying power restante?
            remaining_bp = buying_power - capital_used
            if position_cost > remaining_bp:
                # Reducir shares para que quepa
                shares_ideal = int(remaining_bp / entry_p)
                if shares_ideal <= 0:
                    continue
                position_cost = shares_ideal * entry_p

            capital_used += position_cost
            sized_trades.append((setup, result, shares_ideal))

        # Calcular P&L del día
        day_pnl_net = 0
        day_pnl_R = 0
        trades_executed = 0

        for setup, result, shares in sized_trades:
            pnl_gross = result['pnl_per_share'] * shares
            comm = shares * COMMISSION_PER_SHARE * 2
            pnl_net = pnl_gross - comm
            pnl_R = result['pnl_per_share'] / result['sl_distance']

            day_pnl_net += pnl_net
            day_pnl_R += pnl_R
            trades_executed += 1
            trade_id += 1

            all_trade_details.append({
                'trade_id': trade_id,
                'date': date,
                'ticker': result['ticker'],
                'direction': result['direction'],
                'entry_price': round(result['entry_price'], 4),
                'sl_distance': round(result['sl_distance'], 4),
                'shares': shares,
                'pnl_gross': round(pnl_gross, 2),
                'pnl_net': round(pnl_net, 2),
                'pnl_R': round(pnl_R, 3),
                'reason': result['reason'],
            })

        capital += day_pnl_net

        all_daily_results.append({
            'date': date,
            'capital_start': capital - day_pnl_net,
            'capital_end': capital,
            'trades_eligible': len(day_s),
            'trades_triggered': len(trade_results),
            'trades_executed': trades_executed,
            'pnl_net': round(day_pnl_net, 2),
            'pnl_R': round(day_pnl_R, 3),
            'capital_used': round(capital_used, 2),
            'capital_used_pct': round(capital_used / max(1, buying_power) * 100, 1),
        })

    return all_daily_results, all_trade_details, capital


def print_report(title, daily_results, trade_details, capital_final, capital_init):
    """Imprime métricas del portfolio."""
    print(f"\n{'='*70}")
    print(f"  {title}")
    print(f"{'='*70}")

    ddf = pd.DataFrame(daily_results)
    tdf = pd.DataFrame(trade_details) if trade_details else pd.DataFrame()

    total_trades = len(tdf) if not tdf.empty else 0
    total_days = len(ddf)
    ret_pct = (capital_final - capital_init) / capital_init * 100

    print(f"\n  --- Capital ---")
    print(f"  Inicial:                    ${capital_init:>12,.2f}")
    print(f"  Final:                      ${capital_final:>12,.2f}")
    print(f"  Retorno:                    {ret_pct:>+11.1f}%")

    if not tdf.empty:
        wins = tdf[tdf['pnl_net'] > 0]
        losses = tdf[tdf['pnl_net'] <= 0]

        print(f"\n  --- Trades ---")
        print(f"  Total:                      {total_trades:>8,}")
        print(f"  Win Rate (por trade):       {len(wins)/total_trades*100:>8.1f}%")
        print(f"  Ganadores:                  {len(wins):>8,}")
        print(f"  Perdedores:                 {len(losses):>8,}")

        stopped = tdf[tdf['reason'] == 'stop']
        eod = tdf[tdf['reason'] == 'eod']
        print(f"  Cerrados por stop:          {len(stopped):>8,} ({len(stopped)/total_trades*100:.1f}%)")
        print(f"  Cerrados EOD:               {len(eod):>8,} ({len(eod)/total_trades*100:.1f}%)")

        print(f"\n  --- P&L por trade ---")
        print(f"  P&L neto medio:             ${tdf['pnl_net'].mean():>+10.2f}")
        print(f"  P&L medio en R:             {tdf['pnl_R'].mean():>+10.3f} R")

        print(f"\n  --- Position sizing ---")
        print(f"  Shares medio:               {tdf['shares'].mean():>8.1f}")
        print(f"  Shares mediana:             {tdf['shares'].median():>8.1f}")
        print(f"  Trades con 1 share:         {(tdf['shares']==1).sum():>8,} ({(tdf['shares']==1).mean()*100:.1f}%)")

    # Métricas diarias
    print(f"\n  --- Portfolio diario ---")
    print(f"  Días totales:               {total_days:>8}")
    hit_ratio = (ddf['pnl_net'] > 0).mean() * 100
    print(f"  Hit Ratio (días positivos): {hit_ratio:>8.1f}%")
    print(f"  P&L diario medio:           ${ddf['pnl_net'].mean():>+10.2f}")
    print(f"  P&L diario mediana:         ${ddf['pnl_net'].median():>+10.2f}")
    print(f"  Mejor día:                  ${ddf['pnl_net'].max():>+10.2f}")
    print(f"  Peor día:                   ${ddf['pnl_net'].min():>+10.2f}")

    print(f"\n  --- Trades por día ---")
    print(f"  Elegibles (media):          {ddf['trades_eligible'].mean():>8.1f}")
    print(f"  Con breakout (media):       {ddf['trades_triggered'].mean():>8.1f}")
    print(f"  Ejecutados (media):         {ddf['trades_executed'].mean():>8.1f}")
    print(f"  Ejecutados (máximo):        {ddf['trades_executed'].max():>8}")

    if 'capital_used_pct' in ddf.columns:
        print(f"\n  --- Uso de capital ---")
        print(f"  % capital usado (media):    {ddf['capital_used_pct'].mean():>8.1f}%")
        print(f"  % capital usado (mediana):  {ddf['capital_used_pct'].median():>8.1f}%")

    # Sharpe
    daily_pnl = ddf['pnl_net']
    if len(daily_pnl) > 1 and daily_pnl.std() > 0:
        sharpe = (daily_pnl.mean() / daily_pnl.std()) * np.sqrt(252)
        print(f"\n  Sharpe Ratio:               {sharpe:>8.3f}")

    # Max Drawdown
    equity = capital_init + daily_pnl.cumsum()
    equity = pd.concat([pd.Series([capital_init]), equity]).reset_index(drop=True)
    max_dd = ((equity - equity.cummax()) / equity.cummax() * 100).min()
    print(f"  Max Drawdown:               {max_dd:>8.1f}%")

    # R diario
    if 'pnl_R' in ddf.columns:
        daily_R = ddf['pnl_R']
        print(f"\n  --- PnL en R (diario) ---")
        print(f"  R diario medio:             {daily_R.mean():>+8.3f}")
        print(f"  R diario mediana:           {daily_R.median():>+8.3f}")
        print(f"  R total acumulado:          {daily_R.sum():>+8.1f}")

    print(f"{'='*70}")


def main():
    parser = argparse.ArgumentParser(description="Diagnóstico Portfolio Diario ORB")
    parser.add_argument("--start", type=str, default="2024-07-01")
    parser.add_argument("--end", type=str, default="2024-12-31")
    args = parser.parse_args()

    os.chdir(r"C:\OBR\data")

    print(f"\n{'='*70}")
    print(f"  DIAGNÓSTICO PORTFOLIO DIARIO — ORB ZARATTINI")
    print(f"  Periodo: {args.start} -> {args.end}")
    print(f"  Capital: ${INITIAL_CAPITAL:,.0f} | Margen: NO")
    print(f"{'='*70}")

    # Cargar setups
    print("\n[1/3] Cargando setups...", flush=True)
    day_setups = load_setups(args.start, args.end)
    if not day_setups:
        print("[ERROR] No se generaron setups")
        return

    # Simulación 1: Portfolio diario SIN margen ($10K, 1x)
    print("\n[2/3] Simulando portfolio diario sin margen...", flush=True)
    daily_1x, trades_1x, capital_1x = simulate_portfolio_daily(
        day_setups, INITIAL_CAPITAL, use_margin=False
    )
    print_report(
        "PORTFOLIO DIARIO — $10K SIN MARGEN (1x)",
        daily_1x, trades_1x, capital_1x, INITIAL_CAPITAL
    )

    # Simulación 2: Portfolio diario CON margen ($10K, 4x) — para comparar con el paper
    print("\n[3/3] Simulando portfolio diario con margen 4x (referencia)...", flush=True)
    daily_4x, trades_4x, capital_4x = simulate_portfolio_daily(
        day_setups, INITIAL_CAPITAL, use_margin=True
    )
    print_report(
        "PORTFOLIO DIARIO — $10K CON MARGEN 4x (referencia paper)",
        daily_4x, trades_4x, capital_4x, INITIAL_CAPITAL
    )

    # Simulación 3: Solo en R (teórico, sin capital)
    print(f"\n{'='*70}")
    print(f"  REFERENCIA: RESULTADOS TEÓRICOS EN R (sin restricción de capital)")
    print(f"{'='*70}")

    all_R = []
    R_by_date = defaultdict(float)
    trades_by_date = defaultdict(int)
    stopped_count = 0
    eod_count = 0

    for setup in day_setups:
        result = simulate_single_trade(setup)
        if result is not None:
            pnl_R = result['pnl_per_share'] / result['sl_distance']
            all_R.append(pnl_R)
            R_by_date[setup['date']] += pnl_R
            trades_by_date[setup['date']] += 1
            if result['reason'] == 'stop':
                stopped_count += 1
            else:
                eod_count += 1

    all_R = np.array(all_R)
    daily_R_values = np.array([R_by_date[d] for d in sorted(R_by_date.keys())])
    daily_trades = np.array([trades_by_date[d] for d in sorted(trades_by_date.keys())])

    print(f"\n  Trades totales:             {len(all_R):,}")
    print(f"  Win Rate (por trade):       {(all_R > 0).mean()*100:.1f}%")
    print(f"  Cerrados por stop:          {stopped_count:,} ({stopped_count/len(all_R)*100:.1f}%)")
    print(f"  Cerrados EOD:               {eod_count:,} ({eod_count/len(all_R)*100:.1f}%)")
    print(f"\n  R medio por trade:          {all_R.mean():+.4f}")
    print(f"  R mediana por trade:        {np.median(all_R):+.4f}")
    print(f"  R total acumulado:          {all_R.sum():+.1f}")
    print(f"\n  R diario medio:             {daily_R_values.mean():+.3f}")
    print(f"  Hit Ratio diario:           {(daily_R_values > 0).mean()*100:.1f}%")
    print(f"  Trades/día (media):         {daily_trades.mean():.1f}")

    if len(daily_R_values) > 1 and daily_R_values.std() > 0:
        sharpe_R = (daily_R_values.mean() / daily_R_values.std()) * np.sqrt(252)
        print(f"  Sharpe (en R):              {sharpe_R:.3f}")

    print(f"\n{'='*70}")
    print(f"  COMPARACIÓN RESUMEN")
    print(f"{'='*70}")
    print(f"  {'Métrica':<30} {'Sin margen':>12} {'Con margen 4x':>14} {'Teórico (R)':>12}")
    print(f"  {'-'*30} {'-'*12} {'-'*14} {'-'*12}")

    # Calcular métricas de comparación
    for label, daily, trades, cap in [
        ("Sin margen", daily_1x, trades_1x, capital_1x),
        ("Con margen 4x", daily_4x, trades_4x, capital_4x),
    ]:
        ddf = pd.DataFrame(daily)
        tdf = pd.DataFrame(trades) if trades else pd.DataFrame()
        pass  # Se imprime abajo

    ddf_1x = pd.DataFrame(daily_1x)
    ddf_4x = pd.DataFrame(daily_4x)
    tdf_1x = pd.DataFrame(trades_1x) if trades_1x else pd.DataFrame()
    tdf_4x = pd.DataFrame(trades_4x) if trades_4x else pd.DataFrame()

    ret_1x = (capital_1x - INITIAL_CAPITAL) / INITIAL_CAPITAL * 100
    ret_4x = (capital_4x - INITIAL_CAPITAL) / INITIAL_CAPITAL * 100

    hr_1x = (ddf_1x['pnl_net'] > 0).mean() * 100
    hr_4x = (ddf_4x['pnl_net'] > 0).mean() * 100
    hr_R = (daily_R_values > 0).mean() * 100

    wr_1x = (tdf_1x['pnl_net'] > 0).mean() * 100 if not tdf_1x.empty else 0
    wr_4x = (tdf_4x['pnl_net'] > 0).mean() * 100 if not tdf_4x.empty else 0
    wr_R = (all_R > 0).mean() * 100

    tpd_1x = ddf_1x['trades_executed'].mean()
    tpd_4x = ddf_4x['trades_executed'].mean()
    tpd_R = daily_trades.mean()

    print(f"  {'Retorno total':<30} {ret_1x:>+11.1f}% {ret_4x:>+13.1f}% {'N/A':>12}")
    print(f"  {'Win Rate (trade)':<30} {wr_1x:>11.1f}% {wr_4x:>13.1f}% {wr_R:>11.1f}%")
    print(f"  {'Hit Ratio (día)':<30} {hr_1x:>11.1f}% {hr_4x:>13.1f}% {hr_R:>11.1f}%")
    print(f"  {'Trades/día':<30} {tpd_1x:>12.1f} {tpd_4x:>14.1f} {tpd_R:>12.1f}")
    print(f"  {'Capital final':<30} ${capital_1x:>10,.0f} ${capital_4x:>12,.0f} {'N/A':>12}")
    print(f"{'='*70}")

    # Guardar resultados
    output = {
        'periodo': f"{args.start} -> {args.end}",
        'capital_inicial': INITIAL_CAPITAL,
        'sin_margen': {
            'capital_final': round(capital_1x, 2),
            'retorno_pct': round(ret_1x, 2),
            'hit_ratio_diario': round(hr_1x, 1),
            'win_rate_trade': round(wr_1x, 1),
            'trades_dia_media': round(tpd_1x, 1),
            'total_trades': len(tdf_1x),
        },
        'con_margen_4x': {
            'capital_final': round(capital_4x, 2),
            'retorno_pct': round(ret_4x, 2),
            'hit_ratio_diario': round(hr_4x, 1),
            'win_rate_trade': round(wr_4x, 1),
            'trades_dia_media': round(tpd_4x, 1),
            'total_trades': len(tdf_4x),
        },
        'teorico_R': {
            'R_medio_trade': round(float(all_R.mean()), 4),
            'hit_ratio_diario': round(float(hr_R), 1),
            'win_rate_trade': round(float(wr_R), 1),
            'R_total': round(float(all_R.sum()), 1),
        },
    }

    output_file = 'diagnostico_portfolio_results.json'
    with open(output_file, 'w') as f:
        json.dump(output, f, indent=2, default=str)
    print(f"\n[OK] Resultados guardados en {output_file}")


if __name__ == "__main__":
    main()
