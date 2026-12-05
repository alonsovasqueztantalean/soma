"""
Guardado de la sesion: ecg.csv (con la fase de cada muestra), rr.csv,
resumen.csv, gsr.csv (si hay datos del tinyGSR), comparacion_detectores.csv,
eventos.csv (si se marcaron eventos), tacograma.png y reporte_SOMA.pdf.
v0.5: el PDF agrega la comparacion Pan-Tompkins vs. umbral, la calibracion
del GSR usada y si se detecto el cargador conectado durante la sesion.
"""
import csv
import os

import numpy as np
from matplotlib.figure import Figure
from matplotlib.patches import Patch
from matplotlib.backends.backend_pdf import PdfPages

from .config import (FS, VENTANA_ANALISIS_S, MORADO, GRIS, AZUL, ROJO, VERDE, AMBAR, GSR_UNIDAD,
                     AVISO_NO_DIAGNOSTICO, VERSION, DETECTOR_R)
from .procesamiento import (detectar_picos_r, analizar_rr, metricas, fmt, fmt_pct,
                            filtrar_ecg, DESCRIPCION_FILTRO, DESCRIPCION_DETECTOR,
                            gsr_nivel, gsr_hay_contacto, gsr_tonico, comparar_detectores)
from . import calibracion

AVISO_DEMO = "MODO DEMOSTRACIÓN: datos de un ECG grabado, no corresponden a un paciente en vivo."


def guardar_datos(sesion, x, gsr):
    """Escribe los CSV y el tacograma. Devuelve (t_rr, rr, validos) o None si no hay datos."""
    if len(x) < 10:
        return None
    carpeta = sesion.carpeta
    os.makedirs(carpeta, exist_ok=True)
    fase = sesion.fase_de_muestras(len(x))
    xf = filtrar_ecg(x)          # se guardan ambas: la cruda y la filtrada
    with open(os.path.join(carpeta, "ecg.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["muestra", "tiempo_s", "ecg", "ecg_filtrado", "fase"])
        for i, (v, vf, fa) in enumerate(zip(x, xf, fase)):
            w.writerow([i, f"{i / FS:.4f}", v, f"{vf:.2f}", fa])
    picos = detectar_picos_r(xf)
    t_rr, rr, v = analizar_rr(picos)
    with open(os.path.join(carpeta, "rr.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["tiempo_s", "rr_ms", "valido"])
        for a, b, c in zip(t_rr, rr, v):
            w.writerow([f"{a:.3f}", f"{b:.1f}", int(c)])
    if len(gsr):
        with open(os.path.join(carpeta, "gsr.csv"), "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["tiempo_s", "gsr_mV_crudo", f"gsr_nivel_{GSR_UNIDAD}", "contacto"])
            niveles = gsr_nivel(gsr[:, 1])
            contacto = gsr_hay_contacto(niveles)
            for (n, g), nv, ok in zip(gsr, niveles, contacto):
                w.writerow([f"{n / FS:.3f}", f"{g:.1f}", f"{nv:.1f}", "si" if ok else "no"])
    with open(os.path.join(carpeta, "resumen.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["voluntario", "intervencion", "tecnica", "modo", "completo", "inicio_s",
                    "fin_s", "dur_antes_s", "dur_tecnica_s", "dur_despues_s", "fc_antes", "fc_durante",
                    "fc_despues", "delta_fc_%", "rmssd_antes", "rmssd_durante",
                    "rmssd_despues", "delta_rmssd_%", "gsr_antes", "gsr_durante",
                    "gsr_despues", "delta_gsr_%", "guia_visual"])
        for k, iv in enumerate(sesion.intervenciones, 1):
            if iv["resumen"] is None:
                sesion.calcular_resumen(x, iv, gsr=gsr)
            r = iv["resumen"]
            w.writerow([sesion.voluntario or "", k, iv["tecnica"], _modo(iv),
                        "si" if iv.get("completo", True) else "no",
                        f"{iv['ini'] / FS:.1f}", f"{iv['fin'] / FS:.1f}",
                        f"{r['dur_antes_s']:.1f}", f"{r['dur_tecnica_s']:.1f}",
                        f"{r['dur_despues_s']:.1f}",
                        fmt(r["antes"][0], 1), fmt(r["durante"][0], 1), fmt(r["despues"][0], 1),
                        fmt(r["delta_fc"], 1), fmt(r["antes"][1], 1), fmt(r["durante"][1], 1),
                        fmt(r["despues"][1], 1), fmt(r["delta_rmssd"], 1),
                        fmt(r["gsr"][0], 1), fmt(r["gsr"][1], 1), fmt(r["gsr"][2], 1),
                        fmt(r["delta_gsr"], 1), iv.get("guia", "")])
    comp = comparar_detectores(x)
    with open(os.path.join(carpeta, "comparacion_detectores.csv"), "w", newline="",
              encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["metodo", "latidos", "rr_validos", "rr_excluidos", "fc_lpm", "rmssd_ms",
                    "sdnn_ms"])
        for metodo in ("pan_tompkins", "umbral"):
            c = comp[metodo]
            w.writerow([metodo, c["latidos"], c["rr_validos"], c["rr_excluidos"],
                        fmt(c["fc"], 1), fmt(c["rmssd"], 1), fmt(c["sdnn"], 1)])
        w.writerow(["latidos_coincidentes_50ms", comp["coinciden"], "", "", "", "", ""])
    sesion.comparacion = comp
    if sesion.eventos:
        with open(os.path.join(carpeta, "eventos.csv"), "w", newline="",
                  encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["evento", "tiempo_s", "tiempo_min", "fase", "descripcion"])
            for k, ev in enumerate(sesion.eventos, 1):
                w.writerow([k, f"{ev['n'] / FS:.1f}", f"{ev['n'] / FS / 60:.2f}",
                            sesion.fase_de_muestra(ev["n"]), ev["texto"]])
    fig_t = figura_tacograma(sesion, t_rr, rr, v)
    fig_t.savefig(os.path.join(carpeta, "tacograma.png"), dpi=200)
    return t_rr, rr, v


def _modo(iv):
    return f"protocolo {iv['protocolo']}" if iv.get("protocolo") else "manual"


def _sombrear_fases(ax, sesion, escala=1.0):
    """Franjas de color de las fases. escala: 1 = eje en segundos, 60 = en minutos."""
    n = int(VENTANA_ANALISIS_S * FS)
    for iv in sesion.intervenciones:
        i0, i1 = iv["ini"] / FS / escala, iv["fin"] / FS / escala
        na = iv.get("n_antes", n) / FS / escala
        nd = iv.get("n_despues", n) / FS / escala
        ax.axvspan(max(0, i0 - na), i0, color="#9bb7d9", alpha=0.25, lw=0)
        ax.axvspan(i0, i1, color=MORADO, alpha=0.15, lw=0)
        if nd > 0:
            ax.axvspan(i1, i1 + nd, color="#8fc7a3", alpha=0.25, lw=0)
    dibujar_eventos(ax, getattr(sesion, "eventos", []), escala)


def dibujar_eventos(ax, eventos, escala=1.0, tam=8):
    """
    Linea vertical punteada con su numero arriba por cada evento marcado.
    escala: 1 = eje en segundos, 60 = en minutos. Devuelve los objetos dibujados
    (la ventana los usa para borrarlos y redibujarlos).
    """
    dibujos = []
    for k, ev in enumerate(eventos, 1):
        t = ev["n"] / FS / escala
        dibujos.append(ax.axvline(t, color=AMBAR, ls="--", lw=1.2, zorder=3))
        dibujos.append(ax.text(t, 0.02, f" {k}", transform=ax.get_xaxis_transform(),
                               color=AMBAR, fontsize=tam, fontweight="bold",
                               ha="left", va="bottom", zorder=4))
    return dibujos


def _dibujar_tacograma(ax, sesion, t_rr, rr, v, chico=False):
    """Tacograma con fases, intervalos excluidos (X rojas) y leyenda.
    Se usa igual en tacograma.png y en el PDF (chico=True: letras y puntos mas pequenos)."""
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    _sombrear_fases(ax, sesion)
    if len(rr):
        ax.plot(t_rr[v], rr[v], color=AZUL, lw=1.2 if chico else 1.5, marker="o",
                ms=2 if chico else 3, label="Intervalos R-R")
        if (~v).any():
            ax.plot(t_rr[~v], rr[~v], "x", color=ROJO, ms=6 if chico else 8, mew=1.6 if chico else 2,
                    label="Excluidos")
    h, l = ax.get_legend_handles_labels()
    if sesion.intervenciones:
        h += [Patch(color="#9bb7d9", alpha=.5), Patch(color=MORADO, alpha=.3),
              Patch(color="#8fc7a3", alpha=.5)]
        l += ["Antes", "Técnica", "Después"]
    if h:
        ax.legend(h, l, loc="lower right", bbox_to_anchor=(1, 1), ncol=len(l), frameon=False,
                  fontsize=7 if chico else 8, handlelength=1.5 if chico else 2,
                  columnspacing=1.0 if chico else 2)
    fs = 9 if chico else None
    ax.set_xlabel("Tiempo (s)", fontsize=fs); ax.set_ylabel("Intervalo R-R (ms)", fontsize=fs)
    ax.grid(axis="y", alpha=0.25)
    ax.set_title("Tacograma R-R de la sesión", loc="left", fontsize=9 if chico else 11,
                 pad=18 if chico else 22)


def figura_tacograma(sesion, t_rr, rr, v):
    fig = Figure(figsize=(9, 3.2))
    _dibujar_tacograma(fig.add_subplot(111), sesion, t_rr, rr, v)
    fig.tight_layout()
    return fig


def _grafica_gsr(ax, sesion, x, gsr):
    """Nivel tonico del GSR de toda la sesion, con las fases y el cambio % escrito."""
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    _sombrear_fases(ax, sesion, escala=60)
    t, tonico = gsr_tonico(gsr)
    ax.plot(t / 60, tonico, color="#2e7d4f", lw=1.8)
    ax.set_xlim(0, max(len(x) / FS / 60, 0.1))
    ax.set_title(f"GSR – nivel tónico de activación ({GSR_UNIDAD}; más alto = más activación)",
                 fontsize=9, loc="left")
    ax.set_xlabel("Tiempo (min)", fontsize=9)
    ax.set_ylabel(GSR_UNIDAD, fontsize=9)
    ax.grid(axis="y", alpha=0.25)
    for k, iv in enumerate(sesion.intervenciones, 1):
        d = (iv["resumen"] or {}).get("delta_gsr", np.nan)
        if np.isnan(d):
            continue
        ax.annotate(f"Int. {k}: {fmt_pct(d)}\n(después vs. antes)",
                    xy=((iv["fin"] + iv.get("n_despues", 0) / 2) / FS / 60, 0.97),
                    xycoords=("data", "axes fraction"), ha="center", va="top", fontsize=8,
                    color=MORADO, fontweight="bold")


def exportar_pdf(sesion, x, gsr):
    """Guarda los datos y genera reporte_SOMA.pdf. Devuelve la ruta o None si no hay datos."""
    datos = guardar_datos(sesion, x, gsr)
    if datos is None:
        return None
    t_rr, rr, v = datos
    ruta = os.path.join(sesion.carpeta, "reporte_SOMA.pdf")
    with PdfPages(ruta) as pdf:
        hoja = Figure(figsize=(8.27, 11.69))
        hoja.text(0.08, 0.95, "SOMA", fontsize=26, fontweight="bold", color=MORADO)
        hoja.text(0.08, 0.925, f"Reporte de sesión - respuesta autonómica (SOMA v{VERSION})",
                  fontsize=13)
        vol = f"Voluntario: {sesion.voluntario}     " if sesion.voluntario else ""
        hoja.text(0.08, 0.905, vol + "Fecha: " + sesion.inicio.strftime("%d/%m/%Y %H:%M") +
                  f"     Duración del registro: {len(x) / FS / 60:.1f} min", fontsize=10,
                  color=GRIS)
        fc, rmssd, sdnn = metricas(rr, v) if len(rr) else (np.nan,) * 3
        hoja.text(0.08, 0.875, f"Sesión completa:  FC media {fmt(fc, 1)} lpm   ·   "
                  f"RMSSD {fmt(rmssd, 1)} ms   ·   SDNN {fmt(sdnn, 1)} ms", fontsize=10)
        hoja.text(0.08, 0.857, f"Procesamiento del ECG: {DESCRIPCION_FILTRO}. Picos R: {DESCRIPCION_DETECTOR}.", fontsize=8.5,
                  color=GRIS)
        hoja.text(0.08, 0.842, f"GSR: tinyGSR v1, unidades relativas ({GSR_UNIDAD}), no microsiemens. "
                  "Se analiza el nivel tónico y su cambio en la sesión.", fontsize=8.5,
                  color=GRIS)
        cal = getattr(sesion, "calibracion_gsr", "") or calibracion.texto_estado()
        hoja.text(0.08, 0.828, f"Calibración del GSR: {cal}.", fontsize=8.5, color=GRIS)
        if getattr(sesion, "cargador_detectado", False):
            hoja.text(0.08, 0.813, "ATENCIÓN: se detectó el cargador de la laptop conectado "
                      "durante la sesión (debe usarse solo batería).", fontsize=8.5, color=ROJO)
        else:
            hoja.text(0.08, 0.813, "Laptop a batería durante la sesión (no se detectó el "
                      "cargador).", fontsize=8.5, color=VERDE)
        y = 0.79
        if sesion.demo:
            hoja.text(0.08, y, AVISO_DEMO, fontsize=9.5, color=ROJO, fontweight="bold")
            y -= 0.03
        if not sesion.intervenciones:
            hoja.text(0.08, y, "No se registraron intervenciones en esta sesión.", fontsize=10)
        for k, iv in enumerate(sesion.intervenciones, 1):
            r = iv["resumen"] or sesion.calcular_resumen(x, iv, gsr=gsr)
            hoja.text(0.08, y, f"Intervención {k}: {iv['tecnica']}  "
                      f"({iv['ini'] / FS:.0f}-{iv['fin'] / FS:.0f} s, "
                      f"{r['dur_tecnica_s']:.0f} s)", fontsize=11, fontweight="bold")
            y -= 0.02
            nota = (f"Modo: {_modo(iv)}  ·  antes {r['dur_antes_s']:.0f} s, "
                    f"después {r['dur_despues_s']:.0f} s")
            if iv.get("guia"):
                nota += f"  ·  guía visual: {iv['guia']}"
            if not iv.get("completo", True):
                nota += "  ·  PROTOCOLO DETENIDO ANTES DE TIEMPO"
            hoja.text(0.08, y, nota, fontsize=8.5,
                      color=ROJO if not iv.get("completo", True) else GRIS)
            y -= 0.025
            filas = [("", "Antes", "Durante", "Después", "Δ%"),
                     ("FC (lpm)", fmt(r["antes"][0], 1), fmt(r["durante"][0], 1),
                      fmt(r["despues"][0], 1), fmt_pct(r["delta_fc"])),
                     ("RMSSD (ms)", fmt(r["antes"][1], 1), fmt(r["durante"][1], 1),
                      fmt(r["despues"][1], 1), fmt_pct(r["delta_rmssd"])),
                     (f"GSR ({GSR_UNIDAD})", fmt(r["gsr"][0], 1), fmt(r["gsr"][1], 1),
                      fmt(r["gsr"][2], 1), fmt_pct(r["delta_gsr"]))]
            for fila in filas:
                for c, txt in zip([0.10, 0.32, 0.47, 0.62, 0.78], fila):
                    hoja.text(c, y, txt, fontsize=10)
                y -= 0.022
            y -= 0.015
        hay_gsr = len(gsr) > 0 and np.isfinite(gsr_tonico(gsr)[1]).any()
        # si no caben el tacograma y el GSR en la primera hoja, el GSR va en una segunda
        gsr_en_hoja1 = hay_gsr and y - 0.56 >= 0.07
        alto_t = 0.20 if gsr_en_hoja1 else 0.24
        ax_t = hoja.add_axes([0.10, max(0.08, y - 0.06 - alto_t), 0.82, alto_t])
        _dibujar_tacograma(ax_t, sesion, t_rr, rr, v, chico=True)
        if gsr_en_hoja1:
            _grafica_gsr(hoja.add_axes([0.10, y - 0.52, 0.82, 0.18]), sesion, x, gsr)
        hoja.text(0.08, 0.04, AVISO_NO_DIAGNOSTICO, fontsize=8, color=GRIS)
        pdf.savefig(hoja)
        if hay_gsr and not gsr_en_hoja1:
            hoja2 = Figure(figsize=(8.27, 11.69))
            hoja2.text(0.08, 0.95, "SOMA", fontsize=20, fontweight="bold", color=MORADO)
            hoja2.text(0.08, 0.925, "Actividad electrodérmica (GSR)", fontsize=12)
            _grafica_gsr(hoja2.add_axes([0.10, 0.62, 0.82, 0.24]), sesion, x, gsr)
            hoja2.text(0.08, 0.04, AVISO_NO_DIAGNOSTICO, fontsize=8, color=GRIS)
            pdf.savefig(hoja2)
        if sesion.eventos:
            pdf.savefig(_hoja_eventos(sesion))
        pdf.savefig(_hoja_comparacion(sesion, x))
    return ruta


def _hoja_eventos(sesion):
    """Hoja con la lista de eventos marcados (numerados igual que en las graficas)."""
    nombres = {"antes": "antes", "tecnica": "técnica", "despues": "después"}
    hoja = Figure(figsize=(8.27, 11.69))
    hoja.text(0.08, 0.95, "SOMA", fontsize=20, fontweight="bold", color=MORADO)
    hoja.text(0.08, 0.925, "Eventos marcados durante la sesión", fontsize=12)
    hoja.text(0.08, 0.90, "Anotados por el psicólogo (ansiedad, emoción, movimiento, tos, ruido…). "
              "Las líneas punteadas\nnumeradas del tacograma y del GSR corresponden a estos "
              "eventos.", fontsize=9, color=GRIS, va="top", linespacing=1.5)
    y = 0.84
    for c, txt in zip([0.10, 0.18, 0.32, 0.50], ["N°", "Tiempo", "Fase", "Descripción"]):
        hoja.text(c, y, txt, fontsize=10, fontweight="bold")
    y -= 0.025
    for k, ev in enumerate(sesion.eventos, 1):
        if y < 0.08:
            hoja.text(0.10, y, f"… y {len(sesion.eventos) - k + 1} evento(s) más en eventos.csv",
                      fontsize=9, color=GRIS)
            break
        t = ev["n"] / FS
        fase = sesion.fase_de_muestra(ev["n"])
        base, _, num = fase.partition("_")
        fase_txt = f"{nombres[base]} (int. {num})" if base in nombres else "registro"
        for c, txt in zip([0.10, 0.18, 0.32, 0.50],
                          [str(k), f"{int(t // 60):02d}:{int(t % 60):02d}", fase_txt,
                           ev["texto"][:60]]):
            hoja.text(c, y, txt, fontsize=10, color=AMBAR if c == 0.10 else "black")
        y -= 0.022
    if sesion.demo:
        hoja.text(0.08, 0.07, AVISO_DEMO, fontsize=9, color=ROJO, fontweight="bold")
    hoja.text(0.08, 0.04, AVISO_NO_DIAGNOSTICO, fontsize=8, color=GRIS)
    return hoja


def _hoja_comparacion(sesion, x):
    """Hoja final del PDF: Pan-Tompkins (metodo de SOMA) vs. umbral relativo (v0.3)."""
    comp = getattr(sesion, "comparacion", None) or comparar_detectores(x)
    hoja = Figure(figsize=(8.27, 11.69))
    hoja.text(0.08, 0.95, "SOMA", fontsize=20, fontweight="bold", color=MORADO)
    hoja.text(0.08, 0.925, "Anexo: comparación de detectores de picos R", fontsize=12)
    hoja.text(0.08, 0.90, f"Sesión completa ({len(x) / FS / 60:.1f} min), misma señal filtrada "
              f"({DESCRIPCION_FILTRO}).", fontsize=9, color=GRIS)
    usado = "Pan-Tompkins" if DETECTOR_R != "umbral" else "umbral relativo"
    hoja.text(0.08, 0.885, f"Método usado en los resultados de este reporte: {usado}.",
              fontsize=9, color=GRIS)
    hoja.text(0.08, 0.870, "R-R válidos: ±20 % de la mediana local y entre 300 y 2000 ms "
              "(igual para ambos métodos).", fontsize=9, color=GRIS)
    pt, um = comp["pan_tompkins"], comp["umbral"]
    filas = [("", "Pan-Tompkins", "Umbral (v0.3)"),
             ("Latidos detectados", str(pt["latidos"]), str(um["latidos"])),
             ("Intervalos R-R válidos", str(pt["rr_validos"]), str(um["rr_validos"])),
             ("Intervalos R-R excluidos", str(pt["rr_excluidos"]), str(um["rr_excluidos"])),
             ("FC media (lpm)", fmt(pt["fc"], 1), fmt(um["fc"], 1)),
             ("RMSSD (ms)", fmt(pt["rmssd"], 1), fmt(um["rmssd"], 1)),
             ("SDNN (ms)", fmt(pt["sdnn"], 1), fmt(um["sdnn"], 1))]
    y = 0.835
    for i, fila in enumerate(filas):
        for c, txt in zip([0.10, 0.48, 0.70], fila):
            hoja.text(c, y, txt, fontsize=10.5, fontweight="bold" if i == 0 else "normal")
        y -= 0.026
    y -= 0.01
    hoja.text(0.10, y, f"Latidos detectados por ambos métodos (a menos de 50 ms): "
              f"{comp['coinciden']} de {pt['latidos']} de Pan-Tompkins.", fontsize=9.5)
    y -= 0.03
    hoja.text(0.10, y, "Pan-Tompkins revisa cada candidato en dos señales, adapta sus umbrales "
              "y busca latidos perdidos;\nel método de umbral usa un único umbral fijo para "
              "todo el registro. Si las cifras difieren mucho,\nrevise el tacograma: suele "
              "indicar ruido o latidos de baja amplitud.", fontsize=8.5, color=GRIS,
              va="top", linespacing=1.5)
    if sesion.demo:
        hoja.text(0.08, 0.07, AVISO_DEMO, fontsize=9, color=ROJO, fontweight="bold")
    hoja.text(0.08, 0.04, AVISO_NO_DIAGNOSTICO, fontsize=8, color=GRIS)
    return hoja
