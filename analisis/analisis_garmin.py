"""
SOMA - Comparación de FC con el Garmin HRM 600 (sesión RIP01, 28/11/2026)
=========================================================================
Fuente de referencia: grabación de pantalla de Garmin Connect en la tablet
("Screen_Recording_20261128_174202_Garmin Connect.mp4"). La app solo mostró un
indicador de FC con actualización intermitente; las lecturas se transcribieron
manualmente cada 15 s (lecturas "--" omitidas). Sincronización: el video termina a
las 17:42:02 (nombre del archivo) y dura 952,9 s -> inicio 17:26:09 (coincide con el
cambio de minuto del reloj visible); la sesión SOMA inició a las 17:20:45.
La grabación de RIP02 no mostró ninguna lectura ("--" todo el tiempo) y no se analiza.
La app no entregó frecuencia respiratoria.
"""
import csv
import glob
import os
import sys

import numpy as np

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
sys.path.insert(0, RAIZ)
from soma.procesamiento import detectar_picos_r, analizar_rr, filtrar_ecg   # noqa: E402

OFFSET_S = (17 * 3600 + 26 * 60 + 9) - (17 * 3600 + 20 * 60 + 45)            # 324 s
# (segundo del video, FC mostrada por Garmin Connect)
GARMIN = [(0, 81), (15, 79), (45, 80), (60, 80), (75, 81), (120, 81), (135, 81), (150, 84), (165, 83),
          (180, 82), (195, 82), (210, 82), (225, 81), (240, 82), (255, 81), (270, 80), (330, 79), (345, 79),
          (390, 79), (405, 80), (420, 81), (435, 82), (450, 81), (465, 80), (480, 79), (630, 78)]


def main():
    d = sorted(glob.glob(os.path.join(RAIZ, "sesiones", "sesion_RIP01_*")))[0]
    x = np.array([float(r["ecg"]) for r in csv.DictReader(open(os.path.join(d, "ecg.csv"), encoding="utf-8-sig"))])
    t_rr, rr, v = analizar_rr(detectar_picos_r(filtrar_ecg(x)))
    filas, resumen = [], []
    for w in (10, 30):
        err = []
        for tv, g in GARMIN:
            ts = OFFSET_S + tv
            m = (t_rr > ts - w) & (t_rr <= ts) & v
            s = 60000 / rr[m].mean()
            err.append(s - g)
            if w == 10:
                filas.append({"Segundo del video": tv, "Tiempo SOMA (s)": ts, "FC Garmin (lpm)": g,
                              "FC SOMA ventana 10 s (lpm)": round(s, 1), "Diferencia (lpm)": round(s - g, 1)})
        e = np.array(err)
        resumen.append({"Ventana SOMA (s)": w, "n": len(e), "MAE (lpm)": round(np.mean(np.abs(e)), 2),
                        "Mediana |error| (lpm)": round(np.median(np.abs(e)), 2), "Sesgo (lpm)": round(e.mean(), 2),
                        "DE (lpm)": round(e.std(ddof=1), 2), "Error máx. (lpm)": round(np.max(np.abs(e)), 2),
                        "LdA inferior": round(e.mean() - 1.96 * e.std(ddof=1), 2),
                        "LdA superior": round(e.mean() + 1.96 * e.std(ddof=1), 2),
                        "Dentro de ±5 lpm (%)": round(100 * np.mean(np.abs(e) <= 5), 1)})
    import pandas as pd
    with pd.ExcelWriter(os.path.join(AQUI, "resultados_garmin_RIP01.xlsx"), engine="openpyxl") as wr:
        pd.DataFrame(filas).to_excel(wr, sheet_name="Lecturas", index=False)
        pd.DataFrame(resumen).to_excel(wr, sheet_name="Resumen", index=False)
    print(pd.DataFrame(resumen).to_string(index=False))


if __name__ == "__main__":
    main()
