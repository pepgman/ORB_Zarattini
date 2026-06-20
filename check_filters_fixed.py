"""
Verificar que los filtros base funcionan correctamente con prices_daily corregida
"""
import duckdb

DB_PATH = r"C:\OBR\data\market_data.duckdb"
con = duckdb.connect(DB_PATH, read_only=True)

# 1. ¿Cuántos tickers pasan filtros ahora?
print("=== Tickers elegibles el 2024-10-15 (prices_daily corregida) ===")
r = con.execute("""
    WITH daily_tr AS (
        SELECT
            ticker, date, close, volume, high, low,
            LAG(close) OVER (PARTITION BY ticker ORDER BY date) as prev_close,
            GREATEST(
                high - low,
                ABS(high - LAG(close) OVER (PARTITION BY ticker ORDER BY date)),
                ABS(low - LAG(close) OVER (PARTITION BY ticker ORDER BY date))
            ) as true_range
        FROM prices_daily
        WHERE volume > 0 AND close > 0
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
    SELECT COUNT(*) as eligible,
           COUNT(CASE WHEN avg_vol_14d >= 1000000 THEN 1 END) as vol_ok,
           COUNT(CASE WHEN atr_14d >= 0.50 THEN 1 END) as atr_ok,
           COUNT(CASE WHEN close > 5 THEN 1 END) as price_ok
    FROM with_avgs
    WHERE date = '2024-10-15'
      AND avg_vol_14d IS NOT NULL
""").fetchdf()
print(r.to_string())

# 2. Top 20 por volumen
print("\n=== Top 20 tickers por volumen (2024-10-15) ===")
r2 = con.execute("""
    WITH daily_tr AS (
        SELECT
            ticker, date, close, volume, high, low,
            LAG(close) OVER (PARTITION BY ticker ORDER BY date) as prev_close,
            GREATEST(
                high - low,
                ABS(high - LAG(close) OVER (PARTITION BY ticker ORDER BY date)),
                ABS(low - LAG(close) OVER (PARTITION BY ticker ORDER BY date))
            ) as true_range
        FROM prices_daily
        WHERE volume > 0 AND close > 0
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
    SELECT ticker, close,
           ROUND(avg_vol_14d) as avg_vol_14d,
           ROUND(atr_14d, 2) as atr_14d,
           ROUND(atr_14d * 0.10, 2) as sl_distance
    FROM with_avgs
    WHERE date = '2024-10-15'
      AND close > 5
      AND avg_vol_14d >= 1000000
      AND atr_14d >= 0.50
    ORDER BY avg_vol_14d DESC
    LIMIT 20
""").fetchdf()
print(r2.to_string())

con.close()
