"""
Captura de la ventana de SOMA (captura_interfaz.png).
Usa la funcion PrintWindow de Windows, que fotografia SOLO la ventana de
SOMA aunque este tapada por otras ventanas (nunca captura el resto de la
pantalla).
"""
import ctypes
from ctypes import wintypes


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


def capturar_ventana(root, ruta):
    """Guarda una imagen PNG de la ventana. Devuelve True si lo logro."""
    from PIL import Image
    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    W = wintypes
    # Tipos de cada funcion de Windows (necesarios en Python de 64 bits)
    for fn, res, args in [
        (user32.GetParent, W.HWND, [W.HWND]),
        (user32.GetClientRect, W.BOOL, [W.HWND, ctypes.POINTER(W.RECT)]),
        (user32.GetDC, W.HDC, [W.HWND]),
        (user32.ReleaseDC, ctypes.c_int, [W.HWND, W.HDC]),
        (user32.PrintWindow, W.BOOL, [W.HWND, W.HDC, W.UINT]),
        (gdi32.CreateCompatibleDC, W.HDC, [W.HDC]),
        (gdi32.CreateCompatibleBitmap, W.HBITMAP, [W.HDC, ctypes.c_int, ctypes.c_int]),
        (gdi32.SelectObject, W.HGDIOBJ, [W.HDC, W.HGDIOBJ]),
        (gdi32.DeleteObject, W.BOOL, [W.HGDIOBJ]),
        (gdi32.DeleteDC, W.BOOL, [W.HDC]),
        (gdi32.GetDIBits, ctypes.c_int, [W.HDC, W.HBITMAP, W.UINT, W.UINT, ctypes.c_void_p,
                                         ctypes.c_void_p, W.UINT]),
    ]:
        fn.restype, fn.argtypes = res, args

    root.update_idletasks()
    hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    ancho, alto = rect.right - rect.left, rect.bottom - rect.top
    if ancho <= 0 or alto <= 0:
        return False

    hdc = user32.GetDC(hwnd)
    memdc = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, ancho, alto)
    viejo = gdi32.SelectObject(memdc, bmp)
    try:
        # 1 = solo el area interior de la ventana, 2 = contenido completo (incluye graficos)
        if not user32.PrintWindow(hwnd, memdc, 1 | 2):
            return False
        cab = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), ancho, -alto, 1, 32, 0,
                                0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(ancho * alto * 4)
        if not gdi32.GetDIBits(memdc, bmp, 0, alto, buf, ctypes.byref(cab), 0):
            return False
        Image.frombuffer("RGB", (ancho, alto), buf, "raw", "BGRX", 0, 1).save(ruta)
        return True
    finally:
        gdi32.SelectObject(memdc, viejo)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(memdc)
        user32.ReleaseDC(hwnd, hdc)
