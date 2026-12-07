// RP2040 motor firmware for a DRV8833 dual motor driver with two quadrature encoders (Pip Mobile's motor board).
// Build: Arduino IDE, "Raspberry Pi Pico/RP2040" core (earlephilhower) -> board "Raspberry Pi Pico" (or your RP2040).
//
// Wiring:  GP0 AIN1, GP1 AIN2 (motor A)   GP2 BIN1, GP3 BIN2 (motor B)   GP4 nSLEEP (both)
//          GP5/GP6 encoder 1 (motor A)     GP7/GP8 encoder 2 (motor B)
//
// It speaks the same text protocol as firmware/rp2040_motor_usb, so robotd drives it the same way (robotd/links.py):
//   PING            -> PONG rp2040-motor v0.6 uptime_ms=<n> imu=0 cfg=1 board=drv8833
//   M v1 ... v8     -> OK M ...   v1 = motor A, v2 = motor B (-127..127; the other six are accepted and ignored)
//   STOP            -> OK STOP    (coast, driver asleep)
//   BRAKE           -> OK BRAKE   (both motors shorted for 300 ms, then coast)
//   INFO            -> INFO {json}  (also encoder counts and speeds)
//   PWM [hz [min]]  -> OK PWM hz=<n> top=<n> min=<pct>   (default 20000 Hz; min = MIN_DUTY like rp2040_motor_usb)
//   DECAY s|f       -> OK DECAY slow|fast   slow = drive/brake (default, speed follows power more evenly), fast = drive/coast
//   ENC hz          -> OK ENC hz; then lines "C <ms> <count1> <count2> <speed1> <speed2>" at that rate (speeds in counts/s)
//   ZERO            -> OK ZERO    (encoder counts to 0)
//   SET e1 -1       that encoder counts the other way from the default (also e2); forward should count up
//   K               keepalive, no answer
//   IMU / GB / AX / SET / GET are answered so robotd's set-up succeeds; this board has no IMU (a phone has its own).
//   GO / BAL / ARM  -> ERR no IMU
// SAFETY: both motors coast and the driver sleeps if no motor command arrives for FAILSAFE_MS.
#include <Arduino.h>
#include <math.h>
#include "hardware/pwm.h"
#include "hardware/clocks.h"
#include "hardware/gpio.h"

#define FW_VERSION   "0.6"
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
  uint16_t full = PWM_TOP + 1, lvl = (uint16_t)lroundf(fabsf(v) * full / 127.0f);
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

// ---------------------------------------------------------------- protocol
void info(Stream &s) {
  s.printf("INFO {\"fw\":\"rp2040-motor\",\"board\":\"drv8833\",\"ver\":\"" FW_VERSION "\",\"uptime_ms\":%lu,\"cmds\":%lu,\"bad\":%lu,"
           "\"failsafe\":%s,\"failsafe_ms\":%d,\"m\":[%d,%d,0,0,0,0,0,0],\"awake\":%s,\"decay\":\"%s\","
           "\"enc\":[%ld,%ld],\"enc_cps\":[%.0f,%.0f],\"enc_bad\":[%lu,%lu],"
           "\"imu\":{\"ok\":false},\"mode\":0,\"pwm_hz\":%lu,\"min_duty\":%g}\n",
           millis(), cmdCount, badCount, failsafeTripped ? "true" : "false", FAILSAFE_MS, cur[0], cur[1],
           awake ? "true" : "false", slowDecay ? "slow" : "fast",
           (long)encCount[0], (long)encCount[1], encSpeed[0], encSpeed[1], (unsigned long)encBad[0], (unsigned long)encBad[1],
           pwmHz, minDuty * 100);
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
  if (!strcasecmp(p, "STOP")) { stopAll(); failsafeTripped = true; s.println("OK STOP"); return; }
  if (!strcasecmp(p, "BRAKE")) { brakeAll(); failsafeTripped = true; s.println("OK BRAKE"); return; }
  if (!strcasecmp(p, "INFO")) { info(s); return; }
  if (!strcasecmp(p, "ZERO")) { noInterrupts(); encCount[0] = encCount[1] = 0; encPrev[0] = encPrev[1] = 0; interrupts(); s.println("OK ZERO"); return; }
  if (!strncasecmp(p, "PWM", 3) && (p[3] == ' ' || !p[3])) {
    float v[2]; int n = floats(p + 3, v, 2);
    if (n >= 1) { if (v[0] < 500 || v[0] > 40000) { badCount++; s.println("ERR PWM hz 500-40000"); return; } pwmSetup((uint32_t)v[0]); }
    if (n >= 2) minDuty = constrain(v[1], 0.0f, 60.0f) / 100.0f;
    s.printf("OK PWM hz=%lu top=%d min=%g\n", pwmHz, PWM_TOP, minDuty * 100); return;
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
    brakeUntil = 0;
    setMotorF(0, hostPower(v[0])); setMotorF(1, hostPower(v[1]));
    for (int i = 2; i < 8; i++) cur[i] = 0;
    alive(); failsafeTripped = false;
    s.printf("OK M %d %d %d %d %d %d %d %d\n", v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7]); return;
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
      s.printf("OK SET %s %g\n", name, x); return;
    }
    badCount++; s.println("ERR SET name value"); return;
  }
  if (!strcasecmp(p, "GET")) { s.printf("PARAMS wl=%g wr=%g dl=%g dr=%g e1=%d e2=%d\n", wl, wr, dl, dr, encSign[0], encSign[1]); return; }
  if (!strcasecmp(p, "GO") || !strcasecmp(p, "BAL") || !strcasecmp(p, "ARM")) { s.println("ERR no IMU"); return; }
  if (!strcasecmp(p, "HELP") || !strcmp(p, "?")) {
    s.println("PING  M a b  STOP  BRAKE  INFO  PWM [hz [min]]  DECAY s|f  ENC hz  ZERO  K"); return;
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
  if (!failsafeTripped && now - lastCmdMs > FAILSAFE_MS) { stopAll(); failsafeTripped = true; }
  if (brakeUntil && (int32_t)(now - brakeUntil) >= 0) { brakeUntil = 0; stopAll(); }
  if (awake && !cur[0] && !cur[1] && !brakeUntil && now - lastMoveMs > SLEEP_AFTER) driverAwake(false);
  if (streamEvery && now - streamT >= streamEvery && Serial.availableForWrite() > 60) {
    streamT = now;
    Serial.printf("C %lu %ld %ld %.0f %.0f\n", now, (long)encCount[0], (long)encCount[1], encSpeed[0], encSpeed[1]);
  }
}
