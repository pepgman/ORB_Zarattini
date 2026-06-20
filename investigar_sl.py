"""
============================================================================
Investigación: SL óptimo para S&P 500
============================================================================
Prueba diferentes niveles de SL (% del ATR) manteniendo todo lo demás
igual. Mide R por trade por año, con y sin slippage.

Hipótesis: 10% ATR es demasiado ajustado para large caps del S&P 500.
Un SL más amplio podría reducir los stops por ruido y mejorar el edge.

Nota: R se redefine para cada nivel de SL.
  - Con SL=10% ATR: R = 10% ATR → stop = -1R
  - Con SL=20% ATR: R = 20% ATR → stop = -1R (más $ por R)
  Así que los R son comparables entre niveles: -1R siempre = stop hit.

USO:
    cd C:\ORB_Zarattini
    python investigar_sl.py
============================================================================
"""

import os
import sys
import time
from collections import defaultdict

import numpy as np

sys.path.insert(0, os.getcwd())

DB_PATH = r"C:\OBR\data\market_data.duckdb"
ORB_END = 575
EOD_CLOSE = 960
SLIPPAGE_PCT = 0.0005


def simulate_all_trades(setups_by_day, sl_pct, slippage):
    """
    Simula todos los trades con un SL dado como % del ATR.
    Retorna resultados agrupados por año.
    """
    results_by_year = defaultdict(lambda: {
        'R_list': [], 'daily_R': defaultdict(float),
        'stopped': 0, 'eod': 0, 'no_entry': 0, 'total_setups': 0
    })

    for date_str, day_setups in setups_by_day.items():
        year = date_str[:4]

        for setup in day_setups:
            results_by_year[year]['total_setups'] += 1
            direction = setup['direction']
            sl_distance = setup['atr_14d'] * sl_pct

            if sl_distance <= 0:
                continue

            breakout_level = setup['orb_high'] if direction == "LONG" else setup['orb_low']
            in_trade = False
            trade_done = False

            for time_min, h, l, c, ts in setup['post_bars']:
                if not in_trade:
                    if direction == "LONG" and h >= breakout_level:
                        entry = breakout_level * (1 + slippage)
                        stop = entry - sl_distance
                        in_trade = True
                    elif direction == "SHORT" and l <= breakout_level:
                        entry = breakout_level * (1 - slippage)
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
                    pnl_R = pnl / sl_distance
                    results_by_year[year]['R_list'].append(pnl_R)
                    results_by_year[year]['daily_R'][date_str] += pnl_R
                    if reason == "stop":
                        results_by_year[year]['stopped'] += 1
                    else:
                        results_by_year[year]['eod'] += 1
                    trade_done = True
                    break

            if not trade_done and not in_trade:
                results_by_year[year]['no_entry'] += 1

    return results_by_year


def print_results_table(sl_pct, results_by_year, slippage_label):
    """Imprime tabla de resultados por año para un nivel de SL."""

    all_R_global = []
    all_daily_global = []

    year_data = []
    for year in sorted(results_by_year.keys()):
        data = results_by_year[year]
        R_arr = np.array(data['R_list']) if data['R_list'] else np.array([0])
        daily_R_arr = np.array(list(data['daily_R'].values())) if data['daily_R'] else np.array([0])
        total = len(data['R_list'])
        if total == 0:
            continue

        stopped = data['stopped']
        wr = (R_arr > 0).mean() * 100
        hr = (daily_R_arr > 0).mean() * 100
        r_mean = R_arr.mean()
        stop_pct = stopped / total * 100

        year_data.append((year, total, wr, hr, r_mean, R_arr.sum(), stop_pct))
        all_R_global.extend(data['R_list'])
        all_daily_global.extend(list(data['daily_R'].values()))

    # Total
    all_R = np.array(all_R_global)
    all_daily = np.array(all_daily_global)
    if len(all_R) == 0:
        return None

    total_r_mean = all_R.mean()
    total_wr = (all_R > 0).mean() * 100
    total_hr = (all_daily > 0).mean() * 100
    total_sharpe = (all_daily.mean() / all_daily.std()) * np.sqrt(252) if all_daily.std() > 0 else 0

    return {
        'sl_pct': sl_pct,
        'slippage': slippage_label,
        'years': year_data,
        'total_trades': len(all_R),
        'total_wr': total_wr,
        'total_hr': total_hr,
        'total_r_mean': total_r_mean,
        'total_r_sum': all_R.sum(),
        'total_sharpe': total_sharpe,
        'total_stop_pct': sum(results_by_year[y]['stopped'] for y in results_by_year) / len(all_R) * 100,
    }


def main():
    os.chdir(r"C:\OBR\data")
    from backtest_v5 import prepare_data

    start = "2021-07-01"
    end = "2024-12-31"

    print(f"\n{'='*70}")
    print(f"  INVESTIGACIÓN: SL ÓPTIMO PARA S&P 500")
    print(f"  Periodo: {start} -> {end}")
    print(f"  Config: RelVol >= 1.0, Top 20")
    print(f"{'='*70}")

    print("\n  Cargando setups...", flush=True)
    t0 = time.time()
    setups_by_day = prepare_data(start, end, min_relvol=1.0, top_n=20)
    total_setups = sum(len(v) for v in setups_by_day.values())
    print(f"  {total_setups} setups en {len(setups_by_day)} días ({time.time()-t0:.1f}s)")

    # Niveles de SL a probar
    sl_levels = [0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50]

    for slip_label, slip_val in [("SIN slippage", 0.0), ("CON slippage 0.05%", SLIPPAGE_PCT)]:
        print(f"\n{'='*70}")
        print(f"  {slip_label}")
        print(f"{'='*70}")

        all_results = []

        for sl_pct in sl_levels:
            results_by_year = simulate_all_trades(setups_by_day, sl_pct, slip_val)
            summary = print_results_table(sl_pct, results_by_year, slip_label)
            if summary:
                all_results.append(summary)

        # Tabla resumen compacta
        print(f"\n  {'SL%':>5} {'Trades':>7} {'WR%':>6} {'HR%':>6} {'R/trade':>9} {'R total':>9} "
              f"{'Sharpe':>8} {'Stop%':>7}")
        print(f"  {'-'*5} {'-'*7} {'-'*6} {'-'*6} {'-'*9} {'-'*9} {'-'*8} {'-'*7}")

        for r in all_results:
            print(f"  {r['sl_pct']*100:>4.0f}% {r['total_trades']:>7,} {r['total_wr']:>5.1f}% "
                  f"{r['total_hr']:>5.1f}% {r['total_r_mean']:>+8.4f} {r['total_r_sum']:>+8.1f} "
                  f"{r['total_sharpe']:>8.3f} {r['total_stop_pct']:>6.1f}%")

        # Desglose por año del mejor SL
        best = max(all_results, key=lambda x: x['total_sharpe'])
        print(f"\n  Mejor SL por Sharpe: {best['sl_pct']*100:.0f}% ATR (Sharpe: {best['total_sharpe']:.3f})")
        print(f"\n  Desglose por año (SL = {best['sl_pct']*100:.0f}% ATR):")
        print(f"  {'Año':<8} {'Trades':>7} {'WR%':>6} {'HR%':>6} {'R/trade':>9} {'R total':>9} {'Stop%':>7}")
        print(f"  {'-'*8} {'-'*7} {'-'*6} {'-'*6} {'-'*9} {'-'*9} {'-'*7}")
        for year, total, wr, hr, r_mean, r_sum, stop_pct in best['years']:
            print(f"  {year:<8} {total:>7,} {wr:>5.1f}% {hr:>5.1f}% {r_mean:>+8.4f} {r_sum:>+8.1f} {stop_pct:>6.1f}%")

    print(f"\n{'='*70}")
    print(f"  COMPLETADO en {time.time()-t0:.1f}s")
    print(f"{'='*70}")


if __name__ == "__main__":
    main()
