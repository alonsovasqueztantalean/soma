"""
Guia de respiracion para el PACIENTE (ventana aparte).

Muestra SOLO como respirar: un circulo que crece al inhalar, queda quieto al
mantener y se achica al exhalar, con la instruccion en letras grandes y una
cuenta regresiva. NUNCA muestra datos fisiologicos (FC, RMSSD, GSR), para que
el paciente no reaccione a sus propias cifras.

La ventana principal le dice en cada momento que mostrar:
  - tecnica(nombre, segundos)  -> guia activa, sincronizada con la sesion
  - espera(texto, detalle)     -> "Respira con normalidad" (linea base, recuperacion)
El boton "Practicar" (abajo a la derecha) muestra la guia GUIA_PRACTICA_S
segundos, para ensenar el ritmo ANTES de colocar los electrodos.

Teclas: F11 = pantalla completa;  Esc = salir de pantalla completa.
Los ritmos de cada tecnica estan en config.GUIA_TECNICAS.
"""
import math
import time
import tkinter as tk

from . import config as C

FUENTE = "Segoe UI"
COLOR_CIRCULO = {"Inhala": "#8fb3e0", "Exhala": "#a9d6b9", "Mantén": "#c9bce8"}


def descripcion_ritmo(tecnica):
    """Texto corto del ritmo de una tecnica, para el reporte (o '' si no hay guia)."""
    datos = C.GUIA_TECNICAS.get(tecnica)
    if datos is None:
        return ""
    if not datos["pasos"]:
        return "frases de atención plena, sin ritmo fijo"
    ciclo = sum(seg for _, seg in datos["pasos"])
    pasos = " · ".join(f"{accion.lower()} {seg:g} s" for accion, seg in datos["pasos"])
    return f"{pasos} ({60 / ciclo:.1f} resp/min)"


def _suave(f):
    """Curva suave 0 -> 1 (el circulo acelera y frena, como una respiracion real)."""
    return 0.5 - 0.5 * math.cos(math.pi * min(max(f, 0.0), 1.0))


class GuiaRespiracion:
    def __init__(self, padre, obtener_tecnica, al_cerrar=None):
        self._obtener_tecnica = obtener_tecnica      # tecnica elegida (para "Practicar")
        self._al_cerrar = al_cerrar
        self.win = tk.Toplevel(padre)
        self.win.title("SOMA - Guía de respiración")
        self.win.configure(bg="white")
        self.win.geometry("1000x700")
        self.win.minsize(500, 400)
        self.win.protocol("WM_DELETE_WINDOW", self.cerrar)
        self.win.bind("<F11>", lambda _e: self._pantalla_completa(None))
        self.win.bind("<Escape>", lambda _e: self._pantalla_completa(False))

        self.cv = tk.Canvas(self.win, bg="white", highlightthickness=0)
        self.cv.pack(fill="both", expand=True)
        self._titulo = self.cv.create_text(0, 0, text="", fill=C.MORADO, anchor="n")
        self._indicacion = self.cv.create_text(0, 0, text="", fill=C.GRIS, anchor="n",
                                               justify="center")
        self._circulo = self.cv.create_oval(0, 0, 0, 0, fill="#eeeaf6", outline="")
        self._accion = self.cv.create_text(0, 0, text="", fill=C.TINTA, justify="center")
        self._cuenta = self.cv.create_text(0, 0, text="", fill=C.GRIS)
        self._pie = self.cv.create_text(0, 0, text="", fill=C.GRIS, anchor="s",
                                        justify="center")
        self._ayuda = self.cv.create_text(0, 0, text="F11: pantalla completa", fill="#b8b2c8",
                                          anchor="sw")
        self.btn_practicar = tk.Button(self.win, text="Practicar", command=self.practicar,
                                       relief="flat", bg=C.LILA_BOTON, fg=C.TINTA,
                                       activebackground=C.LILA_BOTON_HOVER, cursor="hand2",
                                       font=(FUENTE, 9), padx=10, pady=3)
        self.btn_practicar.place(relx=1.0, rely=1.0, x=-12, y=-10, anchor="se")

        # estado: "espera", "tecnica" o "practica"
        self._modo = "espera"
        self._tecnica = None
        self._t_ref, self._reloj_ref = 0.0, time.time()   # segundos de tecnica en ese momento
        self._texto_espera = ("Respira con normalidad", "La guía comenzará con la técnica.")
        self._vivo = True
        self._animar()

    # ------------------------------------------------------------------
    #  Lo que llama la ventana principal
    # ------------------------------------------------------------------
    def tecnica(self, nombre, segundos):
        """Tecnica en curso desde hace 'segundos' (contados con las muestras de ECG)."""
        nueva = self._modo != "tecnica" or self._tecnica != nombre
        self._modo, self._tecnica = "tecnica", nombre
        # se re-sincroniza al empezar o si se desfaso (evita saltos pequenos en la animacion)
        if nueva or abs(self._segundos() - segundos) > 0.3:
            self._t_ref, self._reloj_ref = segundos, time.time()

    def espera(self, texto, detalle="", respetar_practica=False):
        """
        Pantalla de espera. respetar_practica=True: si se esta practicando, la
        practica sigue (antes de empezar). False: la practica se corta (por ejemplo,
        al empezar la linea base del protocolo, que debe ser respiracion normal).
        """
        if self._modo == "practica" and respetar_practica:
            return
        self._modo, self._tecnica = "espera", None
        self._texto_espera = (texto, detalle)

    def practicar(self):
        self._modo, self._tecnica = "practica", self._obtener_tecnica()
        self._t_ref, self._reloj_ref = 0.0, time.time()

    def existe(self):
        return self._vivo

    def traer_al_frente(self):
        self.win.deiconify()
        self.win.lift()

    def cerrar(self):
        self._vivo = False
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        if self._al_cerrar:
            self._al_cerrar()

    # ------------------------------------------------------------------
    #  Dibujo
    # ------------------------------------------------------------------
    def _pantalla_completa(self, valor):
        actual = bool(self.win.attributes("-fullscreen"))
        self.win.attributes("-fullscreen", (not actual) if valor is None else valor)

    def _segundos(self):
        return self._t_ref + (time.time() - self._reloj_ref)

    def _animar(self):
        if not self._vivo:
            return
        try:
            self._dibujar()
        except tk.TclError:
            return
        self.win.after(C.GUIA_REFRESCO_MS, self._animar)

    def _dibujar(self):
        w, h = max(self.cv.winfo_width(), 200), max(self.cv.winfo_height(), 200)
        cx, cy = w / 2, h * 0.50
        esc = min(w, h)
        r_min, r_max = 0.11 * esc, 0.27 * esc
        cv = self.cv
        # tamanos de letra en PIXELES (numero negativo en Tk): escalan con la ventana
        t_tit, t_ind, t_pie = int(esc * 0.06), int(esc * 0.032), int(esc * 0.03)
        cv.coords(self._titulo, cx, h * 0.035)
        cv.coords(self._indicacion, cx, h * 0.035 + t_tit * 1.45)
        cv.coords(self._cuenta, cx, cy + r_max + esc * 0.06)
        cv.coords(self._pie, cx, h - esc * 0.07)
        cv.coords(self._ayuda, 12, h - 10)
        cv.itemconfig(self._titulo, font=(FUENTE, -t_tit, "bold"))
        cv.itemconfig(self._indicacion, font=(FUENTE, -t_ind))
        cv.itemconfig(self._cuenta, font=(FUENTE, -int(esc * 0.07), "bold"))
        cv.itemconfig(self._pie, font=(FUENTE, -t_pie))
        cv.itemconfig(self._ayuda, font=(FUENTE, -11))

        if self._modo == "practica" and self._segundos() >= C.GUIA_PRACTICA_S:
            self._modo, self._tecnica = "espera", None
            self._texto_espera = ("Práctica terminada", "Respira con normalidad.")

        datos = C.GUIA_TECNICAS.get(self._tecnica) if self._modo != "espera" else None
        if datos is None:                           # espera (o tecnica sin guia definida)
            texto, detalle = self._texto_espera if self._modo == "espera" else (
                "Respira con normalidad", "")
            self._poner(cx, cy, (r_min + r_max) / 2 * 0.8, "#f1eef8", texto, "",
                        -int(esc * 0.065))
            cv.itemconfig(self._titulo, text="")
            cv.itemconfig(self._indicacion, text="")
            cv.itemconfig(self._pie, text=detalle)
            return

        t = self._segundos()
        cv.itemconfig(self._titulo, text=self._tecnica)
        cv.itemconfig(self._indicacion, text=datos["indicacion"])
        pie = "Práctica" if self._modo == "practica" else ""
        if self._modo == "practica":
            falta = max(0, C.GUIA_PRACTICA_S - t)
            pie += f" · termina en {int(falta)} s"
        cv.itemconfig(self._pie, text=pie)

        if not datos["pasos"]:                      # mindfulness: frases, sin ritmo
            frases = datos["frases"]
            k = int(t // datos["cambio_frase_s"]) % len(frases)
            pulso = 1 + 0.03 * math.sin(2 * math.pi * t / 8.0)     # movimiento muy leve
            self._poner(cx, cy, r_max * 0.85 * pulso, "#eeeaf6", frases[k], "",
                        -int(esc * 0.042))
            return

        pasos = datos["pasos"]
        ciclo = sum(seg for _, seg in pasos)
        tc = t % ciclo
        inicio, radio = 0.0, r_min
        for i, (accion, seg) in enumerate(pasos):
            if tc < inicio + seg or i == len(pasos) - 1:
                f = (tc - inicio) / seg
                if accion == "Inhala":
                    radio = r_min + (r_max - r_min) * _suave(f)
                    texto = "Inhala"
                elif accion == "Exhala":
                    radio = r_max - (r_max - r_min) * _suave(f)
                    texto = "Exhala"
                else:                               # Manten: el circulo queda quieto
                    anterior = pasos[i - 1][0] if i > 0 else pasos[-1][0]
                    lleno = anterior == "Inhala"
                    radio = r_max if lleno else r_min
                    texto = "Mantén el aire" if lleno else "Mantén sin aire"
                cuenta = str(max(1, math.ceil(seg - (tc - inicio))))
                self._poner(cx, cy, radio, COLOR_CIRCULO.get(accion, "#eeeaf6"), texto,
                            cuenta, -int(esc * 0.085))
                return
            inicio += seg

    def _poner(self, cx, cy, r, color, texto, cuenta, tam):
        self.cv.coords(self._circulo, cx - r, cy - r, cx + r, cy + r)
        self.cv.itemconfig(self._circulo, fill=color)
        self.cv.coords(self._accion, cx, cy)
        self.cv.itemconfig(self._accion, text=texto, font=(FUENTE, tam, "bold"))
        self.cv.itemconfig(self._cuenta, text=cuenta)
