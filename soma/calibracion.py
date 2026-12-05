"""
Calibracion del GSR (tinyGSR v1).

El tinyGSR v1 no da microsiemens: SOMA calcula un NIVEL en unidades relativas
(u.r.) como la diferencia entre el voltaje SIN CONTACTO (referencia) y el
voltaje que llega del equipo. Esa referencia depende de cada placa y de su
trimpot, por eso se mide con el boton "Calibrar GSR":

  1. Los electrodos GSR quedan conectados al cable pero SIN tocar la piel.
  2. SOMA registra GSR_CALIB_S segundos y toma la mediana del voltaje.
  3. Si la lectura es estable y no esta saturada, se guarda en
     Documentos\\SOMA\\calibracion_gsr.json y se usa en todas las sesiones.

Si nunca se calibro, se usa el valor por defecto de config.py.
"""
import json
import os
from datetime import datetime

import numpy as np

from . import config as C

_actual = {"ref_mv": C.GSR_REF_SIN_CONTACTO_MV, "fecha": None, "calibrado": False}


def cargar():
    """Lee la calibracion guardada (si existe). Devuelve el diccionario en uso."""
    try:
        with open(C.ARCHIVO_CALIBRACION_GSR, encoding="utf-8") as f:
            datos = json.load(f)
        ref = float(datos["ref_mv"])
        if np.isfinite(ref):
            _actual.update(ref_mv=ref, fecha=datos.get("fecha"), calibrado=True)
    except (OSError, ValueError, KeyError, TypeError):
        pass                    # sin archivo o archivo danado: se usa el valor por defecto
    return dict(_actual)


def referencia_mv():
    """Voltaje sin contacto (mV) que se usa ahora para calcular el nivel."""
    return _actual["ref_mv"]


def estado():
    """Copia de la calibracion en uso: ref_mv, fecha, calibrado (True/False)."""
    return dict(_actual)


def texto_estado():
    """Texto corto para pantallas y reportes."""
    if _actual["calibrado"]:
        return f"referencia sin contacto {_actual['ref_mv']:.0f} mV (calibrado el {_actual['fecha']})"
    return (f"referencia sin contacto {_actual['ref_mv']:.0f} mV (valor por defecto, "
            "SIN calibrar)")


def evaluar(voltajes_mv):
    """
    Revisa las lecturas tomadas sin contacto.
    Devuelve (ok, referencia_mv, mensaje para el usuario).
    """
    v = np.asarray(voltajes_mv, dtype=float)
    v = v[np.isfinite(v)]
    if len(v) < C.GSR_CALIB_MIN_LECTURAS:
        return False, float("nan"), (
            f"Llegaron muy pocas lecturas del tinyGSR ({len(v)}). Revise el cable Qwiic "
            "y que el programa SOMA_ECG_GSR esté cargado en la placa.")
    ref = float(np.median(v))
    variacion = float(np.percentile(v, 95) - np.percentile(v, 5))
    if np.abs(v).max() >= C.GSR_SATURACION_MV:
        return False, ref, (
            f"La lectura está saturada (llega a {np.abs(v).max():.0f} mV). Revise el trimpot "
            "del tinyGSR o pida ayuda al grupo.")
    if abs(ref) < 1.0:
        return False, ref, ("El tinyGSR entrega 0 mV: parece reiniciado o mal conectado. "
                            "Desconecte y vuelva a conectar el cable USB.")
    if variacion > C.GSR_CALIB_MAX_VARIACION_MV:
        return False, ref, (
            f"La lectura no fue estable (varió {variacion:.0f} mV). Asegúrese de que los "
            "electrodos GSR NO toquen la piel ni la mesa y repita la calibración.")
    return True, ref, (f"Referencia sin contacto: {ref:.0f} mV (variación {variacion:.0f} mV). "
                       "Calibración correcta.")


def guardar(ref_mv):
    """Guarda la referencia y la deja en uso desde ese momento."""
    fecha = datetime.now().strftime("%d/%m/%Y %H:%M")
    os.makedirs(os.path.dirname(C.ARCHIVO_CALIBRACION_GSR), exist_ok=True)
    with open(C.ARCHIVO_CALIBRACION_GSR, "w", encoding="utf-8") as f:
        json.dump({"ref_mv": round(float(ref_mv), 1), "fecha": fecha,
                   "nota": "Voltaje del tinyGSR sin contacto (nivel GSR = 0). Lo escribe SOMA."},
                  f, ensure_ascii=False, indent=2)
    _actual.update(ref_mv=float(ref_mv), fecha=fecha, calibrado=True)


cargar()
