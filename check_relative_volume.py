"""
ORB_Zarattini — Fase 1: Verificar datos para Relative Volume
=============================================================
Comprueba que podemos calcular:
1. Volumen de los primeros 5 minutos (09:30-09:35 ET) por ticker/día
2. Media de 14 días del volumen de los primeros 5 minutos
3. Relative Volume = volumen_hoy / media_14d

Ejecutar desde C:\ORB_Zarattini:
    python check_relative_volume.py
"""

import duckdb
import pandas as pd

DB_PATH = r"C:\OBR\data\market_data.duckdb"

# Ruta del proyecto: C:\ORB_Zarattini
# La BD está en C:\OBR\data\ (compartida con el proyecto anterior)

con = duckdb.connect(DB_PATH, read_only=True)

# ==========================================================
# TEST 1: Ver las barras de los primeros 5 minutos en ET
# para un ticker y día concreto
# ==========================================================
print("=" * 70)
print("TEST 1: Barras 09:30-09:35 ET para NVDA el 2024-10-15")
print("=" * 70)

# Octubre = EDT (UTC-4), así que 09:30 ET = 13:30 UTC
test = con.execute("""
    SELECT
        ts,
        ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' as ts_et,
        open, high, low, close, volume
    FROM prices_1min
    WHERE ticker = 'NVDA'
      AND CAST(ts AS DATE) = '2024-10-15'
    ORDER BY ts
    LIMIT 15
""").fetchdf()

print(test.to_string())
print()

# ==========================================================
# TEST 2: Calcular volumen de los primeros 5 min (09:30-09:35 ET)
# usando conversión de timezone en DuckDB
# ==========================================================
print("=" * 70)
print("TEST 2: Volumen primeros 5 min ET — NVDA, últimos 20 días de trading")
print("=" * 70)

or_volume = con.execute("""
    WITH bars_et AS (
        SELECT
            ticker,
            ts,
            ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' as ts_et,
            volume
        FROM prices_1min
        WHERE ticker = 'NVDA'
    )
    SELECT
        CAST(ts_et AS DATE) as trade_date,
        SUM(volume) as or_volume_5min,
        COUNT(*) as num_bars
    FROM bars_et
    WHERE EXTRACT(HOUR FROM ts_et) = 9
      AND EXTRACT(MINUTE FROM ts_et) >= 30
      AND EXTRACT(MINUTE FROM ts_et) < 35
    GROUP BY CAST(ts_et AS DATE)
    ORDER BY trade_date DESC
    LIMIT 20
""").fetchdf()

print(or_volume.to_string())
print()

# ==========================================================
# TEST 3: Calcular Relative Volume completo para un día
# ==========================================================
print("=" * 70)
print("TEST 3: Relative Volume para NVDA el 2024-10-15")
print("=" * 70)

rv = con.execute("""
    WITH bars_et AS (
        SELECT
            ticker,
            ts,
            ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' as ts_et,
            volume
        FROM prices_1min
        WHERE ticker = 'NVDA'
    ),
    daily_or_vol AS (
        SELECT
            CAST(ts_et AS DATE) as trade_date,
            SUM(volume) as or_volume
        FROM bars_et
        WHERE EXTRACT(HOUR FROM ts_et) = 9
          AND EXTRACT(MINUTE FROM ts_et) >= 30
          AND EXTRACT(MINUTE FROM ts_et) < 35
        GROUP BY CAST(ts_et AS DATE)
    )
    SELECT
        d.trade_date,
        d.or_volume as vol_today,
        AVG(prev.or_volume) as avg_vol_14d,
        CASE WHEN AVG(prev.or_volume) > 0
            THEN d.or_volume / AVG(prev.or_volume) * 100
            ELSE 0
        END as relative_volume_pct
    FROM daily_or_vol d
    JOIN daily_or_vol prev
        ON prev.trade_date < d.trade_date
        AND prev.trade_date >= d.trade_date - INTERVAL 30 DAY
    WHERE d.trade_date = '2024-10-15'
    GROUP BY d.trade_date, d.or_volume
""").fetchdf()

print(rv.to_string())
print()

# ==========================================================
# TEST 4: Top 20 Stocks in Play para un día concreto
# ==========================================================
print("=" * 70)
print("TEST 4: Top 20 Stocks in Play — 2024-10-15")
print("=" * 70)

# Obtener tickers del universo
tickers = [r[0] for r in con.execute(
    "SELECT ticker FROM universe WHERE in_top50 = TRUE"
).fetchall()]
ticker_list = "','".join(tickers)

sip = con.execute(f"""
    WITH bars_et AS (
        SELECT
            ticker,
            ts,
            ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' as ts_et,
            volume
        FROM prices_1min
        WHERE ticker IN ('{ticker_list}')
    ),
    daily_or_vol AS (
        SELECT
            ticker,
            CAST(ts_et AS DATE) as trade_date,
            SUM(volume) as or_volume
        FROM bars_et
        WHERE EXTRACT(HOUR FROM ts_et) = 9
          AND EXTRACT(MINUTE FROM ts_et) >= 30
          AND EXTRACT(MINUTE FROM ts_et) < 35
        GROUP BY ticker, CAST(ts_et AS DATE)
    ),
    relative_vols AS (
        SELECT
            d.ticker,
            d.trade_date,
            d.or_volume as vol_today,
            AVG(prev.or_volume) as avg_vol_14d,
            CASE WHEN AVG(prev.or_volume) > 0
                THEN d.or_volume / AVG(prev.or_volume) * 100
                ELSE 0
            END as relative_volume_pct
        FROM daily_or_vol d
        JOIN daily_or_vol prev
            ON prev.ticker = d.ticker
            AND prev.trade_date < d.trade_date
            AND prev.trade_date >= d.trade_date - INTERVAL 30 DAY
        WHERE d.trade_date = '2024-10-15'
        GROUP BY d.ticker, d.trade_date, d.or_volume
    )
    SELECT *
    FROM relative_vols
    WHERE relative_volume_pct >= 100
    ORDER BY relative_volume_pct DESC
    LIMIT 20
""").fetchdf()

if sip.empty:
    print("  No se encontraron Stocks in Play. Puede que la fecha no tenga datos.")
else:
    print(sip.to_string())

print()

# ==========================================================
# TEST 5: Verificar ATR 14 días disponible
# ==========================================================
print("=" * 70)
print("TEST 5: ATR 14 días desde prices_daily — NVDA")
print("=" * 70)

atr = con.execute("""
    WITH daily_atr AS (
        SELECT
            date,
            high, low, close,
            LAG(close) OVER (ORDER BY date) as prev_close,
            GREATEST(
                high - low,
                ABS(high - LAG(close) OVER (ORDER BY date)),
                ABS(low - LAG(close) OVER (ORDER BY date))
            ) as true_range
        FROM prices_daily
        WHERE ticker = 'NVDA' AND volume > 0
    )
    SELECT
        date,
        close,
        true_range,
        AVG(true_range) OVER (ORDER BY date ROWS BETWEEN 13 PRECEDING AND CURRENT ROW) as atr_14d
    FROM daily_atr
    WHERE date >= '2024-10-01' AND date <= '2024-10-31'
    ORDER BY date
""").fetchdf()

print(atr.to_string())
print()

# ==========================================================
# RESUMEN
# ==========================================================
print("=" * 70)
print("RESUMEN")
print("=" * 70)

total_1min = con.execute("SELECT COUNT(*) FROM prices_1min").fetchone()[0]
total_tickers = con.execute("SELECT COUNT(DISTINCT ticker) FROM prices_1min").fetchone()[0]
total_universe = con.execute("SELECT COUNT(*) FROM universe WHERE in_top50 = TRUE").fetchone()[0]
min_date = con.execute("SELECT MIN(CAST(ts AS DATE)) FROM prices_1min").fetchone()[0]
max_date = con.execute("SELECT MAX(CAST(ts AS DATE)) FROM prices_1min").fetchone()[0]

print(f"  Barras 1min:       {total_1min:,}")
print(f"  Tickers totales:   {total_tickers}")
print(f"  Universo (top 50): {total_universe}")
print(f"  Rango de fechas:   {min_date} -> {max_date}")
print(f"  Test RV funciona:  {'SI' if not sip.empty else 'VERIFICAR'}")

con.close()
