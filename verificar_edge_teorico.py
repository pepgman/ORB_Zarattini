"""
============================================================================
Verificación: Edge teórico en R por año (sin restricción de capital)
============================================================================
Simula TODOS los trades del Top 20 RelVol sin sizing ni capital.
Mide R por trade y Hit Ratio por año.

Si el edge teórico es positivo en todos los años pero el backtest
con capital es negativo, el problema es la capitalización.
Si el edge teórico también es negativo en algunos años, el problema
es más profundo.

USO:
    cd C:\ORB_Zarattini
    python verificar_edge_teorico.py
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


def main():
    os.chdir(r"C:\OBR\data")

    from backtest_v5 import prepare_data

    start = "2021-07-01"
    end = "2024-12-31"

    print(f"\n{'='*70}")
    print(f"  EDGE TEÓRICO EN R — SIN RESTRICCIÓN DE CAPITAL")
    print(f"  Periodo: {start} -> {end}")
    print(f"  Config: RelVol >= 1.0, Top 20 (paper)")
    print(f"{'='*70}")

    print("\n  Cargando setups...", flush=True)
    t0 = time.time()
    setups_by_day = prepare_data(start, end, min_relvol=1.0, top_n=20)

    if not setups_by_day:
        print("  [ERROR] No se generaron setups")
        return

    total_setups = sum(len(v) for v in setups_by_day.values())
    print(f"  {total_setups} setups en {len(setups_by_day)} días ({time.time()-t0:.1f}s)")

    # Simular todos los trades sin capital, medir R
    # Dos versiones: sin slippage y con slippage
    for slip_label, slip_pct in [("SIN slippage", 0.0), ("Slippage 0.01%", 0.0001), ("Slippage 0.02%", 0.0002), ("Slippage 0.05%", 0.0005)]:
        print(f"\n{'='*70}")
        print(f"  {slip_label}")
        print(f"{'='*70}")

        results_by_year = defaultdict(lambda: {'R_list': [], 'daily_R': defaultdict(float),
                                                'stopped': 0, 'eod': 0, 'no_entry': 0})

        for date_str, day_setups in setups_by_day.items():
            year = date_str[:4]

            for setup in day_setups:
                direction = setup['direction']
                sl_distance = setup['atr_14d'] * 0.10
                if sl_distance <= 0:
                    continue

                breakout_level = setup['orb_high'] if direction == "LONG" else setup['orb_low']
                in_trade = False
                trade_done = False

                for time_min, h, l, c, ts in setup['post_bars']:
                    if not in_trade:
                        if direction == "LONG" and h >= breakout_level:
                            entry = breakout_level * (1 + slip_pct)
                            stop = entry - sl_distance
                            in_trade = True
                        elif direction == "SHORT" and l <= breakout_level:
                            entry = breakout_level * (1 - slip_pct)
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

        # Imprimir resultados por año
        print(f"\n  {'Año':<8} {'Trades':>7} {'WR%':>6} {'HR%':>6} {'R/trade':>9} {'R total':>9} "
              f"{'Sharpe':>8} {'Stop%':>7} {'EOD%':>6}")
        print(f"  {'-'*8} {'-'*7} {'-'*6} {'-'*6} {'-'*9} {'-'*9} {'-'*8} {'-'*7} {'-'*6}")

        all_R_global = []
        all_daily_R_global = []

        for year in sorted(results_by_year.keys()):
            data = results_by_year[year]
            R_arr = np.array(data['R_list'])
            daily_R_arr = np.array(list(data['daily_R'].values()))
            total = len(R_arr)
            stopped = data['stopped']
            eod = data['eod']

            if total == 0:
                continue

            wr = (R_arr > 0).mean() * 100
            hr = (daily_R_arr > 0).mean() * 100
            r_mean = R_arr.mean()
            r_total = R_arr.sum()
            sharpe = (daily_R_arr.mean() / daily_R_arr.std()) * np.sqrt(252) if daily_R_arr.std() > 0 else 0
            stop_pct = stopped / total * 100
            eod_pct = eod / total * 100

            print(f"  {year:<8} {total:>7,} {wr:>5.1f}% {hr:>5.1f}% {r_mean:>+8.4f} {r_total:>+8.1f} "
                  f"{sharpe:>8.3f} {stop_pct:>6.1f}% {eod_pct:>5.1f}%")

            all_R_global.extend(data['R_list'])
            all_daily_R_global.extend(list(data['daily_R'].values()))

        # Total
        all_R = np.array(all_R_global)
        all_daily = np.array(all_daily_R_global)
        total = len(all_R)
        if total > 0:
            wr = (all_R > 0).mean() * 100
            hr = (all_daily > 0).mean() * 100
            r_mean = all_R.mean()
            r_total = all_R.sum()
            sharpe = (all_daily.mean() / all_daily.std()) * np.sqrt(252) if all_daily.std() > 0 else 0

            print(f"  {'TOTAL':<8} {total:>7,} {wr:>5.1f}% {hr:>5.1f}% {r_mean:>+8.4f} {r_total:>+8.1f} "
                  f"{sharpe:>8.3f}")

    print(f"\n{'='*70}")
    print(f"  Si R/trade es positivo en todos los años -> edge existe,")
    print(f"  problema es capitalización con $10K.")
    print(f"  Si R/trade es negativo en algunos años -> edge no es robusto.")
    print(f"{'='*70}")


if __name__ == "__main__":
    main()
