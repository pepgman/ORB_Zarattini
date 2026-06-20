"""
Verificar volúmenes en la BD vs volúmenes reales de mercado
"""
import duckdb

DB_PATH = r"C:\OBR\data\market_data.duckdb"
con = duckdb.connect(DB_PATH, read_only=True)

# 1. Volumen diario de NVDA en prices_daily
print("=== Volumen en prices_daily (NVDA, Oct 2024) ===")
r1 = con.execute("""
    SELECT date, volume, close
    FROM prices_daily
    WHERE ticker = 'NVDA'
      AND date >= '2024-10-10' AND date <= '2024-10-20'
    ORDER BY date
""").fetchdf()
print(r1.to_string())

# 2. Volumen sumando todas las barras de 1min del día
print("\n=== Volumen sumado desde prices_1min (NVDA, Oct 15) ===")
r2 = con.execute("""
    SELECT
        SUM(volume) as total_vol_all_bars,
        COUNT(*) as num_bars
    FROM prices_1min
    WHERE ticker = 'NVDA'
      AND CAST(ts AS DATE) = '2024-10-15'
""").fetchdf()
print(r2.to_string())

# 3. Volumen solo horario regular ET (09:30-16:00)
print("\n=== Volumen horario regular ET (09:30-16:00) ===")
r3 = con.execute("""
    WITH bars_et AS (
        SELECT
            volume,
            ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' as ts_et
        FROM prices_1min
        WHERE ticker = 'NVDA'
          AND CAST(ts AS DATE) >= '2024-10-15'
          AND CAST(ts AS DATE) <= '2024-10-16'
    )
    SELECT
        SUM(volume) as vol_regular,
        COUNT(*) as num_bars
    FROM bars_et
    WHERE EXTRACT(HOUR FROM ts_et) * 60 + EXTRACT(MINUTE FROM ts_et) >= 570
      AND EXTRACT(HOUR FROM ts_et) * 60 + EXTRACT(MINUTE FROM ts_et) < 960
      AND CAST(ts_et AS DATE) = '2024-10-15'
""").fetchdf()
print(r3.to_string())

# 4. Comparar con AAPL y TSLA
print("\n=== Volumen diario de otros tickers (Oct 15 2024) ===")
r4 = con.execute("""
    SELECT ticker, volume, close
    FROM prices_daily
    WHERE date = '2024-10-15'
      AND ticker IN ('AAPL', 'NVDA', 'TSLA', 'AMD', 'META', 'AMZN', 'MSFT', 'SPY')
    ORDER BY volume DESC
""").fetchdf()
print(r4.to_string())

con.close()
