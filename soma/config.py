"""
Ajustes de SOMA.
Aqui se cambian los valores generales sin tocar el resto del codigo.
"""
import os
import sys

# ======================= EQUIPO (HealthyPi 5) =======================
BAUDIOS = 115200
FS = 128.0                  # frecuencia de muestreo del firmware SOMA_ECG_GSR (Hz)
INVERTIR = False            # True si los picos R salen hacia abajo
ETIQUETA_ECG = "ECG"        # el equipo envia lineas "ECG:valor"
ETIQUETAS_GSR = ("GSR", "EDA")  # tinyGSR: lineas "GSR:valor" (voltaje crudo en mV)
SEGUNDOS_SIN_DATOS = 3.0    # aviso si el puerto esta abierto pero no llegan datos

# ======================= PROCESAMIENTO =======================
VENTANA_ECG_S = 10          # segundos visibles del ECG
VENTANA_HRV_S = 60          # ventana movil del RMSSD
ACTUALIZAR_HRV_S = 5        # cada cuanto se actualiza el RMSSD
VENTANA_ANALISIS_S = 60     # duracion de los periodos ANTES y DESPUES
TOLERANCIA_RR = 0.20        # R-R que se aleja >20 % de la mediana local -> excluido
VENTANA_GSR_S = 5           # promedio mostrado en la tarjeta de GSR

# ======================= GSR (tinyGSR v1) =======================
# La v1 NO da microsiemens: se trabaja en unidades relativas (u.r.).
# Sistema de la v0.5 (el que funciono con la HealthyPi 5 y la laptop a bateria):
# tinyGSR en la direccion I2C 0x49, escala +-4.096 V (ver el firmware).
# El equipo envia el voltaje crudo (mV). En esta placa el voltaje BAJA cuando la
# piel conduce mas, asi que SOMA calcula:
#     nivel GSR = referencia sin contacto - voltaje
# Sin contacto (conduccion cero) el nivel queda cerca de 0, y sube con la
# conduccion de la piel (mas activacion = nivel mas alto).
# La referencia sin contacto se mide con el boton "Calibrar GSR" de SOMA y se
# guarda en ARCHIVO_CALIBRACION_GSR (ver mas abajo). El valor de aqui solo se
# usa si todavia no se ha calibrado nunca.
# Cada tinyGSR v1 tiene su trimpot ajustado a mano: si se cambia de placa o se
# mueve el trimpot, hay que volver a calibrar.
GSR_UNIDAD = "u.r."                 # unidades relativas
GSR_INVERTIR = True                 # True: el voltaje baja con mas conduccion
GSR_REF_SIN_CONTACTO_MV = 1780.0    # referencia por defecto (antes de calibrar)
GSR_NIVEL_MIN_CONTACTO = 8.0        # nivel menor a esto = electrodo suelto (como en tinygsr.h)
GSR_SEGUNDOS_SIN_DATOS = 3.0        # aviso si el tinyGSR deja de enviar datos
GSR_SATURACION_MV = 4000.0          # lectura a partir de aqui = ADC saturado (limite 4096 mV)

# Calibracion del GSR (boton "Calibrar GSR", con los electrodos SIN tocar la piel)
GSR_CALIB_S = 10                    # segundos de medicion
GSR_CALIB_MIN_LECTURAS = 50         # minimo de lecturas validas (10 por segundo)
GSR_CALIB_MAX_VARIACION_MV = 20.0   # si la lectura varia mas que esto, no es estable

# GSR simulado en el modo demostracion (para probar sin la placa)
GSR_DEMO_ACTIVO = True
GSR_DEMO_SIN_CONTACTO_S = 8         # los primeros segundos simulan "electrodo suelto"
GSR_DEMO_NIVEL_INICIAL = 70.0       # nivel simulado al empezar (u.r.)
GSR_DEMO_BAJADA = 15.0              # cuanto baja el nivel en la sesion (relajacion)
GSR_DEMO_TAU_S = 300.0              # rapidez de esa bajada (s)
GSR_DEMO_RUIDO = 1.0                # ruido aleatorio (u.r.)
# Grafica del GSR: muestra la SESION COMPLETA (eje en minutos), con la senal en
# gris y encima el componente TONICO (nivel de fondo, cambia en minutos).
# El componente fasico no se grafica aparte: la tinyGSR v1 casi no lo capta.
GSR_TONICO_S = 15                   # ventana de la mediana movil que da el tonico
GSR_GRAFICA_MIN_MIN = 2             # el eje muestra al menos 2 min
GSR_GRAFICA_PASO_MIN = 1            # y se alarga de 1 en 1 min, siguiendo a la sesion

# ======================= FILTRO DEL ECG (Butterworth pasa-banda) =======================
FILTRO_ACTIVO = True        # False = analizar la senal tal como llega (para comparar)
FILTRO_BAJO_HZ = 0.5        # quita la deriva lenta de la linea base (respiracion, movimiento)
FILTRO_ALTO_HZ = 40.0       # quita ruido muscular y la interferencia electrica de 60 Hz
FILTRO_ORDEN = 4            # orden del Butterworth (mas alto = corte mas brusco)
MARGEN_FILTRO_S = 3.0       # segundos extra a cada lado al filtrar un tramo (evita bordes)

# ======================= DETECCION DE PICOS R =======================
# "pan_tompkins" = algoritmo Pan-Tompkins (metodo actual de SOMA)
# "umbral"       = metodo de la version 0.3 (umbral relativo), se conserva para comparar
DETECTOR_R = "pan_tompkins"

# Ajustes de Pan-Tompkins (valores del articulo original, salvo el refractario)
PT_BANDA_HZ = (5.0, 15.0)   # filtro SOLO para detectar: deja pasar la energia del QRS
PT_VENTANA_S = 0.150        # ventana de integracion (ancho tipico de un QRS)
PT_REFRACTARIO_S = 0.25     # tras un latido no se acepta otro antes de 250 ms (~240 lpm max)
PT_ONDA_T_S = 0.36          # un candidato antes de 360 ms se revisa por si es una onda T
PT_BUSQUEDA_ATRAS = True    # recuperar latidos perdidos con un umbral mas bajo
PT_FACTOR_BUSQUEDA = 1.66   # se busca hacia atras si pasan >1.66 veces el R-R promedio

# Ajustes del metodo anterior ("umbral"), sin cambios respecto a la version 0.3
UMBRAL_FRACCION = 0.5       # fraccion del percentil 99 de la senal
UMBRAL_REFRACTARIO_S = 0.33

# ======================= PROTOCOLO ESTANDARIZADO =======================
# Duraciones por defecto (en minutos); se pueden cambiar en la ventana antes de empezar.
PROTOCOLO_LINEA_BASE_MIN = 3
PROTOCOLO_TECNICA_MIN = 5
PROTOCOLO_RECUPERACION_MIN = 3
PROTOCOLO_MAX_MIN = 30          # limite de cada fase en los selectores

# ======================= MODO DEMOSTRACION =======================
VELOCIDAD_REPRODUCCION = 1.0
DEMO_EN_BUCLE = True        # al terminar el archivo, vuelve a empezar

# ======================= INTERFAZ =======================
INTERVALO_MS = 200          # cada cuanto se refresca la pantalla
TECNICAS = ["Respiración diafragmática", "Respiración lenta guiada",
            "Respiración cuadrada", "Mindfulness"]

# ======================= GUIA DE RESPIRACION PARA EL PACIENTE =======================
# Ventana aparte ("Abrir guía para el paciente") que SOLO muestra como respirar:
# nunca muestra datos fisiologicos. Se activa sola durante la tecnica.
# "pasos": lista de (accion, segundos). Acciones: "Inhala", "Exhala", "Mantén"
# (el circulo crece al inhalar, se achica al exhalar y queda quieto al mantener).
# "pasos": None = sin ritmo (mindfulness): se muestran frases que van cambiando.
# El grupo puede ajustar los tiempos aqui; el ritmo usado queda escrito en el PDF.
GUIA_TECNICAS = {
    "Respiración diafragmática": {
        "pasos": [("Inhala", 4), ("Exhala", 4)],                  # 7.5 resp/min
        "indicacion": "Inhala por la nariz y deja que el ABDOMEN se infle.\n"
                      "El pecho casi no se mueve. Exhala suave por la nariz o la boca.",
    },
    "Respiración lenta guiada": {
        "pasos": [("Inhala", 4), ("Exhala", 6)],                  # 6 resp/min
        "indicacion": "Respira suave por la nariz, sin forzar.\n"
                      "Exhala más lento de lo que inhalas.",
    },
    "Respiración cuadrada": {
        "pasos": [("Inhala", 4), ("Mantén", 4), ("Exhala", 4), ("Mantén", 4)],
        "indicacion": "Cuatro tiempos iguales: inhala, mantén el aire,\n"
                      "exhala y mantén sin aire.",
    },
    "Mindfulness": {
        "pasos": None,
        "indicacion": "Respira de forma natural, sin controlar la respiración.",
        "frases": ["Lleva tu atención al aire que entra y sale por la nariz.",
                   "Siente cómo el abdomen sube y baja con cada respiración.",
                   "Si aparece un pensamiento, obsérvalo sin juzgarlo\n"
                   "y vuelve a la respiración.",
                   "Nota el peso de tu cuerpo sobre la silla.",
                   "Observa los sonidos a tu alrededor, sin juzgarlos.",
                   "Vuelve a notar el aire que entra… y el aire que sale."],
        "cambio_frase_s": 30,
    },
}
GUIA_PRACTICA_S = 60            # duracion del boton "Practicar" (antes de la sesion)
GUIA_REFRESCO_MS = 40           # cada cuanto se redibuja la animacion

MORADO = "#6f52b5"
MORADO_OSCURO = "#5a3fa0"
MORADO_CLARO = "#efebf8"
LILA_BOTON = "#e7e3f1"
LILA_BOTON_HOVER = "#d8d1ea"
LINEA = "#e4def2"
TINTA = "#222222"
GRIS = "#6b6b6b"
GRIS_DESACTIVADO = "#a8a2b8"
VERDE = "#2e7d4f"
AMBAR = "#b7791f"
ROJO = "#b0413e"
AZUL = "#2a6fb0"
ROSA_BOTON = "#f3dede"
ROSA_BOTON_HOVER = "#ebcaca"


# ======================= RUTAS =======================
def _carpeta_programa():
    """Carpeta donde estan los archivos del programa (tambien dentro del .exe)."""
    if hasattr(sys, "_MEIPASS"):           # ejecutandose como .exe (PyInstaller)
        return sys._MEIPASS
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _carpeta_documentos():
    """Carpeta 'Documentos' real del usuario de Windows."""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf)   # 5 = Mis documentos
        if buf.value:
            return buf.value
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), "Documents")


CARPETA_PROGRAMA = _carpeta_programa()
ARCHIVO_DEMO = os.path.join(CARPETA_PROGRAMA, "datos_demo", "ecg_demo.csv")
CARPETA_SOMA = os.path.join(_carpeta_documentos(), "SOMA")
CARPETA_SESIONES = os.path.join(CARPETA_SOMA, "sesiones")
# Registro de voluntarios (codigo -> nombre o iniciales). Se guarda APARTE de las
# sesiones: en los archivos de cada sesion solo aparece el codigo.
ARCHIVO_VOLUNTARIOS = os.path.join(CARPETA_SOMA, "voluntarios.csv")
# Calibracion del tinyGSR (referencia sin contacto), guardada por el boton "Calibrar GSR"
ARCHIVO_CALIBRACION_GSR = os.path.join(CARPETA_SOMA, "calibracion_gsr.json")

# ======================= TEXTOS FIJOS =======================
VERSION = "0.5"
AVISO_NO_DIAGNOSTICO = ("Información fisiológica complementaria al criterio clínico del "
                        "psicólogo. SOMA no es un dispositivo de diagnóstico.")
