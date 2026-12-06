"""Cálculo de los modelos del gemelo. Sin red, sin MQTT: solo numpy y pandas.

MOD-001  Respuesta de la subcuenca del Mint a la lluvia. Modelo dinámico
         identificado con SINDy (regresión dispersa, sesión S05): la
         derivada del nivel se explica con pocos términos de una biblioteca
         de candidatos. Nivel 3 (equipo), comportamiento.
MOD-002  Previsión del nivel en Victoria Bridge a 1 y 2 horas. Modelo ARX
         de tránsito: lo que pasa hoy aguas arriba y la lluvia reciente
         explican el cambio de nivel en Kendal. Nivel 2 (sistema).
MOD-003  Decisión: estado hidrológico, probabilidad de superar el umbral de
         aviso y recomendación al técnico de guardia. Nivel 1 (activo).
MOD-004  Diagnóstico por reglas ligadas a modos de fallo (ver diagnostico.py).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

PASO = pd.Timedelta(minutes=15)
COLUMNAS_NIVEL = {"VB": "KENT_VB.level", "BOW": "KENT_BOW.level", "SPR": "SPRINT_SM.level", "MNT": "MINT_MB.level"}
PLUVIOMETROS = ["PLU_584772.rainfall", "PLU_585512.rainfall", "PLU_585022.rainfall"]
AGUAS_ARRIBA = ["BOW", "SPR", "MNT"]

UMBRAL_AVISO = 2.0     # m, límite superior del rango típico publicado por la EA
UMBRAL_ALERTA = 2.66   # m, máximo reciente antes de 2015 (crecida del 04/11/2010)


# ======================================================================
# Preparación de datos
# ======================================================================

def rejilla(df_largo: pd.DataFrame) -> pd.DataFrame:
    """De formato largo (time, tag, v) a una rejilla de 15 min con una
    columna por señal: VB, BOW, SPR, MNT y P (lluvia media de la cuenca).

    Los huecos de nivel de hasta una hora se interpolan; los más largos se
    dejan vacíos y esas filas no se usan para calibrar. La lluvia media se
    calcula con los pluviómetros que tengan dato en cada instante."""
    if df_largo.empty:
        return pd.DataFrame(columns=list(COLUMNAS_NIVEL) + ["P"])
    ancho = df_largo.pivot_table(index="time", columns="tag", values="v", aggfunc="last")
    ancho.index = pd.to_datetime(ancho.index, utc=True)
    ancho = ancho.resample("15min").mean()
    salida = pd.DataFrame(index=ancho.index)
    for corto, tag in COLUMNAS_NIVEL.items():
        salida[corto] = ancho[tag].interpolate(limit=4, limit_area="inside") if tag in ancho else np.nan
    plu = [c for c in PLUVIOMETROS if c in ancho]
    salida["P"] = ancho[plu].mean(axis=1, skipna=True) if plu else np.nan
    return salida


def lluvia_acumulada(p: pd.Series, pasos: int) -> pd.Series:
    return p.rolling(pasos, min_periods=max(1, pasos // 2)).sum()


# ======================================================================
# MOD-002: ARX de tránsito
# ======================================================================

def matriz_arx(df: pd.DataFrame, aguas_arriba: list[str]) -> pd.DataFrame:
    """Regresores evaluados en el instante t (solo pasado y presente). Se
    calculan todos los candidatos; cada versión del modelo guarda en
    `variables` cuáles usa."""
    X = pd.DataFrame(index=df.index)
    X["VB"] = df["VB"]
    X["dVB_15"] = df["VB"].diff(1)
    X["dVB_60"] = df["VB"].diff(4)
    for u in aguas_arriba:
        X[u] = df[u]
        X[f"d{u}_15"] = df[u].diff(1)
        X[f"d{u}_60"] = df[u].diff(4)
        X[f"d{u}_120"] = df[u].diff(8)
    X["P_1h"] = lluvia_acumulada(df["P"], 4)
    X["P_3h"] = lluvia_acumulada(df["P"], 12)
    X["P_6h"] = lluvia_acumulada(df["P"], 24)
    return X


@dataclass
class ARX:
    horizonte_pasos: int
    variables: list[str]
    media: list[float]
    escala: list[float]
    coef: list[float]
    intercepto: float
    sigma: float
    aguas_arriba: list[str]
    sigma_por_tramos: list | None = None   # v2.0: σ en subida por tramos de nivel de Victoria Bridge

    def sigma_en(self, nivel: float | None) -> float:
        """σ de la previsión para el nivel actual. El error crece con el nivel,
        así que la v2.0 la guarda por tramos; la v1.1 tiene una sola."""
        if not self.sigma_por_tramos or nivel is None:
            return self.sigma
        for t in self.sigma_por_tramos:
            if t["desde_m"] <= nivel < t["hasta_m"]:
                return t["sigma_m"]
        return self.sigma_por_tramos[-1]["sigma_m"]

    def predecir_delta(self, X: pd.DataFrame) -> np.ndarray:
        Z = (X[self.variables].to_numpy(float) - np.array(self.media)) / np.array(self.escala)
        return Z @ np.array(self.coef) + self.intercepto

    def predecir(self, X: pd.DataFrame) -> np.ndarray:
        return X["VB"].to_numpy(float) + self.predecir_delta(X)

    def a_dict(self) -> dict:
        return self.__dict__.copy()

    @classmethod
    def de_dict(cls, d: dict) -> "ARX":
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


def ajustar_arx(df: pd.DataFrame, horizonte_pasos: int, aguas_arriba: list[str], alfa: float = 10.0,
                absolutos: bool = False) -> ARX:
    """Ajuste por mínimos cuadrados con regularización ridge para que las
    variables muy correlacionadas no den coeficientes inestables.

    El objetivo es el cambio de nivel, no el nivel: así el modelo parte de
    la persistencia y solo aprende lo que la persistencia no ve. Por defecto
    (versión 1.1) las estaciones aguas arriba entran solo por sus cambios en
    15, 60 y 120 min y no por su nivel absoluto: un coeficiente sobre el
    nivel absoluto extrapola mal cuando la crecida supera lo visto en
    calibración (la relación entre niveles de dos estaciones no es lineal)."""
    X = matriz_arx(df, aguas_arriba)
    if not absolutos:
        X = X[[c for c in X.columns if c not in aguas_arriba]]
    y = df["VB"].shift(-horizonte_pasos) - df["VB"]
    ok = X.notna().all(axis=1) & y.notna()
    if ok.sum() < 200:
        raise ValueError(f"datos insuficientes para el ARX ({int(ok.sum())} filas válidas)")
    Xo, yo = X[ok], y[ok].to_numpy(float)
    media = Xo.mean().to_numpy(float)
    escala = Xo.std().replace(0, 1).to_numpy(float)
    Z = (Xo.to_numpy(float) - media) / escala
    A = Z.T @ Z + alfa * np.eye(Z.shape[1])
    coef = np.linalg.solve(A, Z.T @ (yo - yo.mean()))
    intercepto = float(yo.mean())
    resid = yo - (Z @ coef + intercepto)
    return ARX(horizonte_pasos, list(X.columns), media.tolist(), escala.tolist(), coef.tolist(),
               intercepto, float(np.std(resid)), aguas_arriba)


def metricas(obs: np.ndarray, pred: np.ndarray, base: np.ndarray | None = None) -> dict:
    obs, pred = np.asarray(obs, float), np.asarray(pred, float)
    ok = ~(np.isnan(obs) | np.isnan(pred))
    if base is not None:
        base = np.asarray(base, float)
        ok &= ~np.isnan(base)
    o, p = obs[ok], pred[ok]
    if len(o) == 0:
        return {"n": 0}
    err = p - o
    m = {
        "n": int(len(o)),
        "mae_m": float(np.mean(np.abs(err))),
        "rmse_m": float(np.sqrt(np.mean(err ** 2))),
        "sesgo_m": float(np.mean(err)),
        "error_max_m": float(np.max(np.abs(err))),
        "nse": float(1 - np.sum(err ** 2) / np.sum((o - o.mean()) ** 2)) if np.var(o) > 0 else float("nan"),
        "pct_dentro_5cm": float(np.mean(np.abs(err) <= 0.05) * 100),
    }
    if base is not None:
        eb = base[ok] - o
        mse_b = np.mean(eb ** 2)
        m["rmse_persistencia_m"] = float(np.sqrt(mse_b))
        m["habilidad_vs_persistencia"] = float(1 - np.mean(err ** 2) / mse_b) if mse_b > 0 else float("nan")
    return m


def evaluar_arx(modelo: ARX, df: pd.DataFrame, solo_subidas: bool = False) -> dict:
    X = matriz_arx(df, modelo.aguas_arriba)
    h = modelo.horizonte_pasos
    obs = df["VB"].shift(-h).to_numpy(float)
    pred = modelo.predecir(X)
    pers = df["VB"].to_numpy(float)
    if solo_subidas:
        # Crecida: el nivel sube al menos 3 cm en la hora previa.
        mascara = (df["VB"].diff(4) >= 0.03).to_numpy()
        obs = np.where(mascara, obs, np.nan)
    return metricas(obs, pred, pers)


# ======================================================================
# MOD-001: SINDy sobre la subcuenca del Mint
# ======================================================================

BIBLIOTECAS = {
    "lineal": ["1", "h", "P"],                  # depósito lineal: dh = a - b·h + c·P
    "completa": ["1", "h", "h^2", "P", "h*P"],  # con términos no lineales
}
NOMBRES_BIBLIOTECA = BIBLIOTECAS["completa"]


def biblioteca(h: np.ndarray, p: np.ndarray, nombre: str = "completa") -> np.ndarray:
    if nombre == "lineal":
        return np.column_stack([np.ones_like(h), h, p])
    return np.column_stack([np.ones_like(h), h, h ** 2, p, h * p])


def stlsq(Theta: np.ndarray, dh: np.ndarray, umbral: float, iteraciones: int = 10) -> np.ndarray:
    """Sequentially Thresholded Least Squares (Brunton et al., 2016), el
    algoritmo de SINDy que se vio en la sesión S05. Las columnas se
    normalizan para que el umbral sea comparable entre términos."""
    norma = np.linalg.norm(Theta, axis=0)
    norma[norma == 0] = 1
    T = Theta / norma
    xi = np.linalg.lstsq(T, dh, rcond=None)[0]
    for _ in range(iteraciones):
        pequenos = np.abs(xi) < umbral
        xi[pequenos] = 0
        grandes = ~pequenos
        if not grandes.any():
            break
        xi[grandes] = np.linalg.lstsq(T[:, grandes], dh, rcond=None)[0]
    return xi / norma


def retardo_optimo(h: pd.Series, p: pd.Series, max_pasos: int = 16) -> int:
    """Retardo (en pasos de 15 min) que maximiza la correlación entre la
    lluvia y la subida de nivel. Es el tiempo de respuesta de la subcuenca."""
    dh = h.diff()
    mejores = []
    for k in range(0, max_pasos + 1):
        c = dh.corr(p.shift(k))
        mejores.append((-1 if pd.isna(c) else c, k))
    return max(mejores)[1]


def ajustar_sindy(h: pd.Series, p: pd.Series, umbral: float = 0.02, nombre_bib: str = "lineal",
                  retardo: int | None = None) -> dict:
    retardo = retardo_optimo(h, p) if retardo is None else retardo
    p_ret = p.shift(retardo).rolling(4, min_periods=1).mean()  # lluvia de la última hora, retardada
    hs = h.rolling(3, center=True, min_periods=1).mean()          # suavizado ligero antes de derivar
    dh = hs.diff().shift(-1)                                       # derivada hacia delante, m por paso
    datos = pd.DataFrame({"h": hs, "p": p_ret, "dh": dh}).dropna()
    if len(datos) < 200:
        raise ValueError(f"datos insuficientes para SINDy ({len(datos)} filas)")
    Theta = biblioteca(datos["h"].to_numpy(), datos["p"].to_numpy(), nombre_bib)
    xi = stlsq(Theta, datos["dh"].to_numpy(), umbral)
    return {"coeficientes": xi.tolist(), "terminos": BIBLIOTECAS[nombre_bib], "biblioteca": nombre_bib,
            "retardo_pasos": int(retardo), "umbral_stlsq": umbral, "ecuacion": ecuacion(xi, BIBLIOTECAS[nombre_bib])}


def ecuacion(xi, nombres=None) -> str:
    nombres = nombres or NOMBRES_BIBLIOTECA
    partes = [f"{c:+.5f}·{n}" for c, n in zip(xi, nombres) if c != 0]
    return "dh/dt [m/15min] = " + (" ".join(partes) if partes else "0")


def simular_sindy(params: dict, h0: float, p: np.ndarray, h_min: float = 0.0) -> np.ndarray:
    """Integra el modelo hacia delante (Euler, paso de 15 min) a partir de
    un nivel inicial y una serie de lluvia ya retardada."""
    xi = np.array(params["coeficientes"])
    h = np.empty(len(p) + 1)
    h[0] = h0
    for i, pi in enumerate(p):
        pi = 0.0 if (pi is None or math.isnan(pi)) else pi
        dh = biblioteca(np.array([h[i]]), np.array([pi]), params.get("biblioteca", "completa")) @ xi
        h[i + 1] = max(h_min, h[i] + float(dh[0]))
    return h[1:]


def simular_sindy_serie(params: dict, h: pd.Series, p: pd.Series) -> pd.Series:
    """Simulación libre sobre un periodo: arranca en el primer nivel medido
    y solo recibe la lluvia. Es la prueba dura: no se corrige con la medida."""
    p_ret = p.shift(params["retardo_pasos"]).rolling(4, min_periods=1).mean().fillna(0)
    sim = simular_sindy(params, float(h.dropna().iloc[0]), p_ret.to_numpy()[:-1])
    return pd.Series(np.r_[h.dropna().iloc[0], sim], index=h.index)


# ======================================================================
# MOD-003: decisión
# ======================================================================

ESTADOS = {0: "NORMAL", 1: "VIGILANCIA", 2: "AVISO", 3: "ALERTA"}


def prob_superar(pred: float, sigma: float, umbral: float) -> float:
    """Probabilidad de que el nivel real supere el umbral, suponiendo un
    error de previsión normal con la desviación medida en la calibración."""
    if pred is None or math.isnan(pred):
        return float("nan")
    s = max(sigma, 0.01)
    return float(0.5 * (1 - math.erf((umbral - pred) / (s * math.sqrt(2)))))


def minutos_hasta(obs: float, p1: float, p2: float, umbral: float) -> int | None:
    """Interpola entre ahora, +60 min y +120 min para estimar cuándo se
    cruzaría el umbral. None si no se cruza en el horizonte."""
    puntos = [(0, obs), (60, p1), (120, p2)]
    if obs >= umbral:
        return 0
    for (t0, v0), (t1, v1) in zip(puntos, puntos[1:]):
        if v0 < umbral <= v1:
            return int(round(t0 + (umbral - v0) / (v1 - v0) * (t1 - t0)))
    return None


CICLOS_CONFIRMAR_BAJADA = 4   # 4 lecturas de 15 min: una hora


def confirmar_bajada(publicado: int | None, propuesto: int, racha: int,
                     n: int = CICLOS_CONFIRMAR_BAJADA) -> tuple[int, int]:
    """Subir de estado es inmediato; bajar exige que el estado más bajo se
    repita en n ciclos seguidos. Es la confirmación de la sesión 12 (ISA-18.2):
    evita que el aviso se encienda y se apague cuando el río ronda un umbral.
    Devuelve (estado que se publica, racha de ciclos pidiendo bajar)."""
    if publicado is None or propuesto >= publicado:
        return propuesto, 0
    racha += 1
    if racha >= n:
        return propuesto, 0
    return publicado, racha


def decidir(obs: float, subida_1h: float, p1: float, p2: float, sigma1: float, sigma2: float,
            lluvia_prev_3h: float | None, variante: str, fundamentos_extra: list[str] | None = None,
            estado_minimo: int | None = None) -> dict:
    p_aviso = max(prob_superar(p1, sigma1, UMBRAL_AVISO), prob_superar(p2, sigma2, UMBRAL_AVISO))
    p_alerta = max(prob_superar(p1, sigma1, UMBRAL_ALERTA), prob_superar(p2, sigma2, UMBRAL_ALERTA))
    if obs >= UMBRAL_ALERTA or p_alerta >= 0.5:
        estado = 3
    elif obs >= UMBRAL_AVISO or p_aviso >= 0.5:
        estado = 2
    elif p_aviso >= 0.10 or (subida_1h >= 0.05 and obs >= 1.6) or (lluvia_prev_3h or 0) >= 10:
        estado = 1
    else:
        estado = 0
    if estado_minimo is not None and estado_minimo > estado:
        estado = estado_minimo   # bajada pendiente de confirmar

    umbral_ref = UMBRAL_ALERTA if estado == 3 else UMBRAL_AVISO
    t_umbral = minutos_hasta(obs, p1, p2, umbral_ref)
    fmt = lambda x: f"{x:.2f}".replace(".", ",")  # noqa: E731
    lo2, hi2 = p2 - 1.645 * sigma2, p2 + 1.645 * sigma2
    fundamentos = [
        f"Nivel medido en Victoria Bridge: {fmt(obs)} m ({'+' if subida_1h >= 0 else ''}{subida_1h * 100:.0f} cm en la última hora).",
        f"Nivel previsto a 1 h: {fmt(p1)} m; a 2 h: {fmt(p2)} m (intervalo del 90 %: {fmt(lo2)} a {fmt(hi2)} m).",
        f"Probabilidad de superar {fmt(UMBRAL_AVISO)} m en 2 h: {p_aviso * 100:.0f} %.",
        f"Modelo usado: MOD-002, variante {variante}.",
    ]
    if lluvia_prev_3h is not None:
        mm = f"{lluvia_prev_3h:.1f}".replace(".", ",")
        fundamentos.append(f"Lluvia prevista en la cuenca en las próximas 3 h: {mm} mm (Open-Meteo).")
    else:
        fundamentos.append("Sin previsión de lluvia disponible: la recomendación se basa solo en datos medidos.")
    fundamentos += fundamentos_extra or []

    acciones = {
        0: "Sin acciones. Seguimiento ordinario.",
        1: "Vigilancia reforzada: revisar el panel cada 15 minutos y confirmar la disponibilidad del equipo de guardia.",
        2: "Preparar el despliegue de barreras temporales en Victoria Bridge y avisar a los vecinos de las calles ribereñas.",
        3: "Desplegar las barreras, cortar el paso peatonal junto a Victoria Bridge y coordinar con los servicios de emergencia.",
    }
    texto = acciones[estado]
    if estado >= 2 and t_umbral is not None and t_umbral > 0:
        texto += f" Tiempo estimado hasta {fmt(umbral_ref)} m: unos {t_umbral} minutos."
    return {"estado": estado, "estado_texto": ESTADOS[estado], "p_aviso_2h": p_aviso, "p_alerta_2h": p_alerta,
            "minutos_hasta_umbral": t_umbral, "recomendacion": texto, "fundamentos": fundamentos}
