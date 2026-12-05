"""
Ventana principal de SOMA (Tkinter + grafica matplotlib incrustada).

Distribucion (igual que la version 0.3):
  - Encabezado: SOMA, fecha/hora de la sesion y cronometro.
  - Izquierda: ECG de los ultimos 10 s, tendencia del GSR (ultimos 3 min),
    tarjetas FC / RMSSD / GSR,
    estado de la senal y resumen ANTES / DURANTE / DESPUES.
  - Panel derecho: conexion del equipo, calibracion del GSR, tecnica de
    relajacion, modo (manual o protocolo estandarizado) y botones.
"""
import os
import time
import traceback
from types import SimpleNamespace
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog

import numpy as np
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

from . import config as C
from . import exportacion
from .dispositivo import Dispositivo, listar_puertos
from .procesamiento import (detectar_picos_r, analizar_rr, metricas_segmento, fmt, fmt_pct,
                            FiltroTiempoReal, DESCRIPCION_FILTRO, gsr_nivel, gsr_hay_contacto,
                            gsr_tonico)
from .sesion import Sesion, NOMBRE_FASE, LINEA_BASE, TECNICA, RECUPERACION, COMPLETO
from . import voluntarios
from . import calibracion
from .guia import GuiaRespiracion, descripcion_ritmo

FS = C.FS
OPCION_DEMO = "Modo demostración (ECG grabado)"
SIN_PUERTOS = "No se detectan puertos COM"
FUENTE = "Segoe UI"


class VentanaSOMA:
    def __init__(self, root):
        self.root = root
        self.dev = Dispositivo()
        self.sesion = None
        self.puerto_sel = tk.StringVar()
        self.tecnica_sel = tk.StringVar(value=C.TECNICAS[0])
        self.modo_protocolo = tk.BooleanVar(value=False)
        self.min_base = tk.StringVar(value=str(C.PROTOCOLO_LINEA_BASE_MIN))
        self.min_tecnica = tk.StringVar(value=str(C.PROTOCOLO_TECNICA_MIN))
        self.min_recup = tk.StringVar(value=str(C.PROTOCOLO_RECUPERACION_MIN))
        self.nombre_voluntario = ""      # solo se muestra en pantalla, no va a los archivos
        self._puertos = {}               # texto visible -> nombre del puerto (COMx)
        self._colores_boton = {}
        self._t_bateria, self._aviso_bat = -1e9, ""
        self._calib = None               # calibracion del GSR en curso (ver _calibrar_gsr)
        self._n_msg_equipo = 0           # mensajes "#" del firmware ya mostrados
        self.guia = None                 # ventana de guia de respiracion para el paciente
        self._reiniciar_indicadores()

        esc = root.winfo_fpixels("1i") / 96.0      # escala de pantalla de Windows
        self.px = lambda n: int(round(n * esc))

        root.title(f"SOMA {C.VERSION} - Monitoreo de respuesta autonómica")
        root.configure(bg="white")
        root.minsize(self.px(1100), self.px(680))
        try:
            root.state("zoomed")
        except tk.TclError:
            root.geometry(f"{self.px(1400)}x{self.px(860)}")

        self._estilos()
        self._construir_encabezado()
        cuerpo = tk.Frame(root, bg="white")
        cuerpo.pack(fill="both", expand=True)
        self._construir_panel(cuerpo)
        self._construir_zona_principal(cuerpo)
        self._actualizar_puertos()
        self._mostrar_sin_sesion()

        root.protocol("WM_DELETE_WINDOW", self._al_cerrar)
        self._ciclo()

    def _reiniciar_indicadores(self):
        self.ultimo_hrv = -1e9
        self.fc_txt, self.rmssd_txt = "--", "--"
        # Filtro de la grafica en vivo: guarda solo los ultimos 10 s ya filtrados
        self.filtro_vivo = FiltroTiempoReal()
        self.ecg_vivo = np.zeros(0)
        self.n_filtradas = 0
        self._aviso_gsr = ""             # aviso del GSR que se agrega a la linea de calidad

    # ==================================================================
    #  Construccion de la ventana
    # ==================================================================
    def _estilos(self):
        st = ttk.Style(self.root)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure("TCombobox", padding=self.px(5), fieldbackground="white",
                     background=C.LILA_BOTON, bordercolor=C.LINEA, arrowcolor=C.MORADO)
        st.map("TCombobox", fieldbackground=[("readonly", "white"), ("disabled", "#f4f2f8")],
               foreground=[("disabled", C.GRIS_DESACTIVADO)])
        self.root.option_add("*TCombobox*Listbox.font", (FUENTE, 10))
        self.root.option_add("*TCombobox*Listbox.selectBackground", C.MORADO)

    def _construir_encabezado(self):
        enc = tk.Frame(self.root, bg="white")
        enc.pack(fill="x", padx=self.px(24), pady=(self.px(12), self.px(6)))
        tk.Label(enc, text="SOMA", font=(FUENTE, 24, "bold"), fg=C.MORADO,
                 bg="white").pack(side="left")
        bloque = tk.Frame(enc, bg="white")
        bloque.pack(side="left", padx=(self.px(14), 0))
        tk.Label(bloque, text="Monitoreo de respuesta autonómica", font=(FUENTE, 12),
                 fg=C.TINTA, bg="white").pack(anchor="w")
        self.lbl_inicio = tk.Label(bloque, text="", font=(FUENTE, 9), fg=C.GRIS, bg="white")
        self.lbl_inicio.pack(anchor="w")
        tk.Label(bloque, text=C.AVISO_NO_DIAGNOSTICO, font=(FUENTE, 8), fg=C.GRIS,
                 bg="white").pack(anchor="w")

        reloj = tk.Frame(enc, bg="white")
        reloj.pack(side="right")
        self.lbl_reloj = tk.Label(reloj, text="00:00", font=(FUENTE, 20, "bold"),
                                  fg=C.TINTA, bg="white")
        self.lbl_reloj.pack(anchor="e")
        tk.Label(reloj, text="tiempo de sesión", font=(FUENTE, 8), fg=C.GRIS,
                 bg="white").pack(anchor="e")

        # Fase del protocolo y cuenta regresiva (solo visible durante un protocolo)
        self.lbl_fase = tk.Label(enc, text="", font=(FUENTE, 13, "bold"), fg=C.MORADO,
                                 bg=C.MORADO_CLARO, justify="center", padx=self.px(14),
                                 pady=self.px(4))

        self.lbl_demo = tk.Label(enc, text="  MODO DEMOSTRACIÓN · ECG grabado, no es un paciente  ",
                                 font=(FUENTE, 9, "bold"), fg="white", bg=C.AMBAR)
        tk.Frame(self.root, bg=C.LINEA, height=1).pack(fill="x", padx=self.px(24))

    def _titulo(self, padre, texto, arriba=14):
        tk.Label(padre, text=texto, font=(FUENTE, 12, "bold"), fg=C.TINTA, bg="white",
                 anchor="w").pack(fill="x", pady=(self.px(arriba), self.px(6)))

    def _boton(self, padre, texto, comando, tipo="secundario"):
        colores = {"primario": (C.MORADO, "white", C.MORADO_OSCURO),
                   "secundario": (C.LILA_BOTON, C.TINTA, C.LILA_BOTON_HOVER),
                   "salida": (C.ROSA_BOTON, C.TINTA, C.ROSA_BOTON_HOVER)}
        bg, fg, act = colores[tipo]
        b = tk.Button(padre, text=texto, command=comando, bg=bg, fg=fg, activebackground=act,
                      activeforeground=fg, relief="flat", bd=0, cursor="hand2",
                      font=(FUENTE, 10, "bold" if tipo == "primario" else "normal"),
                      padx=self.px(8), pady=self.px(7),
                      disabledforeground=C.GRIS_DESACTIVADO)
        self._colores_boton[b] = bg
        return b

    def _habilitar(self, boton, activo):
        estado = "normal" if activo else "disabled"
        if str(boton["state"]) != estado:
            boton.config(state=estado, bg=self._colores_boton[boton] if activo else "#f1eff5",
                         cursor="hand2" if activo else "arrow")

    def _construir_panel(self, cuerpo):
        p = tk.Frame(cuerpo, bg="white", width=self.px(320))
        p.pack(side="right", fill="y", padx=(self.px(8), self.px(24)), pady=(0, self.px(14)))
        p.pack_propagate(False)
        ancho_texto = self.px(310)

        # --- conexion ---
        self._titulo(p, "Conexión del equipo", arriba=10)
        self.lbl_conexion = tk.Label(p, text="", font=(FUENTE, 10, "bold"), bg="white",
                                     anchor="nw", justify="left", wraplength=ancho_texto,
                                     height=2)      # alto fijo: el panel no salta
        self.lbl_conexion.pack(fill="x")
        self.cmb_puerto = ttk.Combobox(p, textvariable=self.puerto_sel, state="readonly",
                                       font=(FUENTE, 10))
        self.cmb_puerto.pack(fill="x", pady=(self.px(6), self.px(6)))
        self.cmb_puerto.bind("<<ComboboxSelected>>", lambda _e: self._actualizar_botones())
        fila = tk.Frame(p, bg="white")
        fila.pack(fill="x")
        self.btn_puertos = self._boton(fila, "Actualizar puertos", self._actualizar_puertos)
        self.btn_puertos.pack(side="left", fill="x", expand=True, padx=(0, self.px(3)))
        self.btn_conectar = self._boton(fila, "Conectar HealthyPi", self._conectar, "primario")
        self.btn_conectar.pack(side="left", fill="x", expand=True, padx=(self.px(3), 0))

        # --- calibracion del GSR ---
        self.btn_calibrar = self._boton(p, "Calibrar GSR (electrodos sin tocar la piel)",
                                        self._calibrar_gsr)
        self.btn_calibrar.pack(fill="x", pady=(self.px(6), 0))
        self.lbl_calib = tk.Label(p, text="", font=(FUENTE, 8), bg="white", anchor="w",
                                  justify="left", wraplength=ancho_texto)
        self.lbl_calib.pack(fill="x", pady=(self.px(2), 0))
        self._mostrar_estado_calibracion()

        # --- tecnica ---
        self._titulo(p, "Técnica de relajación", arriba=18)
        caja = tk.Frame(p, bg=C.MORADO_CLARO, padx=self.px(10), pady=self.px(8))
        caja.pack(fill="x")
        self.radios = []
        for t in C.TECNICAS:
            r = tk.Radiobutton(caja, text=t, value=t, variable=self.tecnica_sel,
                               font=(FUENTE, 10), bg=C.MORADO_CLARO, fg=C.TINTA,
                               activebackground=C.MORADO_CLARO, selectcolor="white",
                               anchor="w", cursor="hand2", highlightthickness=0)
            r.pack(fill="x", pady=self.px(1))
            self.radios.append(r)
        self.btn_guia = self._boton(p, "Abrir guía para el paciente", self._abrir_guia)
        self.btn_guia.pack(fill="x", pady=(self.px(6), 0))

        # --- modo de registro ---
        self.chk_protocolo = tk.Checkbutton(
            p, text="Protocolo estandarizado (fases automáticas)", variable=self.modo_protocolo,
            command=self._al_cambiar_modo, font=(FUENTE, 10), bg="white", fg=C.TINTA,
            activebackground="white", selectcolor="white", anchor="w", cursor="hand2",
            highlightthickness=0)
        self.chk_protocolo.pack(fill="x", pady=(self.px(10), 0))
        fila_p = tk.Frame(p, bg="white")
        fila_p.pack(fill="x", pady=(self.px(2), 0))
        self.spins = []
        for texto, var in (("Base", self.min_base), ("Técnica", self.min_tecnica),
                           ("Recup.", self.min_recup)):
            tk.Label(fila_p, text=texto, font=(FUENTE, 9), fg=C.GRIS,
                     bg="white").pack(side="left", padx=(0, self.px(3)))
            sp = tk.Spinbox(fila_p, from_=1, to=C.PROTOCOLO_MAX_MIN, increment=1,
                            textvariable=var, width=3, font=(FUENTE, 10), justify="center",
                            relief="solid", bd=1, highlightthickness=0,
                            disabledbackground="#f4f2f8")
            sp.pack(side="left", padx=(0, self.px(8)))
            self.spins.append(sp)
        tk.Label(fila_p, text="min", font=(FUENTE, 9), fg=C.GRIS, bg="white").pack(side="left")

        self.btn_ini = self._boton(p, "▶  Iniciar técnica", self._iniciar, "primario")
        self.btn_ini.pack(fill="x", pady=(self.px(12), self.px(6)))
        self.btn_fin = self._boton(p, "■  Finalizar técnica", self._finalizar)
        self.btn_fin.pack(fill="x")
        self.btn_evento = self._boton(p, "⚑  Marcar evento (ansiedad, movimiento…)",
                                      self._marcar_evento)
        self.btn_evento.pack(fill="x", pady=(self.px(6), 0))

        self.lbl_estado = tk.Label(p, text="", font=(FUENTE, 9), fg=C.GRIS, bg="white",
                                   anchor="nw", justify="left", wraplength=ancho_texto)
        self.lbl_estado.pack(fill="x", pady=(self.px(10), 0))

        # --- parte inferior del panel ---
        self.lbl_aviso = tk.Label(p, text="", font=(FUENTE, 8), fg=C.GRIS, bg="white",
                                  anchor="w", justify="left", wraplength=ancho_texto)
        self.lbl_aviso.pack(side="bottom", fill="x", pady=(self.px(6), 0))
        self.btn_salir = self._boton(p, "Finalizar sesión", self._finalizar_sesion, "salida")
        self.btn_salir.pack(side="bottom", fill="x")
        self.btn_pdf = self._boton(p, "Exportar reporte PDF", self._exportar_pdf)
        self.btn_pdf.pack(side="bottom", fill="x", pady=(0, self.px(6)))

    def _construir_zona_principal(self, cuerpo):
        zona = tk.Frame(cuerpo, bg="white")
        zona.pack(side="left", fill="both", expand=True,
                  padx=(self.px(24), self.px(8)), pady=(self.px(8), self.px(14)))

        # --- resumen (abajo) ---
        self.frm_res = tk.Frame(zona, bg="white")
        self.frm_res.pack(side="bottom", fill="x", pady=(self.px(10), 0))

        # --- estado de la senal ---
        self.lbl_calidad = tk.Label(zona, text="", font=(FUENTE, 10), fg=C.GRIS, bg="white",
                                    anchor="w", justify="left")
        self.lbl_calidad.pack(side="bottom", fill="x", pady=(self.px(8), 0))

        # --- tarjetas ---
        fila = tk.Frame(zona, bg="white")
        fila.pack(side="bottom", fill="x", pady=(self.px(8), 0))
        self.tarjetas = {}
        datos = [("fc", "Frecuencia cardíaca", "lpm"), ("rmssd", "HRV (RMSSD)", "ms"),
                 ("gsr", "GSR", C.GSR_UNIDAD)]
        for i, (clave, titulo, unidad) in enumerate(datos):
            fila.columnconfigure(i, weight=1, uniform="tarjeta")
            t = tk.Frame(fila, bg=C.MORADO_CLARO, padx=self.px(14), pady=self.px(8))
            t.grid(row=0, column=i, sticky="nsew",
                   padx=(0 if i == 0 else self.px(6), 0 if i == 2 else self.px(6)))
            t.columnconfigure(0, weight=1)
            tk.Label(t, text=titulo, font=(FUENTE, 10), fg=C.GRIS,
                     bg=C.MORADO_CLARO).grid(row=0, column=0, sticky="w")
            nota = tk.Label(t, text="", font=(FUENTE, 8), fg=C.GRIS, bg=C.MORADO_CLARO)
            nota.grid(row=0, column=1, sticky="e")
            val = tk.Label(t, text="--", font=(FUENTE, 26, "bold"), fg=C.TINTA,
                           bg=C.MORADO_CLARO)
            val.grid(row=1, column=0, sticky="w")
            tk.Label(t, text=unidad, font=(FUENTE, 11), fg=C.GRIS,
                     bg=C.MORADO_CLARO).grid(row=1, column=1, sticky="se", pady=(0, self.px(6)))
            self.tarjetas[clave] = (val, nota)

        # --- ECG (ocupa el resto del espacio) ---
        import matplotlib
        matplotlib.rcParams.update({"font.family": [FUENTE, "DejaVu Sans"], "font.size": 10})
        self.fig = Figure(facecolor="white")
        self.canvas = FigureCanvasTkAgg(self.fig, master=zona)
        self.canvas.get_tk_widget().configure(bg="white", highlightthickness=0)
        self.canvas.get_tk_widget().pack(side="top", fill="both", expand=True)
        self.ax_ecg = self.fig.add_axes([0.075, 0.55, 0.915, 0.37])
        self.ax_ecg.set_title("Electrocardiograma (últimos 10 s)", loc="left",
                              fontsize=11, color=C.TINTA)
        self.ax_ecg.set_title(f"Filtro: {DESCRIPCION_FILTRO}", loc="right",
                              fontsize=8, color=C.GRIS)
        self.ax_ecg.set_xlabel("Tiempo (s)", color=C.GRIS)
        self.ax_ecg.set_ylabel("Amplitud (cuentas ADC)", color=C.GRIS)
        self.ax_ecg.grid(alpha=0.25)
        for s in ("top", "right"):
            self.ax_ecg.spines[s].set_visible(False)
        # La linea y los picos se redibujan solos (rapido); el resto solo si cambia la escala.
        self.linea_ecg, = self.ax_ecg.plot([], [], color="#c0392b", lw=1.1, animated=True)
        self.marcas_r, = self.ax_ecg.plot([], [], "o", color=C.AZUL, ms=5, animated=True)
        self.ax_ecg.set_xlim(0, C.VENTANA_ECG_S)
        self.ax_ecg.set_ylim(-1, 1)

        # --- GSR (debajo del ECG): sesion completa, senal en gris + nivel tonico ---
        self.ax_gsr = self.fig.add_axes([0.075, 0.10, 0.915, 0.31])
        self.ax_gsr.set_title("GSR – nivel de activación (sesión completa)", loc="left",
                              fontsize=11, color=C.TINTA)
        self.ax_gsr.set_title(f"Verde: nivel tónico · gris: señal · {C.GSR_UNIDAD} · "
                              "más alto = más activación", loc="right", fontsize=8, color=C.GRIS)
        self.ax_gsr.set_xlabel("Minutos desde el inicio de la sesión", color=C.GRIS)
        self.ax_gsr.set_ylabel(C.GSR_UNIDAD, color=C.GRIS)
        self.ax_gsr.grid(alpha=0.25)
        for s in ("top", "right"):
            self.ax_gsr.spines[s].set_visible(False)
        self.linea_gsr, = self.ax_gsr.plot([], [], color="#b5b5b5", lw=0.8, animated=True)
        self.linea_tonico, = self.ax_gsr.plot([], [], color="#2e7d4f", lw=2.2, animated=True)
        self._fases_gsr = []             # franjas de color de las fases (antes/tecnica/despues)
        self._dibujos_eventos = []       # lineas de los eventos marcados en la grafica del GSR
        self._n_eventos_dibujados = 0
        self._firma_fases = None         # para redibujar las franjas solo si cambian
        self.ax_gsr.set_xlim(0, C.GSR_GRAFICA_MIN_MIN)
        self.ax_gsr.set_ylim(0, 1)
        self._fondo_ecg = None
        self.canvas.mpl_connect("draw_event", self._al_redibujar_ecg)

        self._dibujar_resumen(None)

    # ---------- grafica del ECG ----------
    def _al_redibujar_ecg(self, _evento):
        """Tras un dibujo completo, guarda el fondo y pinta la linea encima."""
        self._fondo_ecg = self.canvas.copy_from_bbox(self.fig.bbox)
        self._pintar_lineas()

    def _pintar_lineas(self):
        self.ax_ecg.draw_artist(self.linea_ecg)
        self.ax_ecg.draw_artist(self.marcas_r)
        self.ax_gsr.draw_artist(self.linea_gsr)
        self.ax_gsr.draw_artist(self.linea_tonico)

    def _ajustar_tamano_grafica(self):
        """
        Hace que la grafica mida exactamente lo mismo que su espacio en la ventana.
        (Con la escala de Windows al 125 % o 150 %, matplotlib puede agrandarla al
        arrancar y quedar recortada a la derecha y abajo.)
        """
        wdg = self.canvas.get_tk_widget()
        w, h = wdg.winfo_width(), wdg.winfo_height()
        if w < 50 or h < 50:
            return
        if abs(self.fig.bbox.width - w) > 2 or abs(self.fig.bbox.height - h) > 2:
            self.canvas.resize(SimpleNamespace(width=w, height=h))
            self._fondo_ecg = None
            self.canvas.draw()

    def _ajustar_escala(self, ax, ylim):
        """Cambia la escala vertical de ax solo si hace falta. True si cambio."""
        if ylim is None:
            return False
        lo, hi = ax.get_ylim()
        span = hi - lo
        fuera = ylim[0] < lo or ylim[1] > hi
        muy_holgado = (ylim[1] - ylim[0]) < 0.6 * span
        if fuera or muy_holgado:
            extra = 0.12 * (ylim[1] - ylim[0])     # holgura para no redibujar seguido
            ax.set_ylim(ylim[0] - extra, ylim[1] + extra)
            return True
        return False

    def _refrescar_ecg(self, ylim=None, ylim_gsr=None):
        """Si cambia alguna escala vertical redibuja todo; si no, solo las lineas (blit)."""
        if self._ajustar_escala(self.ax_ecg, ylim):
            self._fondo_ecg = None
        if self._ajustar_escala(self.ax_gsr, ylim_gsr):
            self._fondo_ecg = None
        if self._fondo_ecg is None:
            self.canvas.draw()              # dispara _al_redibujar_ecg
            return
        self.canvas.restore_region(self._fondo_ecg)
        self._pintar_lineas()
        self.canvas.blit(self.fig.bbox)

    # ==================================================================
    #  Conexion del equipo
    # ==================================================================
    def _actualizar_puertos(self):
        puertos = listar_puertos()
        self._puertos = {texto: dev for dev, texto, _ in puertos}
        opciones = list(self._puertos) + [OPCION_DEMO]
        self.cmb_puerto["values"] = opciones
        actual = self.puerto_sel.get()
        if actual not in opciones or actual == SIN_PUERTOS:
            probable = [texto for _, texto, es_hp in puertos if es_hp]
            if probable:
                self.puerto_sel.set(probable[0])
            elif puertos:
                self.puerto_sel.set(puertos[0][1])
            else:
                self.puerto_sel.set(SIN_PUERTOS)
        n = len(puertos)
        self._aviso("No se detectó ningún puerto COM. Conecte el cable USB del HealthyPi y "
                    "presione «Actualizar puertos»." if n == 0 else
                    f"{n} puerto(s) COM detectado(s).")
        self._actualizar_botones()

    def _conectar(self):
        if self.dev.estado == "conectado":
            self.dev.desconectar()
            self._aviso("Equipo desconectado. Los datos registrados se conservan; puede "
                        "volver a conectar para continuar la sesión.")
            return
        sel = self.puerto_sel.get()
        demo = sel == OPCION_DEMO
        if not demo and sel not in self._puertos:
            self._aviso("Seleccione un puerto. Si no aparece, conecte el cable USB del "
                        "HealthyPi y presione «Actualizar puertos».", C.ROJO)
            return
        ruta = None
        if demo:
            ruta = C.ARCHIVO_DEMO if os.path.exists(C.ARCHIVO_DEMO) else filedialog.askopenfilename(
                title="Elija un ECG grabado (CSV con columna 'ecg')",
                filetypes=[("Archivo CSV", "*.csv")])
            if not ruta:
                return

        # No mezclar un ECG grabado con uno real en la misma sesion
        if self.sesion is not None and self.sesion.demo != demo and self.dev.n_ecg() >= 10:
            tipo = "de demostración" if self.sesion.demo else "con el HealthyPi"
            if not messagebox.askyesno(
                    "Cambiar de fuente de datos",
                    f"Hay una sesión {tipo} en curso.\n\nPara cambiar de fuente se finalizará y "
                    "guardará esa sesión. ¿Desea continuar?"):
                return
            self._cerrar_sesion(guardar=True)
        elif self.sesion is not None and self.sesion.demo != demo:
            self._cerrar_sesion(guardar=False)

        nueva = self.sesion is None
        codigo = None
        if nueva and not demo:
            elegido = self._pedir_voluntario()
            if elegido is None:
                return                      # se cancelo: no se conecta
            codigo, self.nombre_voluntario = elegido
        elif nueva:
            self.nombre_voluntario = ""
        if nueva:
            self.dev.reiniciar_datos()
        if demo:
            ok, msg = self.dev.conectar_demo(ruta)
        else:
            self.lbl_conexion.config(text=f"● Conectando a {self._puertos[sel]}…", fg=C.AMBAR)
            self.root.update_idletasks()
            ok, msg = self.dev.conectar_serial(self._puertos[sel])
        if not ok:
            self._aviso(msg, C.ROJO)
            return
        if nueva:
            self.sesion = Sesion(demo=demo, voluntario=codigo)
            self.sesion.calibracion_gsr = calibracion.texto_estado()
            self._reiniciar_indicadores()
            texto = "Sesión iniciada: " + self.sesion.inicio.strftime("%d/%m/%Y %H:%M")
            if codigo:
                texto += f"   ·   Voluntario {codigo}"
                if self.nombre_voluntario:
                    texto += f" ({self.nombre_voluntario})"
            self.lbl_inicio.config(text=texto)
            if demo:
                self.lbl_demo.pack(side="right", padx=self.px(20))
            self._texto_inicio_sesion()
        self._aviso(msg, C.VERDE)

    # ==================================================================
    #  Calibracion del GSR
    # ==================================================================
    def _mostrar_estado_calibracion(self):
        e = calibracion.estado()
        if e["calibrado"]:
            self.lbl_calib.config(text=f"GSR calibrado el {e['fecha']} · referencia "
                                  f"{e['ref_mv']:.0f} mV", fg=C.GRIS)
        else:
            self.lbl_calib.config(text="GSR sin calibrar: calibre antes de la primera sesión.",
                                  fg=C.AMBAR)

    def _calibrar_gsr(self):
        """Paso 1: instrucciones. La medicion sigue en _tarea_calibracion (cada ciclo)."""
        if self.dev.estado != "conectado":
            return
        if not messagebox.askokcancel(
                "Calibrar GSR",
                "1. Deje los electrodos GSR conectados al cable, pero SIN tocar la piel "
                "(que cuelguen en el aire, sin tocar la mesa).\n"
                "2. Presione Aceptar y no mueva los cables durante "
                f"{C.GSR_CALIB_S} segundos.\n\n"
                "Se medirá el voltaje «sin contacto» del tinyGSR (nivel GSR = 0)."):
            return
        if self.dev.es_demo:
            self.dev.simular_sin_contacto(C.GSR_CALIB_S + 1)
        self._calib = {"t0": time.time(), "k0": self.dev.n_gsr()}
        self._actualizar_botones()

    def _tarea_calibracion(self):
        """Cuenta regresiva y, al terminar, evalua y ofrece guardar la calibracion."""
        if self._calib is None:
            return
        pasado = time.time() - self._calib["t0"]
        if pasado < C.GSR_CALIB_S:
            self._aviso(f"Calibrando GSR… no mueva los electrodos "
                        f"({C.GSR_CALIB_S - pasado:.0f} s)", C.AMBAR)
            return
        valores = self.dev.copia_gsr_desde(self._calib["k0"])
        self._calib = None
        ok, ref, mensaje = calibracion.evaluar(valores)
        if not ok:
            self._aviso("Calibración no válida: " + mensaje, C.ROJO)
            messagebox.showwarning("Calibración no válida", mensaje)
            return
        anterior = calibracion.referencia_mv()
        if not messagebox.askyesno(
                "Calibración del GSR",
                f"{mensaje}\n\nReferencia anterior: {anterior:.0f} mV.\n\n"
                "¿Guardar esta calibración?"):
            self._aviso("Calibración descartada; se mantiene la anterior.")
            return
        try:
            calibracion.guardar(ref)
        except OSError as e:
            messagebox.showerror("No se pudo guardar", f"No se pudo guardar la calibración:\n{e}")
            return
        if self.sesion is not None:
            self.sesion.calibracion_gsr = calibracion.texto_estado()
        self._mostrar_estado_calibracion()
        self._aviso("GSR calibrado. Ahora coloque los electrodos en la palma: la tarjeta GSR "
                    f"debe mostrar un número mayor que {C.GSR_NIVEL_MIN_CONTACTO:g}.", C.VERDE)

    # ==================================================================
    #  Voluntario
    # ==================================================================
    def _pedir_voluntario(self):
        """
        Ventana para elegir el codigo del voluntario y escribir su nombre o
        iniciales. Devuelve (codigo, nombre) o None si se cancela.
        El nombre se guarda en voluntarios.csv, APARTE de los datos de la sesion.
        """
        registro = voluntarios.cargar()
        sugerido = voluntarios.siguiente_codigo(registro)
        resultado = {}

        dlg = tk.Toplevel(self.root)
        dlg.title("Voluntario de la sesión")
        dlg.configure(bg="white")
        dlg.resizable(False, False)
        dlg.transient(self.root)
        marco = tk.Frame(dlg, bg="white", padx=self.px(20), pady=self.px(16))
        marco.pack(fill="both", expand=True)
        tk.Label(marco, text="Voluntario de la sesión", font=(FUENTE, 13, "bold"), fg=C.TINTA,
                 bg="white").grid(row=0, column=0, columnspan=2, sticky="w")

        tk.Label(marco, text="Código", font=(FUENTE, 10), fg=C.GRIS,
                 bg="white").grid(row=1, column=0, sticky="w", pady=(self.px(12), self.px(2)))
        cod_var = tk.StringVar(value=sugerido)
        cmb = ttk.Combobox(marco, textvariable=cod_var, font=(FUENTE, 11), width=12,
                           values=sorted(registro))
        cmb.grid(row=2, column=0, sticky="w", padx=(0, self.px(12)))

        tk.Label(marco, text="Nombre o iniciales (opcional)", font=(FUENTE, 10), fg=C.GRIS,
                 bg="white").grid(row=1, column=1, sticky="w", pady=(self.px(12), self.px(2)))
        nom_var = tk.StringVar()
        ent = tk.Entry(marco, textvariable=nom_var, font=(FUENTE, 11), width=28, relief="solid",
                       bd=1)
        ent.grid(row=2, column=1, sticky="we", ipady=self.px(3))

        lbl_info = tk.Label(marco, text="", font=(FUENTE, 9), fg=C.GRIS, bg="white",
                            anchor="w", justify="left")
        lbl_info.grid(row=3, column=0, columnspan=2, sticky="w", pady=(self.px(6), 0))
        tk.Label(marco, text="El nombre se guarda aparte, en «voluntarios.csv». En los archivos "
                 "de la sesión\n(ECG, resumen, PDF) solo aparece el código.",
                 font=(FUENTE, 9), fg=C.GRIS, bg="white", justify="left").grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(self.px(8), 0))

        def al_cambiar_codigo(*_):
            cod = voluntarios.normalizar_codigo(cod_var.get())
            if cod in registro:
                nom_var.set(registro[cod]["nombre"])
                lbl_info.config(text=f"Voluntario ya registrado ({registro[cod]['fecha']}).",
                                fg=C.VERDE)
            else:
                lbl_info.config(text="Voluntario nuevo.", fg=C.GRIS)
        cmb.bind("<<ComboboxSelected>>", al_cambiar_codigo)
        cod_var.trace_add("write", al_cambiar_codigo)
        al_cambiar_codigo()

        def aceptar(_e=None):
            cod = voluntarios.normalizar_codigo(cod_var.get())
            if not voluntarios.codigo_valido(cod):
                lbl_info.config(text="Código no válido: use solo letras, números, «-» o «_» "
                                "(por ejemplo V03).", fg=C.ROJO)
                return
            try:
                datos = voluntarios.registrar(cod, nom_var.get())
            except OSError as e:
                messagebox.showerror("No se pudo guardar",
                                     f"No se pudo guardar el registro de voluntarios:\n{e}",
                                     parent=dlg)
                return
            resultado["valor"] = (cod, datos[cod]["nombre"])
            dlg.destroy()

        botones = tk.Frame(marco, bg="white")
        botones.grid(row=5, column=0, columnspan=2, sticky="e", pady=(self.px(14), 0))
        self._boton(botones, "Cancelar", dlg.destroy).pack(side="left", padx=(0, self.px(6)))
        self._boton(botones, "Aceptar y conectar", aceptar, "primario").pack(side="left")
        dlg.bind("<Return>", aceptar)
        dlg.bind("<Escape>", lambda _e: dlg.destroy())

        dlg.update_idletasks()        # centrar sobre la ventana principal
        x = self.root.winfo_rootx() + (self.root.winfo_width() - dlg.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - dlg.winfo_height()) // 3
        dlg.geometry(f"+{max(0, x)}+{max(0, y)}")
        ent.focus_set()
        dlg.grab_set()
        self.root.wait_window(dlg)
        return resultado.get("valor")

    # ==================================================================
    #  Protocolo estandarizado
    # ==================================================================
    def _al_cambiar_modo(self):
        self._actualizar_botones()
        if self.sesion is not None and self.sesion.actual is None:
            self._texto_inicio_sesion()

    def _texto_inicio_sesion(self):
        if self.modo_protocolo.get():
            txt = ("Modo protocolo. Revise la señal, seleccione la técnica y presione "
                   "«Iniciar protocolo». La línea base empieza al presionarlo.")
        else:
            txt = ("Registrando línea base.\nSeleccione la técnica y presione «Iniciar "
                   "técnica» cuando intervenga.")
        self.lbl_estado.config(text=txt, fg=C.GRIS)

    def _minutos_protocolo(self):
        """Lee las tres duraciones (min). Devuelve la tupla o None si alguna no es valida."""
        valores = []
        for nombre, var in (("línea base", self.min_base), ("técnica", self.min_tecnica),
                            ("recuperación", self.min_recup)):
            try:
                v = float(var.get().replace(",", "."))
            except ValueError:
                v = -1
            if not 0.5 <= v <= C.PROTOCOLO_MAX_MIN:
                self._aviso(f"Duración de {nombre} no válida: escriba un número de minutos "
                            f"entre 0.5 y {C.PROTOCOLO_MAX_MIN}.", C.ROJO)
                return None
            valores.append(v)
        return tuple(valores)

    def _estado_conexion(self):
        """(texto, color, recibiendo_datos) segun el estado del equipo."""
        d = self.dev
        if d.estado == "conectado":
            if d.segundos_sin_datos() > C.SEGUNDOS_SIN_DATOS:
                return (f"● Conectado a {d.nombre}, pero no llegan datos. "
                        "¿Está encendido el HealthyPi?", C.AMBAR, False)
            if d.es_demo:
                return "● Modo demostración en curso", C.AMBAR, True
            return f"● HealthyPi conectado ({d.nombre})", C.VERDE, True
        if d.estado == "perdida":
            return ("● Conexión perdida. Reconecte el cable USB y presione «Conectar».",
                    C.ROJO, False)
        if d.estado == "fin_archivo":
            return "● Terminó el archivo de demostración", C.AMBAR, False
        return "● HealthyPi no conectado", C.ROJO, False

    # ==================================================================
    #  Acciones del psicologo
    # ==================================================================
    def _iniciar(self):
        if self.sesion is None:
            return
        n = self.dev.n_ecg()
        if self.modo_protocolo.get():
            minutos = self._minutos_protocolo()
            if minutos is None:
                return
            if self.sesion.iniciar_protocolo(self.tecnica_sel.get(), n, *minutos):
                self._aviso(f"Protocolo iniciado a los {n / FS:.0f} s: línea base de "
                            f"{minutos[0]:g} min.", C.VERDE)
            else:
                self._aviso("Espere a que termine el registro en curso.")
            return
        if self.sesion.actual is not None and self.sesion.actual["resumen"] is None:
            self._aviso("Ya hay una técnica en curso.")
            return
        self.sesion.actual = None
        if self.sesion.iniciar_tecnica(self.tecnica_sel.get(), n):
            self._aviso(f"Inicio marcado a los {n / FS:.0f} s.")

    def _finalizar(self):
        if self.sesion is None:
            return
        n = self.dev.n_ecg()
        if self.sesion.protocolo_en_curso():
            fase = self.sesion.protocolo["fase"]
            consecuencia = ("No se registrará esta intervención." if fase == LINEA_BASE else
                            "La intervención se guardará marcada como INCOMPLETA.")
            if not messagebox.askyesno("Detener protocolo",
                                       f"¿Desea detener el protocolo antes de tiempo?\n\n"
                                       f"Fase actual: {NOMBRE_FASE[fase]}.\n{consecuencia}"):
                return
            r = self.sesion.detener_protocolo(n)
            self._aviso("Protocolo cancelado." if r == "cancelado" else
                        "Protocolo detenido: intervención marcada como incompleta.", C.AMBAR)
            if r == "cancelado":
                self.sesion.actual = None
                self._texto_inicio_sesion()
            return
        if self.sesion.finalizar_tecnica(n):
            self._aviso(f"Fin marcado a los {n / FS:.0f} s.")
        elif self.sesion.actual is not None:
            self._aviso("La técnica ya fue finalizada; se está registrando el periodo DESPUÉS.")
        else:
            self._aviso("Primero presione «Iniciar técnica».")

    # ==================================================================
    #  Guia de respiracion para el paciente (ventana aparte, sin datos)
    # ==================================================================
    def _abrir_guia(self):
        if self.guia is not None and self.guia.existe():
            self.guia.traer_al_frente()
            return
        self.guia = GuiaRespiracion(self.root, obtener_tecnica=self.tecnica_sel.get,
                                    al_cerrar=self._guia_cerrada)
        self._aviso("Guía abierta: muévala a la pantalla que ve el paciente (F11 = pantalla "
                    "completa). Use «Practicar» para enseñar el ritmo antes de empezar.")

    def _guia_cerrada(self):
        self.guia = None

    def _actualizar_guia(self):
        """Le dice a la guia que mostrar segun el momento de la sesion."""
        g = self.guia
        if g is None or not g.existe():
            return
        s = self.sesion
        normal = "Respira con normalidad"
        if s is None:
            g.espera(normal, "La guía comenzará cuando empiece la técnica.",
                     respetar_practica=True)
            return
        n = self.dev.n_ecg()
        a = s.actual

        def mmss(seg):
            return f"{int(seg // 60):02d}:{int(seg % 60):02d}"

        if a is not None and a["fin"] is None:                 # tecnica en curso
            g.tecnica(a["tecnica"], (n - a["ini"]) / FS)
            ritmo = descripcion_ritmo(a["tecnica"])
            if ritmo:
                a["guia"] = ritmo                               # queda en el reporte
            return
        if s.protocolo_en_curso():
            fase, faltan = s.protocolo["fase"], s.segundos_restantes(n)
            if fase == LINEA_BASE:
                g.espera(normal, "Quédate quieto y en silencio.\n"
                         f"La técnica empieza en {mmss(faltan)}")
            else:
                g.espera(normal + ",\nsin controlar la respiración",
                         f"Quédate quieto y en silencio · faltan {mmss(faltan)}")
            return
        if a is not None and a["resumen"] is None:              # DESPUES del modo manual
            g.espera(normal + ",\nsin controlar la respiración",
                     "Quédate quieto y en silencio unos momentos más.")
            return
        if a is not None and a.get("protocolo"):
            g.espera("Terminamos", "Gracias. Puedes moverte con normalidad.")
            return
        # sin tecnica ni protocolo en curso: se puede seguir practicando
        g.espera(normal, "Quédate quieto y en silencio.", respetar_practica=True)

    def _marcar_evento(self):
        """
        Marca un evento (ansiedad, emocion, movimiento, tos, ruido...) en el momento
        exacto en que se presiona el boton; la descripcion se pide despues y es opcional.
        """
        if self.sesion is None:
            return
        n = self.dev.n_ecg()                 # el momento se toma ANTES de abrir la ventana
        texto = simpledialog.askstring(
            "Marcar evento",
            f"Evento a los {int(n / FS // 60):02d}:{int(n / FS % 60):02d}.\n"
            "Descripción breve (opcional): ansiedad, emoción, movimiento, tos, ruido…",
            parent=self.root)
        k = self.sesion.marcar_evento(n, texto)
        self._aviso(f"Evento {k} marcado a los {int(n / FS // 60):02d}:{int(n / FS % 60):02d}"
                    f" ({self.sesion.eventos[-1]['texto']}).", C.AMBAR)

    def _exportar_pdf(self):
        if self.sesion is None:
            return
        try:
            ruta = exportacion.exportar_pdf(self.sesion, self.dev.copia_ecg(),
                                            self.dev.copia_gsr())
        except Exception as e:
            messagebox.showerror("No se pudo exportar", f"No se pudo guardar el reporte:\n{e}")
            return
        if ruta is None:
            self._aviso("Aún no hay datos para exportar.")
            return
        self._aviso("Reporte guardado en " + ruta, C.VERDE)
        if messagebox.askyesno("Reporte guardado",
                               f"El reporte se guardó en:\n{ruta}\n\n¿Desea abrirlo?"):
            self._abrir(ruta)

    def _finalizar_sesion(self):
        if self.sesion is None:
            return
        if not messagebox.askyesno(
                "Finalizar sesión",
                "¿Desea finalizar la sesión?\n\nSe guardarán el ECG, los intervalos R-R, el "
                "resumen y el reporte PDF, y se desconectará el equipo."):
            return
        carpeta = self._cerrar_sesion(guardar=True)
        if carpeta is None:
            self._aviso("La sesión no tenía datos registrados; no se guardó nada.")
            return
        if messagebox.askyesno("Sesión guardada",
                               f"Los archivos se guardaron en:\n{carpeta}\n\n"
                               "¿Desea abrir la carpeta?"):
            self._abrir(carpeta)

    def _cerrar_sesion(self, guardar):
        """Guarda (opcional), desconecta y deja la ventana lista para otra sesion."""
        carpeta = None
        if self.sesion is not None:
            x = self.dev.copia_ecg()
            if self.sesion.protocolo_en_curso():     # protocolo sin terminar
                self.sesion.detener_protocolo(len(x))
            elif self.sesion.tecnica_en_curso():     # no perder una tecnica sin finalizar
                self.sesion.finalizar_tecnica(len(x))
            if guardar and len(x) >= 10:
                try:
                    os.makedirs(self.sesion.carpeta, exist_ok=True)
                    self._captura(os.path.join(self.sesion.carpeta, "captura_interfaz.png"))
                    exportacion.exportar_pdf(self.sesion, x, self.dev.copia_gsr())
                    carpeta = self.sesion.carpeta
                except Exception as e:
                    messagebox.showerror("No se pudo guardar",
                                         f"Ocurrió un problema al guardar la sesión:\n{e}")
        self.dev.desconectar()
        self.dev.reiniciar_datos()
        self.sesion = None
        self._reiniciar_indicadores()
        self._mostrar_sin_sesion()
        return carpeta

    def _al_cerrar(self):
        if self.sesion is not None and self.dev.n_ecg() >= 10:
            r = messagebox.askyesnocancel("Cerrar SOMA",
                                          "¿Desea guardar la sesión antes de cerrar SOMA?")
            if r is None:
                return
            self._cerrar_sesion(guardar=r)
        else:
            self.dev.desconectar()
        self.root.destroy()

    # ==================================================================
    #  Actualizacion periodica de la pantalla
    # ==================================================================
    def _ciclo(self):
        try:
            self._actualizar()
        except Exception:
            traceback.print_exc()
        finally:
            self.root.after(C.INTERVALO_MS, self._ciclo)

    def _actualizar(self):
        self._ajustar_tamano_grafica()
        txt_con, col_con, recibiendo = self._estado_conexion()
        if self.lbl_conexion.cget("text") != txt_con:
            self.lbl_conexion.config(text=txt_con, fg=col_con)
        self._actualizar_botones(recibiendo)
        aviso_bat = self._aviso_cargador()
        if aviso_bat and self.sesion is not None:
            self.sesion.cargador_detectado = True      # queda anotado en el reporte
        self._tarea_calibracion()
        self._actualizar_guia()
        if self.dev.n_mensajes_equipo != self._n_msg_equipo:   # mensaje nuevo del firmware
            self._n_msg_equipo = self.dev.n_mensajes_equipo
            self._aviso("Equipo: " + self.dev.mensaje_equipo)

        if self.sesion is None:
            self._calidad("● Sin monitoreo: elija el puerto y presione «Conectar HealthyPi».",
                          C.GRIS, aviso_bat)
            return

        x = self.dev.copia_ecg()
        n_total = len(x)
        t_ses = n_total / FS
        self._texto(self.lbl_reloj, f"{int(t_ses // 60):02d}:{int(t_ses % 60):02d}")
        if n_total < 20:
            if recibiendo or self.dev.estado == "conectado":
                self._calidad("● Esperando datos del HealthyPi 5…", C.GRIS, aviso_bat)
            else:
                self._calidad(txt_con, col_con, aviso_bat)
            return

        # ECG: se filtran solo las muestras nuevas y se conservan los ultimos 10 s
        n_vis = int(C.VENTANA_ECG_S * FS)
        nuevas = self.filtro_vivo.procesar(x[self.n_filtradas:])
        self.n_filtradas = n_total
        self.ecg_vivo = np.concatenate([self.ecg_vivo, nuevas])[-n_vis:]
        seg = self.ecg_vivo
        t = np.arange(len(seg)) / FS
        self.linea_ecg.set_data(t, seg)
        m = 0.1 * (seg.max() - seg.min() + 1)
        picos = detectar_picos_r(seg)
        self.marcas_r.set_data(t[picos], seg[picos])

        # GSR: tarjeta, grafica y aviso de electrodo (antes de redibujar la grafica)
        gsr = self.dev.copia_gsr()
        ylim_gsr = self._actualizar_gsr(gsr, n_total)
        if self._actualizar_eje_gsr(n_total):
            self._fondo_ecg = None
        self._refrescar_ecg((seg.min() - m, seg.max() + m), ylim_gsr)

        # FC instantanea (ultimos 10 s)
        _, rr10, v10 = analizar_rr(picos)
        if v10.sum() >= 2:
            self.fc_txt = fmt(60000.0 / rr10[v10].mean())

        # RMSSD (ventana movil de 60 s, cada 5 s)
        if t_ses - self.ultimo_hrv >= C.ACTUALIZAR_HRV_S:
            self.ultimo_hrv = t_ses
            _, rmssd60, _ = metricas_segmento(x, n_total - C.VENTANA_HRV_S * FS, n_total)
            self.rmssd_txt = fmt(rmssd60)
            nota = "ventana 60 s" if t_ses >= C.VENTANA_HRV_S else f"ventana {t_ses:.0f} s"
            self._texto(self.tarjetas["rmssd"][1], nota)
        self._texto(self.tarjetas["fc"][0], self.fc_txt)
        self._texto(self.tarjetas["rmssd"][0], self.rmssd_txt)

        # calidad de senal (si no llegan datos, manda el estado de la conexion)
        if recibiendo:
            self._actualizar_calidad(seg, picos, rr10, v10, aviso_bat)
        elif self.dev.estado == "perdida":
            self._calidad("● Conexión perdida: " + self.dev.mensaje + " Los datos registrados "
                          "se conservan.", C.ROJO, aviso_bat)
        else:
            self._calidad(txt_con, col_con, aviso_bat)

        # estado de la tecnica
        self._actualizar_estado(x, gsr, n_total)

    def _tramos_fases(self, n_total):
        """
        Franjas (inicio_min, fin_min, color) de las fases de la sesion para la
        grafica del GSR. En el protocolo se dibuja cada fase completa desde que
        empieza (se ve hasta donde llegara); en modo manual la tecnica en curso
        llega hasta "ahora" (redondeado a 5 s para no redibujar en cada ciclo).
        """
        s = self.sesion
        AZUL_F, VERDE_F = "#9bb7d9", "#8fc7a3"
        ahora = (int(n_total / FS / 5) + 1) * 5 * FS
        tramos = []

        def agregar(iv, fin_tecnica):
            ini = iv["ini"]
            tramos.append((max(0, ini - iv["n_antes"]), ini, AZUL_F))
            tramos.append((ini, fin_tecnica, C.MORADO))
            if iv["fin"] is not None and iv["n_despues"] > 0:
                tramos.append((iv["fin"], iv["fin"] + iv["n_despues"], VERDE_F))

        for iv in s.intervenciones:
            agregar(iv, iv["fin"])
        a = s.actual
        p = s.protocolo
        if a is not None and a["fin"] is None:              # tecnica en curso
            if s.protocolo_en_curso():
                fin_t = a["ini"] + p["n_tecnica"]
                agregar(a, fin_t)
                tramos.append((fin_t, fin_t + p["n_recup"], VERDE_F))
            else:
                agregar(a, max(a["ini"] + FS, ahora))
        elif s.protocolo_en_curso() and p["fase"] == LINEA_BASE:
            ini_t = p["n_inicio"] + p["n_base"]
            tramos += [(p["n_inicio"], ini_t, AZUL_F),
                       (ini_t, ini_t + p["n_tecnica"], C.MORADO),
                       (ini_t + p["n_tecnica"], ini_t + p["n_tecnica"] + p["n_recup"], VERDE_F)]
        return tuple((round(t0 / FS / 60, 4), round(t1 / FS / 60, 4), col)
                     for t0, t1, col in tramos)

    def _actualizar_eje_gsr(self, n_total):
        """
        Alarga el eje del GSR (de 5 en 5 min) y redibuja las franjas de las fases
        si cambiaron. Devuelve True si hay que redibujar el fondo de la grafica.
        """
        cambio = False
        t_min = n_total / FS / 60
        tramos = self._tramos_fases(n_total) if self.sesion is not None else ()
        # el eje sigue al tiempo de la sesion (la linea ocupa casi todo el ancho);
        # las franjas de fases futuras quedan fuera hasta que se llega a ellas
        paso = C.GSR_GRAFICA_PASO_MIN
        x_max = max(C.GSR_GRAFICA_MIN_MIN, np.ceil((t_min + 0.1) / paso) * paso)
        if self.ax_gsr.get_xlim()[1] != x_max:
            self.ax_gsr.set_xlim(0, x_max)
            cambio = True
        if tramos != self._firma_fases:
            for franja in self._fases_gsr:
                franja.remove()
            self._fases_gsr = [self.ax_gsr.axvspan(t0, t1, color=col, lw=0,
                                                   alpha=0.15 if col == C.MORADO else 0.25)
                               for t0, t1, col in tramos]
            self._firma_fases = tramos
            cambio = True
        eventos = self.sesion.eventos if self.sesion is not None else []
        if len(eventos) != self._n_eventos_dibujados:
            self._borrar_eventos()
            self._dibujos_eventos = exportacion.dibujar_eventos(self.ax_gsr, eventos, escala=60,
                                                                tam=9)
            self._n_eventos_dibujados = len(eventos)
            cambio = True
        return cambio

    def _borrar_eventos(self):
        for d in self._dibujos_eventos:
            d.remove()
        self._dibujos_eventos, self._n_eventos_dibujados = [], 0

    def _actualizar_gsr(self, gsr, n_total):
        """
        Actualiza la tarjeta y la grafica de GSR y el aviso de electrodo.
        gsr: tabla [indice de muestra ECG, voltaje crudo mV]. Devuelve la escala
        vertical deseada para la grafica (o None si no hay datos que mostrar).
        """
        val, nota = self.tarjetas["gsr"]
        self._aviso_gsr = ""
        sin_datos = self.dev.segundos_sin_gsr()
        if len(gsr) == 0 or sin_datos is None:
            self._texto(val, "--")
            self._texto(nota, "tinyGSR: sin datos")
            self.linea_gsr.set_data([], [])
            self.linea_tonico.set_data([], [])
            return None

        # Grafica: sesion completa (minutos); los tramos sin contacto quedan en blanco
        tramo = gsr
        nivel = gsr_nivel(tramo[:, 1])
        contacto = gsr_hay_contacto(nivel)
        y = np.where(contacto, nivel, np.nan)
        self.linea_gsr.set_data(tramo[:, 0] / FS / 60, y)
        t_ton, tonico = gsr_tonico(gsr)
        self.linea_tonico.set_data(t_ton / 60, tonico)
        ylim = None
        if contacto.any():
            # escala segun el 1-99 % de la senal: un salto aislado (movimiento) no
            # aplasta el resto de la grafica
            lo, hi = np.nanpercentile(y, [1, 99])
            centro, mitad = (lo + hi) / 2, max((hi - lo) / 2, 10.0)   # minimo +-10 u.r.
            ylim = (centro - mitad, centro + mitad)

        # Tarjeta y avisos
        if sin_datos > C.GSR_SEGUNDOS_SIN_DATOS:
            self._texto(val, "--")
            self._texto(nota, "tinyGSR sin datos")
            self._aviso_gsr = "   ·   GSR: no llegan datos (¿cable Qwiic?)"
        elif abs(tramo[-1, 1]) >= C.GSR_SATURACION_MV:
            self._texto(val, "--")
            self._texto(nota, "saturado")
            self._aviso_gsr = "   ·   GSR: lectura saturada (revise el trimpot)"
        elif self._calib is not None:
            self._texto(val, "--")
            self._texto(nota, "calibrando…")
        elif len(contacto) and not contacto[-1]:
            self._texto(val, "--")
            self._texto(nota, "sin contacto")
            self._aviso_gsr = "   ·   GSR: revisar electrodos"
        else:
            recientes = nivel[(tramo[:, 0] >= n_total - C.VENTANA_GSR_S * FS) & contacto]
            self._texto(val, fmt(recientes.mean(), 0) if len(recientes) else "--")
            self._texto(nota, f"media {C.VENTANA_GSR_S} s" if calibracion.estado()["calibrado"]
                        else "SIN calibrar")
        return ylim

    def _actualizar_botones(self, recibiendo=None):
        if recibiendo is None:
            recibiendo = self._estado_conexion()[2]
        conectado = self.dev.estado == "conectado"
        demo_sel = self.puerto_sel.get() == OPCION_DEMO
        texto = "Desconectar" if conectado else (
            "Iniciar demostración" if demo_sel else "Conectar HealthyPi")
        if self.btn_conectar.cget("text") != texto:
            self.btn_conectar.config(text=texto)
        self._habilitar(self.btn_puertos, not conectado)
        estado_cmb = "disabled" if conectado else "readonly"
        if str(self.cmb_puerto.cget("state")) != estado_cmb:
            self.cmb_puerto.config(state=estado_cmb)

        s = self.sesion
        ocupado = s is not None and s.actual is not None and s.actual["resumen"] is None
        en_protocolo = s is not None and s.protocolo_en_curso()
        protocolo = self.modo_protocolo.get()
        t_ini = "▶  Iniciar protocolo" if protocolo else "▶  Iniciar técnica"
        t_fin = "■  Detener protocolo" if protocolo else "■  Finalizar técnica"
        if self.btn_ini.cget("text") != t_ini:
            self.btn_ini.config(text=t_ini)
        if self.btn_fin.cget("text") != t_fin:
            self.btn_fin.config(text=t_fin)
        self._habilitar(self.btn_ini, s is not None and recibiendo and not ocupado
                        and not en_protocolo)
        self._habilitar(self.btn_fin, s is not None and (en_protocolo or s.tecnica_en_curso()))
        # Mientras se registra una intervencion no se puede cambiar el modo ni la tecnica
        bloqueado = ocupado or en_protocolo
        estado = "disabled" if bloqueado else "normal"
        for w in [self.chk_protocolo] + self.radios:
            if str(w.cget("state")) != estado:
                w.config(state=estado)
        estado_sp = "disabled" if bloqueado or not protocolo else "normal"
        for sp in self.spins:
            if str(sp.cget("state")) != estado_sp:
                sp.config(state=estado_sp)
        self._habilitar(self.btn_pdf, s is not None and self.dev.n_ecg() >= 10)
        self._habilitar(self.btn_evento, s is not None and recibiendo)
        # calibrar: equipo conectado y sin un registro de tecnica/protocolo en curso
        self._habilitar(self.btn_calibrar, conectado and recibiendo and self._calib is None
                        and not ocupado and not en_protocolo)
        self._habilitar(self.btn_salir, s is not None)

    def _calidad(self, texto, color, aviso_bat):
        aviso_gsr = self._aviso_gsr if self.sesion is not None else ""
        if (aviso_bat or aviso_gsr) and color == C.VERDE:
            color = C.AMBAR
        self._texto(self.lbl_calidad, texto + aviso_gsr + aviso_bat, color)

    @staticmethod
    def _texto(etiqueta, texto, color=None):
        """Cambia el texto de una etiqueta solo si es distinto (evita trabajo innecesario)."""
        cambios = {}
        if etiqueta.cget("text") != texto:
            cambios["text"] = texto
        if color is not None and str(etiqueta.cget("fg")) != color:
            cambios["fg"] = color
        if cambios:
            etiqueta.config(**cambios)

    def _actualizar_calidad(self, seg, picos, rr, validos, aviso_bat):
        rango = seg.max() - seg.min()
        ultimos4 = (len(seg) - picos[-1]) / FS if len(picos) else 99
        if rango < 800 or ultimos4 > 3:
            txt, col = "● Revisar electrodos: no se detectan latidos", C.ROJO
        elif len(rr) and (~validos).any():
            txt, col = "● Señal con artefacto: intervalo R-R excluido del cálculo", C.AMBAR
        else:
            txt, col = "● Señal ECG adecuada", C.VERDE
        self._calidad(txt, col, aviso_bat)

    def _aviso_cargador(self):
        ahora = time.time()
        if ahora - self._t_bateria < 5:           # se revisa cada 5 s
            return self._aviso_bat
        self._t_bateria = ahora
        self._aviso_bat = ""
        try:
            import psutil
            bat = psutil.sensors_battery()
            if bat is not None and bat.power_plugged:
                self._aviso_bat = "     ⚠ Cargador conectado: desconéctelo durante la sesión"
        except Exception:
            pass
        return self._aviso_bat

    def _actualizar_estado(self, x, gsr, n_total):
        s = self.sesion
        if s.protocolo is not None:
            self._actualizar_protocolo(n_total)
        a = s.actual
        if a is None:
            return
        if s.protocolo_en_curso():
            return                            # el protocolo maneja sus propios textos
        if a["fin"] is None:
            dur = (n_total - a["ini"]) / FS
            self.lbl_estado.config(text=f"Técnica en curso: {a['tecnica']}\n"
                                   f"Duración: {int(dur // 60):02d}:{int(dur % 60):02d}\n"
                                   "Presione «Finalizar técnica» al terminar.", fg=C.MORADO)
            return
        faltan = self.sesion.esperando_despues(n_total)
        if a["resumen"] is None:
            if faltan > 0:
                self.lbl_estado.config(text=f"Técnica finalizada.\nRegistrando periodo DESPUÉS: "
                                       f"faltan {faltan:.0f} s", fg=C.AMBAR)
            else:
                self.sesion.calcular_resumen(x, a, gsr=gsr)
                self._dibujar_resumen(a)
                if a.get("protocolo"):
                    self.lbl_estado.config(
                        text=("Protocolo completo. " if a.get("completo", True) else
                              "Protocolo detenido antes de tiempo. ") +
                        "Resumen listo.\nPuede iniciar otro protocolo, exportar el reporte o "
                        "finalizar la sesión.", fg=C.VERDE if a.get("completo", True) else C.AMBAR)
                    return
                self.lbl_estado.config(text=f"Resumen listo ({len(self.sesion.intervenciones)} "
                                       "intervención/es).\nPuede iniciar otra técnica o "
                                       "exportar el reporte.", fg=C.VERDE)

    def _actualizar_protocolo(self, n_total):
        """Avanza las fases del protocolo y muestra la cuenta regresiva."""
        s = self.sesion
        cambio = s.avanzar_protocolo(n_total)
        if cambio is not None:
            self.root.bell()                  # aviso sonoro al cambiar de fase
            avisos = {TECNICA: f"Comienza la técnica: {s.protocolo['tecnica']}.",
                      RECUPERACION: "Terminó la técnica: comienza la recuperación.",
                      COMPLETO: "Protocolo completo."}
            self._aviso(avisos[cambio], C.MORADO if cambio != COMPLETO else C.VERDE)
        if not s.protocolo_en_curso():
            if self.lbl_fase.winfo_ismapped():
                self.lbl_fase.pack_forget()
            return
        fase = s.protocolo["fase"]
        faltan = s.segundos_restantes(n_total)
        colores = {LINEA_BASE: C.AZUL, TECNICA: C.MORADO, RECUPERACION: C.VERDE}
        self._texto(self.lbl_fase, f"{NOMBRE_FASE[fase].upper()}\nfaltan "
                    f"{int(faltan // 60):02d}:{int(faltan % 60):02d}", colores[fase])
        if not self.lbl_fase.winfo_ismapped():
            self.lbl_fase.pack(side="right", padx=(0, self.px(20)))
        instrucciones = {
            LINEA_BASE: "Línea base: el voluntario permanece sentado, en reposo y sin hablar.",
            TECNICA: f"Técnica en curso: {s.protocolo['tecnica']}.\nGuíe al voluntario hasta que "
                     "termine la cuenta regresiva.",
            RECUPERACION: "Recuperación: el voluntario permanece en reposo y sin hablar.",
        }
        self._texto(self.lbl_estado, instrucciones[fase] + "\nSOMA cambiará de fase "
                    "automáticamente.", colores[fase])

    def _dibujar_resumen(self, interv):
        frm = self.frm_res
        for w in frm.winfo_children():
            w.destroy()
        for c, peso in enumerate((30, 16, 16, 18, 20)):
            frm.columnconfigure(c, weight=peso, uniform="res")

        def celda(texto, fila, col, color=C.TINTA, tam=11, negrita=False, span=1):
            tk.Label(frm, text=texto, font=(FUENTE, tam, "bold" if negrita else "normal"),
                     fg=color, bg="white", anchor="w").grid(row=fila, column=col,
                                                           columnspan=span, sticky="w",
                                                           pady=self.px(1))

        celda("Resumen de la intervención", 0, 0, tam=12, negrita=True, span=2)
        if interv is None or interv["resumen"] is None:
            celda("El resumen aparecerá al terminar el periodo DESPUÉS (60 s tras el fin de "
                  "la técnica, o la recuperación del protocolo).", 1, 0, C.GRIS, 10, span=5)
            for fila in (2, 3, 4):                       # reserva el alto de la tabla
                celda(" ", fila, 0)
            return
        r = interv["resumen"]
        detalle = f"{interv['tecnica']}  ·  {r['dur_tecnica_s']:.0f} s"
        if interv.get("protocolo"):
            detalle += "  ·  protocolo" + ("" if interv.get("completo", True) else " incompleto")
        celda(detalle, 0, 2, C.MORADO, 10, span=3)
        for c, e in enumerate(["Indicador", "Antes", "Durante", "Después", "Cambio (Δ%)"]):
            celda(e, 1, c, C.GRIS, 10, negrita=True)
        filas = [
            ("FC (lpm)", r["antes"][0], r["durante"][0], r["despues"][0], r["delta_fc"], -1, 1),
            ("RMSSD (ms)", r["antes"][1], r["durante"][1], r["despues"][1], r["delta_rmssd"], +1, 1),
            (f"GSR ({C.GSR_UNIDAD})", r["gsr"][0], r["gsr"][1], r["gsr"][2], r["delta_gsr"], -1, 1),
        ]
        for i, (nombre, a, d, p, dl, signo_favorable, dec) in enumerate(filas, 2):
            celda(nombre, i, 0)
            celda(fmt(a, dec), i, 1)
            celda(fmt(d, dec), i, 2)
            celda(fmt(p, dec), i, 3)
            if np.isnan(dl):
                celda("--", i, 4, C.GRIS)
            else:
                fav = np.sign(dl) == signo_favorable and abs(dl) >= 1.0
                celda(fmt_pct(dl) + ("  ✓" if fav else ""), i, 4,
                      C.VERDE if fav else (C.GRIS if abs(dl) < 1.0 else C.ROJO), negrita=True)
        celda("Respuesta favorable: ↓ FC, ↑ RMSSD, ↓ GSR. Información complementaria al "
              "criterio clínico; no constituye diagnóstico.", 5, 0, C.GRIS, 8, span=5)

    # ==================================================================
    #  Utilidades
    # ==================================================================
    def _mostrar_sin_sesion(self):
        """Pantalla inicial: sin equipo y sin datos."""
        self.lbl_inicio.config(text="Sin sesión activa")
        self.lbl_reloj.config(text="00:00")
        self.lbl_demo.pack_forget()
        self.lbl_fase.pack_forget()
        self.linea_ecg.set_data([], [])
        self.marcas_r.set_data([], [])
        self.linea_gsr.set_data([], [])
        self.linea_tonico.set_data([], [])
        for franja in self._fases_gsr:
            franja.remove()
        self._fases_gsr, self._firma_fases = [], None
        self._borrar_eventos()
        self.ax_gsr.set_xlim(0, C.GSR_GRAFICA_MIN_MIN)
        self.ax_gsr.set_ylim(0, 1)
        self.ax_ecg.set_ylim(-1, 1)
        for clave in ("fc", "rmssd", "gsr"):
            self.tarjetas[clave][0].config(text="--")
        self.tarjetas["fc"][1].config(text="")
        self.tarjetas["rmssd"][1].config(text="ventana 60 s")
        self.tarjetas["gsr"][1].config(text="tinyGSR: sin datos")
        self._dibujar_resumen(None)
        self.lbl_estado.config(text="Conecte el HealthyPi para comenzar. La línea base se "
                               "registra automáticamente al conectar.", fg=C.GRIS)
        self._fondo_ecg = None
        self.canvas.draw_idle()

    def _captura(self, ruta):
        """Guarda una imagen de la ventana completa (captura_interfaz.png)."""
        try:
            from .captura import capturar_ventana
            if capturar_ventana(self.root, ruta):
                return
        except Exception:
            pass
        self.fig.savefig(ruta, dpi=150)     # si falla, al menos la grafica del ECG

    def _aviso(self, texto, color=C.GRIS):
        self.lbl_aviso.config(text=texto, fg=color)

    @staticmethod
    def _abrir(ruta):
        try:
            os.startfile(ruta)
        except Exception:
            pass
