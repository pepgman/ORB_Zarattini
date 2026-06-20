"""
============================================================================
Verificación: ¿Más volatilidad = más edge dentro del S&P 500?
============================================================================
Si las acciones más volátiles y con mayor RelVol del S&P 500 tienen
mejor R por trade, eso es evidencia de que ampliar a mid/small caps
(más volátiles) mejoraría los resultados.

Divide los trades en grupos por:
  1. ATR relativo (ATR/precio) — proxy de volatilidad
  2. RelVol — actividad inusual
  3. Precio — las más baratas tienden a moverse más en %

Todo sin slippage y sin capital para medir el edge puro.

USO:
    cd C:\ORB_Zarattini
    python verificar_volatilidad_edge.py
============================================================================
"""

import os
import sys
import time
from collections import defaultdict

import numpy as np
import pandas as pd

sys.path.insert(0, os.getcwd())

ORB_END = 575
EOD_CLOSE = 960


def simulate_trade_pure(setup):
    """Simula trade sin slippage, retorna pnl_R o None."""
    direction = setup['direction']
    sl_distance = setup['atr_14d'] * 0.10
    if sl_distance <= 0:
        return None

    breakout_level = setup['orb_high'] if direction == "LONG" else setup['orb_low']
    in_trade = False

    for time_min, h, l, c, ts in setup['post_bars']:
        if not in_trade:
            if direction == "LONG" and h >= breakout_level:
                entry = breakout_level
                stop = entry - sl_distance
                in_trade = True
            elif direction == "SHORT" and l <= breakout_level:
                entry = breakout_level
                stop = entry + sl_distance
                in_trade = True
            continue

        exit_p = None
        if direction == "LONG":
            if l <= stop:
                exit_p = stop
            elif time_min >= EOD_CLOSE:
                exit_p = c
        else:
            if h >= stop:
                exit_p = stop
            elif time_min >= EOD_CLOSE:
                exit_p = c

        if exit_p is not None:
            pnl = (exit_p - entry) if direction == "LONG" else (entry - exit_p)
            return pnl / sl_distance

    return None


def analyze_by_groups(all_trades_data, group_col, group_name, n_groups=5):
    """Divide trades en N grupos por una columna y muestra edge por grupo."""
    df = pd.DataFrame(all_trades_data)
    df['group'] = pd.qcut(df[group_col], n_groups, labels=False, duplicates='drop')

    print(f"\n  {'='*70}")
    print(f"  EDGE POR {group_name.upper()} (dividido en {n_groups} grupos)")
    print(f"  {'='*70}")

    # Calcular bounds de cada grupo
    group_stats = df.groupby('group').agg(
        trades=('pnl_R', 'count'),
        r_mean=('pnl_R', 'mean'),
        r_total=('pnl_R', 'sum'),
        wr=('pnl_R', lambda x: (x > 0).mean() * 100),
        col_min=(group_col, 'min'),
        col_max=(group_col, 'max'),
        col_median=(group_col, 'median'),
    ).reset_index()

    print(f"\n  {'Grupo':<8} {'Rango':<25} {'Trades':>7} {'WR%':>6} {'R/trade':>9} {'R total':>9}")
    print(f"  {'-'*8} {'-'*25} {'-'*7} {'-'*6} {'-'*9} {'-'*9}")

    for _, row in group_stats.iterrows():
        g = int(row['group'])
        label = f"{row['col_min']:.3f} - {row['col_max']:.3f}"
        print(f"  Q{g+1:<6} {label:<25} {int(row['trades']):>7,} {row['wr']:>5.1f}% "
              f"{row['r_mean']:>+8.4f} {row['r_total']:>+8.1f}")

    # Correlación
    corr = df[[group_col, 'pnl_R']].corr().iloc[0, 1]
    print(f"\n  Correlación {group_col} vs pnl_R: {corr:+.4f}")

    # ¿El grupo más alto tiene mejor edge que el más bajo?
    lowest = group_stats[group_stats['group'] == group_stats['group'].min()].iloc[0]
    highest = group_stats[group_stats['group'] == group_stats['group'].max()].iloc[0]
    diff = highest['r_mean'] - lowest['r_mean']
    print(f"  Diferencia Q{int(highest['group'])+1} vs Q{int(lowest['group'])+1}: {diff:+.4f} R/trade")

    if diff > 0:
        print(f"  → Más {group_name} = más edge ✓")
    else:
        print(f"  → Más {group_name} NO mejora el edge ✗")

    return diff > 0


def main():
    os.chdir(r"C:\OBR\data")
    from backtest_v5 import prepare_data

    start = "2021-07-01"
    end = "2024-12-31"

    print(f"\n{'='*70}")
    print(f"  VERIFICACIÓN: ¿MÁS VOLATILIDAD = MÁS EDGE?")
    print(f"  Periodo: {start} -> {end}")
    print(f"  Universo: S&P 500 (lo que tenemos)")
    print(f"  Sin filtro RelVol (todos los setups)")
    print(f"  Sin slippage, sin capital")
    print(f"{'='*70}")

    # Cargar TODOS los setups (sin filtro RelVol para tener más datos)
    print("\n  Cargando setups...", flush=True)
    t0 = time.time()
    setups_by_day = prepare_data(start, end, min_relvol=None, top_n=None)
    total_setups = sum(len(v) for v in setups_by_day.values())
    print(f"  {total_setups} setups en {len(setups_by_day)} días ({time.time()-t0:.1f}s)")

    # Simular todos los trades y recoger metadatos
    print("  Simulando trades...", flush=True)
    all_trades_data = []

    for date_str, day_setups in setups_by_day.items():
        for setup in day_setups:
            pnl_R = simulate_trade_pure(setup)
            if pnl_R is not None:
                breakout = setup['orb_high'] if setup['direction'] == "LONG" else setup['orb_low']
                atr_pct = setup['atr_14d'] / breakout if breakout > 0 else 0
                orb_range = setup['orb_high'] - setup['orb_low']
                orb_range_pct = orb_range / breakout if breakout > 0 else 0

                all_trades_data.append({
                    'ticker': setup['ticker'],
                    'date': date_str,
                    'pnl_R': pnl_R,
                    'rel_vol': setup['rel_vol'],
                    'atr_14d': setup['atr_14d'],
                    'atr_pct': atr_pct,
                    'price': breakout,
                    'orb_range_pct': orb_range_pct,
                })

    print(f"  {len(all_trades_data):,} trades simulados")

    # Análisis global
    all_R = np.array([t['pnl_R'] for t in all_trades_data])
    print(f"\n  R medio global: {all_R.mean():+.4f}")
    print(f"  Win Rate global: {(all_R > 0).mean()*100:.1f}%")

    # Análisis por grupos
    results = {}

    # 1. Por ATR relativo (volatilidad)
    r1 = analyze_by_groups(all_trades_data, 'atr_pct', 'volatilidad (ATR/precio)')

    # 2. Por Relative Volume
    r2 = analyze_by_groups(all_trades_data, 'rel_vol', 'Relative Volume')

    # 3. Por precio (las más baratas se mueven más en %)
    r3 = analyze_by_groups(all_trades_data, 'price', 'precio de la acción')

    # 4. Por ORB range % (amplitud del rango de apertura)
    r4 = analyze_by_groups(all_trades_data, 'orb_range_pct', 'amplitud ORB (%)')

    # Conclusión
    print(f"\n{'='*70}")
    print(f"  CONCLUSIÓN")
    print(f"{'='*70}")
    evidence_for = sum([r1, r2, r4])  # No incluimos precio (inverso)
    print(f"\n  Factores que mejoran el edge:")
    print(f"    Más volatilidad (ATR%):     {'SÍ ✓' if r1 else 'NO ✗'}")
    print(f"    Más Relative Volume:        {'SÍ ✓' if r2 else 'NO ✗'}")
    print(f"    Mayor amplitud ORB:         {'SÍ ✓' if r4 else 'NO ✗'}")

    if evidence_for >= 2:
        print(f"\n  → EVIDENCIA A FAVOR de ampliar a mid/small caps")
        print(f"    (más volátiles, más movimiento = más edge)")
    else:
        print(f"\n  → EVIDENCIA INSUFICIENTE para justificar ampliar tickers")

    print(f"\n{'='*70}")


if __name__ == "__main__":
    main()
