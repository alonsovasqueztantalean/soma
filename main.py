"""
SOMA - Monitoreo de respuesta autonomica
========================================
Este es el archivo que se ejecuta para abrir la aplicacion:

    python main.py        (o abrirlo en VS Code / IDLE y ejecutarlo)

Mas adelante, este mismo archivo se convertira en SOMA.exe con PyInstaller.
"""
import tkinter as tk


def _pantalla_nitida():
    """Evita que Windows muestre la ventana borrosa en pantallas con zoom (125 %, 150 %)."""
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def main():
    _pantalla_nitida()
    root = tk.Tk()
    from soma.ventana import VentanaSOMA
    VentanaSOMA(root)
    root.mainloop()


if __name__ == "__main__":
    main()
