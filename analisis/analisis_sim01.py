"""
SOMA - Análisis de la sesión SIM01 (ProSim 8, 28/11/2026)
=========================================================
Algunas etiquetas se registraron solo con el número ("80", "100"...) y la prueba de electrodo
suelto con texto libre; por eso los tramos se asignan aquí explícitamente a partir de los
tiempos de eventos.csv (los archivos originales no se modifican). P3 y P4 no se realizaron
(el simulador no ofrecía la opción). P7 (USB) no tiene eventos registrados.
"""
import csv
import glob
import os
import sys

import numpy as np

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
sys.path.insert(0, RAIZ)
sys.path.insert(0, AQUI)
from soma import config as C                                            # noqa: E402
from soma.procesamiento import detectar_picos_r, analizar_rr, tramo_filtrado, filtrar_ecg  # noqa: E402
import analisis_simulador as AS                                          # noqa: E402

FS = C.FS
D = sorted(glob.glob(os.path.join(RAIZ, "sesiones", "sesion_SIM01_*")))[-1]
ecg = np.array([float(x["ecg"]) for x in csv.DictReader(open(os.path.join(D, "ecg.csv"), encoding="utf-8-sig"))])
ev = [(float(e["tiempo_s"]), e["descripcion"]) for e in csv.DictReader(open(os.path.join(D, "eventos.csv"), encoding="utf-8-sig"))]
T = {k + 1: t for k, (t, _) in enumerate(ev)}                           # tiempo de cada evento por número
FIN = len(ecg) / FS

# --- tramos (evento inicio, evento fin) según el orden ejecutado
FC = [(30, 1, 2), (60, 2, 3), (80, 3, 4), (100, 4, 5), (120, 5, 6), (150, 6, 7), (180, 7, 8)]
AMP = [(0.25, 9, 10), (0.5, 10, 11), (1.0, 11, 12), (2.0, 12, 13), (5.0, 13, 14)]
DESC_REC = [(15, 17), (18, 19), (20, 21)]          # (desconexión, reconexión); el evento 16 es un duplicado
PASOS = [(23, 120, 60), (24, 60, 120), (25, 120, 60), (26, 60, 120)]   # (evento, nueva FC, FC previa)


def latidos(a, b):
    ia, ib = int(a * FS), int(b * FS)
    return detectar_picos_r(tramo_filtrado(ecg, ia, ib)) + ia


def main():
    filas = []
    print("Sesión:", D, f"({FIN / 60:.1f} min)\n")
    print("P1 – FC (se descartan 10 s tras cada cambio)")
    for fc_ref, e0, e1 in FC:
        a, b = T[e0] + 10, min(T[e1], T[e0] + 10 + 75)
        fc, n, rmssd, excl = AS.medir(ecg, a, b)
        esperados = fc_ref * (b - a) / 60
        filas.append(("P1", fc_ref, fc, fc - fc_ref, 100 * (fc - fc_ref) / fc_ref, n, esperados, excl, rmssd, b - a))
        print(f"  {fc_ref:5.0f} lpm | SOMA {fc:7.2f} | error {fc - fc_ref:+6.2f} lpm ({100 * (fc - fc_ref) / fc_ref:+5.2f} %) | "
              f"latidos {n}/{esperados:.0f} | excl {excl} | RMSSD {rmssd:.2f} ms | tramo {b - a:.0f} s")
    ref = np.array([f[1] for f in filas]); med = np.array([f[2] for f in filas]); err = med - ref
    print(f"  MAE {np.mean(np.abs(err)):.3f} lpm | RMSE {np.sqrt(np.mean(err ** 2)):.3f} | sesgo {err.mean():+.3f} | "
          f"error máx {np.max(np.abs(err)):.3f} | límites de acuerdo {err.mean() - 1.96 * err.std(ddof=1):+.2f} a "
          f"{err.mean() + 1.96 * err.std(ddof=1):+.2f} lpm")
    AS.figura(ref, med, err)

    print("\nP2 – Amplitud (60 lpm)")
    amp_filas = []
    for amp, e0, e1 in AMP:
        a, b = T[e0] + 10, T[e1]
        fc, n, rmssd, excl = AS.medir(ecg, a, b)
        esperados = 60 * (b - a) / 60
        ia, ib = int(a * FS), int(b * FS)
        pk = latidos(a, b)
        y = filtrar_ecg(ecg[ia - 384:ib + 384])[384:-384]
        amp_r = float(np.median(y[pk - ia])) if len(pk) else float("nan")
        amp_filas.append((amp, n, esperados, fc, excl, amp_r))
        print(f"  {amp:4.2f} mV | latidos {n}/{esperados:.0f} ({100 * n / esperados:5.1f} %) | FC {fc:6.2f} | excl {excl} | "
              f"amplitud R mediana {amp_r:8.0f} cuentas")

    print("\nP5 – Electrodo LA desconectado")
    elec = []
    for k, (e_d, e_r) in enumerate(DESC_REC, 1):
        td, tr = T[e_d], T[e_r]
        pk_antes = latidos(td - 20, td + 2) / FS
        ultimo = pk_antes[pk_antes <= td + 2].max() if len(pk_antes) else float("nan")
        pk_desp = latidos(tr, tr + 30) / FS
        # recuperación: 3 latidos seguidos con R-R plausible (±20 % de 1 s a 60 lpm)
        rec = float("nan")
        for i in range(len(pk_desp) - 3):
            rr = np.diff(pk_desp[i:i + 4])
            if np.all(np.abs(rr - 1.0) < 0.2):
                rec = pk_desp[i] - tr; break
        # aviso en SOMA: sin latidos durante 3 s -> aviso a ~3 s del último latido
        aviso = (ultimo + 3) - td
        elec.append((k, tr - td, aviso, rec))
        print(f"  intento {k}: desconectado {tr - td:5.1f} s | último latido {ultimo - td:+5.1f} s | aviso estimado "
              f"{aviso:4.1f} s | recuperación (3 latidos regulares) {rec:4.1f} s tras reconectar")

    print("\nP6 – Latencia de la FC de la tarjeta (ventana de 10 s, actualización cada 0,2 s)")
    lat = []
    for e, nueva, previa in PASOS:
        t0 = T[e]
        pk = latidos(t0 - 15, t0 + 30) / FS
        sig = min([t for t in T.values() if t > t0] + [FIN])    # hasta el siguiente cambio
        tiempos = np.arange(t0, min(t0 + 30, sig), 0.2)
        dentro = []
        for tt in tiempos:
            p = pk[(pk > tt - C.VENTANA_ECG_S) & (pk <= tt)]
            fc = 60 / np.mean(np.diff(p)) if len(p) > 2 else np.nan
            dentro.append(abs(fc - nueva) <= 0.05 * nueva)
        dentro = np.array(dentro)
        t_resp = next((tiempos[i] - t0 for i in range(len(dentro) - 1) if dentro[i] and dentro[i + 1:].all()), np.nan)
        lat.append((previa, nueva, t_resp))
        print(f"  {previa} → {nueva} lpm: entra y se mantiene en ±5 % a los {t_resp:4.1f} s")

    print(f"\nP7 – USB: sin eventos en la sesión. Duración total registrada {FIN:.0f} s; último evento a {T[26]:.0f} s.")
    import pandas as pd
    with pd.ExcelWriter(os.path.join(AQUI, "resultados_SIM01.xlsx"), engine="openpyxl") as w:
        pd.DataFrame(filas, columns=["Prueba", "FC simulador (lpm)", "FC SOMA (lpm)", "Error abs. (lpm)", "Error rel. (%)",
                                     "Latidos detectados", "Latidos esperados", "R-R excluidos", "RMSSD (ms)",
                                     "Tramo (s)"]).round(3).to_excel(w, sheet_name="P1 FC", index=False)
        pd.DataFrame([{"MAE (lpm)": np.mean(np.abs(err)), "RMSE (lpm)": np.sqrt(np.mean(err ** 2)), "Sesgo (lpm)": err.mean(),
                       "Error máx (lpm)": np.max(np.abs(err)), "LdA inf": err.mean() - 1.96 * err.std(ddof=1),
                       "LdA sup": err.mean() + 1.96 * err.std(ddof=1)}]).round(3).to_excel(w, sheet_name="P1 resumen", index=False)
        pd.DataFrame(amp_filas, columns=["Amplitud (mV)", "Latidos detectados", "Latidos esperados", "FC (lpm)",
                                         "R-R excluidos", "Amplitud R mediana (cuentas)"]).round(2).to_excel(w, sheet_name="P2 Amplitud", index=False)
        pd.DataFrame(elec, columns=["Intento", "Tiempo desconectado (s)", "Aviso estimado (s)",
                                    "Recuperación (s)"]).round(1).to_excel(w, sheet_name="P5 Electrodo", index=False)
        pd.DataFrame(lat, columns=["FC previa", "FC nueva", "Tiempo de respuesta ±5 % (s)"]).round(1).to_excel(w, sheet_name="P6 Latencia", index=False)
    print("\nExcel: analisis/resultados_SIM01.xlsx  |  Figura: analisis/figuras/figG_simulador.png")


if __name__ == "__main__":
    main()
