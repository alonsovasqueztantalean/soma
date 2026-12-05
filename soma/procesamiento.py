"""
Procesamiento de senal: filtro Butterworth, picos R, intervalos R-R,
FC, RMSSD y SDNN.

Regla general: los datos se guardan CRUDOS (tal como llegan del equipo)
y se filtran aqui, en el momento de mostrarlos o analizarlos.

Deteccion de picos R: Pan-Tompkins (1985). El metodo de la version 0.3
(umbral relativo) se conserva para comparar; se elige en config.DETECTOR_R.
La comparacion de ambos (comparar_detectores) se incluye en el reporte PDF.
"""
import warnings

import numpy as np
from scipy.signal import find_peaks, butter, sosfilt, sosfilt_zi, sosfiltfilt

from .config import (FS, TOLERANCIA_RR, FILTRO_ACTIVO, FILTRO_BAJO_HZ, FILTRO_ALTO_HZ,
                     FILTRO_ORDEN, MARGEN_FILTRO_S, DETECTOR_R, PT_BANDA_HZ, PT_VENTANA_S,
                     PT_REFRACTARIO_S, PT_ONDA_T_S, PT_BUSQUEDA_ATRAS, PT_FACTOR_BUSQUEDA,
                     UMBRAL_FRACCION, UMBRAL_REFRACTARIO_S, GSR_INVERTIR,
                     GSR_NIVEL_MIN_CONTACTO, GSR_TONICO_S)
from . import calibracion


# ------------------------------------------------------------------
#  Filtro Butterworth pasa-banda
# ------------------------------------------------------------------
# Coeficientes en "secciones de segundo orden" (sos): la forma numericamente
# estable de aplicar un Butterworth en el computador.
_SOS = butter(FILTRO_ORDEN, [FILTRO_BAJO_HZ, FILTRO_ALTO_HZ], btype="bandpass",
              fs=FS, output="sos")
_MIN_MUESTRAS = 3 * (2 * len(_SOS) + 1)     # minimo que necesita el filtrado de fase cero

if FILTRO_ACTIVO:
    DESCRIPCION_FILTRO = (f"Butterworth pasa-banda {FILTRO_BAJO_HZ:g}–{FILTRO_ALTO_HZ:g} Hz, "
                          f"orden {FILTRO_ORDEN}")
else:
    DESCRIPCION_FILTRO = "sin filtro digital"

if DETECTOR_R == "umbral":
    DESCRIPCION_DETECTOR = "umbral relativo (método de la versión 0.3)"
else:
    DESCRIPCION_DETECTOR = "algoritmo Pan-Tompkins"


def filtrar_ecg(x):
    """
    Filtro de FASE CERO (se aplica de ida y de vuelta): no desplaza los
    picos R en el tiempo. Se usa para FC, RMSSD, resumen y archivos.
    """
    x = np.asarray(x, dtype=float)
    if not FILTRO_ACTIVO or len(x) == 0:
        return x
    if len(x) <= _MIN_MUESTRAS:
        return x - np.median(x)
    return sosfiltfilt(_SOS, x)


def tramo_filtrado(x, ini, fin, fs=FS):
    """Filtra x[ini:fin] tomando segundos extra a cada lado para evitar efectos de borde."""
    m = int(MARGEN_FILTRO_S * fs)
    a, b = max(0, ini - m), min(len(x), fin + m)
    y = filtrar_ecg(x[a:b])
    return y[ini - a:ini - a + (fin - ini)]


class FiltroTiempoReal:
    """
    Filtro CAUSAL para la grafica en vivo: procesa las muestras a medida
    que llegan, recordando su estado entre una llamada y la siguiente.
    """

    def __init__(self):
        self._zi = None

    def procesar(self, nuevas):
        nuevas = np.asarray(nuevas, dtype=float)
        if not FILTRO_ACTIVO or len(nuevas) == 0:
            return nuevas
        if self._zi is None:          # arranque suave: evita un salto al inicio
            self._zi = sosfilt_zi(_SOS) * nuevas[0]
        y, self._zi = sosfilt(_SOS, nuevas, zi=self._zi)
        return y


# ------------------------------------------------------------------
#  Picos R e intervalos R-R
# ------------------------------------------------------------------


_VACIO = np.array([], dtype=int)


def detectar_picos_r(x, fs=FS, metodo=None):
    """
    Picos R de un tramo de ECG (ya filtrado con el Butterworth).
    El metodo se elige en config.DETECTOR_R; 'metodo' permite forzar uno
    (lo usa comparar_detectores, cuya tabla va en el reporte PDF).
    """
    metodo = metodo or DETECTOR_R
    if metodo == "umbral":
        return detectar_picos_umbral(x, fs)
    return detectar_picos_pan_tompkins(x, fs)


def detectar_picos_umbral(x, fs=FS):
    """METODO ANTERIOR (v0.3): umbral relativo + periodo refractario de 0.33 s."""
    x = np.asarray(x, dtype=float)
    if len(x) < 2 * fs:
        return _VACIO
    xc = x - np.median(x)
    umbral = UMBRAL_FRACCION * np.percentile(xc, 99)
    if umbral <= 0:
        return _VACIO
    picos, _ = find_peaks(xc, height=umbral, distance=int(UMBRAL_REFRACTARIO_S * fs))
    return picos


# ---------------- Pan-Tompkins ----------------
_SOS_PT = butter(2, list(PT_BANDA_HZ), btype="bandpass", fs=FS, output="sos")


def etapas_pan_tompkins(x, fs=FS):
    """
    Pasos 1 a 4 de Pan-Tompkins. Devuelve (banda, derivada, integrada).
      1. filtro 5-15 Hz (fase cero, para no desplazar los latidos)
      2. derivada de 5 puntos (velocidad de cambio de la senal)
      3. cuadrado (todo positivo; lo rapido destaca mucho mas)
      4. promedio en ventana movil de 150 ms (cada QRS se vuelve una "loma")
    """
    x = np.asarray(x, dtype=float)
    banda = sosfiltfilt(_SOS_PT, x - np.median(x))
    deriv = np.convolve(banda, [1, 2, 0, -2, -1], mode="same") * fs / 8.0
    cuad = deriv ** 2
    w = max(1, int(round(PT_VENTANA_S * fs)))
    integ = np.convolve(cuad, np.ones(w) / w, mode="same")
    return banda, deriv, integ


def detectar_picos_pan_tompkins(x, fs=FS):
    """
    Paso 5 de Pan-Tompkins: umbrales adaptativos, con periodo refractario,
    descarte de ondas T y busqueda hacia atras.

    Como en el articulo original, cada candidato se revisa en DOS senales:
    la integrada y la filtrada 5-15 Hz. Solo es latido si supera el umbral
    en ambas. Al final se ubica la punta del pico R en la senal recibida (x).
    """
    x = np.asarray(x, dtype=float)
    if len(x) < 2 * fs:
        return _VACIO
    banda, deriv, integ = etapas_pan_tompkins(x, fs)

    refr = int(round(PT_REFRACTARIO_S * fs))
    lim_t = int(round(PT_ONDA_T_S * fs))
    medio_qrs = int(round(0.075 * fs))

    # Candidatos: cada "loma" de la senal integrada
    cand, _ = find_peaks(integ, distance=refr)
    if len(cand) == 0:
        return _VACIO

    def tramo_max(sen, i):
        a, b = max(0, i - medio_qrs), min(len(sen), i + medio_qrs + 1)
        return np.abs(sen[a:b]).max()

    # Valor de cada candidato en las dos senales: integrada (I) y filtrada (F)
    val_i = integ[cand]
    val_f = np.array([tramo_max(banda, c) for c in cand])
    pend = np.array([tramo_max(deriv, c) for c in cand])

    # Niveles de "latido" (spk) y de "ruido" (npk) de cada senal
    def aprender(desde, hasta):
        """Niveles iniciales a partir de un tramo de 2 s (fase de aprendizaje)."""
        ti, tf = integ[desde:hasta], np.abs(banda[desde:hasta])
        return {"spk_i": ti.max() / 3.0, "npk_i": ti.mean() / 2.0,
                "spk_f": tf.max() / 3.0, "npk_f": tf.mean() / 2.0}

    nv = aprender(0, int(2 * fs))
    if nv["spk_i"] <= 0:
        return _VACIO

    def umbral(canal, bajo=False):
        u = nv["npk_" + canal] + 0.25 * (nv["spk_" + canal] - nv["npk_" + canal])
        return 0.5 * u if bajo else u

    def supera(k, bajo=False):
        return val_i[k] > umbral("i", bajo) and val_f[k] > umbral("f", bajo)

    def aceptar(k, peso):
        latidos.append(k)
        nv["spk_i"] = peso * val_i[k] + (1 - peso) * nv["spk_i"]
        nv["spk_f"] = peso * val_f[k] + (1 - peso) * nv["spk_f"]

    latidos = []                     # indices (en cand) de los latidos aceptados
    rechazados = []                  # candidatos rechazados desde el ultimo latido

    for k, c in enumerate(cand):
        # Busqueda hacia atras: si paso demasiado sin latido, se revisan los
        # candidatos rechazados con el umbral bajo (la mitad)
        if PT_BUSQUEDA_ATRAS and len(latidos) >= 2:
            ult = cand[latidos[-1]]
            rr_prom = np.mean(np.diff(cand[latidos[-9:]]))
            if c - ult > PT_FACTOR_BUSQUEDA * rr_prom:
                def opciones():
                    return [j for j in rechazados if supera(j, bajo=True)
                            and cand[j] - ult >= refr and c - cand[j] >= refr]
                validos = opciones()
                if not validos and c - ult > 2 * PT_FACTOR_BUSQUEDA * rr_prom:
                    # Ni con el umbral bajo aparece el latido: la senal cambio de
                    # tamano (p. ej. el paciente se movio). Se re-aprenden los
                    # niveles con los ultimos 2 s, como al inicio.
                    nv.update(aprender(max(0, c - int(2 * fs)), c + 1))
                    validos = opciones()
                if validos:
                    j = max(validos, key=lambda m: val_i[m])
                    aceptar(j, 0.25)
                    rechazados = [m for m in rechazados if m > j]

        if latidos and c - cand[latidos[-1]] < refr:
            continue                 # dentro del periodo refractario

        es_qrs = supera(k)
        if es_qrs and latidos and c - cand[latidos[-1]] < lim_t:
            # Posible onda T: es mas lenta (menos pendiente) que un QRS
            if pend[k] < 0.5 * pend[latidos[-1]]:
                es_qrs = False

        if es_qrs:
            aceptar(k, 0.125)
            rechazados = []
        else:
            nv["npk_i"] = 0.125 * val_i[k] + 0.875 * nv["npk_i"]
            nv["npk_f"] = 0.125 * val_f[k] + 0.875 * nv["npk_f"]
            rechazados.append(k)

    # Ubicar la punta del pico R en la senal original, cerca de cada deteccion
    busq = int(round(0.10 * fs))
    picos = []
    for c in sorted(cand[latidos]):
        a, b = max(0, c - busq), min(len(x), c + busq + 1)
        p = a + int(np.argmax(x[a:b]))
        if not picos or p - picos[-1] >= refr:
            picos.append(p)
    return np.array(picos, dtype=int)


def analizar_rr(picos, fs=FS):
    """Intervalos R-R (ms), tiempo de cada uno y mascara de validos."""
    if len(picos) < 2:
        return np.array([]), np.array([]), np.array([], dtype=bool)
    rr = np.diff(picos) / fs * 1000.0
    t_rr = picos[1:] / fs
    med = np.array([np.median(rr[max(0, i - 5):i + 6]) for i in range(len(rr))])
    validos = (np.abs(rr - med) / med <= TOLERANCIA_RR) & (rr >= 300) & (rr <= 2000)
    return t_rr, rr, validos


def metricas(rr, validos):
    """FC media, RMSSD y SDNN usando solo intervalos validos."""
    if validos.sum() < 3:
        return float("nan"), float("nan"), float("nan")
    rr_ok = rr[validos]
    fc = 60000.0 / rr_ok.mean()
    dif = np.diff(rr)
    pares = validos[1:] & validos[:-1]
    rmssd = np.sqrt(np.mean(dif[pares] ** 2)) if pares.any() else float("nan")
    sdnn = np.std(rr_ok, ddof=1)
    return fc, rmssd, sdnn


def metricas_segmento(x, ini, fin, fs=FS):
    """Metricas de HRV entre las muestras ini y fin (x es la senal CRUDA)."""
    ini, fin = max(0, int(ini)), min(len(x), int(fin))
    if fin - ini < 5 * fs:
        return float("nan"), float("nan"), float("nan")
    picos = detectar_picos_r(tramo_filtrado(x, ini, fin, fs), fs)
    _, rr, v = analizar_rr(picos, fs)
    return metricas(rr, v)


def comparar_detectores(x, fs=FS, tolerancia_s=0.05):
    """
    Compara los dos detectores de picos R sobre la sesion completa (se incluye
    en el reporte PDF y en comparacion_detectores.csv).
    x es la senal CRUDA; se filtra igual que para el analisis.
    Devuelve un diccionario por metodo ("pan_tompkins" y "umbral") con:
      latidos, rr_validos, rr_excluidos, fc, rmssd, sdnn
    y ademas "coinciden": latidos detectados por ambos metodos (a menos de
    tolerancia_s segundos uno del otro).
    """
    x = np.asarray(x, dtype=float)
    xf = filtrar_ecg(x)
    res, picos_por_metodo = {}, {}
    for metodo in ("pan_tompkins", "umbral"):
        picos = detectar_picos_r(xf, fs, metodo=metodo)
        _, rr, v = analizar_rr(picos, fs)
        fc, rmssd, sdnn = metricas(rr, v)
        res[metodo] = {"latidos": int(len(picos)), "rr_validos": int(v.sum()),
                       "rr_excluidos": int((~v).sum()), "fc": fc, "rmssd": rmssd,
                       "sdnn": sdnn}
        picos_por_metodo[metodo] = picos
    a, b = picos_por_metodo["pan_tompkins"], picos_por_metodo["umbral"]
    if len(a) and len(b):
        # para cada latido de Pan-Tompkins, el latido del umbral mas cercano
        idx = np.searchsorted(b, a)
        izq = b[np.clip(idx - 1, 0, len(b) - 1)]
        der = b[np.clip(idx, 0, len(b) - 1)]
        cerca = np.minimum(np.abs(a - izq), np.abs(a - der))
        res["coinciden"] = int((cerca <= tolerancia_s * fs).sum())
    else:
        res["coinciden"] = 0
    return res


def gsr_nivel(mv):
    """
    Nivel de GSR en unidades relativas a partir del voltaje crudo (mV).
    Mas alto = mas conduccion de la piel (mas activacion). Ver config.py.
    La referencia sin contacto sale de la calibracion (calibracion.py).
    """
    mv = np.asarray(mv, dtype=float)
    ref = calibracion.referencia_mv()
    return ref - mv if GSR_INVERTIR else mv - ref


def gsr_hay_contacto(nivel):
    """True donde el electrodo esta puesto (nivel por encima del minimo)."""
    return np.asarray(nivel, dtype=float) >= GSR_NIVEL_MIN_CONTACTO


def gsr_tonico(gsr, fs=FS, ventana_s=GSR_TONICO_S):
    """
    Componente TONICO del GSR (nivel de fondo, cambia en minutos).
    gsr: tabla [indice de muestra ECG, voltaje crudo mV].
    1) Se promedia cada segundo, solo con los momentos con contacto (un segundo
       con menos de la mitad de lecturas con contacto queda en blanco).
    2) A esos valores se les aplica una mediana movil de ventana_s segundos,
       que deja el nivel de fondo y quita los picos rapidos (fasicos) y los
       saltos por movimiento.
    Devuelve (t_s, tonico): tiempo (s, centro de cada segundo) y nivel (u.r.);
    nan donde no hubo contacto.
    """
    if gsr is None or len(gsr) == 0:
        return np.empty(0), np.empty(0)
    nivel = gsr_nivel(gsr[:, 1])
    contacto = gsr_hay_contacto(nivel)
    seg = (gsr[:, 0] / fs).astype(int)
    seg -= seg.min()
    n = seg.max() + 1
    total = np.bincount(seg, minlength=n)
    con = np.bincount(seg, weights=contacto, minlength=n)
    suma = np.bincount(seg, weights=np.where(contacto, nivel, 0.0), minlength=n)
    por_seg = np.full(n, np.nan)
    ok = (con > 0) & (con >= 0.5 * total)
    por_seg[ok] = suma[ok] / con[ok]
    h = max(1, int(ventana_s)) // 2
    ventanas = np.lib.stride_tricks.sliding_window_view(
        np.pad(por_seg, h, constant_values=np.nan), 2 * h + 1)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)        # ventanas sin contacto
        tonico = np.nanmedian(ventanas, axis=1)
    tonico[~ok] = np.nan            # sin contacto en ese segundo: en blanco
    t_s = (np.arange(n) + int(gsr[0, 0] / fs)) + 0.5
    return t_s, tonico


def gsr_media_segmento(gsr, ini, fin):
    """
    Nivel medio de GSR (u.r.) entre las muestras de ECG ini y fin, usando solo
    los momentos con contacto. gsr es una tabla de 2 columnas:
    [indice de muestra ECG, voltaje crudo en mV].
    Devuelve nan si no hay datos del tinyGSR (o no hubo contacto) en ese tramo.
    """
    if gsr is None or len(gsr) == 0:
        return float("nan")
    sel = (gsr[:, 0] >= ini) & (gsr[:, 0] < fin)
    nivel = gsr_nivel(gsr[sel, 1])
    nivel = nivel[gsr_hay_contacto(nivel)]
    return float(nivel.mean()) if len(nivel) else float("nan")


def variacion(antes, despues):
    if np.isnan(antes) or np.isnan(despues) or antes == 0:
        return float("nan")
    return (despues - antes) / antes * 100.0


def fmt(v, dec=0):
    return "--" if v is None or np.isnan(v) else f"{v:.{dec}f}"


def fmt_pct(v):
    return "--" if np.isnan(v) else f"{v:+.1f} %"
