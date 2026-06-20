"""
Añadir columnas date_et y time_min_et a prices_1min
====================================================
Precalcula la conversión UTC -> ET una sola vez.
Procesa por ticker para evitar problemas de memoria/disco.

USO:
    cd C:\ORB_Zarattini
    python add_et_columns.py
"""

import duckdb
import time
import os
import shutil

DB_PATH = r"C:\OBR\data\market_data.duckdb"

# Cambiar al directorio de la BD para temporales de DuckDB
os.chdir(os.path.dirname(DB_PATH))

# Verificar espacio en disco
disk = shutil.disk_usage(os.path.dirname(DB_PATH))
free_gb = disk.free / (1024**3)
print(f"Espacio libre en disco: {free_gb:.1f} GB")
if free_gb < 5:
    print(f"[AVISO] Solo {free_gb:.1f} GB libres. Puede fallar si no hay suficiente espacio.")

con = duckdb.connect(DB_PATH)

# Verificar columnas
cols = [r[0] for r in con.execute(
    "SELECT column_name FROM information_schema.columns WHERE table_name = 'prices_1min'"
).fetchall()]
print(f"Columnas actuales: {cols}")

# Verificar si ya estan rellenadas
if 'date_et' in cols and 'time_min_et' in cols:
    nulls = con.execute("SELECT COUNT(*) FROM prices_1min WHERE date_et IS NULL").fetchone()[0]
    if nulls == 0:
        print("Las columnas ya existen y estan rellenadas. Nada que hacer.")
        con.close()
        exit()
    print(f"Columnas existen pero {nulls:,} filas sin rellenar.", flush=True)
else:
    if 'date_et' not in cols:
        con.execute("ALTER TABLE prices_1min ADD COLUMN date_et DATE")
        print("Columna date_et creada", flush=True)
    if 'time_min_et' not in cols:
        con.execute("ALTER TABLE prices_1min ADD COLUMN time_min_et INTEGER")
        print("Columna time_min_et creada", flush=True)

# Obtener lista de tickers
tickers = [r[0] for r in con.execute(
    "SELECT DISTINCT ticker FROM prices_1min ORDER BY ticker"
).fetchall()]
total = len(tickers)
print(f"\nRellenando {total} tickers...", flush=True)

t0 = time.time()

for i, ticker in enumerate(tickers):
    if (i + 1) % 25 == 0 or i == 0:
        pct = int((i + 1) / total * 100)
        elapsed = time.time() - t0
        print(f"  [{i+1}/{total}] ({pct}%) {ticker} - {elapsed:.0f}s", flush=True)

    con.execute(f"""
        UPDATE prices_1min SET
            date_et = CAST(ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' AS DATE),
            time_min_et = EXTRACT(HOUR FROM ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York') * 60
                        + EXTRACT(MINUTE FROM ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York')
        WHERE ticker = '{ticker}' AND date_et IS NULL
    """)

elapsed = time.time() - t0
print(f"\nUpdate completado en {elapsed:.0f}s", flush=True)

# Verificar
print("\nVerificando...", flush=True)
r = con.execute("""
    SELECT ts, date_et, time_min_et
    FROM prices_1min
    WHERE ticker = 'NVDA' AND date_et = '2024-10-15'
      AND time_min_et >= 570 AND time_min_et < 575
    ORDER BY ts
    LIMIT 5
""").fetchdf()
print(r.to_string())

nulls = con.execute("SELECT COUNT(*) FROM prices_1min WHERE date_et IS NULL").fetchone()[0]
total_rows = con.execute("SELECT COUNT(*) FROM prices_1min").fetchone()[0]
print(f"\nFilas rellenadas: {total_rows - nulls:,} / {total_rows:,}")
if nulls > 0:
    print(f"[AVISO] Quedan {nulls:,} filas sin rellenar")

con.close()
print("\n[OK] Listo.")
