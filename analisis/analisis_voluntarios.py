"""
SOMA - Análisis de las sesiones con voluntarios (reporte final)
================================================================
Lee las carpetas de Documentos\\SOMA\\sesiones\\sesion_V0X_* (datos crudos
guardados por SOMA v0.5) y genera, en esta carpeta (analisis\\):

  figuras\\fig*.png          figuras a 300 dpi para el artículo y el póster
  resultados_voluntarios.xlsx   todas las tablas (una hoja por análisis)
  resumen_hallazgos.txt      números clave en texto

Se usa el mismo procesamiento de SOMA (soma/procesamiento.py): Butterworth
0,5-40 Hz de fase cero + Pan-Tompkins + exclusión de R-R (±20 % de la mediana
local, 300-2000 ms). Nada se modifica en los datos originales.

Uso (desde la carpeta SOMA):   python analisis\\analisis_voluntarios.py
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
from scipy.signal import find_peaks

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
sys.path.insert(0, RAIZ)
from soma import config as C                                   # noqa: E402
from soma.procesamiento import (filtrar_ecg, detectar_picos_r,   # noqa: E402
                                metricas_segmento, gsr_tonico)

FS = C.FS
REF_GSR = 1900.0                   # calibración usada en las 5 sesiones (26/11/2026)
CARPETA_SES = os.path.join(RAIZ, "sesiones")
CARPETA_FIG = os.path.join(AQUI, "figuras")
os.makedirs(CARPETA_FIG, exist_ok=True)

# Grupos y datos (sin nombres). Edad: 20-25 años.
VOLUNTARIOS = {
    "V01": {"sexo": "F", "grupo": "Reposo"},
    "V02": {"sexo": "M", "grupo": "Reposo"},
    "V03": {"sexo": "F", "grupo": "Ansiedad espontánea"},
    "V04": {"sexo": "M", "grupo": "Estrés inducido"},
    "V05": {"sexo": "F", "grupo": "Estrés inducido"},
}
# Corrección documentada (V04): "fin estrés" se marcó ~2 min tarde (609 s).
# Inicio inferido del salto del GSR (+11 % a los 320 s, al iniciar el protocolo);
# fin = cambio de fase a la técnica (497 s). No se modifican los datos.
# V04 y V05: SOMA marcó "cargador detectado" (el aviso se activa si se ve en cualquier
# momento). Según el operador, el cargador estuvo conectado solo unos segundos al
# inicio, antes del protocolo; toda la medición se hizo a batería.
CARGADOR_SOLO_AL_INICIO = ("V04", "V05")
CORRECCIONES = {"V04": "Estrés: 317-497 s (inicio inferido del GSR; 'fin estrés' marcado tarde, 609 s)"}

# Clasificación de eventos marcados por el operador
EMOCIONALES = ("anx", "ansiedad", "nerviosismo", "estrés", "estres")
FISICOS = ("resp", "mov", "tos")
EXCLUIDOS = ("fin estres", "fin estrés", "evento")

# ---- estilo de figuras (paleta de referencia validada; IEEE: 1 columna = 3,5 in) ----
AZUL, NARANJA, AQUA, AMARILLO = "#2a78d6", "#eb6834", "#1baf7a", "#eda100"
TINTA, TINTA2, MUTED, GRILLA, EJE = "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"
F_ANTES, F_TEC, F_DESP = "#e6eef9", "#ece8f8", "#e6f4ec"     # franjas de fase (tintes suaves)
plt.rcParams.update({
    "font.family": ["Segoe UI", "DejaVu Sans"], "font.size": 8, "axes.titlesize": 8.5,
    "axes.labelsize": 8, "xtick.labelsize": 7, "ytick.labelsize": 7, "legend.fontsize": 7,
    "axes.edgecolor": EJE, "axes.labelcolor": TINTA2, "xtick.color": MUTED,
    "ytick.color": MUTED, "axes.grid": True, "grid.color": GRILLA, "grid.linewidth": 0.5,
    "axes.spines.top": False, "axes.spines.right": False, "savefig.dpi": 300,
    "savefig.bbox": "tight", "axes.titlelocation": "left", "axes.titlecolor": TINTA,
})


def leer(d, f):
    p = os.path.join(d, f)
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def cargar(d):
    vol = os.path.basename(d).split("_")[1]
    r = leer(d, "resumen.csv")[0]
    ecg = np.array([float(x["ecg"]) for x in leer(d, "ecg.csv")])
    g = np.array([[float(x["tiempo_s"]), float(x["gsr_mV_crudo"])] for x in leer(d, "gsr.csv")])
    rr = np.array([[float(x["tiempo_s"]), float(x["rr_ms"]), int(x["valido"])]
                   for x in leer(d, "rr.csv")])
    comp = {x["metodo"]: x for x in leer(d, "comparacion_detectores.csv")}
    ev = [{"t": float(e["tiempo_s"]), "texto": e["descripcion"], "fase": e["fase"]}
          for e in leer(d, "eventos.csv")]
    ini, fin = float(r["inicio_s"]), float(r["fin_s"])
    fases = {"antes": (ini - float(r["dur_antes_s"]), ini), "durante": (ini, fin),
             "despues": (fin, fin + float(r["dur_despues_s"]))}
    bateria = None
    try:                                         # el PDF anota si se detectó el cargador
        import pymupdf
        txt = "".join(p.get_text() for p in pymupdf.open(os.path.join(d, "reporte_SOMA.pdf")))
        bateria = "Laptop a batería" in txt
    except Exception:
        pass
    return {"vol": vol, "dir": d, "res": r, "ecg": ecg, "gsr_t": g[:, 0],
            "gsr_mv": g[:, 1], "gsr": REF_GSR - g[:, 1], "rr": rr, "comp": comp,
            "eventos": ev, "fases": fases, "bateria": bateria}


def tipo_evento(texto):
    t = texto.lower().strip()
    if any(t.startswith(x) for x in EXCLUIDOS):
        return None
    if any(x in t for x in EMOCIONALES):
        return "Emocional"
    if any(x in t for x in FISICOS):
        return "Físico"
    return None


def fc_instantanea(s):
    v = s["rr"][s["rr"][:, 2] == 1]
    return v[:, 0], 60000.0 / v[:, 1]


def respuesta(s, t0, fc_t, fc):
    """Cambio % del GSR (máx 0-15 s vs media 5 s previos) y de la FC (igual)."""
    t, g = s["gsr_t"], s["gsr"]
    a = g[(t >= t0 - 5) & (t < t0)]
    b = g[(t >= t0) & (t < t0 + 15)]
    fa = fc[(fc_t >= t0 - 5) & (fc_t < t0)]
    fb = fc[(fc_t >= t0) & (fc_t < t0 + 15)]
    if len(a) < 10 or len(b) < 10 or len(fa) < 2 or len(fb) < 2:
        return None
    lat = t[(t >= t0) & (t < t0 + 15)][np.argmax(b)] - t0
    return 100 * (b.max() - a.mean()) / a.mean(), 100 * (fb.max() - fa.mean()) / fa.mean(), lat


def espectro_rr(s, a, b):
    """PSD normalizada del tacograma (interpolado a 4 Hz) entre a y b segundos."""
    v = s["rr"][(s["rr"][:, 0] >= a) & (s["rr"][:, 0] < b) & (s["rr"][:, 2] == 1)]
    ti = np.arange(v[0, 0], v[-1, 0], 0.25)
    yi = np.interp(ti, v[:, 0], v[:, 1])
    yi = yi - np.polyval(np.polyfit(ti, yi, 1), ti)          # quita tendencia lineal
    n = 4096                                                  # relleno de ceros: resolución fina
    f = np.fft.rfftfreq(n, 0.25)
    p = np.abs(np.fft.rfft(yi * np.hanning(len(yi)), n)) ** 2
    return f, p, v


def main():
    sesiones = [cargar(d) for d in sorted(glob.glob(os.path.join(CARPETA_SES, "sesion_V0[1-5]_*")))]
    print("Sesiones:", [s["vol"] for s in sesiones])
    hojas = {}

    # ================= T1: verificación funcional y calidad de señal =================
    t1 = []
    for s in sesiones:
        pt, um = s["comp"]["pan_tompkins"], s["comp"]["umbral"]
        coinc = int(s["comp"]["latidos_coincidentes_50ms"]["latidos"])
        dur = len(s["ecg"]) / FS
        a0, b1 = s["fases"]["antes"][0], s["fases"]["despues"][1]
        rp = s["rr"][(s["rr"][:, 0] >= a0) & (s["rr"][:, 0] < b1)]     # solo protocolo
        tg = s["gsr_t"]
        t1.append({
            "Voluntario": s["vol"], "Duración registro (min)": round(dur / 60, 1),
            "Muestras ECG": len(s["ecg"]), "Fs ECG (Hz)": FS,
            "Lecturas GSR": len(tg), "Fs GSR (lect/s)": round(len(tg) / (tg[-1] - tg[0]), 2),
            "Latidos (Pan-Tompkins)": int(pt["latidos"]), "Latidos (umbral)": int(um["latidos"]),
            "Coincidencia PT-umbral (%)": round(100 * coinc / int(pt["latidos"]), 1),
            "R-R válidos en protocolo (%)": round(100 * rp[:, 2].mean(), 1),
            "GSR con contacto (%)": round(100 * (s["gsr"] >= C.GSR_NIVEL_MIN_CONTACTO).mean(), 1),
            "GSR saturado (lecturas)": int((np.abs(s["gsr_mv"]) >= C.GSR_SATURACION_MV).sum()),
            "Laptop a batería": ("Sí (cargador solo al inicio, antes del protocolo)"
                                 if s["vol"] in CARGADOR_SOLO_AL_INICIO else
                                 {True: "Sí", False: "No", None: "?"}[s["bateria"]]),
            "Guía visual": s["res"]["guia_visual"],
        })
    hojas["T1 Calidad de señal"] = t1

    # ================= T2: indicadores por fase =================
    t2 = []
    for s in sesiones:
        fila = {"Voluntario": s["vol"], "Sexo": VOLUNTARIOS[s["vol"]]["sexo"],
                "Grupo": VOLUNTARIOS[s["vol"]]["grupo"]}
        for nom, (a, b) in s["fases"].items():
            fc, rmssd, sdnn = metricas_segmento(s["ecg"], int(a * FS), int(b * FS))
            t, g = s["gsr_t"], s["gsr"]
            gm = g[(t >= a) & (t < b)].mean()
            fila.update({f"FC {nom} (lpm)": fc, f"RMSSD {nom} (ms)": rmssd,
                         f"SDNN {nom} (ms)": sdnn, f"GSR {nom} (u.r.)": gm})
        for k in ("FC", "RMSSD", "SDNN", "GSR"):
            u = {"FC": "lpm", "RMSSD": "ms", "SDNN": "ms", "GSR": "u.r."}[k]
            a_, d_ = fila[f"{k} antes ({u})"], fila[f"{k} despues ({u})"]
            du = fila[f"{k} durante ({u})"]
            fila[f"Δ{k} durante vs antes (%)"] = 100 * (du - a_) / a_
            fila[f"Δ{k} después vs antes (%)"] = 100 * (d_ - a_) / a_
        t2.append({k: (round(v, 1) if isinstance(v, float) else v) for k, v in fila.items()})
    hojas["T2 Indicadores por fase"] = t2

    # ================= T3: oscilación R-R (seguimiento del ritmo guiado) =================
    t3, espectros = [], {"antes": [], "durante": [], "despues": []}
    for s in sesiones:
        fila = {"Voluntario": s["vol"]}
        for nom, (a, b) in s["fases"].items():
            f, p, v = espectro_rr(s, a, b)
            sel = (f >= 0.04) & (f <= 0.40)
            fpk = f[sel][np.argmax(p[sel])]
            potencia_01 = p[(f >= 0.08) & (f <= 0.12)].sum() / p[sel].sum()
            espectros[nom].append((f, p / p[sel].max()))
            fila.update({f"Frec. dominante {nom} (resp/min)": round(60 * fpk, 1),
                         f"Potencia 0,08-0,12 Hz {nom} (%)": round(100 * potencia_01, 1),
                         f"Rango R-R {nom} (ms)": round(float(np.ptp(v[:, 1])), 0)})
        t3.append(fila)
    hojas["T3 Oscilación R-R"] = t3

    # ================= T4: respuesta a eventos vs. fluctuación basal =================
    t4, nulos_g, nulos_f = [], [], []
    rng = np.random.default_rng(2026)
    for s in sesiones:
        fc_t, fc = fc_instantanea(s)
        for e in s["eventos"]:
            tipo = tipo_evento(e["texto"])
            r = respuesta(s, e["t"], fc_t, fc)
            if r is None:
                continue
            t4.append({"Voluntario": s["vol"], "Evento": e["texto"], "Tiempo (s)": round(e["t"], 1),
                       "Fase": e["fase"], "Tipo": tipo or "Excluido",
                       "ΔGSR (%)": round(r[0], 1), "ΔFC (%)": round(r[1], 1),
                       "Latencia pico GSR (s)": round(r[2], 1)})
        # referencia: el mismo cálculo en 200 instantes al azar lejos de eventos (±30 s)
        tev = np.array([e["t"] for e in s["eventos"]])
        cand = np.arange(20, s["gsr_t"][-1] - 20, 1.0)
        cand = cand[np.all(np.abs(cand[:, None] - tev[None, :]) > 30, axis=1)] if len(tev) else cand
        for t0 in rng.choice(cand, size=min(200, len(cand)), replace=False):
            r = respuesta(s, t0, fc_t, fc)
            if r is not None:
                nulos_g.append(r[0]); nulos_f.append(r[1])
    nulos_g, nulos_f = np.array(nulos_g), np.array(nulos_f)
    hojas["T4 Respuesta a eventos"] = t4
    ref = {"ΔGSR mediana azar (%)": np.median(nulos_g), "ΔGSR p95 azar (%)": np.percentile(nulos_g, 95),
           "ΔFC mediana azar (%)": np.median(nulos_f), "ΔFC p95 azar (%)": np.percentile(nulos_f, 95),
           "n instantes al azar": len(nulos_g)}
    hojas["T4b Referencia al azar"] = [{k: round(float(v), 2) for k, v in ref.items()}]

    # ================= T5: actividad electrodérmica espontánea en la línea base =================
    t5 = []
    for s in sesiones:
        a, b = s["fases"]["antes"]
        t, g = s["gsr_t"], s["gsr"]
        m = (t >= a) & (t < b)
        sm = np.convolve(g[m], np.ones(10) / 10, mode="same")[5:-5]
        pk, _ = find_peaks(sm, prominence=0.01 * np.median(sm), distance=30)
        fc_t, fc = fc_instantanea(s)
        mf = (fc_t >= a) & (fc_t < b)
        t5.append({"Voluntario": s["vol"], "Grupo": VOLUNTARIOS[s["vol"]]["grupo"],
                   "SCR espontáneas (n/min)": round(len(pk) / ((b - a) / 60), 1),
                   "FC media línea base (lpm)": round(float(fc[mf].mean()), 1),
                   "DE FC línea base (lpm)": round(float(fc[mf].std(ddof=1)), 1)})
    hojas["T5 SCR espontáneas"] = t5

    # ================= T6: descriptiva (media ± DE, n = 5) =================
    t6 = []
    for k in ("FC", "RMSSD", "SDNN", "GSR"):
        for cmp_ in ("durante vs antes", "después vs antes"):
            vals = np.array([f[f"Δ{k} {cmp_} (%)"] for f in t2])
            fav = {"FC": vals < 0, "RMSSD": vals > 0, "SDNN": vals > 0, "GSR": vals < 0}[k]
            t6.append({"Indicador": k, "Comparación": cmp_, "Media (%)": round(vals.mean(), 1),
                       "DE (%)": round(vals.std(ddof=1), 1), "Mín (%)": round(vals.min(), 1),
                       "Máx (%)": round(vals.max(), 1),
                       "Voluntarios en dirección de relajación": f"{int(fav.sum())}/5"})
    hojas["T6 Descriptiva"] = t6
    hojas["Notas"] = [{"Nota": n} for n in [
        "Datos crudos de SOMA v0.5; procesamiento idéntico al de la aplicación.",
        f"GSR en unidades relativas: nivel = {REF_GSR:.0f} mV (referencia sin contacto) - voltaje.",
        "Limitación: GSR y ECG comparten tierra; valores absolutos de GSR no comparables entre personas.",
        "Dirección de relajación: ↓FC, ↑RMSSD, ↑SDNN, ↓GSR.",
        "Respuesta a eventos: máximo 0-15 s tras el evento vs media 5 s previos; "
        "referencia = mismo cálculo en instantes al azar a >30 s de cualquier evento.",
        "SCR espontáneas: picos con prominencia ≥1 % del nivel, separados ≥3 s (media móvil 1 s).",
        CORRECCIONES["V04"],
        "V04 y V05: SOMA registró el cargador en algún momento; según el operador se conectó "
        "solo unos segundos al inicio, antes del protocolo (medición a batería).",
    ]]

    guardar_excel(hojas)
    figuras(sesiones, t2, t3, t4, ref, t5, espectros)
    escribir_resumen(t1, t2, t3, t4, ref, t5, t6)


def guardar_excel(hojas):
    ruta = os.path.join(AQUI, "resultados_voluntarios.xlsx")
    try:
        import pandas as pd
        with pd.ExcelWriter(ruta, engine="openpyxl") as w:
            for nombre, filas in hojas.items():
                pd.DataFrame(filas).to_excel(w, sheet_name=nombre[:31], index=False)
        print("Excel:", ruta)
    except ImportError:
        for nombre, filas in hojas.items():                 # respaldo: un CSV por tabla
            p = os.path.join(AQUI, re.sub(r"[^\w]+", "_", nombre) + ".csv")
            with open(p, "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.DictWriter(fh, fieldnames=list(filas[0]))
                w.writeheader(); w.writerows(filas)
        print("Sin pandas/openpyxl: tablas guardadas como CSV")


def _fases(ax, s, escala=1.0):
    for (a, b), col in zip(s["fases"].values(), (F_ANTES, F_TEC, F_DESP)):
        ax.axvspan(a / escala, b / escala, color=col, lw=0, zorder=0)


def _eventos(ax, s, escala=1.0):
    for k, e in enumerate(s["eventos"], 1):
        ax.axvline(e["t"] / escala, color=MUTED, ls=(0, (2, 2)), lw=0.8, zorder=1)


def figuras(sesiones, t2, t3, t4, ref, t5, espectros):
    S = {s["vol"]: s for s in sesiones}

    # ---- Fig. A: procesamiento del ECG (V01, 6 s de línea base) ----
    s = S["V01"]
    a = int((s["fases"]["antes"][0] + 30) * FS); b = a + int(6 * FS)
    m = int(C.MARGEN_FILTRO_S * FS)
    crudo = s["ecg"][a:b]
    filt = filtrar_ecg(s["ecg"][a - m:b + m])[m:-m]
    pk = detectar_picos_r(filtrar_ecg(s["ecg"][a - m:b + m]))
    pk = pk[(pk >= m) & (pk < m + (b - a))] - m
    t = np.arange(len(crudo)) / FS
    fig, ax = plt.subplots(2, 1, figsize=(3.5, 2.6), sharex=True)
    ax[0].plot(t, crudo / 1000, color=MUTED, lw=0.8)
    ax[0].set_title("(a) ECG crudo (MAX30001, 128 Hz)")
    ax[0].set_ylabel("Cuentas ×10³")
    ax[1].plot(t, filt / 1000, color=AZUL, lw=0.9)
    ax[1].plot(t[pk], filt[pk] / 1000, "o", ms=3.5, color=NARANJA, mec="white", mew=0.6,
               label="Pico R (Pan-Tompkins)")
    ax[1].set_title("(b) Butterworth 0,5–40 Hz, fase cero")
    ax[1].set_ylabel("Cuentas ×10³"); ax[1].set_xlabel("Tiempo (s)")
    ax[1].legend(loc="upper center", bbox_to_anchor=(0.5, -0.52), frameon=False)
    fig.tight_layout(); fig.savefig(os.path.join(CARPETA_FIG, "figA_procesamiento_ecg.png")); plt.close(fig)

    # ---- Fig. B: sesión representativa (V03): tacograma + GSR con fases y eventos ----
    s = S["V03"]
    fig, ax = plt.subplots(2, 1, figsize=(7.16, 3.6), sharex=True)
    v = s["rr"][s["rr"][:, 2] == 1]; x = s["rr"][s["rr"][:, 2] == 0]
    for k in range(2):
        _fases(ax[k], s, 60); _eventos(ax[k], s, 60)
    ax[0].plot(v[:, 0] / 60, v[:, 1], color=AZUL, lw=0.8)
    ax[0].plot(x[:, 0] / 60, np.clip(x[:, 1], 400, 1300), "x", color=MUTED, ms=4, label="R-R excluido")
    ax[0].set_ylabel("Intervalo R-R (ms)"); ax[0].set_ylim(500, 1200)
    ax[0].set_title("(a) Tacograma R-R")
    ax[0].legend(loc="upper left", frameon=False)
    tt, ton = gsr_tonico(np.column_stack([s["gsr_t"] * FS, s["gsr_mv"]]))
    ax[1].plot(s["gsr_t"] / 60, s["gsr"], color="#b9b8b1", lw=0.5, label="GSR (10 lect/s)")
    ax[1].plot(tt / 60, ton, color=AQUA, lw=1.6, label="Nivel tónico (mediana 15 s)")
    ax[1].set_ylabel("GSR (u.r.)"); ax[1].set_xlabel("Tiempo (min)")
    ax[1].set_title("(b) Actividad electrodérmica")
    lo, hi = s["gsr"].min(), s["gsr"].max()
    ax[1].set_ylim(lo - 0.45 * (hi - lo), hi + 0.05 * (hi - lo))
    ax[1].legend(loc="lower right", frameon=False, ncol=2)
    for nom, (a_, b_) in s["fases"].items():
        ax[0].text((a_ + b_) / 2 / 60, 1185, {"antes": "Línea base", "durante": "Técnica (guía 6 resp/min)",
                   "despues": "Recuperación"}[nom], ha="center", va="top", fontsize=7, color=TINTA2)
    for k, e in enumerate(s["eventos"], 1):          # número de evento al pie del tacograma
        ax[0].text(e["t"] / 60 + 0.08, 515, f"{k}", ha="left", va="bottom", fontsize=6.5, color=TINTA2)
    fig.tight_layout(); fig.savefig(os.path.join(CARPETA_FIG, "figB_sesion_V03.png")); plt.close(fig)

    # ---- Fig. C: espectro del tacograma (promedio n = 5), línea base vs técnica ----
    fig, ax = plt.subplots(figsize=(3.5, 2.2))
    for nom, col, et in (("antes", MUTED, "Línea base"), ("durante", AZUL, "Técnica guiada")):
        f = espectros[nom][0][0]
        p = np.mean([e[1] for e in espectros[nom]], axis=0)
        ax.plot(f, p, color=col, lw=1.5 if nom == "durante" else 1.2, label=et)
    ax.axvline(0.1, color=NARANJA, ls=(0, (3, 2)), lw=1)
    ax.text(0.104, 0.97, "Ritmo de la guía\n0,1 Hz (6 resp/min)", transform=ax.get_xaxis_transform(),
            va="top", fontsize=6.5, color=TINTA2)
    ax.set_xlim(0.02, 0.4); ax.set_ylim(0, None)
    ax.set_xlabel("Frecuencia (Hz)"); ax.set_ylabel("PSD normalizada (u.a.)")
    ax.set_title("Espectro del tacograma, promedio n = 5")
    ax.legend(loc="upper right", frameon=False)
    fig.tight_layout(); fig.savefig(os.path.join(CARPETA_FIG, "figC_espectro_rr.png")); plt.close(fig)

    # ---- Fig. D: Δ% por voluntario (durante y después vs. antes), 4 indicadores ----
    fig, axs = plt.subplots(1, 4, figsize=(7.16, 2.3), sharey=False)
    vols = [f["Voluntario"] for f in t2]
    xx = np.arange(len(vols)); w = 0.36
    for ax, k in zip(axs, ("FC", "RMSSD", "SDNN", "GSR")):
        d1 = [f[f"Δ{k} durante vs antes (%)"] for f in t2]
        d2 = [f[f"Δ{k} después vs antes (%)"] for f in t2]
        ax.bar(xx - w / 2 - 0.01, d1, w, color=AZUL, label="Técnica vs línea base")
        ax.bar(xx + w / 2 + 0.01, d2, w, color=NARANJA, label="Recuperación vs línea base")
        ax.axhline(0, color=EJE, lw=0.8)
        ax.set_xticks(xx, vols, rotation=0); ax.grid(axis="x", visible=False)
        ax.set_title({"FC": "FC", "RMSSD": "RMSSD", "SDNN": "SDNN", "GSR": "GSR"}[k] + "  " +
                     {"FC": "(↓ relajación)", "RMSSD": "(↑ relajación)", "SDNN": "(↑ relajación)",
                      "GSR": "(↓ relajación)"}[k], fontsize=8)
    axs[0].set_ylabel("Cambio (%)")
    h, l = axs[0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=2, frameon=False, bbox_to_anchor=(0.5, 1.06))
    fig.tight_layout(); fig.savefig(os.path.join(CARPETA_FIG, "figD_cambios_por_voluntario.png")); plt.close(fig)

    # ---- Fig. E: respuesta a eventos: ΔGSR vs ΔFC ----
    fig, ax = plt.subplots(figsize=(3.5, 2.6))
    ax.axhline(ref["ΔFC p95 azar (%)"], color=MUTED, ls=(0, (3, 2)), lw=0.9, zorder=1)
    ax.axvline(ref["ΔGSR p95 azar (%)"], color=MUTED, ls=(0, (3, 2)), lw=0.9, zorder=1)
    for tipo, col, mk in (("Emocional", NARANJA, "o"), ("Físico", AZUL, "s")):
        pts = [(e["ΔGSR (%)"], e["ΔFC (%)"]) for e in t4 if e["Tipo"] == tipo]
        if pts:
            p = np.array(pts)
            ax.scatter(p[:, 0], p[:, 1], s=26, color=col, marker=mk, edgecolor="white",
                       linewidth=0.8, label=f"{tipo} (n = {len(p)})", zorder=3)
    ax.text(ref["ΔGSR p95 azar (%)"] - 0.15, 24.5, "p95 al azar (GSR)", fontsize=6.5, color=MUTED,
            ha="right", va="top")
    ax.text(11.9, ref["ΔFC p95 azar (%)"] + 0.5, "p95 al azar (FC)", fontsize=6.5, color=MUTED, ha="right")
    ax.set_xlabel("ΔGSR tras el evento (%)"); ax.set_ylabel("ΔFC tras el evento (%)")
    ax.set_xlim(0, 12); ax.set_ylim(0, 25)
    ax.set_title("Respuesta a eventos marcados por el operador")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.22), ncol=2, frameon=False)
    fig.tight_layout(); fig.savefig(os.path.join(CARPETA_FIG, "figE_eventos_gsr_vs_fc.png")); plt.close(fig)

    # ---- Fig. F: SCR espontáneas vs FC en la línea base ----
    fig, ax = plt.subplots(figsize=(3.5, 2.2))
    for f in t5:
        ax.scatter(f["FC media línea base (lpm)"], f["SCR espontáneas (n/min)"], s=30, color=AQUA,
                   edgecolor="white", linewidth=0.8, zorder=3)
        ax.annotate(f'{f["Voluntario"]} · {f["Grupo"].lower()}', (f["FC media línea base (lpm)"],
                    f["SCR espontáneas (n/min)"]), xytext=(5, 0), textcoords="offset points",
                    va="center", fontsize=6.5, color=TINTA2)
    ax.set_xlabel("FC media en línea base (lpm)"); ax.set_ylabel("SCR espontáneas (n/min)")
    ax.set_title("Actividad electrodérmica vs FC en reposo")
    ax.set_xlim(66, 84); ax.set_ylim(0, None)
    fig.tight_layout(); fig.savefig(os.path.join(CARPETA_FIG, "figF_scr_vs_fc.png")); plt.close(fig)
    print("Figuras en:", CARPETA_FIG)


def escribir_resumen(t1, t2, t3, t4, ref, t5, t6):
    L = []
    w = L.append
    w("SOMA - Resumen de hallazgos (5 voluntarios, 26/11/2026)\n")
    w("Calidad de señal:")
    for f in t1:
        w(f"  {f['Voluntario']}: {f['Duración registro (min)']} min, {f['Latidos (Pan-Tompkins)']} latidos, "
          f"R-R válidos protocolo {f['R-R válidos en protocolo (%)']} %, coincidencia PT-umbral "
          f"{f['Coincidencia PT-umbral (%)']} %, GSR {f['Fs GSR (lect/s)']} lect/s, contacto "
          f"{f['GSR con contacto (%)']} %, saturado {f['GSR saturado (lecturas)']}, batería {f['Laptop a batería']}")
    w("\nOscilación R-R (frecuencia dominante, resp/min) y potencia 0,08-0,12 Hz:")
    for f in t3:
        w(f"  {f['Voluntario']}: base {f['Frec. dominante antes (resp/min)']} ({f['Potencia 0,08-0,12 Hz antes (%)']} %), "
          f"técnica {f['Frec. dominante durante (resp/min)']} ({f['Potencia 0,08-0,12 Hz durante (%)']} %), "
          f"recup {f['Frec. dominante despues (resp/min)']}")
    w("\nIndicadores (Δ% durante / después vs antes):")
    for f in t2:
        w(f"  {f['Voluntario']} ({f['Grupo']}): FC {f['ΔFC durante vs antes (%)']}/{f['ΔFC después vs antes (%)']}, "
          f"RMSSD {f['ΔRMSSD durante vs antes (%)']}/{f['ΔRMSSD después vs antes (%)']}, "
          f"SDNN {f['ΔSDNN durante vs antes (%)']}/{f['ΔSDNN después vs antes (%)']}, "
          f"GSR {f['ΔGSR durante vs antes (%)']}/{f['ΔGSR después vs antes (%)']}")
    w("\nDescriptiva (media ± DE, n = 5):")
    for f in t6:
        w(f"  {f['Indicador']} {f['Comparación']}: {f['Media (%)']} ± {f['DE (%)']} % "
          f"[{f['Mín (%)']}, {f['Máx (%)']}], en dirección de relajación {f['Voluntarios en dirección de relajación']}")
    w("\nRespuesta a eventos (referencia al azar: ΔGSR p95 = %.1f %%, ΔFC p95 = %.1f %%, n = %d):"
      % (ref["ΔGSR p95 azar (%)"], ref["ΔFC p95 azar (%)"], ref["n instantes al azar"]))
    for tipo in ("Emocional", "Físico"):
        ev = [e for e in t4 if e["Tipo"] == tipo]
        if ev:
            g = np.array([e["ΔGSR (%)"] for e in ev]); fc = np.array([e["ΔFC (%)"] for e in ev])
            w(f"  {tipo} (n={len(ev)}): ΔGSR mediana {np.median(g):.1f} % ({(g > ref['ΔGSR p95 azar (%)']).sum()}/{len(ev)} sobre p95), "
              f"ΔFC mediana {np.median(fc):.1f} % ({(fc > ref['ΔFC p95 azar (%)']).sum()}/{len(ev)} sobre p95)")
    w("\nSCR espontáneas en línea base:")
    for f in t5:
        w(f"  {f['Voluntario']} ({f['Grupo']}): {f['SCR espontáneas (n/min)']} /min, FC {f['FC media línea base (lpm)']} lpm")
    txt = "\n".join(L)
    with open(os.path.join(AQUI, "resumen_hallazgos.txt"), "w", encoding="utf-8") as fh:
        fh.write(txt + "\n")
    print(txt)


if __name__ == "__main__":
    main()
