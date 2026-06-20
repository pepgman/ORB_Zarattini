"""
Diagnóstico del backtest base — ¿por qué solo 3 tickers?
"""

import duckdb
import pandas as pd

DB_PATH = r"C:\OBR\data\market_data.duckdb"
con = duckdb.connect(DB_PATH, read_only=True)

# 1. ¿Cuántos tickers pasan los filtros base para un día concreto?
print("=" * 70)
print("TEST 1: Tickers que pasan filtros base el 2024-10-15")
print("=" * 70)

r = con.execute("""
    WITH daily_with_prev AS (
        SELECT
            ticker, date, close, volume,
            LAG(close) OVER (PARTITION BY ticker ORDER BY date) as prev_close,
            high, low
        FROM prices_daily
        WHERE volume > 0 AND close > 0
    ),
    daily_tr AS (
        SELECT
            ticker, date, close, volume,
            GREATEST(
                high - low,
                ABS(high - COALESCE(prev_close, close)),
                ABS(low - COALESCE(prev_close, close))
            ) as true_range
        FROM daily_with_prev
    ),
    with_avgs AS (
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
        FROM daily_tr
    )
    SELECT
        ticker, close, avg_vol_14d, atr_14d
    FROM with_avgs
    WHERE date = '2024-10-15'
      AND close > 5
      AND avg_vol_14d >= 1000000
      AND atr_14d >= 0.50
    ORDER BY avg_vol_14d DESC
""").fetchdf()

print(f"Tickers elegibles: {len(r)}")
print(r.head(20).to_string())

# 2. ¿Cuál es la distribución de avg_vol_14d?
print()
print("=" * 70)
print("TEST 2: Distribución de volumen medio 14d (todos los tickers)")
print("=" * 70)

r2 = con.execute("""
    WITH daily_with_prev AS (
        SELECT
            ticker, date, close, volume,
            LAG(close) OVER (PARTITION BY ticker ORDER BY date) as prev_close,
            high, low
        FROM prices_daily
        WHERE volume > 0 AND close > 0
    ),
    daily_tr AS (
        SELECT
            ticker, date, close, volume,
            GREATEST(
                high - low,
                ABS(high - COALESCE(prev_close, close)),
                ABS(low - COALESCE(prev_close, close))
            ) as true_range
        FROM daily_with_prev
    ),
    with_avgs AS (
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
        FROM daily_tr
    )
    SELECT
        COUNT(*) as total,
        COUNT(CASE WHEN avg_vol_14d >= 1000000 THEN 1 END) as above_1M,
        COUNT(CASE WHEN avg_vol_14d >= 500000 THEN 1 END) as above_500K,
        COUNT(CASE WHEN avg_vol_14d >= 100000 THEN 1 END) as above_100K,
        PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY avg_vol_14d) as median_vol,
        PERCENTILE_CONT(0.90) WITHIN GROUP (ORDER BY avg_vol_14d) as p90_vol,
        MAX(avg_vol_14d) as max_vol
    FROM with_avgs
    WHERE date = '2024-10-15'
      AND close > 5
      AND avg_vol_14d IS NOT NULL
""").fetchdf()

print(r2.to_string())

# 3. Verificar un trade concreto — tiempos de entrada y salida
print()
print("=" * 70)
print("TEST 3: Barras post-ORB de NVDA el 2024-10-15 (primeras 10)")
print("=" * 70)

r3 = con.execute("""
    SELECT
        ts,
        ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' as ts_et,
        open, high, low, close, volume
    FROM prices_1min
    WHERE ticker = 'NVDA'
      AND CAST(ts AS DATE) >= '2024-10-15'
      AND CAST(ts AS DATE) <= '2024-10-16'
    ORDER BY ts
""").fetchdf()

r3['time_min_et'] = r3['ts_et'].dt.hour * 60 + r3['ts_et'].dt.minute

# Mostrar barras ORB (09:30-09:35 ET)
orb = r3[(r3['time_min_et'] >= 570) & (r3['time_min_et'] < 575)]
print("Barras ORB (09:30-09:35 ET):")
print(orb[['ts', 'ts_et', 'open', 'high', 'low', 'close', 'volume']].to_string())

orb_high = orb['high'].max()
orb_low = orb['low'].min()
print(f"\nORB High: {orb_high}, ORB Low: {orb_low}")

# Post-ORB primeras 10 barras
post = r3[(r3['time_min_et'] >= 575) & (r3['time_min_et'] <= 960)]
print(f"\nPrimeras 10 barras post-ORB:")
print(post[['ts', 'ts_et', 'open', 'high', 'low', 'close']].head(10).to_string())

# ATR 14d para ese día
atr = con.execute("""
    WITH daily_tr AS (
        SELECT date,
            GREATEST(
                high - low,
                ABS(high - LAG(close) OVER (ORDER BY date)),
                ABS(low - LAG(close) OVER (ORDER BY date))
            ) as true_range
        FROM prices_daily
        WHERE ticker = 'NVDA' AND volume > 0
    )
    SELECT AVG(true_range) as atr_14d
    FROM daily_tr
    WHERE date >= '2024-09-25' AND date < '2024-10-15'
""").fetchone()

print(f"\nATR 14d NVDA: {atr[0]:.4f}")
print(f"SL distance (10% ATR): {atr[0] * 0.10:.4f}")
print(f"ORB range: {orb_high - orb_low:.4f}")
print(f"Ratio SL/ORB_range: {(atr[0] * 0.10) / (orb_high - orb_low):.2f}")

con.close()
