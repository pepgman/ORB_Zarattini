"""
============================================================================
Regenerar prices_daily con conversión de timezone correcta
============================================================================
Bug original: 'ts AT TIME ZONE America/New_York' sobre timestamp sin tz
interpreta el ts como hora de NY y convierte a zona local (Barcelona).

Fix: 'ts AT TIME ZONE UTC AT TIME ZONE America/New_York'
primero declara UTC, luego convierte a ET.

IMPORTANTE: Esto borra y regenera TODA la tabla prices_daily.
Hacer backup antes si es necesario.

USO:
    cd C:\ORB_Zarattini
    python regenerate_daily.py
============================================================================
"""

import duckdb
import time

DB_PATH = r"C:\OBR\data\market_data.duckdb"


def main():
    print("=" * 60)
    print("  REGENERAR prices_daily (fix timezone)")
    print("=" * 60)
    print(f"  BD: {DB_PATH}")

    con = duckdb.connect(DB_PATH)

    # Verificar estado actual
    old_count = con.execute("SELECT COUNT(*) FROM prices_daily").fetchone()[0]
    tickers_1min = con.execute("SELECT COUNT(DISTINCT ticker) FROM prices_1min").fetchone()[0]
    print(f"  prices_daily actual: {old_count:,} filas")
    print(f"  Tickers en 1min:    {tickers_1min}")

    # Verificar un volumen antes del fix
    old_vol = con.execute("""
        SELECT volume FROM prices_daily
        WHERE ticker = 'NVDA' AND date = '2024-10-15'
    """).fetchone()
    old_vol_str = f"{old_vol[0]:,}" if old_vol else "N/A"
    print(f"  NVDA vol 2024-10-15 (antes): {old_vol_str}")

    print()
    input("  Pulsa Enter para continuar (o Ctrl+C para cancelar)...")

    # Borrar tabla
    print("\n[1/3] Borrando prices_daily...", flush=True)
    con.execute("DELETE FROM prices_daily")

    # Regenerar con timezone correcta
    print("[2/3] Regenerando desde prices_1min (puede tardar unos minutos)...", flush=True)
    t0 = time.time()

    con.execute("""
        INSERT INTO prices_daily (ticker, date, open, high, low, close, volume, vwap)
        SELECT
            ticker,
            CAST(ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' AS DATE) as date,
            FIRST(open ORDER BY ts) as open,
            MAX(high) as high,
            MIN(low) as low,
            LAST(close ORDER BY ts) as close,
            SUM(volume) as volume,
            CASE WHEN SUM(volume) > 0
                THEN SUM(vwap * volume) / SUM(volume) ELSE NULL
            END as vwap
        FROM prices_1min
        WHERE
            EXTRACT(HOUR FROM ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York') * 60
            + EXTRACT(MINUTE FROM ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York') >= 570
            AND EXTRACT(HOUR FROM ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York') * 60
            + EXTRACT(MINUTE FROM ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York') < 960
        GROUP BY ticker, CAST(ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' AS DATE)
        HAVING SUM(volume) > 0
    """)

    elapsed = time.time() - t0
    print(f"    Completado en {elapsed:.1f}s", flush=True)

    # Verificar resultado
    print("[3/3] Verificando...", flush=True)

    new_count = con.execute("SELECT COUNT(*) FROM prices_daily").fetchone()[0]
    new_tickers = con.execute("SELECT COUNT(DISTINCT ticker) FROM prices_daily").fetchone()[0]

    new_vol = con.execute("""
        SELECT volume FROM prices_daily
        WHERE ticker = 'NVDA' AND date = '2024-10-15'
    """).fetchone()
    new_vol_str = f"{new_vol[0]:,}" if new_vol else "N/A"

    # Verificar más tickers
    check = con.execute("""
        SELECT ticker, volume, close
        FROM prices_daily
        WHERE date = '2024-10-15'
          AND ticker IN ('NVDA', 'AAPL', 'TSLA', 'AMD', 'SPY', 'META', 'MSFT', 'AMZN')
        ORDER BY volume DESC
    """).fetchdf()

    con.close()

    print()
    print("=" * 60)
    print("  RESULTADO")
    print("=" * 60)
    print(f"  Filas antes:     {old_count:,}")
    print(f"  Filas después:   {new_count:,}")
    print(f"  Tickers:         {new_tickers}")
    print(f"  NVDA vol antes:  {old_vol_str}")
    print(f"  NVDA vol después: {new_vol_str}")
    print()
    print("  Volúmenes de tickers clave (2024-10-15):")
    print(check.to_string())
    print("=" * 60)


if __name__ == "__main__":
    main()
