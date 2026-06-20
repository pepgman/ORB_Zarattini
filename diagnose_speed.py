"""
Diagnóstico: ¿dónde se cuelga exactamente?
"""
import duckdb
import time

DB_PATH = r"C:\OBR\data\market_data.duckdb"
con = duckdb.connect(DB_PATH, read_only=True)

# Test 1: query simple con columnas precalculadas
print("Test 1: Query simple NVDA 6 meses...", flush=True)
t0 = time.time()
r = con.execute("""
    SELECT ts, date_et, time_min_et, open, high, low, close
    FROM prices_1min
    WHERE ticker = 'NVDA'
      AND date_et >= '2024-07-01'
      AND date_et <= '2024-12-31'
      AND time_min_et >= 570
      AND time_min_et <= 960
    ORDER BY ts
""").fetchdf()
print(f"  {len(r)} filas en {time.time()-t0:.1f}s", flush=True)

# Test 2: ¿hay índice en date_et?
print("\nTest 2: Query sin ORDER BY...", flush=True)
t0 = time.time()
r2 = con.execute("""
    SELECT ts, date_et, time_min_et, open, high, low, close
    FROM prices_1min
    WHERE ticker = 'NVDA'
      AND date_et >= '2024-07-01'
      AND date_et <= '2024-12-31'
      AND time_min_et >= 570
      AND time_min_et <= 960
""").fetchdf()
print(f"  {len(r2)} filas en {time.time()-t0:.1f}s", flush=True)

# Test 3: Query solo con ticker (sin filtros de fecha ET)
print("\nTest 3: Query solo ticker + rango ts...", flush=True)
t0 = time.time()
r3 = con.execute("""
    SELECT COUNT(*)
    FROM prices_1min
    WHERE ticker = 'NVDA'
      AND ts >= '2024-07-01'
      AND ts <= '2025-01-01'
""").fetchone()
print(f"  {r3[0]} filas en {time.time()-t0:.1f}s", flush=True)

# Test 4: ¿date_et tiene índice?
print("\nTest 4: EXPLAIN de query con date_et...", flush=True)
t0 = time.time()
r4 = con.execute("""
    EXPLAIN SELECT COUNT(*)
    FROM prices_1min
    WHERE ticker = 'NVDA'
      AND date_et >= '2024-07-01'
      AND date_et <= '2024-12-31'
""").fetchdf()
print(r4.to_string(), flush=True)
print(f"  en {time.time()-t0:.1f}s", flush=True)

con.close()
print("\n[OK] Diagnóstico completo")
