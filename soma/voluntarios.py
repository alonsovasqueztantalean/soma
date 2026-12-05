"""
Registro de voluntarios.

Cada voluntario tiene un CODIGO (V01, V02...) que es lo unico que aparece en
los archivos de la sesion (CSV, PDF, nombre de la carpeta). El nombre o las
iniciales se guardan APARTE, en Documentos\\SOMA\\voluntarios.csv, para poder
saber despues quien es cada codigo sin que el nombre quede en los resultados.
"""
import csv
import os
import re
from datetime import datetime

from .config import ARCHIVO_VOLUNTARIOS

COLUMNAS = ["codigo", "nombre_o_iniciales", "fecha_registro"]
_PATRON_CODIGO = re.compile(r"^[A-Z0-9_-]{1,20}$")


def normalizar_codigo(texto):
    """Mayusculas y sin espacios: 'v 3' -> 'V3'."""
    return re.sub(r"\s+", "", texto or "").upper()


def codigo_valido(codigo):
    """Solo letras, numeros, '-' y '_' (el codigo se usa en el nombre de la carpeta)."""
    return bool(_PATRON_CODIGO.match(codigo))


def cargar(ruta=ARCHIVO_VOLUNTARIOS):
    """Devuelve {codigo: {'nombre': ..., 'fecha': ...}} (vacio si aun no hay registro)."""
    datos = {}
    if not os.path.exists(ruta):
        return datos
    try:
        with open(ruta, newline="", encoding="utf-8-sig") as f:
            for fila in csv.DictReader(f):
                cod = normalizar_codigo(fila.get("codigo", ""))
                if cod:
                    datos[cod] = {"nombre": (fila.get("nombre_o_iniciales") or "").strip(),
                                  "fecha": (fila.get("fecha_registro") or "").strip()}
    except (OSError, csv.Error):
        pass
    return datos


def siguiente_codigo(datos):
    """Primer codigo libre del tipo V01, V02, ..."""
    usados = {int(m.group(1)) for c in datos for m in [re.match(r"^V(\d+)$", c)] if m}
    n = 1
    while n in usados:
        n += 1
    return f"V{n:02d}"


def registrar(codigo, nombre, ruta=ARCHIVO_VOLUNTARIOS):
    """
    Agrega el voluntario o actualiza su nombre. Si 'nombre' esta vacio y el
    codigo ya existe, se conserva el nombre anterior.
    """
    datos = cargar(ruta)
    nombre = (nombre or "").strip()
    if codigo in datos:
        if nombre:
            datos[codigo]["nombre"] = nombre
    else:
        datos[codigo] = {"nombre": nombre, "fecha": datetime.now().strftime("%Y-%m-%d %H:%M")}
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    temporal = ruta + ".tmp"            # se escribe aparte y luego se reemplaza (no se corrompe)
    with open(temporal, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(COLUMNAS)
        for cod in sorted(datos):
            w.writerow([cod, datos[cod]["nombre"], datos[cod]["fecha"]])
    os.replace(temporal, ruta)
    return datos
