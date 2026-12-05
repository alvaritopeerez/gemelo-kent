# Calibración v1.1 (2026-12-05T20:14:46Z)

Periodo 2026-11-07 20:15:00+00:00 a 2026-12-05 19:30:00+00:00; 4 bloques, margen 8 h.
Entradas aguas arriba: BOW, SPR, MNT. Pluviómetros con datos: PLU_584772.rainfall, PLU_585512.rainfall.

| Variante | Horizonte | Bloque | Nivel máx. (m) | RMSE (cm) | RMSE persist. (cm) | Habilidad | RMSE subida (cm) | Habilidad subida | Error en el pico (cm) |
|---|---|---|---|---|---|---|---|---|---|
| completo | 1h | 1 | 1.27 | 0.1 | 0.1 | 0.09 | — | — | -0.1 |
| completo | 1h | 2 | 1.57 | 0.4 | 1.3 | 0.90 | 1.0 | 0.98 | -0.6 |
| completo | 1h | 3 | 1.79 | 0.9 | 2.3 | 0.82 | 4.2 | 0.87 | -0.2 |
| completo | 1h | 4 | 2.32 | 0.7 | 3.1 | 0.96 | 1.7 | 0.96 | -0.1 |
| completo | 1h | **todos** | — | 0.6 | 2.0 | 0.91 | 2.6 | 0.93 | σ=0.6 |
| completo | 2h | 1 | 1.27 | 0.2 | 0.1 | -1.94 | — | — | 0.3 |
| completo | 2h | 2 | 1.57 | 1.3 | 2.3 | 0.68 | 1.9 | 0.97 | -1.8 |
| completo | 2h | 3 | 1.79 | 1.4 | 4.1 | 0.88 | 4.5 | 0.94 | -3.4 |
| completo | 2h | 4 | 2.32 | 1.4 | 6.0 | 0.94 | 2.7 | 0.97 | -1.7 |
| completo | 2h | **todos** | — | 1.2 | 3.9 | 0.90 | 3.1 | 0.96 | σ=1.2 |
| reducido | 1h | 1 | 1.27 | 0.3 | 0.1 | -4.27 | — | — | -0.1 |
| reducido | 1h | 2 | 1.57 | 0.9 | 1.2 | 0.48 | 2.4 | 0.88 | 1.5 |
| reducido | 1h | 3 | 1.79 | 1.4 | 2.3 | 0.62 | 6.2 | 0.70 | 4.5 |
| reducido | 1h | 4 | 2.32 | 1.3 | 3.1 | 0.82 | 3.5 | 0.84 | -0.8 |
| reducido | 1h | **todos** | — | 1.1 | 2.0 | 0.72 | 4.3 | 0.79 | σ=1.1 |
| reducido | 2h | 1 | 1.27 | 0.6 | 0.1 | -13.47 | — | — | -0.1 |
| reducido | 2h | 2 | 1.57 | 2.3 | 2.2 | -0.11 | 3.5 | 0.89 | 2.8 |
| reducido | 2h | 3 | 1.79 | 2.5 | 4.1 | 0.63 | 10.0 | 0.70 | 3.7 |
| reducido | 2h | 4 | 2.32 | 3.6 | 6.0 | 0.64 | 10.2 | 0.64 | -5.6 |
| reducido | 2h | **todos** | — | 2.5 | 3.8 | 0.57 | 9.5 | 0.67 | σ=2.5 |

Rango validado: [1.236, 2.323]. Pico del periodo: {'nivel_m': 2.323, 'instante': '2026-11-30 21:30:00+00:00'}.

MOD-001 (lineal): dh/dt [m/15min] = +0.00300·1 -0.00930·h +0.02478·P (retardo 9 pasos)
- lineal: MAE medio 8.5 cm; NSE global fuera de bloque 0.687; B1 MAE 6.4 cm NSE -8.81; B2 MAE 11.0 cm NSE -0.33; B3 MAE 2.3 cm NSE 0.81; B4 MAE 14.5 cm NSE 0.41
- completa: MAE medio 21.3 cm; NSE global fuera de bloque -0.540; B1 MAE 17.0 cm NSE -96.07; B2 MAE 36.0 cm NSE -8.61; B3 MAE 13.5 cm NSE -1.61; B4 MAE 18.9 cm NSE -0.08
