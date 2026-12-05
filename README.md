# SOMA: monitoreo de la respuesta autonómica durante técnicas de relajación

Proyecto del curso Instrumentación Biomédica, Universidad Peruana Cayetano Heredia (2026-2), Grupo 1.

SOMA registra el ECG y la actividad electrodérmica (GSR) mientras un paciente hace una técnica de relajación guiada. En tiempo real muestra la frecuencia cardíaca (FC), la variabilidad de la frecuencia cardíaca (RMSSD) y el nivel de GSR. Al final de la sesión genera un reporte en PDF para el psicólogo.

SOMA no es un dispositivo de diagnóstico. Da información complementaria al criterio clínico.

## Hardware

- ProtoCentral HealthyPi 5 (RP2040), con el ECG del MAX30001 a 128 Hz
- ProtoCentral tinyGSR v1 (TLA2022), conectado por I2C en la dirección 0x49
- Electrodos de ECG (3 derivaciones) y electrodos de dedo para el GSR
- Carcasa propia (fotos en docs/figuras)

## Estructura del repositorio

- main.py: abre la aplicación
- soma/: código de la aplicación en Python. config.py tiene los ajustes; procesamiento.py, el filtrado y la detección de latidos (Pan-Tompkins); ventana.py, la interfaz; exportacion.py, los CSV y el reporte PDF
- firmware/SOMA_ECG_GSR/: programa para la HealthyPi 5 (Arduino IDE)
- datos_demo/: ECG grabado para el modo de demostración, que funciona sin la placa
- analisis/: scripts de análisis de la validación, sus resultados (.xlsx) y las figuras
- sesiones/: datos crudos de las sesiones de validación, con código anónimo
- docs/: artículo, protocolo de validación, manual de uso, notas de pruebas y fotos

## Instalación y uso

Requisitos: Python 3.11 o más reciente.

    python -m pip install -r requirements.txt
    python main.py

Para cargar el firmware se usa Arduino IDE con el soporte de RP2040 y la librería "ProtoCentral MAX30001". El paso a paso completo está en docs/manual_de_uso.txt.

## Procesamiento

- ECG: filtro Butterworth pasabanda de 0,5 a 40 Hz (orden 4, fase cero) y detección de latidos con Pan-Tompkins.
- Intervalos R-R: se excluyen los que se alejan más de ±20 % de la mediana local o que están fuera de 300 a 2000 ms.
- FC: ventana de 10 s.
- RMSSD: ventana de 60 s, actualizada cada 5 s.
- GSR: el firmware promedia 25 lecturas cada 100 ms, con lo que cancela el ruido de 50/60 Hz. El GSR se reporta en unidades relativas respecto a una calibración sin contacto.

## Validación (resumen)

- Simulador de paciente Fluke ProSim 8 (SIM01, 28/11/2026). Entre 30 y 180 lpm, la FC tuvo un error medio absoluto de 0,02 lpm (máximo 0,10 lpm). La detección de latidos fue del 100 % desde 0,5 mV. El aviso de electrodo suelto aparece en 3 a 5,5 s.
- Verificación del RMSSD con secuencias R-R sintéticas (analisis/secuencias_rr): el resultado es idéntico al de la referencia independiente. La diferencia máxima, debida al muestreo de 128 Hz, fue de 0,96 ms.
- Comparación con una banda torácica Garmin HRM 600 (RIP01): error medio absoluto de 2,5 lpm, con el 85 % de las lecturas dentro de ±5 lpm.
- Voluntarios (V01 a V05, 26/11/2026). Con la guía respiratoria, el ritmo cardíaco osciló a unos 6 ciclos/min. El SDNN subió en promedio un 77 % durante la técnica. El GSR respondió a 16 de 19 eventos marcados y la FC, a 1 de 19.
- El canal de GSR no se caracterizó con resistencias de referencia.

Los detalles están en docs/SOMA - Articulo IEEE.pdf y en el protocolo de validación lleno.

## Reproducir el análisis

Desde la carpeta raíz:

    python analisis/analisis_sim01.py
    python analisis/analisis_voluntarios.py
    python analisis/analisis_garmin.py
    python analisis/verificacion_rmssd_filtro.py

Además de los paquetes de requirements.txt, los scripts necesitan pandas, openpyxl y pymupdf.

## Limitaciones conocidas

- El GSR y el ECG comparten tierra.
- Después de reconectar un electrodo, el ECG del MAX30001 tarda de 17 a 21 s en estabilizarse.
- Con solo ruido (asistolia simulada), el detector puede marcar latidos falsos.
- El GSR está en unidades relativas, no en µS.

## Privacidad

Las sesiones solo usan códigos (V01, SIM01, RIP01...). El archivo voluntarios.csv, donde se guardan los nombres, no se sube al repositorio (ver .gitignore).

## Equipo

- Julio Alonso Vásquez Tantaleán
- Mariel Andrea Brachowicz Suarez
- Abigail Karina Alcazar Vargas
- Ana Paula Vela Velasquez

Asesor: Miguel Rogger Hoyos Alvitez
