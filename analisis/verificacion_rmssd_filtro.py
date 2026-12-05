"""
SOMA - Verificación independiente del cálculo de RMSSD y del filtro de ECG
==========================================================================
Responde a la sección 6 del protocolo del docente (RMSSD con secuencias R-R conocidas) y
complementa la prueba P3 (respuesta del filtro con señales sintéticas conocidas).
No modifica el código de SOMA: importa sus funciones tal como están.

Secuencias R-R (300 intervalos, ~5 min):
  RR-01  constante 1000 ms                      -> RMSSD esperado = 0
  RR-02  1000 + 50·sen(2π·i/10) ms               -> variabilidad conocida (tipo respiratoria)
  RR-03  RR-02 con un intervalo atípico de 1600 ms en la posición 150 -> manejo de artefactos
  RR-04  850 ms + ruido gaussiano (DE 25 ms, semilla fija) -> variabilidad irregular

Niveles de prueba:
  A  algoritmo de SOMA (analizar_rr + metricas) con los intervalos exactos
  B  igual, pero con los latidos redondeados a la muestra (128 Hz): efecto de la cuantización
  C  cadena completa: ECG sintético con esos latidos -> filtro -> Pan-Tompkins -> RMSSD

Referencia: cálculo independiente en Python puro (sin numpy ni código de SOMA).
Salidas: analisis/verificacion_rmssd_filtro.xlsx, analisis/figuras/figH_respuesta_filtro.png,
         analisis/secuencias_rr/RR-0X.txt (para importar en Kubios HRV si se desea).
"""
import math
import os
import sys

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy.signal import sosfreqz

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
sys.path.insert(0, RAIZ)
from soma import config as C                                         # noqa: E402
from soma.procesamiento import (analizar_rr, metricas, metricas_segmento,  # noqa: E402
                                filtrar_ecg, _SOS)

FS = C.FS


# ---------------------------------------------------------------- referencia independiente
def rmssd_ref(rr, excluir=()):
    """RMSSD = sqrt( (1/(N-1)) * sum (RR[i+1]-RR[i])^2 ), omitiendo diferencias que tocan 'excluir'."""
    difs = [(rr[i + 1] - rr[i]) ** 2 for i in range(len(rr) - 1)
            if i not in excluir and (i + 1) not in excluir]
    return math.sqrt(sum(difs) / len(difs)) if difs else float("nan")


def secuencias():
    i = np.arange(300)
    rr02 = 1000 + 50 * np.sin(2 * np.pi * i / 10)
    rr03 = rr02.copy(); rr03[150] = 1600.0
    rr04 = 850 + np.random.default_rng(2026).normal(0, 25, 300)
    return {"RR-01": (np.full(300, 1000.0), "Intervalos constantes (1000 ms)", ()),
            "RR-02": (rr02, "Variabilidad conocida: 1000 + 50·sen(2π·i/10) ms", ()),
            "RR-03": (rr03, "RR-02 con un intervalo atípico (1600 ms en i = 150)", (150,)),
            "RR-04": (rr04, "850 ms + ruido gaussiano (DE 25 ms)", ())}


def soma_desde_rr(rr, redondear=False):
    """Pasa los intervalos por el algoritmo de SOMA (analizar_rr + metricas)."""
    picos = np.concatenate([[0.0], np.cumsum(rr)]) / 1000.0 * FS + FS     # posiciones en muestras
    if redondear:
        picos = np.round(picos)
    _, rr_s, v = analizar_rr(picos)
    fc, rmssd, sdnn = metricas(rr_s, v)
    return rmssd, int((~v).sum())


def soma_desde_ecg(rr):
    """Genera un ECG sintético con esos latidos y aplica toda la cadena de SOMA."""
    t_lat = np.concatenate([[1.0], 1.0 + np.cumsum(rr) / 1000.0])
    n = int((t_lat[-1] + 2) * FS)
    t = np.arange(n) / FS
    x = np.random.default_rng(1).normal(0, 40, n)
    for tl in t_lat:                                       # QRS gaussiano + onda T
        x += 6000 * np.exp(-((t - tl) / 0.012) ** 2) - 1500 * np.exp(-((t - tl - 0.02) / 0.01) ** 2)
        x += 1200 * np.exp(-((t - tl - 0.25) / 0.05) ** 2)
    fc, rmssd, sdnn = metricas_segmento(x, 0, n)
    return rmssd


def main():
    filas = []
    os.makedirs(os.path.join(AQUI, "secuencias_rr"), exist_ok=True)
    for nombre, (rr, desc, excl) in secuencias().items():
        with open(os.path.join(AQUI, "secuencias_rr", f"{nombre}.txt"), "w") as fh:
            fh.write("\n".join(f"{v:.3f}" for v in rr))             # ms, uno por línea (Kubios)
        ref_todo = rmssd_ref(list(rr))
        ref = rmssd_ref(list(rr), excl)
        a, excl_a = soma_desde_rr(rr)
        b, _ = soma_desde_rr(rr, redondear=True)
        c = soma_desde_ecg(rr)
        filas.append({"Secuencia": nombre, "Descripción": desc,
                      "RMSSD referencia sin artefacto (ms)": round(ref, 3),
                      "RMSSD referencia con todo (ms)": round(ref_todo, 3),
                      "A: SOMA intervalos exactos (ms)": round(a, 3),
                      "Dif. A (ms)": round(a - ref, 3),
                      "R-R excluidos por SOMA": excl_a,
                      "B: SOMA con muestreo 128 Hz (ms)": round(b, 3), "Dif. B (ms)": round(b - ref, 3),
                      "C: SOMA desde ECG sintético (ms)": round(c, 3), "Dif. C (ms)": round(c - ref, 3)})

    # ---------------- filtro: respuesta teórica (fase cero = |H|^2) y medida con senoides
    frecs = [0.05, 0.5, 1, 5, 10, 20, 30, 40, 50, 60]
    w, h = sosfreqz(_SOS, worN=np.linspace(0.01, 63.9, 4000), fs=FS)
    teor = lambda f: 20 * np.log10(np.abs(sosfreqz(_SOS, worN=[f], fs=FS)[1][0]) ** 2)
    filtro = []
    for f in frecs:
        t = np.arange(int(max(60, 20 / f) * FS)) / FS
        x = 1000 * np.sin(2 * np.pi * f * t)
        y = filtrar_ecg(x)
        m = slice(len(t) // 4, 3 * len(t) // 4)                    # parte central (sin bordes)
        g = 20 * np.log10((np.percentile(y[m], 99) - np.percentile(y[m], 1)) /
                          (np.percentile(x[m], 99) - np.percentile(x[m], 1)))
        filtro.append({"Frecuencia (Hz)": f, "Ganancia teórica (dB)": round(float(teor(f)), 2),
                       "Ganancia medida con senoide (dB)": round(float(g), 2),
                       "Diferencia (dB)": round(float(g - teor(f)), 2)})

    fig, ax = plt.subplots(figsize=(3.5, 2.3))
    ax.semilogx(w, 20 * np.log10(np.maximum(np.abs(h) ** 2, 1e-12)), color="#2a78d6", lw=1.4,
                label="Teórica (Butterworth 4.º orden, fase cero)")
    ax.semilogx([r["Frecuencia (Hz)"] for r in filtro], [r["Ganancia medida con senoide (dB)"] for r in filtro],
                "o", color="#eb6834", ms=4, mec="white", label="Medida con senoides sintéticas")
    ax.axhline(-6, color="#898781", lw=0.8, ls=(0, (3, 2)))
    ax.set_ylim(-60, 5); ax.set_xlim(0.02, 64)
    ax.set_xlabel("Frecuencia (Hz)"); ax.set_ylabel("Ganancia (dB)")
    ax.set_title("Respuesta del filtro de ECG de SOMA", loc="left", fontsize=8.5)
    ax.legend(frameon=False, fontsize=6.5, loc="lower center")
    ax.grid(True, which="both", color="#e1e0d9", lw=0.5)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    fig.tight_layout(); fig.savefig(os.path.join(AQUI, "figuras", "figH_respuesta_filtro.png"), dpi=300)

    import pandas as pd
    with pd.ExcelWriter(os.path.join(AQUI, "verificacion_rmssd_filtro.xlsx"), engine="openpyxl") as wr:
        pd.DataFrame(filas).to_excel(wr, sheet_name="RMSSD", index=False)
        pd.DataFrame(filtro).to_excel(wr, sheet_name="Filtro", index=False)
    pd.set_option("display.width", 250); pd.set_option("display.max_columns", 20)
    print(pd.DataFrame(filas).drop(columns=["Descripción"]).to_string(index=False))
    print()
    print(pd.DataFrame(filtro).to_string(index=False))


if __name__ == "__main__":
    main()
