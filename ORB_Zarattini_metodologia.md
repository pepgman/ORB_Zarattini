# ORB_Zarattini — Metodología

## Fuente

**Paper**: "A Profitable Day Trading Strategy For The U.S. Equity Market"
**Autores**: Carlo Zarattini (Concretum Research), Andrea Barbon (University of St. Gallen), Andrew Aziz (Peak Capital Trading)
**Fecha**: Febrero 2024 (revisado Abril 2025)
**SSRN**: https://ssrn.com/abstract=4729284
**Periodo del estudio**: Enero 2016 — Diciembre 2023
**Universo**: ~7,000 acciones US (NYSE + Nasdaq), libre de survivorship bias
**Datos**: CRSP (diarios) + IQFeed (intradía), sin ajustar por splits/dividendos
**Software original**: MATLAB R2023a

---

## Resultados del paper

| Estrategia | Retorno Total | Retorno Anual | Sharpe | Max DD | Alpha | Beta |
|---|---|---|---|---|---|---|
| ORB Base (todos los tickers) | 29% | 3.2% | 0.48 | -13% | 3.3% | 0.01 |
| ORB + Stocks in Play (top 20) | >1,600% | ~36% | 2.81 | — | 36% | ~0 |
| S&P 500 Buy & Hold | 198% | 14.2% | 0.78 | -34% | 0% | 1.00 |

**Conclusión principal**: Sin filtro de Stocks in Play, el ORB apenas supera el breakeven. Con el filtro, se convierte en una estrategia excepcional. La selección de ticker es lo que genera el alpha.

---

## Estrategia: Definición Completa

### Paso 0 — Universo base

Antes del inicio de cada día, aplicar filtros estáticos sobre todos los tickers disponibles:

1. **Precio de apertura > $5** (excluir penny stocks)
2. **Volumen medio 14 días > 1,000,000 acciones/día** (liquidez mínima)
3. **ATR 14 días > $0.50** (volatilidad mínima para que el breakout sea operable)

Estos filtros se calculan con datos del cierre del día anterior (D-1). No hay look-ahead.

### Paso 1 — Opening Range (09:30 - 09:35 ET)

Para cada ticker que pasa los filtros base:

- Registrar la **primera vela de 5 minutos** del día (09:30:00 - 09:34:59 ET)
- Extraer: `open`, `high`, `low`, `close`, `volume` de esa vela
- Determinar dirección:
  - `close > open` → vela alcista → candidato LONG
  - `close < open` → vela bajista → candidato SHORT
  - `close == open` → doji → **no operar** este ticker hoy

### Paso 2 — Relative Volume (se calcula a las 09:35 ET)

Para cada ticker candidato, calcular:

```
Relative_Volume(t, j) = OR_Volume(t, j) / Media(OR_Volume(t-1..t-14, j))
```

Donde:
- `OR_Volume(t, j)` = volumen del ticker j en los primeros 5 minutos del día t
- `Media(OR_Volume(t-1..t-14, j))` = media del volumen de los primeros 5 minutos de los 14 días de trading anteriores

**Filtro**: solo considerar tickers con Relative Volume >= 100% (al menos el doble de lo normal).

**Selección**: de los que pasan el filtro, tomar los **top 20** por Relative Volume.

### Paso 3 — Entrada

Para cada ticker seleccionado:

- **LONG**: colocar stop buy order al `high` de la vela de 5 minutos
- **SHORT**: colocar stop sell order al `low` de la vela de 5 minutos

La orden se activa cuando el precio alcanza el nivel del breakout. Si no se activa durante el día, se cancela al cierre.

**Nota sobre la entrada**: es una stop order (no limit), es decir, se ejecuta al precio de mercado una vez el nivel es alcanzado. En el backtest se simula como ejecución al precio del breakout + slippage.

### Paso 4 — Stop Loss

Si la orden de entrada se ejecuta:

- **Stop Loss = 10% del ATR de 14 días** desde el precio de entrada
- LONG: `stop = entry_price - (ATR_14d × 0.10)`
- SHORT: `stop = entry_price + (ATR_14d × 0.10)`

**Nota**: el paper NO usa trailing stop. Es un stop fijo.

### Paso 5 — Salida

La primera condición que se cumpla:

1. **Stop Loss**: precio alcanza el stop → salida inmediata
2. **End of Day**: cierre forzado a las **16:00 ET** si el stop no ha saltado

**No hay take profit fijo.** El paper demostró que eliminar el profit target y dejar correr los ganadores hasta EOD mejora la rentabilidad.

### Paso 6 — Position Sizing

**IMPORTANTE: Operamos SIN MARGEN. Solo capital disponible en cash.**

- Riesgo por trade: si salta el stop, la pérdida = **1% del capital total**
- `shares = (capital_total × 0.01) / stop_distance`
- `stop_distance = ATR_14d × 0.10`
- **Sin apalancamiento**: el valor total de todas las posiciones abiertas no puede superar el capital disponible
- Si el position sizing requiere más capital del disponible, reducir shares o no abrir el trade

**Adaptación vs paper**: el paper usa 4x leverage con 20 posiciones. Sin margen,
reducimos a un número menor de posiciones (3-5) con sizing mayor por posición.
La diversificación se reduce pero el riesgo de margen desaparece.

### Paso 7 — Costes

- Comisión: **$0.0035 por acción** (IBKR Pro tiered, entrada + salida)
- Slippage: no modelado explícitamente en el paper (pero la stop order implica ejecución al precio del breakout)

---

## Hallazgos clave del paper

### Relative Volume es el predictor principal

| Relative Volume | PnL medio por trade (en R) |
|---|---|
| < 100% | -0.02 R |
| > 100% | +0.08 R |
| > 3,000% (30x) | +0.38 R |

La correlación entre Relative Volume y PnL es fuerte y positiva. Operar tickers con volumen normal destruye valor. Solo los tickers con volumen anormal generan alpha.

### ORB de 5 minutos es el mejor timeframe

El paper compara 5, 15, 30 y 60 minutos. El ORB de 5 minutos produce los mejores resultados. Timeframes más largos diluyen la señal.

### La dirección de la primera vela importa

Solo operar en la dirección de la primera vela (alcista → long, bajista → short) es un filtro que mejora significativamente la calidad de los trades. El paper demuestra que operar contra la dirección de la vela es consistentemente perdedor.

### Sin profit target es mejor que con profit target

Estudios anteriores (Wu et al. 2020) ya habían demostrado que introducir un profit target es "detrimental" para la rentabilidad del ORB. Dejar correr los ganadores hasta EOD captura los movimientos completos del día.

---

## Diferencias con nuestro backtest actual

| Aspecto | Nuestro backtest (v4) | Paper Zarattini |
|---|---|---|
| Rango ORB | 30 minutos (09:30-10:00) | **5 minutos (09:30-09:35)** |
| Selección ticker | Score histórico (dollar_vol × ATR) | **Relative Volume de los 5 min del día** |
| Nº tickers/día | 1 | **Top 20** |
| Dirección | Long si close > ORB high, short si close < ORB low | **Solo en dirección de la 1ª vela de 5 min** |
| Stop Loss | 1.5% del precio de entrada | **10% del ATR 14 días** |
| Profit Target | 1.5x del SL | **No hay — cierre al EOD** |
| Capital | $10,000 | $25,000 |
| Comisiones | $0.005/acción | $0.0035/acción |

---

## Plan de implementación

### Fase 1 — Verificar datos
- Confirmar que podemos calcular el volumen de los primeros 5 minutos (09:30-09:35 ET) con los timestamps UTC de la BD
- Confirmar que tenemos 14 días de lookback para el Relative Volume
- Confirmar que podemos calcular ATR 14 días desde prices_daily

### Fase 2 — Implementar backtest base (sin Stocks in Play)
- ORB de 5 minutos sobre todos los tickers del universo
- Sin filtro de Relative Volume
- Verificar que los resultados sean similares al paper (Sharpe ~0.48, retorno modesto)

### Fase 3 — Añadir filtro de Stocks in Play
- Calcular Relative Volume
- Filtrar top 20
- Verificar que los resultados mejoran drásticamente

### Fase 4 — Validar en múltiples periodos
- Probar en periodos alcistas y bajistas
- Verificar estabilidad de parámetros

### Fase 5 — Preparar para live
- Adaptar para IBKR + Massive (warm-up)
- Paper trading antes de dinero real

---

## Notas y precauciones

1. **El paper usa 7,000 tickers**. Nosotros tenemos ~500 (S&P 500). Esto limita la diversificación y el número de Stocks in Play disponibles cada día. Es posible que necesitemos expandir el universo.

2. **Los datos del paper no están ajustados por splits/dividendos**. Necesitamos verificar si nuestros datos de Massive están ajustados o no, y actuar en consecuencia.

3. **El paper no modela slippage explícitamente**. En live, las stop orders pueden tener slippage significativo en momentos de alta volatilidad (que es exactamente cuando los Stocks in Play se mueven).

4. **Operamos sin margen**. El paper usa 4x leverage con 20 posiciones simultáneas y $25,000. Nosotros operamos solo con cash disponible. Con $10,000 y sin margen, el número de posiciones simultáneas debe ser menor (3-5) para que cada posición tenga tamaño suficiente. Esto es una diferencia importante respecto al paper y hay que tenerla en cuenta al comparar resultados.

5. **Survivorship bias**: el paper incluye tickers delisted. Nuestra BD del S&P 500 actual puede no incluirlos. Esto podría inflar ligeramente nuestros resultados.

6. **El Relative Volume se calcula a las 09:35 ET**. En live, necesitamos los datos de los primeros 5 minutos en tiempo real antes de tomar decisiones. Con IBKR streaming esto es factible.

---

## Changelog

Registro de cambios respecto a la metodología original del paper y decisiones tomadas durante la implementación.

| Fecha | Cambio | Motivo | Impacto |
|---|---|---|---|
| 2026-03-29 | Sin margen: eliminado apalancamiento 4x | Decisión del operador | Menos posiciones simultáneas (3-5 vs 20), sizing mayor por posición |
| | | | |
