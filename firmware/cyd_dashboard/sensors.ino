// Optional body-sensor I2C bus on the CYD's CN1 connector (3.3V, GND, IO22, IO27).
// At boot both pin orders are scanned; if an MPU-6050 is found its raw data is streamed to the
// Orange Pi (which does the sensor fusion) whenever the Pi asks with {"t":"imu_stream","on":true}.
// A VL53L1X laser distance sensor (ToF, 0x29) on the same bus ranges continuously; its readings go to the Pi as
// {"t":"tof","mm":..,"st":..,"sig":..,"amb":..} while the Pi has asked with {"t":"tof_cfg","on":true} (0.9.4).
#include "common.h"
#include <Wire.h>
#include <VL53L1X.h>

static int i2cSda = -1, i2cScl = -1;
static uint8_t foundAddr[16];
static int nFound = 0;
static uint8_t mpuAddr = 0, pcfAddr = 0;
static bool imuStream = false;
static uint16_t imuPeriodMs = 20;
static uint32_t lastImu = 0, i2cOk = 0, i2cFail = 0;

static VL53L1X tof;
static bool tofOk = false, tofStream = false, tofSeen = false, tofActiveHigh = false;
static uint32_t lastTofCheck = 0, lastTofRead = 0, tofReads = 0, tofErr = 0;
static uint16_t tofPeriodMs = 50;
static uint8_t tofRoiW = 16, tofRoiH = 16, tofRoiC = 199;   // 199 = the centre of the 16x16 SPAD array
static uint16_t busKhz = 100;                              // CN1 bus clock; slower = more forgiving of long wires
static int busTestN = 0, busTestGood = 0;
static uint8_t tofMode = 2;                                 // 0 short (1.3 m), 1 medium (3 m), 2 long (4 m)

static int scanBus() {
  nFound = 0; mpuAddr = 0; pcfAddr = 0; tofSeen = false;
  for (uint8_t a = 0x08; a < 0x78 && nFound < 16; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      foundAddr[nFound++] = a;
      if (a == 0x68 || a == 0x69) mpuAddr = a;
      if (a == 0x29) tofSeen = true;
      if ((a >= 0x20 && a <= 0x27) || (a >= 0x38 && a <= 0x3F)) pcfAddr = a;
    }
  }
  return nFound;
}

static bool tryBus(int sda, int scl) {
  Wire.end();
  if (!Wire.begin(sda, scl, (uint32_t)busKhz * 1000)) return false;
  Wire.setTimeOut(25);
  if (scanBus() > 0) { i2cSda = sda; i2cScl = scl; return true; }
  return false;
}

static bool mpuWrite(uint8_t reg, uint8_t v) {
  Wire.beginTransmission(mpuAddr); Wire.write(reg); Wire.write(v);
  return Wire.endTransmission() == 0;
}

static void mpuInit() {
  if (!mpuAddr) return;
  mpuWrite(0x6B, 0x01);  // wake, PLL on X gyro
  mpuWrite(0x19, 0x09);  // 100 Hz sample rate
  mpuWrite(0x1A, 0x03);  // DLPF ~44 Hz
  mpuWrite(0x1B, 0x00);  // +-250 dps
  mpuWrite(0x1C, 0x00);  // +-2 g
}

// (Re)start the ToF: timing budget a bit shorter than the period so every period gets a fresh reading.
static void tofInit() {
  tofOk = false;
  if (!tofSeen) return;
  tof.setBus(&Wire);
  tof.setTimeout(100);
  if (!tof.init()) return;              // not a VL53L1X (a VL53L0X has the same address)
  tof.setDistanceMode(tofMode == 0 ? VL53L1X::Short : tofMode == 1 ? VL53L1X::Medium : VL53L1X::Long);
  uint32_t budgetUs = (uint32_t)tofPeriodMs * 1000 - 4000;
  tof.setMeasurementTimingBudget(constrain(budgetUs, (uint32_t)20000, (uint32_t)500000));
  tof.setROISize(tofRoiW, tofRoiH);
  tof.setROICenter(tofRoiC);
  // The Pololu library's dataReady() assumes an active-low interrupt (GPIO_HV_MUX__CTRL bit 4 = 1); read the real
  // polarity like ST's own driver does (0.9.4 never saw a reading on this robot's TOF400 module).
  int lowVotes = 0;                     // 3 reads, majority: one bad read must not flip it (seen: 0x11 read as 0x01)
  for (int i = 0; i < 3; i++) if (tof.readReg(VL53L1X::GPIO_HV_MUX__CTRL) & 0x10) lowVotes++;
  tofActiveHigh = lowVotes < 2;
  tof.startContinuous(tofPeriodMs);
  tofOk = true; lastTofRead = millis();
}

void sensorsInit() {
  if (!tryBus(27, 22) && !tryBus(22, 27)) { Wire.end(); i2cSda = i2cScl = -1; }
  mpuInit();
  tofInit();
}

void sensorsHello(JsonDocument& d) {
  JsonObject o = d["i2c"].to<JsonObject>();
  o["sda"] = i2cSda; o["scl"] = i2cScl;
  JsonArray f = o["found"].to<JsonArray>();
  for (int i = 0; i < nFound; i++) { char b[6]; snprintf(b, sizeof(b), "0x%02x", foundAddr[i]); f.add(b); }
  o["tof"] = tofOk;
}

static void sendTofCfg() {
  JsonDocument r; r["t"] = "tof_state"; r["ok"] = tofOk; r["on"] = tofStream; r["ms"] = tofPeriodMs;
  r["mode"] = tofMode; r["roi_w"] = tofRoiW; r["roi_h"] = tofRoiH; r["roi_c"] = tofRoiC;
  r["reads"] = tofReads; r["err"] = tofErr; r["active_high"] = tofActiveHigh; r["khz"] = busKhz;
  if (busTestN) { r["bus_n"] = busTestN; r["bus_good"] = busTestGood; }
  if (tofOk) {                       // raw registers, for finding out why it does not range
    r["mux"] = tof.readReg(VL53L1X::GPIO_HV_MUX__CTRL);
    r["hv"] = tof.readReg(VL53L1X::GPIO__TIO_HV_STATUS);
    r["sys"] = tof.readReg(VL53L1X::FIRMWARE__SYSTEM_STATUS);
    r["mode_start"] = tof.readReg(VL53L1X::SYSTEM__MODE_START);
    r["count"] = tof.readReg(VL53L1X::RESULT__STREAM_COUNT);
    r["i2c"] = tof.last_status;
    r["osc"] = tof.readReg16Bit(0x00DE);   // RESULT__OSC_CALIBRATE_VAL: init needs it right, or the timing is wrong
  }
  sendJson(r);
}

static void sendScan() {
  JsonDocument d; d["t"] = "i2c"; sensorsHello(d); d["ok"] = i2cOk; d["fail"] = i2cFail; sendJson(d);
}

bool sensorsMsg(const char* t, JsonDocument& d) {
  if (!strcmp(t, "imu_stream")) {
    imuStream = d["on"] | false;
    int hz = d["hz"] | 50; imuPeriodMs = 1000 / constrain(hz, 5, 100);
    return true;
  }
  if (!strcmp(t, "i2c_scan")) {
    if (i2cSda < 0) sensorsInit(); else { scanBus(); mpuInit(); tofInit(); }
    sendScan();
    return true;
  }
  if (!strcmp(t, "tof_cfg")) {          // any field may be left out: {"on", "hz" 1-40, "mode" 0-2, "roi_w"/"roi_h" 4-16, "roi_c",
    bool restart = false;               //   "khz" 10-400 bus clock, "test" n = read the model id n times and count good answers}
    if (d["khz"].is<int>() && i2cSda >= 0) {
      uint16_t k = constrain((int)d["khz"], 10, 400);
      if (k != busKhz) { busKhz = k; Wire.setClock((uint32_t)k * 1000); restart = true; }
    }
    if (d["test"].is<int>() && tofSeen) {
      busTestN = constrain((int)d["test"], 1, 500); busTestGood = 0;
      for (int i = 0; i < busTestN; i++) if (tof.readReg16Bit(0x010F) == 0xEACC) busTestGood++;   // IDENTIFICATION__MODEL_ID
    }
    if (d["on"].is<bool>()) tofStream = d["on"];
    if (d["hz"].is<int>()) { uint16_t p = 1000 / constrain((int)d["hz"], 1, 40); restart |= p != tofPeriodMs; tofPeriodMs = p; }
    if (d["mode"].is<int>()) { uint8_t m = constrain((int)d["mode"], 0, 2); restart |= m != tofMode; tofMode = m; }
    if (d["roi_w"].is<int>()) { uint8_t v = constrain((int)d["roi_w"], 4, 16); restart |= v != tofRoiW; tofRoiW = v; }
    if (d["roi_h"].is<int>()) { uint8_t v = constrain((int)d["roi_h"], 4, 16); restart |= v != tofRoiH; tofRoiH = v; }
    if (d["roi_c"].is<int>()) { uint8_t v = constrain((int)d["roi_c"], 0, 255); restart |= v != tofRoiC; tofRoiC = v; }
    if (restart || (d["init"] | false) || (!tofOk && tofSeen)) { if (tofOk) tof.stopContinuous(); tofInit(); }
    sendTofCfg();
    return true;
  }
  if (!strcmp(t, "pcf_read")) {
    JsonDocument r; r["t"] = "pcf"; r["addr"] = pcfAddr;
    if (pcfAddr && Wire.requestFrom(pcfAddr, (uint8_t)1) == 1) { r["v"] = Wire.read(); i2cOk++; } else { r["err"] = true; i2cFail++; }
    sendJson(r);
    return true;
  }
  if (!strcmp(t, "pcf_write")) {   // quasi-bidirectional: write 1 = input/high, 0 = drive low
    bool ok = false;
    if (pcfAddr) { Wire.beginTransmission(pcfAddr); Wire.write((uint8_t)(d["v"] | 0xFF)); ok = Wire.endTransmission() == 0; }
    JsonDocument r; r["t"] = "pcf_written"; r["ok"] = ok; sendJson(r);
    return true;
  }
  return false;
}

static void tofPoll() {
  if (!tofOk || !tofStream) return;
  uint32_t now = millis();
  if (now - lastTofCheck < 8) return;   // dataReady() is one bus read: do not hammer the shared bus
  lastTofCheck = now;
  bool ready = ((tof.readReg(VL53L1X::GPIO__TIO_HV_STATUS) & 0x01) != 0) == tofActiveHigh;
  if (!ready) {
    if (now - lastTofRead > 1000) { tofErr++; tofInit(); lastTofRead = now; }   // stuck sensor (power blip): start it again
    return;
  }
  uint16_t mm = tof.read(false);
  tofReads++; lastTofRead = now;
  JsonDocument d;
  d["t"] = "tof"; d["ms"] = now; d["mm"] = mm; d["st"] = (int)tof.ranging_data.range_status;
  d["sig"] = (int)(tof.ranging_data.peak_signal_count_rate_MCPS * 100);
  d["amb"] = (int)(tof.ranging_data.ambient_count_rate_MCPS * 100);
  sendJson(d);
}

void sensorsPoll() {
  tofPoll();
  if (!imuStream || !mpuAddr) return;
  uint32_t now = millis();
  if (now - lastImu < imuPeriodMs) return;
  lastImu = now;
  int16_t v[7];
  bool ok = false;
  for (int attempt = 0; attempt < 3 && !ok; attempt++) {
    Wire.beginTransmission(mpuAddr); Wire.write(0x3B);
    if (Wire.endTransmission(false) == 0 && Wire.requestFrom(mpuAddr, (uint8_t)14) == 14) {
      for (int i = 0; i < 7; i++) { int hi = Wire.read(); int lo = Wire.read(); v[i] = (int16_t)((hi << 8) | lo); }
      ok = true; i2cOk++;
    } else i2cFail++;
  }
  if (!ok) return;
  JsonDocument d;
  d["t"] = "imu_raw"; d["ms"] = now;
  JsonArray a = d["a"].to<JsonArray>(); a.add(v[0]); a.add(v[1]); a.add(v[2]);
  JsonArray g = d["g"].to<JsonArray>(); g.add(v[4]); g.add(v[5]); g.add(v[6]);
  d["tr"] = v[3]; d["ok"] = i2cOk; d["fail"] = i2cFail;
  sendJson(d);
}
