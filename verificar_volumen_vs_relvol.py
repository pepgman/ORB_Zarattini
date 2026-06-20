"""
============================================================================
Verificación: ¿Volumen absoluto alto = más días de RelVol alto?
============================================================================
Dentro del S&P 500, ¿las acciones con más volumen diario tienen más
días con RelVol >= 1.0, o menos?

Si más volumen = más RelVol alto → el S&P 500 ya es el mejor universo
Si menos volumen = más RelVol alto → ampliar a mid/small caps ayudaría

USO:
    cd C:\ORB_Zarattini
    python verificar_volumen_vs_relvol.py
============================================================================
"""

import os
import sys
import time

import duckdb
import numpy as np
import pandas as pd

DB_PATH = r"C:\OBR\data\market_data.duckdb"

ORB_START = 570
ORB_END = 575
MIN_PRICE = 5.0
MIN_AVG_VOLUME_14D = 1_000_000
MIN_ATR_14D = 0.50


def main():
    os.chdir(r"C:\OBR\data")
    con = duckdb.connect(DB_PATH, read_only=True)

    start = "2021-07-01"
    end = "2024-12-31"

    print(f"\n{'='*70}")
    print(f"  ¿VOLUMEN ABSOLUTO ALTO = MÁS DÍAS CON RELVOL ALTO?")
    print(f"  Periodo: {start} -> {end}")
    print(f"{'='*70}")

    t0 = time.time()

    # Calcular para cada ticker:
    # - Volumen diario medio (volumen absoluto)
    # - Número de días con RelVol >= 1.0
    # - % de días con RelVol >= 1.0
    # - R medio en días con RelVol >= 1.0
    print("\n  Calculando RelVol por ticker...", flush=True)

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
                ticker, date, close, volume,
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
            SELECT ticker, date, avg_vol_14d, atr_14d
            FROM filters
            WHERE close > {MIN_PRICE}
              AND avg_vol_14d >= {MIN_AVG_VOLUME_14D}
              AND atr_14d >= {MIN_ATR_14D}
              AND avg_vol_14d IS NOT NULL
              AND atr_14d IS NOT NULL
              AND date >= '{start}' AND date <= '{end}'
        ),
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
        )
        SELECT
            e.ticker,
            e.date,
            e.avg_vol_14d,
            CASE WHEN ova.avg_orb_vol_14d > 0
                 THEN ova.orb_vol / ova.avg_orb_vol_14d
                 ELSE NULL END as rel_vol
        FROM eligible e
        INNER JOIN orb_vol_with_avg ova ON e.ticker = ova.ticker AND e.date = ova.date
        WHERE ova.avg_orb_vol_14d IS NOT NULL
          AND ova.avg_orb_vol_14d > 0
    """).fetchdf()

    print(f"  {len(df):,} observaciones ticker-día")

    # Agrupar por ticker: volumen medio y frecuencia de RelVol alto
    ticker_stats = df.groupby('ticker').agg(
        avg_daily_vol=('avg_vol_14d', 'mean'),
        total_days=('rel_vol', 'count'),
        days_relvol_above_1=('rel_vol', lambda x: (x >= 1.0).sum()),
        days_relvol_above_2=('rel_vol', lambda x: (x >= 2.0).sum()),
        days_relvol_above_3=('rel_vol', lambda x: (x >= 3.0).sum()),
        median_relvol=('rel_vol', 'median'),
        max_relvol=('rel_vol', 'max'),
    ).reset_index()

    ticker_stats['pct_relvol_above_1'] = ticker_stats['days_relvol_above_1'] / ticker_stats['total_days'] * 100
    ticker_stats['pct_relvol_above_2'] = ticker_stats['days_relvol_above_2'] / ticker_stats['total_days'] * 100

    # Dividir en quintiles por volumen diario medio
    ticker_stats['vol_group'] = pd.qcut(ticker_stats['avg_daily_vol'], 5, labels=False, duplicates='drop')

    print(f"\n  {'='*70}")
    print(f"  FRECUENCIA DE RELVOL ALTO POR GRUPO DE VOLUMEN")
    print(f"  {'='*70}")
    print(f"\n  {'Grupo':<8} {'Vol diario medio':<20} {'Tickers':>8} {'% días RV>=1':>13} "
          f"{'% días RV>=2':>13} {'RV mediana':>11}")
    print(f"  {'-'*8} {'-'*20} {'-'*8} {'-'*13} {'-'*13} {'-'*11}")

    for g in sorted(ticker_stats['vol_group'].unique()):
        grp = ticker_stats[ticker_stats['vol_group'] == g]
        vol_min = grp['avg_daily_vol'].min()
        vol_max = grp['avg_daily_vol'].max()
        vol_label = f"{vol_min/1e6:.1f}M - {vol_max/1e6:.1f}M"

        print(f"  Q{g+1:<6} {vol_label:<20} {len(grp):>8} "
              f"{grp['pct_relvol_above_1'].mean():>12.1f}% "
              f"{grp['pct_relvol_above_2'].mean():>12.1f}% "
              f"{grp['median_relvol'].mean():>10.2f}")

    # Correlación
    corr = ticker_stats[['avg_daily_vol', 'pct_relvol_above_1']].corr().iloc[0, 1]
    print(f"\n  Correlación volumen diario vs % días RelVol>=1: {corr:+.4f}")

    if corr > 0.05:
        print(f"  → Más volumen = más días de RelVol alto")
        print(f"  → El S&P 500 ya es un buen universo para Stocks in Play")
    elif corr < -0.05:
        print(f"  → Menos volumen = más días de RelVol alto")
        print(f"  → Ampliar a mid/small caps podría dar más Stocks in Play")
    else:
        print(f"  → No hay relación clara entre volumen y RelVol alto")

    # Top 20 tickers con más días de RelVol >= 2.0
    print(f"\n  {'='*70}")
    print(f"  TOP 20 TICKERS CON MÁS DÍAS DE RELVOL >= 2.0")
    print(f"  {'='*70}")
    top = ticker_stats.nlargest(20, 'days_relvol_above_2')
    print(f"\n  {'Ticker':<8} {'Vol diario':>12} {'Días RV>=2':>11} {'% días':>8} {'RV max':>8}")
    print(f"  {'-'*8} {'-'*12} {'-'*11} {'-'*8} {'-'*8}")
    for _, row in top.iterrows():
        print(f"  {row['ticker']:<8} {row['avg_daily_vol']/1e6:>11.1f}M "
              f"{int(row['days_relvol_above_2']):>11} "
              f"{row['pct_relvol_above_2']:>7.1f}% "
              f"{row['max_relvol']:>7.1f}")

    con.close()
    print(f"\n  Completado en {time.time()-t0:.1f}s")
    print(f"{'='*70}")


if __name__ == "__main__":
    main()
