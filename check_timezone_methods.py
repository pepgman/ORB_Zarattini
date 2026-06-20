"""
Verificar: ¿cómo interpreta DuckDB 'AT TIME ZONE' sobre timestamps sin tz?
Y comparar con la conversión que SÍ funciona (UTC -> ET)
"""
import duckdb

DB_PATH = r"C:\OBR\data\market_data.duckdb"
con = duckdb.connect(DB_PATH, read_only=True)

# Test: una barra concreta de NVDA
print("=== Conversiones de timezone en DuckDB ===")
r = con.execute("""
    SELECT
        ts,
        -- Método 1: lo que usa generate_daily_from_1min
        ts AT TIME ZONE 'America/New_York' as metodo_1,
        CAST(ts AT TIME ZONE 'America/New_York' AS DATE) as fecha_metodo_1,
        
        -- Método 2: lo que usamos en check_relative_volume (funciona bien)
        ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' as metodo_2,
        CAST(ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' AS DATE) as fecha_metodo_2
        
    FROM prices_1min
    WHERE ticker = 'NVDA'
      AND CAST(ts AS DATE) = '2024-10-15'
    ORDER BY ts
    LIMIT 5
""").fetchdf()
print(r.to_string())

# Test con barras de diferentes horas para ver el efecto
print("\n=== Barras clave del día (apertura, mediodía, cierre) ===")
r2 = con.execute("""
    SELECT
        ts,
        ts AT TIME ZONE 'America/New_York' as metodo_1,
        ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' as metodo_2
    FROM prices_1min
    WHERE ticker = 'NVDA'
      AND CAST(ts AS DATE) = '2024-10-15'
      AND (
        CAST(ts AS TIME) IN (TIME '08:00', TIME '13:30', TIME '17:00', TIME '20:00')
        OR CAST(ts AS TIME) BETWEEN TIME '13:30' AND TIME '13:35'
      )
    ORDER BY ts
    LIMIT 10
""").fetchdf()
print(r2.to_string())

# Test: volumen con cada método
print("\n=== Volumen diario con cada método de agrupación ===")
r3 = con.execute("""
    SELECT
        'metodo_1 (AT TZ NY)' as metodo,
        CAST(ts AT TIME ZONE 'America/New_York' AS DATE) as fecha,
        SUM(volume) as volumen,
        COUNT(*) as barras
    FROM prices_1min
    WHERE ticker = 'NVDA'
      AND CAST(ts AS DATE) >= '2024-10-15'
      AND CAST(ts AS DATE) <= '2024-10-15'
      AND EXTRACT(HOUR FROM ts AT TIME ZONE 'America/New_York') * 60
          + EXTRACT(MINUTE FROM ts AT TIME ZONE 'America/New_York') >= 570
      AND EXTRACT(HOUR FROM ts AT TIME ZONE 'America/New_York') * 60
          + EXTRACT(MINUTE FROM ts AT TIME ZONE 'America/New_York') < 960
    GROUP BY CAST(ts AT TIME ZONE 'America/New_York' AS DATE)
    
    UNION ALL
    
    SELECT
        'metodo_2 (UTC->NY)' as metodo,
        CAST(ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' AS DATE) as fecha,
        SUM(volume) as volumen,
        COUNT(*) as barras
    FROM prices_1min
    WHERE ticker = 'NVDA'
      AND CAST(ts AS DATE) >= '2024-10-15'
      AND CAST(ts AS DATE) <= '2024-10-16'
      AND EXTRACT(HOUR FROM ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York') * 60
          + EXTRACT(MINUTE FROM ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York') >= 570
      AND EXTRACT(HOUR FROM ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York') * 60
          + EXTRACT(MINUTE FROM ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York') < 960
      AND CAST(ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' AS DATE) = '2024-10-15'
    GROUP BY CAST(ts AT TIME ZONE 'UTC' AT TIME ZONE 'America/New_York' AS DATE)
    
    ORDER BY metodo
""").fetchdf()
print(r3.to_string())

con.close()
