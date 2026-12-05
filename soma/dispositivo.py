"""
Conexion con el equipo de adquisicion.

- Lista los puertos COM disponibles.
- Abre el puerto elegido SOLO cuando el psicologo presiona "Conectar",
  y explica el problema si no se puede (puerto inexistente, ocupado...).
- Lee los datos en un hilo aparte; si el cable se desconecta, lo
  detecta y avisa sin cerrar la aplicacion.
- Modo demostracion: reproduce un ECG grabado como si fuera en vivo.

- En la demostracion tambien se SIMULA el GSR (config.GSR_DEMO_*), para
  probar la parte del GSR sin la placa. Los primeros segundos simulan un
  electrodo suelto; durante una calibracion simula "sin contacto".

Formato de las lineas que llegan por USB:
    ECG:valor            (HealthyPi 5, ya funcionando)
    GSR:valor            (tinyGSR, voltaje crudo en mV; tambien se acepta EDA:valor)
    # texto              (mensaje informativo del firmware, no es un dato)
Pueden venir en lineas separadas o juntas ("ECG:123,GSR:4.5").
"""
import csv
import math
import random
import re
import threading
import time

import numpy as np

from . import config as C
from . import calibracion

_PATRON = re.compile(r"([A-Za-z]+)\s*:\s*(-?\d+(?:\.\d+)?)")
VID_RASPBERRY_PI = 0x2E8A   # fabricante del RP2040 (HealthyPi 5)


def listar_puertos():
    """Lista de (puerto, texto para mostrar, parece_healthypi)."""
    try:
        from serial.tools import list_ports
        puertos = sorted(list_ports.comports(), key=lambda p: p.device)
    except Exception:
        return []
    res = []
    for p in puertos:
        desc = (p.description or "").replace(f"({p.device})", "").strip()
        texto = f"{p.device} — {desc}" if desc and desc != p.device else p.device
        res.append((p.device, texto, p.vid == VID_RASPBERRY_PI))
    return res


def leer_csv_ecg(ruta):
    """Lee la columna 'ecg' de un CSV grabado por SOMA."""
    with open(ruta, encoding="utf-8-sig", newline="") as f:
        lector = csv.DictReader(f)
        col = next((c for c in (lector.fieldnames or []) if c.strip().lower() == "ecg"), None)
        if col is None:
            raise ValueError("el archivo no tiene una columna llamada 'ecg'")
        return [float(r[col]) for r in lector if r[col] not in ("", None)]


def _explicar_error(puerto, error):
    s = str(error)
    if "FileNotFoundError" in s or "no se puede encontrar" in s.lower() or "cannot find" in s.lower():
        return (f"No se encontró el puerto {puerto}. Verifique que el cable USB esté conectado "
                "y presione «Actualizar puertos».")
    if "PermissionError" in s or "denied" in s.lower() or "denegado" in s.lower():
        return (f"El puerto {puerto} está siendo usado por otro programa (por ejemplo, el "
                "Monitor Serie de Arduino u otra ventana de SOMA). Ciérrelo e intente de nuevo.")
    return f"No se pudo abrir {puerto}: {s}"


class Dispositivo:
    """
    Estados posibles:
      "desconectado"  -> no hay equipo conectado
      "conectado"     -> puerto abierto (o demostracion en curso)
      "perdida"       -> se perdio la conexion (cable desconectado, etc.)
      "fin_archivo"   -> termino el archivo de demostracion
    """

    def __init__(self):
        self.lock = threading.Lock()
        self._ecg = []
        self._gsr = []                 # pares [indice de muestra ECG, voltaje crudo mV]
        self._ultimo_gsr = None        # hora del ultimo dato de GSR recibido
        self.estado = "desconectado"
        self.mensaje = ""
        self.nombre = ""
        self.es_demo = False
        self._ser = None
        self._hilo = None
        self._activo = False
        self._t_conexion = None
        self._ultimo_dato = None
        self.mensaje_equipo = ""       # ultimo mensaje "# ..." del firmware
        self.n_mensajes_equipo = 0     # cuenta de mensajes (para saber si hay uno nuevo)
        self._demo_sin_contacto_hasta = 0.0   # demo: simular electrodo suelto hasta esta hora

    # ---------- conexion ----------
    def conectar_serial(self, puerto):
        self.desconectar()
        try:
            import serial
        except ImportError:
            return False, "Falta la librería pyserial (pip install pyserial)."
        try:
            ser = serial.Serial(puerto, C.BAUDIOS, timeout=1)
        except Exception as e:
            return False, _explicar_error(puerto, e)
        self._ser = ser
        self.nombre, self.es_demo = puerto, False
        self._arrancar(self._leer_serial)
        return True, f"HealthyPi conectado en {puerto}."

    def conectar_demo(self, ruta):
        self.desconectar()
        try:
            datos = leer_csv_ecg(ruta)
        except Exception as e:
            return False, f"No se pudo leer el archivo de demostración: {e}"
        if len(datos) < 10 * C.FS:
            return False, "El archivo de demostración tiene muy pocos datos de ECG."
        self.nombre, self.es_demo = "demostración", True
        self._arrancar(lambda: self._reproducir(datos))
        return True, "Modo demostración iniciado (ECG grabado, no es un paciente en vivo)."

    def desconectar(self):
        self._activo = False
        ser, self._ser = self._ser, None
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass
        hilo, self._hilo = self._hilo, None
        if hilo is not None and hilo is not threading.current_thread():
            hilo.join(timeout=2)
        self.estado = "desconectado"

    def _arrancar(self, objetivo):
        self._activo = True
        self.estado = "conectado"
        self.mensaje = ""
        self._t_conexion = time.time()
        self._ultimo_dato = None
        self._hilo = threading.Thread(target=objetivo, daemon=True)
        self._hilo.start()

    def _perder(self, mensaje):
        self._activo = False
        self.estado = "perdida"
        self.mensaje = mensaje
        ser, self._ser = self._ser, None
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass

    def segundos_sin_datos(self):
        if self.estado != "conectado":
            return 0.0
        ref = self._ultimo_dato or self._t_conexion or time.time()
        return time.time() - ref

    # ---------- lectura (hilo aparte) ----------
    def _leer_serial(self):
        ser = self._ser
        while self._activo:
            try:
                linea = ser.readline()
            except Exception:
                if self._activo:
                    self._perder("se desconectó el cable USB o el equipo dejó de responder.")
                return
            if linea:
                self._procesar_linea(linea.decode(errors="ignore"))

    def _procesar_linea(self, linea):
        linea = linea.strip()
        if linea.startswith("#"):            # mensaje informativo del firmware
            self.mensaje_equipo = linea.lstrip("# ").strip()
            self.n_mensajes_equipo += 1
            return
        for etiqueta, valor in _PATRON.findall(linea):
            etiqueta = etiqueta.upper()
            if etiqueta == C.ETIQUETA_ECG:
                v = float(valor)
                with self.lock:
                    self._ecg.append(-v if C.INVERTIR else v)
                self._ultimo_dato = time.time()
            elif etiqueta in C.ETIQUETAS_GSR:
                with self.lock:
                    self._gsr.append((len(self._ecg), float(valor)))
                self._ultimo_gsr = time.time()

    def _reproducir(self, datos):
        paso = 1.0 / (C.FS * C.VELOCIDAD_REPRODUCCION)
        t0, i = time.time(), 0
        while self._activo:
            if i >= len(datos):
                if not C.DEMO_EN_BUCLE:
                    self._activo = False
                    self.estado = "fin_archivo"
                    return
                datos_i = i % len(datos)
            else:
                datos_i = i
            espera = t0 + i * paso - time.time()
            if espera > 0:
                time.sleep(espera)
            v = datos[datos_i]
            with self.lock:
                self._ecg.append(-v if C.INVERTIR else v)
            self._ultimo_dato = time.time()
            i += 1
            # GSR simulado: 10 lecturas por segundo, como el firmware
            if C.GSR_DEMO_ACTIVO and int(i * 10 / C.FS) != int((i - 1) * 10 / C.FS):
                self._procesar_linea(f"GSR:{self._gsr_simulado(i / C.FS):.1f}")

    def _gsr_simulado(self, t):
        """
        Voltaje (mV) que enviaria el tinyGSR en el segundo t de la demostracion.
        Sin contacto = la referencia calibrada; con contacto el voltaje baja
        segun un nivel que desciende lentamente (relajacion) con algo de ruido.
        """
        ref = calibracion.referencia_mv()
        ruido = random.gauss(0, C.GSR_DEMO_RUIDO)
        if t < C.GSR_DEMO_SIN_CONTACTO_S or time.time() < self._demo_sin_contacto_hasta:
            return ref + ruido
        nivel = (C.GSR_DEMO_NIVEL_INICIAL
                 - C.GSR_DEMO_BAJADA * (1 - math.exp(-t / C.GSR_DEMO_TAU_S))
                 + 2.0 * math.sin(2 * math.pi * t / 90.0))      # oscilacion lenta
        return ref - nivel + ruido

    def simular_sin_contacto(self, segundos):
        """Demo: durante 'segundos' el GSR simulado actua como electrodo suelto (calibracion)."""
        self._demo_sin_contacto_hasta = time.time() + segundos

    # ---------- acceso a los datos ----------
    def copia_ecg(self):
        with self.lock:
            return np.array(self._ecg, dtype=float)

    def copia_gsr(self):
        with self.lock:
            return np.array(self._gsr, dtype=float).reshape(-1, 2)

    def copia_gsr_desde(self, k):
        """Lecturas de GSR (voltaje crudo mV) desde la posicion k de la lista."""
        with self.lock:
            return np.array([g for _, g in self._gsr[k:]], dtype=float)

    def n_gsr(self):
        with self.lock:
            return len(self._gsr)

    def segundos_sin_gsr(self):
        """Segundos desde el ultimo dato de GSR (None si nunca llego uno)."""
        return None if self._ultimo_gsr is None else time.time() - self._ultimo_gsr

    def n_ecg(self):
        with self.lock:
            return len(self._ecg)

    def reiniciar_datos(self):
        with self.lock:
            self._ecg.clear()
            self._gsr.clear()
        self._ultimo_gsr = None
