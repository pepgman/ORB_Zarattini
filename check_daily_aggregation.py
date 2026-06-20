"""
Verificar: calcular volumen diario directamente desde prices_1min
con conversión correcta a ET, y comparar con prices_daily
"""
import duckdb

DB_PATH = r"C:\OBR\data\market_data.duckdb"
con = duckdb.connect(DB_PATH, read_only=True)

# 1. Volumen diario calculado CORRECTAMENTE desde 1min (agrupando por fecha ET)
print("=== Volumen diario desde 1min (fecha ET, horario regular) — NVDA Oct 2024 ===")
r1 = con.execute("""
    WITH bars_et AS (
        SELECT
            ticker,
            volume, open, high, low, close,
            ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' as ts_et
        FROM prices_1min
        WHERE ticker = 'NVDA'
          AND CAST(ts AS DATE) >= '2024-10-10'
          AND CAST(ts AS DATE) <= '2024-10-21'
    )
    SELECT
        CAST(ts_et AS DATE) as date_et,
        SUM(volume) as vol_from_1min,
        COUNT(*) as bars
    FROM bars_et
    WHERE EXTRACT(HOUR FROM ts_et) * 60 + EXTRACT(MINUTE FROM ts_et) >= 570
      AND EXTRACT(HOUR FROM ts_et) * 60 + EXTRACT(MINUTE FROM ts_et) < 960
    GROUP BY CAST(ts_et AS DATE)
    ORDER BY date_et
""").fetchdf()
print(r1.to_string())

# 2. Comparar con lo que hay en prices_daily
print("\n=== Volumen en prices_daily (para comparar) — NVDA Oct 2024 ===")
r2 = con.execute("""
    SELECT date, volume
    FROM prices_daily
    WHERE ticker = 'NVDA'
      AND date >= '2024-10-10' AND date <= '2024-10-18'
    ORDER BY date
""").fetchdf()
print(r2.to_string())

# 3. ¿Cómo se generó prices_daily? Verificar si agrupa por fecha UTC
print("\n=== Volumen agrupado por fecha UTC (INCORRECTO) vs fecha ET (CORRECTO) ===")
r3 = con.execute("""
    SELECT
        CAST(ts AS DATE) as date_utc,
        CAST(ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' AS DATE) as date_et,
        SUM(volume) as volume,
        COUNT(*) as bars
    FROM prices_1min
    WHERE ticker = 'NVDA'
      AND CAST(ts AS DATE) = '2024-10-15'
    GROUP BY CAST(ts AS DATE), CAST(ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' AS DATE)
    ORDER BY date_utc, date_et
""").fetchdf()
print(r3.to_string())

con.close()
