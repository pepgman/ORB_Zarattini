"""
============================================================================
Verificación: ¿El orden de asignación de capital explica la diferencia?
============================================================================
Ejecuta la misma simulación de portfolio diario con:
  A) Orden alfabético (como diagnostico_portfolio.py)
  B) Orden por RelVol descendente (como backtest_v5.py)
  C) Orden aleatorio (para ver la varianza)

USO:
    cd C:\ORB_Zarattini
    python verificar_orden.py --start 2024-07-01 --end 2024-12-31
============================================================================
"""

import os
import sys
import time
import random
import argparse
from collections import defaultdict

import numpy as np

# Reutilizamos prepare_data y simulate_trade de backtest_v5
sys.path.insert(0, os.getcwd())

DB_PATH = r"C:\OBR\data\market_data.duckdb"
INITIAL_CAPITAL = 10_000
COMMISSION_PER_SHARE = 0.005
RISK_PER_TRADE = 0.01


def run_simulation(setups_by_day, order_mode, seed=42):
    """
    Simula portfolio diario con un orden específico de asignación.
    order_mode: 'alphabetical', 'relvol', 'random'
    """
    from backtest_v5 import simulate_trade

    capital = INITIAL_CAPITAL
    all_pnl_R = []
    daily_pnl = []

    dates = sorted(setups_by_day.keys())

    for date_str in dates:
        day_setups = list(setups_by_day[date_str])

        # Simular todos los trades
        trade_results = []
        for setup in day_setups:
            result = simulate_trade(setup)
            if result is not None:
                trade_results.append(result)

        if not trade_results:
            daily_pnl.append(0)
            continue

        # Ordenar según modo
        if order_mode == 'alphabetical':
            trade_results.sort(key=lambda x: x['ticker'])
        elif order_mode == 'relvol':
            trade_results.sort(key=lambda x: x['rel_vol'], reverse=True)
        elif order_mode == 'random':
            rng = random.Random(seed + hash(date_str))
            rng.shuffle(trade_results)

        # Asignar capital (misma lógica que backtest_v5)
        buying_power = capital
        capital_used = 0
        day_pnl_net = 0

        for tr in trade_results:
            sl_dist = tr['sl_distance']
            entry_p = tr['entry_price']

            shares = int(capital * RISK_PER_TRADE / sl_dist)
            if shares <= 0:
                continue

            position_cost = shares * entry_p
            remaining = buying_power - capital_used
            if position_cost > remaining * 0.95:
                shares = int((remaining * 0.95) / entry_p)
                if shares <= 0:
                    continue
                position_cost = shares * entry_p

            capital_used += position_cost
            pnl_gross = tr['pnl_per_share'] * shares
            comm = shares * COMMISSION_PER_SHARE * 2
            pnl_net = pnl_gross - comm
            day_pnl_net += pnl_net
            all_pnl_R.append(tr['pnl_per_share'] / tr['sl_distance'])

        capital += day_pnl_net
        daily_pnl.append(day_pnl_net)

    ret_pct = (capital - INITIAL_CAPITAL) / INITIAL_CAPITAL * 100
    daily_arr = np.array(daily_pnl)
    sharpe = (daily_arr.mean() / daily_arr.std()) * np.sqrt(252) if daily_arr.std() > 0 else 0
    hit_ratio = (daily_arr > 0).mean() * 100

    return {
        'capital_final': round(capital, 2),
        'retorno_pct': round(ret_pct, 1),
        'trades': len(all_pnl_R),
        'sharpe': round(sharpe, 3),
        'hit_ratio': round(hit_ratio, 1),
        'R_mean': round(np.mean(all_pnl_R), 4) if all_pnl_R else 0,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", type=str, default="2024-07-01")
    parser.add_argument("--end", type=str, default="2024-12-31")
    args = parser.parse_args()

    os.chdir(r"C:\OBR\data")

    print(f"\n{'='*70}")
    print(f"  VERIFICACIÓN: Efecto del orden de asignación de capital")
    print(f"  Periodo: {args.start} -> {args.end}")
    print(f"  Capital: ${INITIAL_CAPITAL:,.0f} | Sin margen | Sin filtro RelVol")
    print(f"{'='*70}")

    # Cargar setups sin filtro RelVol
    from backtest_v5 import prepare_data
    print("\n  Cargando setups (sin filtro RelVol)...", flush=True)
    setups_by_day = prepare_data(args.start, args.end, min_relvol=None, top_n=None)

    if not setups_by_day:
        print("  [ERROR] No se generaron setups")
        return

    total_setups = sum(len(v) for v in setups_by_day.values())
    print(f"  {total_setups} setups en {len(setups_by_day)} días")

    # Ejecutar con diferentes órdenes
    modes = [
        ('alphabetical', 'Alfabético (A→Z)'),
        ('relvol', 'RelVol (mayor primero)'),
    ]

    # Añadir 5 runs aleatorios para ver varianza
    for i in range(5):
        modes.append((f'random', f'Aleatorio (seed {i})'))

    print(f"\n  {'Orden':<25} {'Ret%':>8} {'Trades':>7} {'Sharpe':>8} {'HR%':>6} {'R/trade':>8}")
    print(f"  {'-'*25} {'-'*8} {'-'*7} {'-'*8} {'-'*6} {'-'*8}")

    for i, (mode, label) in enumerate(modes):
        seed = i if mode == 'random' else 42
        result = run_simulation(setups_by_day, mode if mode != 'random' else 'random', seed=seed)
        print(f"  {label:<25} {result['retorno_pct']:>+7.1f}% {result['trades']:>7} "
              f"{result['sharpe']:>8.3f} {result['hit_ratio']:>5.1f}% {result['R_mean']:>+7.4f}")

    print(f"{'='*70}")


if __name__ == "__main__":
    main()
