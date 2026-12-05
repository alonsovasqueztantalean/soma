"""
SOMA - Validación de la frecuencia cardíaca con un simulador de paciente
========================================================================
Uso (desde la carpeta SOMA):
    python analisis\\analisis_simulador.py                 -> usa la última sesion_SIM*
    python analisis\\analisis_simulador.py <carpeta_sesion>

Cómo grabar la prueba en SOMA:
  - Una sola sesión (código SIM01), modo manual, laptop a batería.
  - Cada vez que se cambia la FC del simulador, «Marcar evento» con el valor, p. ej. "FC 60".
    Opcional: "amp 0.5" (amplitud en mV, a FC fija) o "ruido" (interferencia activada).
  - Unos 90 s por valor.

Además de la FC: amplitud ("AMP x"), ondas senoidales ("SENO f") y arritmias
("ASISTOLIA", "FA", "TV x"). Para cada tramo (de un evento al siguiente) se descartan los primeros DESCARTE_S segundos
(transición) y se usan hasta USO_S segundos. Se calcula, con el mismo procesamiento de SOMA:
FC media, latidos detectados vs esperados, RMSSD (piso de ruido: el simulador es regular),
error absoluto y relativo; y en conjunto MAE, RMSE, sesgo, error máximo y regresión lineal.
Salidas: analisis\\resultados_simulador.xlsx, analisis\\figuras\\figG_simulador.png y texto.
"""
import csv
import glob
import os
import re
import sys

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
sys.path.insert(0, RAIZ)
from soma import config as C                                    # noqa: E402
from soma.procesamiento import (detectar_picos_r, analizar_rr,   # noqa: E402
                                tramo_filtrado)

FS = C.FS
# Etiquetas de evento reconocidas (primera palabra del evento, sin importar mayúsculas):
#   "FC 60"   ritmo sinusal a 60 lpm (1 mV)       "AMP 0.5"  amplitud en mV, a 60 lpm
#   "SENO 10" onda senoidal de 10 Hz               "ASISTOLIA", "FA", "TV 150"  arritmias
# También acepta las etiquetas del protocolo del docente: FC_060, AMP_1.0, SEN_10, IRREG, ASIST, TV_OPC.
TIPOS = ("fc", "amp", "seno", "sen", "asistolia", "asist", "irreg", "fa", "tv")
NORMALIZA = {"sen": "seno", "asist": "asistolia", "asistolia": "asistolia", "irreg": "fa"}
DESCARTE_S = 10.0
USO_S = 75.0
AZUL, NARANJA, TINTA2, MUTED, GRILLA, EJE = "#2a78d6", "#eb6834", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"
plt.rcParams.update({"font.family": ["Segoe UI", "DejaVu Sans"], "font.size": 8, "axes.labelsize": 8,
                     "xtick.labelsize": 7, "ytick.labelsize": 7, "axes.edgecolor": EJE,
                     "axes.labelcolor": TINTA2, "xtick.color": MUTED, "ytick.color": MUTED,
                     "axes.grid": True, "grid.color": GRILLA, "grid.linewidth": 0.5,
                     "axes.spines.top": False, "axes.spines.right": False, "savefig.dpi": 300,
                     "savefig.bbox": "tight", "axes.titlelocation": "left"})


def leer(d, f):
    with open(os.path.join(d, f), encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def tramos(d):
    ecg = np.array([float(x["ecg"]) for x in leer(d, "ecg.csv")])
    ev = sorted(leer(d, "eventos.csv"), key=lambda e: float(e["tiempo_s"]))
    fin_registro = len(ecg) / FS
    out = []
    for k, e in enumerate(ev):
        txt = e["descripcion"].lower().strip()
        txt = txt.replace("_", " ")
        tipo = next((t for t in TIPOS if re.match(rf"{t}\b", txt) or (t == "seno" and txt.startswith("seno"))), None)
        if tipo is None:
            continue                                  # electrodo, usb, paso...: solo se listan
        tipo = NORMALIZA.get(tipo, tipo)
        nums = re.findall(r"\d+(?:[.,]\d+)?", txt)
        valor = float(nums[0].replace(",", ".")) if nums else float("nan")
        t0 = float(e["tiempo_s"])
        t1 = float(ev[k + 1]["tiempo_s"]) if k + 1 < len(ev) else fin_registro
        desc = 5.0 if tipo == "seno" else DESCARTE_S
        a, b = t0 + desc, min(t1, t0 + desc + USO_S)
        if b - a < 15:
            print(f"  aviso: tramo '{e['descripcion']}' demasiado corto ({b - a:.0f} s), se omite")
            continue
        out.append({"tipo": tipo, "valor": valor, "texto": e["descripcion"], "a": a, "b": b})
    return ecg, out


def medir(ecg, a, b):
    ia, ib = int(a * FS), int(b * FS)
    picos = detectar_picos_r(tramo_filtrado(ecg, ia, ib))
    _, rr, v = analizar_rr(picos)
    if v.sum() < 3:
        return float("nan"), len(picos), float("nan"), 0
    fc = 60000.0 / rr[v].mean()
    d = np.diff(rr)
    pares = v[1:] & v[:-1]
    rmssd = float(np.sqrt(np.mean(d[pares] ** 2))) if pares.any() else float("nan")
    return fc, len(picos), rmssd, int((~v).sum())


def senoidal(ecg, a, b):
    """Amplitud de la onda senoidal cruda y filtrada (respuesta en frecuencia)."""
    ia, ib = int(a * FS), int(b * FS)
    crudo = ecg[ia:ib] - np.median(ecg[ia:ib])
    filt = tramo_filtrado(ecg, ia, ib)
    amp = lambda x: (np.percentile(x, 99) - np.percentile(x, 1)) / 2
    ac, af = amp(crudo), amp(filt)
    return {"Amplitud cruda (cuentas)": round(float(ac), 1), "Amplitud filtrada (cuentas)": round(float(af), 1),
            "Ganancia filtro SOMA (dB)": round(float(20 * np.log10(af / ac)), 2) if ac > 0 else float("nan")}


def main():
    if len(sys.argv) > 1:
        d = sys.argv[1]
    else:
        cands = sorted(glob.glob(os.path.join(RAIZ, "sesiones", "sesion_SIM*")))
        if not cands:
            sys.exit("No hay sesiones sesion_SIM* en la carpeta sesiones.")
        d = cands[-1]
    print("Sesión:", d)
    ecg, tr = tramos(d)
    filas = []
    for t in tr:
        fc, n, rmssd, excl = medir(ecg, t["a"], t["b"])
        dur = t["b"] - t["a"]
        fila = {"Condición": t["texto"], "Tipo": t["tipo"], "Valor": t["valor"],
                "Tramo usado (s)": f"{t['a']:.0f}-{t['b']:.0f}", "FC SOMA (lpm)": round(fc, 2),
                "Latidos detectados": n, "R-R excluidos": excl, "RMSSD (ms)": round(rmssd, 2)}
        if t["tipo"] == "seno":
            fila.update(senoidal(ecg, t["a"], t["b"]))
        if t["tipo"] == "asistolia":
            fila["Falsos latidos por min"] = round(n / (dur / 60), 2)
        if t["tipo"] == "amp":
            esperados = 60 * dur / 60
            fila["Detección a 60 lpm (%)"] = round(100 * n / esperados, 1)
        fc_ref = t["valor"] if t["tipo"] in ("fc", "tv") else float("nan")
        if np.isfinite(fc_ref) and not np.isfinite(fc):
            fila["Nota"] = ("Fuera del rango de medición: R-R < 300 ms (FC > 200 lpm) se excluyen por diseño"
                            if fc_ref > 200 else "Sin latidos válidos")
        if np.isfinite(fc_ref):
            esperados = fc_ref * dur / 60
            fila.update({"FC simulador (lpm)": fc_ref, "Error abs. (lpm)": round(fc - fc_ref, 2),
                         "Error rel. (%)": round(100 * (fc - fc_ref) / fc_ref, 2),
                         "Latidos esperados": round(esperados, 1),
                         "Detección (%)": round(100 * n / esperados, 1)})
        filas.append(fila)
    senos = [f for f in filas if f["Tipo"] == "seno" and np.isfinite(f["Valor"])]
    ref10 = next((f["Amplitud cruda (cuentas)"] for f in senos if f["Valor"] == 10), None)
    for f in senos:                                   # respuesta del canal (hardware) relativa a 10 Hz
        if ref10:
            f["Respuesta canal rel. 10 Hz (dB)"] = round(float(20 * np.log10(f["Amplitud cruda (cuentas)"] / ref10)), 2)
    fcs = [f for f in filas if f["Tipo"] == "fc" and np.isfinite(f["FC SOMA (lpm)"])]
    resumen = {}
    if fcs:
        ref = np.array([f["FC simulador (lpm)"] for f in fcs])
        med = np.array([f["FC SOMA (lpm)"] for f in fcs])
        err = med - ref
        pend, inter = np.polyfit(ref, med, 1)
        r2 = 1 - np.sum((med - (pend * ref + inter)) ** 2) / np.sum((med - med.mean()) ** 2) if len(ref) > 2 else float("nan")
        resumen = {"n valores": len(ref), "MAE (lpm)": np.mean(np.abs(err)),
                   "RMSE (lpm)": np.sqrt(np.mean(err ** 2)), "Sesgo (lpm)": np.mean(err),
                   "Error máx. abs. (lpm)": np.max(np.abs(err)),
                   "Error rel. medio abs. (%)": np.mean(np.abs(err) / ref * 100),
                   "Límites de acuerdo 95 % (lpm)": f"{err.mean() - 1.96 * err.std(ddof=1):.2f} a "
                                                     f"{err.mean() + 1.96 * err.std(ddof=1):.2f}" if len(err) > 1 else "",
                   "Pendiente": pend, "Intercepto (lpm)": inter, "R²": r2,
                   "RMSSD medio (piso de ruido, ms)": np.nanmean([f["RMSSD (ms)"] for f in fcs])}
        resumen = {k: (round(v, 3) if isinstance(v, float) else v) for k, v in resumen.items()}
        figura(ref, med, err)
    guardar(filas, resumen)
    print("\nCondición | FC sim | FC SOMA | error | detección")
    for f in filas:
        print(f"  {f['Condición']:12s} | {f.get('FC simulador (lpm)', '—')} | {f['FC SOMA (lpm)']} | "
              f"{f.get('Error abs. (lpm)', '—')} | {f.get('Detección (%)', '—')} %  (excl. {f['R-R excluidos']}, RMSSD {f['RMSSD (ms)']})")
    for k, v in resumen.items():
        print(f"  {k}: {v}")


def figura(ref, med, err):
    fig, ax = plt.subplots(1, 2, figsize=(7.16, 2.5))
    lim = [0, max(ref.max(), med.max()) * 1.08]
    ax[0].plot(lim, lim, color=MUTED, lw=0.9, ls=(0, (3, 2)), label="Identidad")
    ax[0].scatter(ref, med, s=26, color=AZUL, edgecolor="white", linewidth=0.8, zorder=3, label="SOMA")
    ax[0].set_xlim(lim); ax[0].set_ylim(lim)
    ax[0].set_xlabel("FC programada en el simulador (lpm)"); ax[0].set_ylabel("FC medida por SOMA (lpm)")
    ax[0].set_title("(a) FC medida frente a programada"); ax[0].legend(frameon=False, loc="upper left")
    media = (ref + med) / 2
    ax[1].axhline(err.mean(), color=NARANJA, lw=1.1, label=f"Sesgo {err.mean():+.2f} lpm")
    if len(err) > 1:
        s = err.std(ddof=1)
        for k in (-1, 1):
            ax[1].axhline(err.mean() + k * 1.96 * s, color=MUTED, lw=0.9, ls=(0, (3, 2)))
    ax[1].axhline(0, color=EJE, lw=0.8)
    ax[1].scatter(media, err, s=26, color=AZUL, edgecolor="white", linewidth=0.8, zorder=3)
    ax[1].set_xlabel("Media de ambas (lpm)"); ax[1].set_ylabel("SOMA − simulador (lpm)")
    ax[1].set_title("(b) Bland-Altman"); ax[1].legend(frameon=False, loc="upper right")
    fig.tight_layout()
    fig.savefig(os.path.join(AQUI, "figuras", "figG_simulador.png")); plt.close(fig)


def guardar(filas, resumen):
    ruta = os.path.join(AQUI, "resultados_simulador.xlsx")
    import pandas as pd
    with pd.ExcelWriter(ruta, engine="openpyxl") as w:
        pd.DataFrame(filas).to_excel(w, sheet_name="Por condición", index=False)
        pd.DataFrame([resumen]).to_excel(w, sheet_name="Resumen", index=False)
    print("Excel:", ruta)


if __name__ == "__main__":
    main()
