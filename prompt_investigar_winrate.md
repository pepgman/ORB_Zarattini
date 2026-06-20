# Prompt: Investigar Win Rate bajo en backtest ORB Zarattini

## Contexto

Estamos implementando la estrategia Opening Range Breakout (ORB) del paper "A Profitable Day Trading Strategy For The U.S. Equity Market" de Zarattini, Barbon y Aziz (2024). SSRN: https://ssrn.com/abstract=4729284

Este es el backtest **base** (sin el filtro de Stocks in Play). Según el paper, la base debería dar:
- Win Rate ~41.4%
- Sharpe ~0.48
- Retorno modesto (~3.2% anual)

Nuestros resultados son mucho peores:
- Win Rate 14.3%
- Sharpe -2.09
- Retorno -99.7%
- 84.7% de trades cerrados por stop loss

## Datos del proyecto

- **Base de datos**: DuckDB en `C:\OBR\data\market_data.duckdb`
- **Tabla principal**: `prices_1min` — 236M filas, ~500 tickers del S&P 500, desde abril 2021
- **Timestamps**: almacenados en UTC sin timezone. Columnas precalculadas `date_et` (DATE) y `time_min_et` (INTEGER, minutos desde medianoche en hora ET) ya añadidas y verificadas correctas
- **Tabla diaria**: `prices_daily` — regenerada correctamente con conversión UTC→ET. Volúmenes verificados contra datos reales de mercado (NVDA ~337M, no 1.8M como estaba antes)
- **Datos de Massive/Polygon.io**: plan Starter ($29/mes). Los datos de 1min son correctos. Los volúmenes son correctos

## Reglas exactas implementadas (del paper)

### Filtros base (datos de D-1, sin look-ahead):
1. Precio cierre > $5
2. Volumen medio 14 días > 1,000,000 acciones/día
3. ATR 14 días > $0.50

### ORB:
- Rango de apertura: primeros 5 minutos (09:30-09:35 ET, `time_min_et` 570-574)
- Si vela 5min es alcista (close > open) → solo LONG
- Si vela 5min es bajista (close < open) → solo SHORT
- Si doji (close == open) → no operar

### Entrada:
- Stop order al high del rango de 5 min (LONG) o al low (SHORT)
- Se verifica con `high >= breakout_level` (LONG) o `low <= breakout_level` (SHORT) en cada barra post-ORB
- Entry price = breakout_level ± 0.05% slippage

### Stop Loss:
- 10% del ATR de 14 días desde el precio de entrada
- LONG: stop = entry - (ATR_14d × 0.10)
- SHORT: stop = entry + (ATR_14d × 0.10)

### Salida:
- Stop loss fijo (no trailing)
- Si no salta stop → cierre al EOD (16:00 ET, `time_min_et` 960)
- **No hay take profit**

### Position Sizing:
- Riesgo 1% del capital si salta stop: shares = (capital × 0.01) / sl_distance
- **Sin margen** (el paper usa 4x, nosotros no)
- Hard cap: posición no puede superar 95% del capital

### Costes:
- Comisión: $0.005/acción × 2 (entrada + salida)
- Slippage: 0.05% al entry

## Resultados del backtest (H2 2024)

```
P&L:              -$9,974.29 (-99.7%)
Trades:           14,267
Win Rate:         14.3%
Profit Factor:    0.85
Sharpe:           -2.093
Max Drawdown:     -99.8%
Duración media:   76.2 min
Trades/día:       111.5 media, 320 máximo
Tickers únicos:   385
Long/Short:       7,203 / 7,064
Salidas:          stop 84.7%, eod 15.3%
```

## El problema específico a investigar

**¿Por qué el Win Rate es 14.3% cuando el paper reporta 41.4% con las mismas reglas?**

Posibles hipótesis (NO verificadas, necesitan investigación):

1. **El SL de 10% ATR es demasiado ajustado para nuestros datos.** El ATR se calcula sobre `prices_daily` con datos correctos, pero quizás la forma de calcular el ATR difiere del paper. El paper usa ATR de Wilder (EMA), ¿nosotros usamos SMA? Verificar.

2. **Diferencia en la definición de "breakout triggered".** El paper dice "stop order al high/low". En el backtest verificamos si `bar.high >= breakout_level` para LONG. ¿Pero la entrada debería ser al precio del breakout level exacto, o al precio de la barra? Si entramos al precio de la barra (más lejos del ORB range), el stop está más cerca relativamente.

3. **Las barras post-ORB incluyen pre-market o post-market.** Verificar que `time_min_et >= 575 AND time_min_et <= 960` solo incluye horario regular. ¿Hay barras con `time_min_et` entre 575 y 960 que no sean de horario regular?

4. **El paper usa ~7,000 tickers (todo el mercado US). Nosotros usamos ~500 (S&P 500).** Las acciones del S&P 500 son large-caps con menos volatilidad intradía. El ORB puede funcionar mejor en small/mid caps con más movimiento. Pero esto no debería cambiar el Win Rate de 41% a 14%.

5. **Position sizing sin margen.** Con $10,000 y 111 trades/día, el capital se agota rápidamente. ¿El backtest está intentando abrir más trades de los que el capital permite? ¿Está abriendo trades con 1 share porque no hay capital? Verificar el sizing de los trades.

6. **Múltiples trades simultáneos.** El paper opera todos los tickers elegibles cada día (long-short portfolio). ¿Nuestro backtest abre TODOS los trades o solo uno a la vez? Si abre todos, ¿hay capital para cubrir 111 posiciones simultáneas sin margen?

7. **El orden de ejecución de trades en el día.** Si hay 100+ setups por día y el capital se va agotando con cada trade, los últimos trades del día tendrán sizing mínimo. ¿Esto afecta el Win Rate o solo el P&L?

## Archivos relevantes

- `C:\ORB_Zarattini\backtest_base.py` — el backtest (adjunto en este chat)
- `C:\OBR\data\market_data.duckdb` — la BD
- `C:\ORB_Zarattini\ORB_Zarattini_metodologia.md` — documentación de la metodología
- `C:\ORB_Zarattini\BUG_prices_daily.md` — documentación del bug de timezone (ya resuelto)
- `C:\ORB_Zarattini\backtest_base_results.json` — resultados del último backtest

## Lo que necesito

1. **Diagnóstico**: ¿cuál de las hipótesis anteriores (u otra) explica el Win Rate de 14%?
2. **Verificación con datos**: no asumir nada, ejecutar queries contra la BD para confirmar
3. **Propuesta de fix** si se identifica el problema
4. **NO implementar nada sin preguntar primero**

## Principios de trabajo

- No inventar ni suponer. Verificar siempre con datos
- Preguntar antes de hacer cambios
- Verificar que el código funciona antes de enviarlo (no enviar código con errores)
- Los scripts se ejecutan desde `C:\ORB_Zarattini\`
- La BD está en `C:\OBR\data\market_data.duckdb`
- DuckDB necesita `os.chdir()` al directorio de la BD para temporales
