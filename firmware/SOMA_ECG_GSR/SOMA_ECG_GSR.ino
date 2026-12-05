/*
 * SOMA v0.5 - Programa para el RP2040 de la HealthyPi 5:  ECG + GSR
 * ============================================================================
 * Envia por USB el ECG del MAX30001 y el GSR del tinyGSR v1, mezclados:
 *     ECG:valor     128 veces por segundo (cuentas crudas del MAX30001)
 *     GSR:valor     10 veces por segundo, voltaje crudo en mV (unidades RELATIVAS)
 *
 * ECG: sin cambios respecto a la v0.4 (sin filtro por software; el filtrado
 *      lo hace SOMA en la laptop).
 *
 * GSR: sistema NUEVO, el que funciono en las pruebas con la HealthyPi 5 y la
 *      laptop a bateria (reemplaza al de la v0.4):
 *   - Direccion I2C 0x49 (comprobado el 25/11/2026 escaneando el bus: al
 *     desconectar el tinyGSR desaparece 0x49; 0x36 y 0x60 son de la placa).
 *   - Chip TLA2022 (ADC de 12 bits) configurado directamente, SIN la libreria
 *     del tinyGSR: escala +-4.096 V, modo continuo, 128 lecturas/s (0x0203).
 *     Con +-2.048 V la lectura sin contacto quedaba pegada al limite.
 *   - 1 cuenta = 2 mV. Se lee cada 4 ms y se envia el promedio de 25 lecturas
 *     (100 ms): asi se anula la interferencia electrica de 50/60 Hz.
 *   - Nunca se usa delay(): el ECG tiene prioridad y no pierde muestras.
 *   - Se envia el voltaje CRUDO. La calibracion (valor sin contacto) y el
 *     nivel se calculan en SOMA, en la laptop (regla: datos crudos al disco).
 *   - Si el tinyGSR se desconecta, el ECG sigue y se reintenta cada 3 s.
 *
 * Los mensajes informativos empiezan con "#" y no llevan "ETIQUETA:numero",
 * para que SOMA no los confunda con datos.
 *
 *   Placa   : "Raspberry Pi Pico"  (nucleo arduino-pico de Earle Philhower)
 *   Puerto  : cable USB al puerto "RP2040 USB" (no al del ESP32)
 *   Sensores: MAX30001 en SPI0;  tinyGSR v1 en el Qwiic (bus Wire1, GP6/GP7, 0x49)
 *   Salida  : 115200 baudios
 *   Librerias: ProtoCentral HealthyPi 5 y ProtoCentral MAX30001
 *              (la del tinyGSR ya NO es necesaria)
 *
 * IMPORTANTE: tinyGSR v1 = unidades RELATIVAS (no microsiemens). No mover el
 * trimpot durante el estudio; si se mueve, volver a calibrar en SOMA.
 */
#include <SPI.h>
#include <Wire.h>
#include <protocentral_max30001.h>
#include <board.h>                    // pines de la HealthyPi 5

// ------------------------------- ECG -------------------------------
MAX30001 ecg(HPI_PIN_MAX30001_CS);

// ------------------------------- GSR -------------------------------
const uint8_t  DIR_GSR = 0x49;              // direccion del tinyGSR en este equipo
const uint16_t GSR_CONFIG_ADC = 0x0203;     // TLA2022: +-4.096 V, continuo, 128 lecturas/s
const float    GSR_MV_POR_CUENTA = 2.0;     // 4096 mV / 2048 cuentas
const uint32_t GSR_PASO_US = 4000;          // una lectura cada 4 ms
const uint8_t  GSR_LECTURAS = 25;           // 25 x 4 ms = 100 ms -> anula 50 y 60 Hz
const uint32_t GSR_REINTENTO_MS = 3000;     // si no esta el sensor, reintentar cada 3 s
const uint16_t GSR_CEROS_REINICIO = 50;     // 50 lecturas en 0 exacto (0.2 s) = se reinicio

bool     gsr_listo = false;
uint32_t gsr_siguiente_us = 0;
uint32_t gsr_ultimo_intento_ms = 0;
int32_t  gsr_suma = 0;
uint8_t  gsr_n = 0;
uint16_t gsr_ceros = 0;

bool gsr_responde() {
  Wire1.beginTransmission(DIR_GSR);
  return Wire1.endTransmission() == 0;
}

void gsr_escribir_config() {
  Wire1.beginTransmission(DIR_GSR);
  Wire1.write((uint8_t)0x01);               // registro de configuracion
  Wire1.write((uint8_t)(GSR_CONFIG_ADC >> 8));
  Wire1.write((uint8_t)(GSR_CONFIG_ADC & 0xFF));
  Wire1.endTransmission();
}

// Lectura cruda del ADC (12 bits con signo). Devuelve false si fallo el bus.
bool gsr_leer_cuentas(int16_t &cuentas) {
  Wire1.beginTransmission(DIR_GSR);
  Wire1.write((uint8_t)0x00);               // registro de conversion
  if (Wire1.endTransmission() != 0) return false;
  if (Wire1.requestFrom(DIR_GSR, (uint8_t)2) != 2) return false;
  uint16_t v = ((uint16_t)Wire1.read() << 8) | Wire1.read();
  cuentas = ((int16_t)v) >> 4;
  return true;
}

void gsr_reiniciar_bloque() {
  gsr_suma = 0;
  gsr_n = 0;
  gsr_ceros = 0;
}

bool gsr_iniciar() {
  gsr_ultimo_intento_ms = millis();
  if (!gsr_responde()) return false;
  gsr_escribir_config();
  gsr_reiniciar_bloque();
  gsr_siguiente_us = micros() + 20000;      // dar tiempo a la primera conversion (128/s)
  Serial.println("# tinyGSR conectado (0x49)");
  return true;
}

void gsr_perdido() {
  Serial.println("# tinyGSR desconectado (revise el cable Qwiic)");
  gsr_listo = false;
  gsr_ultimo_intento_ms = millis();
}

// Diagnostico: escribe que direcciones responden en el bus Qwiic (Wire1).
// Solo se usa cuando el tinyGSR no responde en DIR_GSR.
void gsr_escanear_bus() {
  Serial.print("# tinyGSR no responde en 0x");
  Serial.print(DIR_GSR, HEX);
  Serial.print(". Dispositivos en el Qwiic:");
  uint8_t encontrados = 0;
  for (uint8_t dir = 0x08; dir < 0x78; dir++) {
    Wire1.beginTransmission(dir);
    if (Wire1.endTransmission() == 0) {
      Serial.print(" 0x");
      if (dir < 0x10) Serial.print("0");
      Serial.print(dir, HEX);
      encontrados++;
    }
  }
  if (encontrados == 0) Serial.print(" ninguno (revise el cable Qwiic)");
  Serial.println();
}

void gsr_tarea() {
  // Sin sensor: reintentar de vez en cuando, sin frenar el ECG
  if (!gsr_listo) {
    if (millis() - gsr_ultimo_intento_ms >= GSR_REINTENTO_MS) {
      gsr_listo = gsr_iniciar();
      if (!gsr_listo) gsr_escanear_bus();
    }
    return;
  }
  if ((int32_t)(micros() - gsr_siguiente_us) < 0) return;
  gsr_siguiente_us += GSR_PASO_US;

  int16_t c;
  if (!gsr_leer_cuentas(c)) {               // el bus no respondio: cable suelto
    gsr_perdido();
    return;
  }
  gsr_suma += c;
  gsr_ceros = (c == 0) ? gsr_ceros + 1 : 0;

  // El tinyGSR se reinicio: su convertidor entrega 0 exacto. Se reconfigura.
  if (gsr_ceros >= GSR_CEROS_REINICIO) {
    gsr_escribir_config();
    gsr_reiniciar_bloque();
    Serial.println("# tinyGSR reconfigurado");
    return;
  }

  if (++gsr_n >= GSR_LECTURAS) {
    Serial.print("GSR:");
    Serial.println((float)gsr_suma / gsr_n * GSR_MV_POR_CUENTA, 1);   // en mV
    gsr_suma = 0;
    gsr_n = 0;
  }
}

// ------------------------------- programa -------------------------------
void setup() {
  Serial.begin(115200);

  // ---- bus SPI0 (MAX30001) ----
  pinMode(HPI_PIN_MAX30001_CS, OUTPUT);
  digitalWrite(HPI_PIN_MAX30001_CS, HIGH);
  // El AFE4400 (PPG) comparte el bus SPI0: se deselecciona para que no interfiera.
  pinMode(HPI_PIN_AFE4400_CS, OUTPUT);
  digitalWrite(HPI_PIN_AFE4400_CS, HIGH);
  SPI.setRX(HPI_PIN_SPI0_MISO);
  SPI.setTX(HPI_PIN_SPI0_MOSI);
  SPI.setSCK(HPI_PIN_SPI0_SCK);
  SPI.begin();
  ecg.begin();
  ecg.startECG(MAX30001_RATE_128);

  // ---- bus I2C1 (Qwiic, tinyGSR) ----
  Wire1.setSDA(HPI_PIN_I2C1_SDA);           // GP6
  Wire1.setSCL(HPI_PIN_I2C1_SCL);           // GP7
  Wire1.setClock(HPI_I2C1_HZ);
  Wire1.begin();
  gsr_listo = gsr_iniciar();
  if (!gsr_listo) Serial.println("# tinyGSR no encontrado en 0x49; se envia solo ECG y se reintenta");
}

void loop() {
  // ECG: una muestra cada 1/128 s (prioridad)
  static uint32_t ecg_siguiente_us = micros();
  if ((int32_t)(micros() - ecg_siguiente_us) >= 0) {
    ecg_siguiente_us += HPI_ACQ_PERIOD_US;
    max30001_ecg_sample_t muestra;
    if (ecg.getECGSample(&muestra) == MAX30001_SUCCESS) {
      Serial.print("ECG:");
      Serial.println((int32_t)muestra.ecg_sample);
    }
  }

  // GSR: lecturas cada 4 ms, envio cada 100 ms
  gsr_tarea();
}
