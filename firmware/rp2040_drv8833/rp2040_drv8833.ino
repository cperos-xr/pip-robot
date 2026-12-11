// RP2040 motor firmware for a DRV8833 dual motor driver with two quadrature encoders (Pip Mobile's motor board).
// Build: Arduino IDE, "Raspberry Pi Pico/RP2040" core (earlephilhower) -> board "Raspberry Pi Pico" (or your RP2040).
//
// Wiring:  GP0 AIN1, GP1 AIN2 (motor A)   GP2 BIN1, GP3 BIN2 (motor B)   GP4 nSLEEP (both)
//          GP5/GP6 encoder 1 (motor A)     GP7/GP8 encoder 2 (motor B)
//          GP10 SDA, GP11 SCL: MPU-6050 (0x68) on hardware I2C1, 400 kHz (other I2C parts can share the bus). Optional.
//          GP12 SDA, GP9 SCL:  INA219 (0x40) on hardware I2C0, in the + wire of the battery (0.1 ohm shunt). Optional.
//
// It speaks the same text protocol as firmware/rp2040_motor_usb, so robotd drives it the same way (robotd/links.py):
//   PING            -> PONG rp2040-motor v0.7 uptime_ms=<n> imu=0 cfg=1 board=drv8833
//   M v1 ... v8     -> OK M ...   v1 = motor A, v2 = motor B (-127..127; the other six are accepted and ignored)
//   STOP            -> OK STOP    (coast, driver asleep)
//   BRAKE           -> OK BRAKE   (both motors shorted for 300 ms, then coast)
//   INFO            -> INFO {json}  (also encoder counts and speeds)
//   PWM [hz [min [max]]] -> OK PWM hz=<n> top=<n> min=<pct> max=<pct>   (default 20000 Hz; min = MIN_DUTY like
//                   rp2040_motor_usb; max (0.7+, 10-100, default 100) = the duty at full power, for a motor battery above
//                   the motors' rating: 9 V pack, 6 V motors -> PWM 20000 0 66.7. All of -127..127 is scaled into it.
//                   A value left out stays as it was.)
//   DECAY s|f       -> OK DECAY slow|fast   slow = drive/brake (default, speed follows power more evenly), fast = drive/coast
//   ENC hz          -> OK ENC hz; then lines "C <ms> <count1> <count2> <speed1> <speed2>" at that rate (speeds in counts/s)
//   ZERO            -> OK ZERO    (encoder counts to 0)
//   SET e1 -1       that encoder counts the other way from the default (also e2); forward should count up
//   K               keepalive, no answer
//   TILT hz         -> OK TILT hz; then lines "T <ms> <tilt_deg> <rate_dps> <ax> <ay> <az>" at that rate (0.8+, MPU-6050
//                   on GP10/GP11: 500 Hz complementary filter; tilt 0 = level; ax/ay/az in g)
//   BAL 1 [drive [turn]] -> OK BAL 1   (0.9+) balance on the two wheels from the MPU-6050 tilt; drive -1..1 = wanted speed,
//                   turn -1..1 = steer. Must be repeated at least every 300 ms (K does NOT count) or it stops, and it stops
//                   by itself past btilt degrees (N bal off fell), on an IMU fault, STOP/BRAKE, or the 0.5 s motor failsafe.
//                   It refuses to start unless the tilt is within 12 deg of upright (hold it there, ERR BAL tilt).
//                   While it runs M is ignored. BAL 0 stops (wheels coast). BAL ZERO = the pose it is held in now is upright.
//   SET bka|bkw|bkv|bmax|btilt|bdead|bsign v   balance gains: bka power per deg of tilt (4), bkw per deg/s (0.25), bkv deg of
//                   lean per count/s of speed error (0 = speed loop off), bmax max lean from it (6 deg), btilt cutoff (35 deg),
//                   bdead motor dead zone in power units (10, ramped in), bsign -1 flips the whole law (if it ever drives the wrong way)
//   BATT            -> BATT <volts> <milliamps>   (0.9.3+, INA219 on GP12/GP9; "ERR no INA219" if it does not answer).
//                   Also in INFO as "batt":{"ok","v","ma"}. Volts are read on the load side of the shunt (what the motors get).
//   IMUCAL          -> OK IMUCAL  (hold still: re-measures the gyro offset, ~0.4 s)
//   SET iaxle 0|1   the axle runs along sensor X (0) or Y (1, default); SET tsign -1 flips the tilt direction;
//                   SET toff <deg> sets the tilt that counts as upright   (these assume sensor Z points about up)
//   TAX nx ny nz ux uy uz -> OK TAX   (0.9.4+) any mounting: n = the axle, u = "up" when upright, both in the sensor's own
//                   axes (robotd measures them: POST /api/tilt calibrate). Tilt = the angle of gravity about n from u,
//                   positive towards n x u (robotd picks n's sign so front up = positive); rate = -(gyro . n), all 3 gyro
//                   axes. Replaces iaxle/tsign (toff still adds on). TAX 0 = back to iaxle/tsign.
//   IMU / GB / AX / SET / GET are answered so robotd's set-up succeeds. PING still says imu=0 on purpose: robotd
//   treats the phone as the IMU; the MPU-6050 is for the balance work and is read through TILT / INFO "tilt".
//   GO / BAL / ARM  -> ERR no IMU
// SAFETY: both motors coast and the driver sleeps if no motor command arrives for FAILSAFE_MS.
#include <Arduino.h>
#include <math.h>
#include "hardware/pwm.h"
#include "hardware/clocks.h"
#include "hardware/gpio.h"
#include "pico/time.h"
#include "hardware/i2c.h"

#define FW_VERSION   "0.9.4"
#define FAILSAFE_MS  500
#define SLEEP_AFTER  2000     // driver to sleep this long after the motors stopped
#define PWM_TOP      999
#define PIN_SLEEP    4

const uint8_t IN1[2] = {0, 2}, IN2[2] = {1, 3};
const uint8_t ENC_A[2] = {5, 7}, ENC_B[2] = {6, 8};

int8_t cur[8] = {0};
float curF[2] = {0, 0};
uint32_t lastCmdMs = 0, lastMoveMs = 0, cmdCount = 0, badCount = 0, brakeUntil = 0;
bool failsafeTripped = true, awake = false, slowDecay = true;
uint32_t pwmHz = 20000;
float minDuty = 0;
float maxDuty = 1.0f;                       // full power (127) = this duty: motor volts / battery volts
float wl = 0, wr = 1, dl = 1, dr = 1;       // wheel settings robotd sends (kept for INFO; channels map 1:1 here)
int encSign[2] = {-1, -1};                  // forward counts up on this board as wired (tested); SET e1/e2 -1 flips one

// ---------------------------------------------------------------- encoders (both edges of both pins: 4 counts a slot)
volatile int32_t encCount[2] = {0, 0};
volatile uint32_t encBad[2] = {0, 0};
volatile uint8_t encState[2] = {0, 0};
const int8_t QDEC[16] = {0, -1, 1, 2, 1, 0, 2, -1, -1, 2, 0, 1, 2, 1, -1, 0};   // 2 = impossible jump

void encUpdate(int i) {
  uint8_t s = (gpio_get(ENC_A[i]) ? 2 : 0) | (gpio_get(ENC_B[i]) ? 1 : 0);
  int8_t d = QDEC[(encState[i] << 2) | s];
  encState[i] = s;
  if (d == 2) encBad[i]++; else encCount[i] += d * encSign[i];
}
void encIsr0() { encUpdate(0); }
void encIsr1() { encUpdate(1); }

int32_t encPrev[2] = {0, 0};
float encSpeed[2] = {0, 0};                 // counts per second, smoothed
uint32_t speedT = 0, streamEvery = 0, streamT = 0;

void speedTick() {                          // every 20 ms
  uint32_t now = millis();
  if (now - speedT < 20) return;
  float dt = (now - speedT) * 1e-3f;
  speedT = now;
  for (int i = 0; i < 2; i++) {
    int32_t c = encCount[i];
    float v = (c - encPrev[i]) / dt;
    encPrev[i] = c;
    encSpeed[i] += (v - encSpeed[i]) * 0.5f;
  }
}

// ---------------------------------------------------------------- motors
void driverAwake(bool on) {
  if (on == awake) return;
  awake = on;
  digitalWrite(PIN_SLEEP, on ? HIGH : LOW);
  if (on) delayMicroseconds(1000);          // DRV8833 wake-up time
}

void setMotorF(int i, float v) {            // i = 0 (A) or 1 (B), v = -127..127
  v = constrain(v, -127.0f, 127.0f);
  curF[i] = v;
  cur[i] = (int8_t)lroundf(v);
  uint16_t full = PWM_TOP + 1, lvl = (uint16_t)lroundf(fabsf(v) * full * maxDuty / 127.0f);
  if (v == 0) { pwm_set_gpio_level(IN1[i], 0); pwm_set_gpio_level(IN2[i], 0); return; }   // coast
  lastMoveMs = millis();
  driverAwake(true);
  if (slowDecay) {        // forward: IN1 high, IN2 low while driving and high (brake) for the rest of the cycle
    pwm_set_gpio_level(v > 0 ? IN1[i] : IN2[i], full);
    pwm_set_gpio_level(v > 0 ? IN2[i] : IN1[i], full - lvl);
  } else {                // forward: IN1 pulses, IN2 low (coast between pulses)
    pwm_set_gpio_level(v > 0 ? IN1[i] : IN2[i], lvl);
    pwm_set_gpio_level(v > 0 ? IN2[i] : IN1[i], 0);
  }
}
void stopAll() { setMotorF(0, 0); setMotorF(1, 0); for (int i = 2; i < 8; i++) cur[i] = 0; }
void brakeAll() {
  driverAwake(true);
  for (int i = 0; i < 2; i++) { curF[i] = 0; cur[i] = 0; pwm_set_gpio_level(IN1[i], PWM_TOP + 1); pwm_set_gpio_level(IN2[i], PWM_TOP + 1); }
  brakeUntil = millis() + 300;
  lastMoveMs = millis();
}

void pwmSetup(uint32_t hz) {
  pwmHz = constrain(hz, 500UL, 40000UL);
  pwm_set_mask_enabled(0);
  pwm_config c = pwm_get_default_config();
  pwm_config_set_clkdiv(&c, clock_get_hz(clk_sys) / ((float)pwmHz * (PWM_TOP + 1)));
  pwm_config_set_wrap(&c, PWM_TOP);
  for (int s = 0; s < 2; s++) pwm_init(s, &c, false);       // GP0/1 = slice 0, GP2/3 = slice 1
  for (int i = 0; i < 2; i++) setMotorF(i, curF[i]);
  pwm_set_mask_enabled(0x3);
}

float hostPower(int v) {                    // MIN_DUTY: 1..127 becomes min..127 (sign kept)
  if (!v || minDuty <= 0) return v;
  float m = minDuty * 127.0f, a = abs(v);
  return (v > 0 ? 1 : -1) * (m + (127.0f - m) * (a - 1) / 126.0f);
}


// ---------------------------------------------------------------- MPU-6050 (hardware I2C1: GP10 SDA, GP11 SCL)
#define PIN_SDA 10
#define PIN_SCL 11
#define MPU_ADDR 0x68
#define I2C_PORT i2c1
void i2cInit() {
  i2c_init(I2C_PORT, 400000);
  gpio_set_function(PIN_SDA, GPIO_FUNC_I2C);
  gpio_set_function(PIN_SCL, GPIO_FUNC_I2C);
  gpio_pull_up(PIN_SDA); gpio_pull_up(PIN_SCL);   // the GY-521 has its own pull-ups; these just add a little
}
void i2cRecover() {                         // a slave stuck holding SDA low: clock SCL until it lets go, then start over
  i2c_deinit(I2C_PORT);
  gpio_init(PIN_SDA); gpio_init(PIN_SCL);
  gpio_set_dir(PIN_SDA, GPIO_IN); gpio_pull_up(PIN_SDA);
  gpio_set_dir(PIN_SCL, GPIO_OUT); gpio_put(PIN_SCL, 1);
  for (int i = 0; i < 9 && !gpio_get(PIN_SDA); i++) {
    gpio_put(PIN_SCL, 0); busy_wait_us_32(5); gpio_put(PIN_SCL, 1); busy_wait_us_32(5);
  }
  gpio_set_dir(PIN_SDA, GPIO_OUT); gpio_put(PIN_SDA, 0); busy_wait_us_32(5);      // a STOP: SDA up while SCL is high
  gpio_put(PIN_SCL, 1); busy_wait_us_32(5); gpio_set_dir(PIN_SDA, GPIO_IN);
  i2cInit();
}
bool mpuRead(uint8_t reg, uint8_t *buf, int n) {
  absolute_time_t until = make_timeout_time_us(3000);
  if (i2c_write_blocking_until(I2C_PORT, MPU_ADDR, &reg, 1, true, until) != 1) return false;
  return i2c_read_blocking_until(I2C_PORT, MPU_ADDR, buf, n, false, until) == n;
}
bool mpuWrite(uint8_t reg, uint8_t v) {
  uint8_t d[2] = {reg, v};
  return i2c_write_blocking_until(I2C_PORT, MPU_ADDR, d, 2, false, make_timeout_time_us(3000)) == 2;
}

// ---------------------------------------------------------------- INA219 battery monitor (I2C0: GP12 SDA, GP9 SCL)
#define PIN_SDA0 12
#define PIN_SCL0 9
#define INA_ADDR 0x40
#define INA_SHUNT_OHM 0.1f                  // R100 board; max about 3.2 A at the /8 gain
bool inaOk = false;
float battV = 0, battMa = 0;
uint32_t inaT = 0, inaRetryT = 0, inaFails = 0;
bool inaWrite(uint16_t reg16v, uint8_t reg) {
  uint8_t d[3] = {reg, (uint8_t)(reg16v >> 8), (uint8_t)reg16v};
  return i2c_write_blocking_until(i2c0, INA_ADDR, d, 3, false, make_timeout_time_us(3000)) == 3;
}
bool inaRead(uint8_t reg, int16_t *out) {
  uint8_t b[2];
  absolute_time_t until = make_timeout_time_us(3000);
  if (i2c_write_blocking_until(i2c0, INA_ADDR, &reg, 1, true, until) != 1) return false;
  if (i2c_read_blocking_until(i2c0, INA_ADDR, b, 2, false, until) != 2) return false;
  *out = (int16_t)((b[0] << 8) | b[1]);
  return true;
}
void inaInit() {
  i2c_init(i2c0, 100000);                   // 100 kHz: a battery monitor does not need more, and it is kinder to long wires
  gpio_set_function(PIN_SDA0, GPIO_FUNC_I2C); gpio_set_function(PIN_SCL0, GPIO_FUNC_I2C);
  gpio_pull_up(PIN_SDA0); gpio_pull_up(PIN_SCL0);
  // 32 V range, shunt gain /8 (+-320 mV), 12-bit with 16-sample averaging (~8.5 ms) on bus and shunt, continuous
  inaOk = inaWrite(0x3D57, 0x00);
}
void inaTick() {                            // every 100 ms; when it is missing, look again every 2 s
  uint32_t now = millis();
  if (!inaOk) { if (now - inaRetryT >= 2000) { inaRetryT = now; inaInit(); } return; }
  if (now - inaT < 100) return;
  inaT = now;
  int16_t bus, shunt;
  if (!inaRead(0x02, &bus) || !inaRead(0x01, &shunt)) { if (++inaFails >= 5) { inaOk = false; inaFails = 0; } return; }
  inaFails = 0;
  battV = (bus >> 3) * 0.004f;              // 4 mV a step, bits 15..3
  battMa = shunt * 0.01f / INA_SHUNT_OHM;   // 10 uV a step; mV / ohm = mA
}

bool imuOk = false;
uint8_t imuWho = 0;
int imuAxle = 1, tiltSign = 1;              // axle along sensor Y; sensor Z is up
float tiltOff = 0;                          // deg that counts as upright
float tilt = 0, tiltRate = 0, accG[3] = {0, 0, 1}, gyroBias[3] = {0, 0, 0};   // gyro bias on X, Y, Z (deg/s)
bool taxOn = false;                         // TAX: the axle n and upright u in sensor axes, f = n x u
float taxN[3] = {1, 0, 0}, taxU[3] = {0, 0, 1}, taxF[3] = {0, 1, 0};
uint32_t imuT = 0, imuRetryT = 0, imuReads = 0, imuFails = 0, tiltEvery = 0, tiltStreamT = 0, imuDrops = 0, imuRecovers = 0;
bool imuCalibrated = false;
const float GYRO_LSB = 131.0f, ACC_LSB = 16384.0f, RAD2DEG = 57.29578f;

bool imuBegin() {
  uint8_t who = 0;
  if (!mpuRead(0x75, &who, 1)) return false;
  imuWho = who;
  if (!mpuWrite(0x6B, 0x01)) return false;  // wake, clock = gyro X PLL
  delay(10);
  mpuWrite(0x1A, 0x03);                     // digital low-pass ~44 Hz
  mpuWrite(0x1B, 0x00);                     // gyro +-250 deg/s
  mpuWrite(0x1C, 0x00);                     // accel +-2 g
  mpuWrite(0x19, 0x01);                     // sample rate 500 Hz (1 kHz / 2)
  return true;
}

bool imuSample(float *a, float *g) {        // a in g (3), g in deg/s (X, Y, Z)
  uint8_t b[14];
  if (!mpuRead(0x3B, b, 14)) return false;
  for (int i = 0; i < 3; i++) a[i] = (int16_t)((b[2 * i] << 8) | b[2 * i + 1]) / ACC_LSB;
  for (int i = 0; i < 3; i++) g[i] = (int16_t)((b[8 + 2 * i] << 8) | b[9 + 2 * i]) / GYRO_LSB;   // bytes 6-7 = temperature
  return true;
}

static inline float dot3(const float *a, const float *b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }

float accTilt(const float *a) {             // deg about the axle; matches the gyro's sign (right-handed about the axle)
  if (taxOn) return atan2f(dot3(a, taxF), dot3(a, taxU)) * RAD2DEG - tiltOff;
  return (imuAxle == 1 ? -atan2f(a[0], a[2]) : atan2f(a[1], a[2])) * RAD2DEG * tiltSign - tiltOff;
}

float gyroTiltRate(const float *g) {        // deg/s about the axle, the same sign as accTilt
  if (taxOn) {                              // gravity seen from the robot turns the other way round: rate = -(w . n)
    float w[3] = {g[0] - gyroBias[0], g[1] - gyroBias[1], g[2] - gyroBias[2]};
    return -dot3(w, taxN);
  }
  return (imuAxle == 1 ? g[1] - gyroBias[1] : g[0] - gyroBias[0]) * tiltSign;
}

bool setTax(const float *v) {               // n = v[0..2], u = v[3..5]: u is made square to n, f = n x u
  float n[3] = {v[0], v[1], v[2]}, u[3] = {v[3], v[4], v[5]};
  float ln = sqrtf(dot3(n, n));
  if (ln < 0.5f) return false;
  for (int i = 0; i < 3; i++) n[i] /= ln;
  float d = dot3(u, n);
  for (int i = 0; i < 3; i++) u[i] -= d * n[i];
  float lu = sqrtf(dot3(u, u));
  if (lu < 0.5f) return false;              // u (nearly) along the axle: not a mounting
  for (int i = 0; i < 3; i++) { u[i] /= lu; taxN[i] = n[i]; taxU[i] = u[i]; }
  taxF[0] = n[1] * u[2] - n[2] * u[1]; taxF[1] = n[2] * u[0] - n[0] * u[2]; taxF[2] = n[0] * u[1] - n[1] * u[0];
  taxOn = true;
  return true;
}

bool imuCalibrate() {                       // robot held still: average the gyro
  float sx = 0, sy = 0, sz = 0; int n = 0;
  for (int i = 0; i < 200; i++) {
    float a[3], g[3];
    if (imuSample(a, g)) { sx += g[0]; sy += g[1]; sz += g[2]; n++; }
    delay(2);
  }
  if (n < 100) return false;
  gyroBias[0] = sx / n; gyroBias[1] = sy / n; gyroBias[2] = sz / n;
  float a[3], g[3];
  if (imuSample(a, g)) tilt = accTilt(a);   // start the filter from the accelerometer
  imuCalibrated = true;
  return true;
}

bool imuTick() {                            // true when a new sample was taken
  uint32_t us = micros();
  if (!imuOk) {                             // retry once a second; the board is optional
    uint32_t ms = us / 1000;
    if (ms - imuRetryT < 1000) return false;
    imuRetryT = ms;
    i2cRecover(); imuRecovers++;
    // after a drop keep the gyro offset we have (the robot may be moving now); only the first start measures it
    if (imuBegin() && (imuCalibrated || imuCalibrate())) {
      float a[3], g[3];
      if (imuSample(a, g)) tilt = accTilt(a);
      imuOk = true; imuT = micros();
    }
    return false;
  }
  if (us - imuT < 2000) return false;
  float dt = (us - imuT) * 1e-6f;
  imuT = us;
  float a[3], g[3];
  if (!imuSample(a, g)) { if (++imuFails > 20) { imuOk = false; imuFails = 0; imuDrops++; imuRetryT = millis() - 900; } return false; }
  imuFails = 0; imuReads++;
  for (int i = 0; i < 3; i++) accG[i] = a[i];
  float rate = gyroTiltRate(g);
  tiltRate = rate;
  float mag = sqrtf(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]);
  float k = (mag > 0.7f && mag < 1.3f) ? 0.02f : 0.0f;    // trust the accelerometer only when it is not being shaken
  tilt = (1.0f - k) * (tilt + rate * dt) + k * accTilt(a);
  return true;
}

// ---------------------------------------------------------------- balance (tilt PD, optional speed loop)
bool balOn = false;
float balDrive = 0, balTurn = 0;
uint32_t balCmdMs = 0;
float bKa = 4.0f, bKw = 0.25f, bKv = 0.0f, bMax = 6.0f, bTilt = 35.0f, bDead = 10.0f, bSign = 1.0f;
const float BAL_VMAX = 1500.0f;             // counts/s a drive of 1 asks for
const uint32_t BAL_HOLD_MS = 300;

void balStop(const char *why) {
  if (!balOn) return;
  balOn = false;
  stopAll();
  Serial.printf("N bal off %s\n", why);
}

void balStep() {                            // once per IMU sample (500 Hz)
  uint32_t now = millis();
  if (!imuOk) { balStop("imu"); return; }
  if (now - balCmdMs > BAL_HOLD_MS) { balStop("silent"); return; }
  float e = tilt;                           // degrees from upright, + = front up
  if (fabsf(e) > bTilt) { balStop("fell"); return; }
  int l = (int)wl & 1, r = (int)wr & 1;
  // each encoder counts the way ITS motor was commanded (dl/dr turn a robot-forward power into that), so undo it
  float v = 0.5f * (dl * encSpeed[l] + dr * encSpeed[r]);          // robot-forward speed, counts/s
  float tgt = constrain(bKv * (balDrive * BAL_VMAX - v), -bMax, bMax);
  // forward wheel power tips the front UP, so the catching drive is the opposite sign of the tilt
  float u = -bSign * (bKa * (e - tgt) + bKw * tiltRate);
  if (bDead > 0) u += (u > 0 ? 1.0f : -1.0f) * bDead * fminf(1.0f, fabsf(u) / bDead);   // dead zone: ramped in, so noise does not buzz
  u = constrain(u, -127.0f, 127.0f);
  float t = balTurn * 40.0f;
  float c[2];
  c[l] = dl * (u - t);
  c[r] = dr * (u + t);
  setMotorF(0, c[0]); setMotorF(1, c[1]);
}

// ---------------------------------------------------------------- protocol
void info(Stream &s) {
  s.printf("INFO {\"fw\":\"rp2040-motor\",\"board\":\"drv8833\",\"ver\":\"" FW_VERSION "\",\"uptime_ms\":%lu,\"cmds\":%lu,\"bad\":%lu,"
           "\"failsafe\":%s,\"failsafe_ms\":%d,\"m\":[%d,%d,0,0,0,0,0,0],\"awake\":%s,\"decay\":\"%s\","
           "\"enc\":[%ld,%ld],\"enc_cps\":[%.0f,%.0f],\"enc_bad\":[%lu,%lu],"
           "\"batt\":{\"ok\":%s,\"v\":%.2f,\"ma\":%.0f},\"imu\":{\"ok\":false},\"tilt\":{\"ok\":%s,\"who\":%u,\"tax\":%s,\"deg\":%.2f,\"rate\":%.1f,\"a\":[%.3f,%.3f,%.3f],\"reads\":%lu,\"drops\":%lu,\"recovers\":%lu},\"bal\":%s,\"mode\":0,\"pwm_hz\":%lu,\"min_duty\":%g,\"max_duty\":%g}\n",
           millis(), cmdCount, badCount, failsafeTripped ? "true" : "false", FAILSAFE_MS, cur[0], cur[1],
           awake ? "true" : "false", slowDecay ? "slow" : "fast",
           (long)encCount[0], (long)encCount[1], encSpeed[0], encSpeed[1], (unsigned long)encBad[0], (unsigned long)encBad[1],
           inaOk ? "true" : "false", battV, battMa,
           imuOk ? "true" : "false", imuWho, taxOn ? "true" : "false", tilt, tiltRate, accG[0], accG[1], accG[2], (unsigned long)imuReads, (unsigned long)imuDrops, (unsigned long)imuRecovers,
           balOn ? "true" : "false",
           pwmHz, minDuty * 100, maxDuty * 100);
}

static int floats(char *t, float *out, int n) {
  int got = 0;
  for (; got < n; got++) { char *e; float x = strtof(t, &e); if (e == t) break; out[got] = x; t = e; }
  return got;
}

char line[96];
int lineLen = 0;

void alive() { lastCmdMs = millis(); cmdCount++; }

void handleLine(Stream &s) {
  line[lineLen] = 0; lineLen = 0;
  char *p = line; while (*p == ' ') p++;
  if (!*p) return;
  if (!strcasecmp(p, "K")) { alive(); return; }
  if (!strcasecmp(p, "PING")) { s.printf("PONG rp2040-motor v" FW_VERSION " uptime_ms=%lu imu=0 cfg=1 board=drv8833\n", millis()); return; }
  if (!strcasecmp(p, "STOP")) { balOn = false; stopAll(); failsafeTripped = true; s.println("OK STOP"); return; }
  if (!strcasecmp(p, "BRAKE")) { balOn = false; brakeAll(); failsafeTripped = true; s.println("OK BRAKE"); return; }
  if (!strcasecmp(p, "INFO")) { info(s); return; }
  if (!strcasecmp(p, "BATT")) { if (inaOk) s.printf("BATT %.2f %.0f\n", battV, battMa); else s.println("ERR no INA219"); return; }
  if (!strcasecmp(p, "ZERO")) { noInterrupts(); encCount[0] = encCount[1] = 0; encPrev[0] = encPrev[1] = 0; interrupts(); s.println("OK ZERO"); return; }
  if (!strncasecmp(p, "PWM", 3) && (p[3] == ' ' || !p[3])) {
    float v[3]; int n = floats(p + 3, v, 3);
    if (n >= 1 && (v[0] < 500 || v[0] > 40000)) { badCount++; s.println("ERR PWM hz 500-40000"); return; }
    if (n >= 3 && (v[2] < 10 || v[2] > 100)) { badCount++; s.println("ERR PWM max 10-100"); return; }
    if (n >= 3) maxDuty = v[2] / 100.0f;
    if (n >= 2) minDuty = constrain(v[1], 0.0f, 60.0f) / 100.0f;
    if (n >= 1) pwmSetup((uint32_t)v[0]);   // also re-applies the running motor values with the new max
    s.printf("OK PWM hz=%lu top=%d min=%g max=%g\n", pwmHz, PWM_TOP, minDuty * 100, maxDuty * 100); return;
  }
  if (!strncasecmp(p, "DECAY ", 6)) {
    char c = tolower(p[6]);
    if (c != 's' && c != 'f') { badCount++; s.println("ERR DECAY s|f"); return; }
    slowDecay = c == 's';
    for (int i = 0; i < 2; i++) setMotorF(i, curF[i]);
    s.printf("OK DECAY %s\n", slowDecay ? "slow" : "fast"); return;
  }
  if ((p[0] == 'M' || p[0] == 'm') && (p[1] == ' ' || !p[1])) {
    int v[8] = {0}; char *t = p + 1;
    for (int i = 0; i < 8; i++) {
      char *e; long x = strtol(t, &e, 10); if (e == t) break;
      if (x < -127 || x > 127) { badCount++; s.println("ERR range"); return; }
      v[i] = x; t = e;
    }
    if (balOn) { alive(); s.println("OK M balancing (ignored)"); return; }
    brakeUntil = 0;
    setMotorF(0, hostPower(v[0])); setMotorF(1, hostPower(v[1]));
    for (int i = 2; i < 8; i++) cur[i] = 0;
    alive(); failsafeTripped = false;
    s.printf("OK M %d %d %d %d %d %d %d %d\n", v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7]); return;
  }
  if (!strncasecmp(p, "TILT", 4) && (p[4] == ' ' || !p[4])) {
    if (!imuOk) { s.println("ERR no MPU-6050 (GP10 SDA, GP11 SCL, 3.3 V)"); return; }
    long hz = constrain(strtol(p + 4, nullptr, 10), 0L, 200L);
    tiltEvery = hz ? 1000 / hz : 0;
    s.printf("OK TILT %ld\n", hz); return;
  }
  if (!strncasecmp(p, "TAX", 3) && (p[3] == ' ' || !p[3])) {
    float v[6]; int n = floats(p + 3, v, 6);
    if (n == 1 && v[0] == 0) { taxOn = false; s.println("OK TAX 0"); return; }
    if (n != 6 || !setTax(v)) { badCount++; s.println("ERR TAX nx ny nz ux uy uz (axle, up when upright; not parallel)"); return; }
    if (imuOk) { float a[3], g[3]; if (imuSample(a, g)) tilt = accTilt(a); }   // the filter starts from the new frame
    s.printf("OK TAX n=%.3f,%.3f,%.3f u=%.3f,%.3f,%.3f\n", taxN[0], taxN[1], taxN[2], taxU[0], taxU[1], taxU[2]); return;
  }
  if (!strcasecmp(p, "IMUCAL")) {
    if (!imuOk) { s.println("ERR no MPU-6050"); return; }
    s.println(imuCalibrate() ? "OK IMUCAL" : "ERR IMUCAL"); return;
  }
  if (!strncasecmp(p, "ENC", 3) && (p[3] == ' ' || !p[3])) {
    long hz = constrain(strtol(p + 3, nullptr, 10), 0L, 100L);
    streamEvery = hz ? 1000 / hz : 0;
    s.printf("OK ENC %ld\n", hz); return;
  }
  // robotd's set-up for the IMU board: answered, so it goes through (no IMU here)
  if (!strncasecmp(p, "IMU", 3) && (p[3] == ' ' || !p[3])) { s.println("OK IMU 0"); return; }
  if (!strncasecmp(p, "GB ", 3)) { s.println("OK GB"); return; }
  if (!strncasecmp(p, "AX ", 3)) { s.println("OK AX"); return; }
  if (!strncasecmp(p, "SET ", 4)) {
    char *name = p + 4; while (*name == ' ') name++;
    char *val = strchr(name, ' ');
    if (val) {
      *val++ = 0;
      float x = strtof(val, nullptr);
      if (!strcasecmp(name, "wl")) wl = x; else if (!strcasecmp(name, "wr")) wr = x;
      else if (!strcasecmp(name, "dl")) dl = x; else if (!strcasecmp(name, "dr")) dr = x;
      else if (!strcasecmp(name, "e1")) encSign[0] = x < 0 ? -1 : 1; else if (!strcasecmp(name, "e2")) encSign[1] = x < 0 ? -1 : 1;
      else if (!strcasecmp(name, "iaxle")) imuAxle = x >= 1 ? 1 : 0; else if (!strcasecmp(name, "tsign")) tiltSign = x < 0 ? -1 : 1;
      else if (!strcasecmp(name, "toff")) tiltOff = x;
      else if (!strcasecmp(name, "bka")) bKa = x; else if (!strcasecmp(name, "bkw")) bKw = x;
      else if (!strcasecmp(name, "bkv")) bKv = x; else if (!strcasecmp(name, "bmax")) bMax = constrain(x, 0.0f, 15.0f);
      else if (!strcasecmp(name, "btilt")) bTilt = constrain(x, 10.0f, 60.0f);
      else if (!strcasecmp(name, "bdead")) bDead = constrain(x, 0.0f, 40.0f); else if (!strcasecmp(name, "bsign")) bSign = x < 0 ? -1.0f : 1.0f;
      s.printf("OK SET %s %g\n", name, x); return;
    }
    badCount++; s.println("ERR SET name value"); return;
  }
  if (!strcasecmp(p, "GET")) { s.printf("PARAMS wl=%g wr=%g dl=%g dr=%g e1=%d e2=%d iaxle=%d tsign=%d toff=%g bka=%g bkw=%g bkv=%g bmax=%g btilt=%g bdead=%g bsign=%g\n",
             wl, wr, dl, dr, encSign[0], encSign[1], imuAxle, tiltSign, tiltOff, bKa, bKw, bKv, bMax, bTilt, bDead, bSign); return; }
  if (!strncasecmp(p, "BAL", 3) && (p[3] == ' ' || !p[3])) {
    char *a = p + 3; while (*a == ' ') a++;
    if (!strcasecmp(a, "ZERO")) {
      if (!imuOk) { s.println("ERR BAL no MPU-6050"); return; }
      tiltOff += tilt; tilt = 0;
      s.printf("OK BAL ZERO toff=%.2f\n", tiltOff); return;
    }
    float v[3] = {0, 0, 0}; int n = floats(a, v, 3);
    if (n < 1 || v[0] == 0) { balOn = false; stopAll(); s.println("OK BAL 0"); return; }
    if (!imuOk) { s.println("ERR BAL no MPU-6050"); return; }
    if (!balOn && fabsf(tilt) > 12.0f) { s.printf("ERR BAL tilt %.1f (hold it within 12 of upright)\n", tilt); return; }
    if (!balOn) { driverAwake(true); }
    balDrive = constrain(n >= 2 ? v[1] : 0, -1.0f, 1.0f);
    balTurn = constrain(n >= 3 ? v[2] : 0, -1.0f, 1.0f);
    balCmdMs = millis(); balOn = true; brakeUntil = 0;
    alive(); failsafeTripped = false;
    s.println("OK BAL 1"); return;
  }
  if (!strcasecmp(p, "GO") || !strcasecmp(p, "ARM")) { s.println("ERR no IMU"); return; }
  if (!strcasecmp(p, "HELP") || !strcmp(p, "?")) {
    s.println("PING  M a b  STOP  BRAKE  INFO  BATT  PWM [hz [min [max]]]  DECAY s|f  ENC hz  ZERO  TILT hz  TAX n u  IMUCAL  BAL 1|0|ZERO  K"); return;
  }
  badCount++; s.println("ERR unknown");
}

void setup() {
  pinMode(PIN_SLEEP, OUTPUT); digitalWrite(PIN_SLEEP, LOW);
  for (int i = 0; i < 2; i++) { gpio_set_function(IN1[i], GPIO_FUNC_PWM); gpio_set_function(IN2[i], GPIO_FUNC_PWM); }
  pwmSetup(pwmHz);                          // all outputs low (coast) until a command
  for (int i = 0; i < 2; i++) {
    pinMode(ENC_A[i], INPUT_PULLUP); pinMode(ENC_B[i], INPUT_PULLUP);
    encState[i] = (gpio_get(ENC_A[i]) ? 2 : 0) | (gpio_get(ENC_B[i]) ? 1 : 0);
  }
  attachInterrupt(digitalPinToInterrupt(ENC_A[0]), encIsr0, CHANGE);
  attachInterrupt(digitalPinToInterrupt(ENC_B[0]), encIsr0, CHANGE);
  attachInterrupt(digitalPinToInterrupt(ENC_A[1]), encIsr1, CHANGE);
  attachInterrupt(digitalPinToInterrupt(ENC_B[1]), encIsr1, CHANGE);
  i2cInit();
  inaInit();
  Serial.begin(115200);                     // USB CDC; baud is ignored
  speedT = streamT = millis();
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') handleLine(Serial);
    else if (lineLen < (int)sizeof(line) - 1) line[lineLen++] = c;
  }
  uint32_t now = millis();
  speedTick();
  inaTick();
  if (imuTick() && balOn) balStep();
  if (!failsafeTripped && now - lastCmdMs > FAILSAFE_MS) { balOn = false; stopAll(); failsafeTripped = true; }
  if (brakeUntil && (int32_t)(now - brakeUntil) >= 0) { brakeUntil = 0; stopAll(); }
  if (awake && !cur[0] && !cur[1] && !brakeUntil && now - lastMoveMs > SLEEP_AFTER) driverAwake(false);
  if (streamEvery && now - streamT >= streamEvery && Serial.availableForWrite() > 60) {
    streamT = now;
    Serial.printf("C %lu %ld %ld %.0f %.0f\n", now, (long)encCount[0], (long)encCount[1], encSpeed[0], encSpeed[1]);
  }
  if (tiltEvery && imuOk && now - tiltStreamT >= tiltEvery && Serial.availableForWrite() > 70) {
    tiltStreamT = now;
    Serial.printf("T %lu %.2f %.1f %.3f %.3f %.3f\n", now, tilt, tiltRate, accG[0], accG[1], accG[2]);
  }
}
