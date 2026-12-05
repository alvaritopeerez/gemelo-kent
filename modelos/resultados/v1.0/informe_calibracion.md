# Calibración 2026-12-05T20:12:42Z

Periodo 2026-11-07 20:15:00+00:00 a 2026-12-05 19:30:00+00:00; corte 2026-11-27 10:15:00+00:00.
Entradas aguas arriba: BOW, SPR, MNT.

| Variante | Horizonte | Conjunto | MAE (cm) | RMSE (cm) | NSE | Habilidad vs persistencia | n |
|---|---|---|---|---|---|---|---|
| completo | 1h | calibracion | 0.1 | 0.2 | 0.998 | 0.94 | 726 |
| completo | 1h | validacion | 2.1 | 3.2 | 0.983 | 0.36 | 85 |
| completo | 1h | validacion_en_subida | 1.4 | 2.0 | 0.949 | 0.99 | 3 |
| completo | 2h | calibracion | 0.1 | 0.2 | 0.998 | 0.96 | 703 |
| completo | 2h | validacion | 3.4 | 5.8 | 0.945 | 0.59 | 82 |
| completo | 2h | validacion_en_subida | 9.9 | 11.7 | -55.849 | 0.88 | 3 |
| reducido | 1h | calibracion | 0.2 | 0.5 | 0.992 | 0.71 | 1463 |
| reducido | 1h | validacion | 0.7 | 1.8 | 0.994 | 0.68 | 352 |
| reducido | 1h | validacion_en_subida | 6.3 | 8.5 | -0.148 | 0.66 | 13 |
| reducido | 2h | calibracion | 0.5 | 1.0 | 0.969 | 0.65 | 1435 |
| reducido | 2h | validacion | 1.6 | 3.7 | 0.973 | 0.58 | 350 |
| reducido | 2h | validacion_en_subida | 9.7 | 13.5 | -110.036 | 0.62 | 13 |

Rango validado de MOD-002 (nivel en Victoria Bridge): [1.236, 1.5739999999999998]
Pico en validación: {'max_medido_validacion_m': 2.323, 'fecha': '2026-11-30 21:30:00+00:00'}

MOD-001: dh/dt [m/15min] = -0.01022·1 +0.05614·h -0.07701·h^2 +0.00584·P +0.02631·h*P (retardo 9 pasos)
Validación en simulación libre: MAE 20.7 cm, NSE -0.249
