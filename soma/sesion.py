"""
Logica de la sesion: marcadores de inicio/fin de la tecnica y resumen
ANTES / DURANTE / DESPUES.

Dos formas de registrar una intervencion:
  - MANUAL: el psicologo presiona Iniciar/Finalizar tecnica. ANTES y DESPUES
    son los 60 s alrededor de la tecnica (VENTANA_ANALISIS_S).
  - PROTOCOLO ESTANDARIZADO: linea base, tecnica y recuperacion con
    duraciones fijas. SOMA cambia de fase solo, asi todas las pruebas duran
    lo mismo. ANTES = toda la linea base; DESPUES = toda la recuperacion.

Los tiempos se cuentan en MUESTRAS de ECG, no con el reloj: si se corta el
cable, el protocolo se detiene y continua al reconectar.
"""
import os
from datetime import datetime

import numpy as np

from .config import FS, VENTANA_ANALISIS_S, CARPETA_SESIONES
from .procesamiento import metricas_segmento, gsr_media_segmento, variacion

# Fases del protocolo
LINEA_BASE, TECNICA, RECUPERACION, COMPLETO = "linea_base", "tecnica", "recuperacion", "completo"
NOMBRE_FASE = {LINEA_BASE: "Línea base", TECNICA: "Técnica", RECUPERACION: "Recuperación",
               COMPLETO: "Protocolo completo"}


class Sesion:
    def __init__(self, demo=False, voluntario=None):
        self.inicio = datetime.now()
        self.demo = demo
        self.voluntario = voluntario       # solo el CODIGO (el nombre se guarda aparte)
        self.intervenciones = []           # dicts: tecnica, ini, fin, resumen, ...
        self.actual = None                 # intervencion en curso
        self.protocolo = None              # protocolo en curso (ver iniciar_protocolo)
        self.cargador_detectado = False    # True si se vio el cargador conectado (exigencia 7)
        self.calibracion_gsr = ""          # texto de la calibracion del GSR usada (para el PDF)
        self.eventos = []                  # eventos marcados: dicts n (muestra ECG), texto
        prefijo = "demo_" if demo else "sesion_"
        if voluntario:
            prefijo += voluntario + "_"
        self.carpeta = os.path.join(CARPETA_SESIONES,
                                    prefijo + self.inicio.strftime("%Y%m%d_%H%M%S"))

    # ------------------------------------------------------------------
    #  Modo manual
    # ------------------------------------------------------------------
    def iniciar_tecnica(self, tecnica, n_muestra, n_antes=None, n_despues=None, protocolo=None):
        if self.actual is None:
            n = int(VENTANA_ANALISIS_S * FS)
            self.actual = {"tecnica": tecnica, "ini": n_muestra, "fin": None, "resumen": None,
                           "n_antes": n if n_antes is None else int(n_antes),
                           "n_despues": n if n_despues is None else int(n_despues),
                           "protocolo": protocolo,   # texto del protocolo o None (manual)
                           "completo": True}
            return True
        return False

    def finalizar_tecnica(self, n_muestra):
        if self.actual is not None and self.actual["fin"] is None:
            self.actual["fin"] = n_muestra
            self.intervenciones.append(self.actual)
            return True
        return False

    def tecnica_en_curso(self):
        return self.actual is not None and self.actual["fin"] is None

    def esperando_despues(self, n_total):
        """Segundos que faltan para completar el periodo DESPUES (0 si ya esta)."""
        if self.actual is None or self.actual["fin"] is None:
            return None
        faltan = (self.actual["n_despues"] - (n_total - self.actual["fin"])) / FS
        return max(0.0, faltan)

    # ------------------------------------------------------------------
    #  Protocolo estandarizado
    # ------------------------------------------------------------------
    def iniciar_protocolo(self, tecnica, n_muestra, base_min, tecnica_min, recup_min):
        """Empieza la linea base del protocolo en la muestra n_muestra."""
        if self.protocolo_en_curso() or self.tecnica_en_curso():
            return False
        if self.actual is not None and self.actual["resumen"] is None:
            return False                   # aun se esta registrando el DESPUES anterior
        self.actual = None
        self.protocolo = {"tecnica": tecnica, "fase": LINEA_BASE, "n_inicio": int(n_muestra),
                          "n_base": int(round(base_min * 60 * FS)),
                          "n_tecnica": int(round(tecnica_min * 60 * FS)),
                          "n_recup": int(round(recup_min * 60 * FS)),
                          "texto": f"estandarizado {base_min:g}/{tecnica_min:g}/{recup_min:g} min"}
        return True

    def protocolo_en_curso(self):
        return self.protocolo is not None and self.protocolo["fase"] != COMPLETO

    def fin_de_fase(self):
        """Muestra en la que termina la fase actual del protocolo."""
        p = self.protocolo
        if p["fase"] == LINEA_BASE:
            return p["n_inicio"] + p["n_base"]
        if p["fase"] == TECNICA:
            return self.actual["ini"] + p["n_tecnica"]
        if p["fase"] == RECUPERACION:
            return self.actual["fin"] + p["n_recup"]
        return None

    def segundos_restantes(self, n_total):
        fin = self.fin_de_fase() if self.protocolo_en_curso() else None
        return None if fin is None else max(0.0, (fin - n_total) / FS)

    def avanzar_protocolo(self, n_total):
        """
        Cambia de fase cuando se cumple el tiempo. Devuelve la fase nueva si hubo
        cambio (TECNICA, RECUPERACION o COMPLETO) o None si sigue igual.
        """
        if not self.protocolo_en_curso():
            return None
        p = self.protocolo
        fin = self.fin_de_fase()
        if n_total < fin:
            return None
        if p["fase"] == LINEA_BASE:
            self.iniciar_tecnica(p["tecnica"], fin, n_antes=p["n_base"],
                                 n_despues=p["n_recup"], protocolo=p["texto"])
            p["fase"] = TECNICA
        elif p["fase"] == TECNICA:
            self.finalizar_tecnica(fin)
            p["fase"] = RECUPERACION
        elif p["fase"] == RECUPERACION:
            p["fase"] = COMPLETO
        return p["fase"]

    def detener_protocolo(self, n_total):
        """
        Detiene el protocolo antes de tiempo. Devuelve lo que paso:
          'cancelado'  -> estaba en linea base: no se registra nada
          'incompleto' -> la intervencion se guarda marcada como incompleta
        """
        if not self.protocolo_en_curso():
            return None
        fase = self.protocolo["fase"]
        self.protocolo["fase"] = COMPLETO
        if fase == LINEA_BASE:
            self.protocolo = None
            return "cancelado"
        if fase == TECNICA:
            self.actual["completo"] = False
            self.finalizar_tecnica(n_total)
            self.actual["n_despues"] = 0            # no hubo periodo de recuperacion
        else:                                       # RECUPERACION
            self.actual["completo"] = False
            self.actual["n_despues"] = max(0, n_total - self.actual["fin"])
        return "incompleto"

    # ------------------------------------------------------------------
    #  Resumen
    # ------------------------------------------------------------------
    def calcular_resumen(self, x, interv, n_despues=None, gsr=None):
        n_a = interv.get("n_antes", int(VENTANA_ANALISIS_S * FS))
        n_d = interv.get("n_despues", int(VENTANA_ANALISIS_S * FS))
        ini, fin = interv["ini"], interv["fin"]
        fin_desp = fin + n_d if n_despues is None else n_despues
        antes = metricas_segmento(x, ini - n_a, ini)
        durante = metricas_segmento(x, ini, fin)
        despues = metricas_segmento(x, fin, fin_desp)
        g = (gsr_media_segmento(gsr, max(0, ini - n_a), ini),
             gsr_media_segmento(gsr, ini, fin),
             gsr_media_segmento(gsr, fin, fin_desp))
        interv["resumen"] = {
            "antes": antes, "durante": durante, "despues": despues,
            "gsr": g,
            "dur_tecnica_s": (fin - ini) / FS,
            "dur_antes_s": (ini - max(0, ini - n_a)) / FS,
            "dur_despues_s": max(0, min(len(x), fin_desp) - fin) / FS,
            "delta_fc": variacion(antes[0], despues[0]),
            "delta_rmssd": variacion(antes[1], despues[1]),
            "delta_gsr": variacion(g[0], g[2]),
        }
        return interv["resumen"]

    # ------------------------------------------------------------------
    #  Eventos (ansiedad, movimiento, tos, ruido...) marcados por el psicologo
    # ------------------------------------------------------------------
    def marcar_evento(self, n_muestra, texto=""):
        """Registra un evento en la muestra n_muestra. Devuelve su numero (1, 2, ...)."""
        self.eventos.append({"n": int(n_muestra), "texto": (texto or "").strip() or "evento"})
        return len(self.eventos)

    def fase_de_muestra(self, n):
        """Fase (antes_1, tecnica_1, despues_1 o registro) de una sola muestra."""
        for k, iv in enumerate(self.intervenciones, 1):
            if max(0, iv["ini"] - iv["n_antes"]) <= n < iv["ini"]:
                return f"antes_{k}"
            if iv["ini"] <= n < iv["fin"]:
                return f"tecnica_{k}"
            if iv["fin"] <= n < iv["fin"] + iv["n_despues"]:
                return f"despues_{k}"
        a = self.actual
        if a is not None and a["fin"] is None and n >= a["ini"]:
            return f"tecnica_{len(self.intervenciones) + 1}"
        return "registro"

    def fase_de_muestras(self, n_total):
        """Etiqueta de fase para cada muestra (para el CSV)."""
        fase = np.array(["registro"] * n_total, dtype=object)
        for k, iv in enumerate(self.intervenciones, 1):
            fase[max(0, iv["ini"] - iv["n_antes"]):iv["ini"]] = f"antes_{k}"
            fase[iv["ini"]:iv["fin"]] = f"tecnica_{k}"
            fase[iv["fin"]:min(n_total, iv["fin"] + iv["n_despues"])] = f"despues_{k}"
        return fase
