// Test-only Arduino API substitute for native firmware tests. In-memory serial
// queues and recorded GPIO writes let the actual dispatch/STEP_DIR code run
// without hardware; timing is stubbed, so this does not validate pulse timing.
#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <vector>

constexpr int HIGH = 1;
constexpr int LOW = 0;
constexpr int OUTPUT = 1;
constexpr int INPUT = 0, INPUT_PULLUP = 2, INPUT_PULLDOWN = 3, SERIAL_8N1 = 0;
int digitalRead(uint8_t);
void analogWriteResolution(unsigned);
void analogWriteFrequency(uint8_t, unsigned);
void analogWrite(uint8_t, unsigned);
double ledcSetup(unsigned, unsigned, unsigned);
void ledcAttachPin(uint8_t, unsigned);
void ledcWrite(unsigned, unsigned);
void ledcDetachPin(uint8_t);
extern int pin_values[256];
extern int pin_writes;
extern unsigned long clock_us;
void pinMode(uint8_t, uint8_t);
void digitalWrite(uint8_t, uint8_t);
void digitalWriteFast(uint8_t, uint8_t);
unsigned long micros();
unsigned long millis();
constexpr int CORE_NUM_DIGITAL = 55;
inline bool digitalPinCanOutput(uint8_t pin) {
  return pin < 34;
}

class FakeArduinoSerial {
 public:
  void begin(int) {
    started = true;
  }
  void begin(int, int, int rx_pin, int tx_pin) {
    started = !fail_begin;
    if (!started) return;
    rx = rx_pin;
    tx = tx_pin;
  }
  void end() {
    started = false;
  }
  void setRX(int p) {
    rx = p;
  }
  void setTX(int p) {
    tx = p;
  }
  explicit operator bool() const {
    return started;
  }
  bool fail_begin = false;
  bool started = false;
  int rx = -1, tx = -1;
  void setTimeout(unsigned long) {}
  void setTxBufferSize(size_t) {}
  int available() {
    return input.size();
  }
  int read() {
    if (input.empty()) return -1;
    const auto byte = input.front();
    input.pop_front();
    return byte;
  }
  size_t readBytes(char* out, size_t count) {
    const size_t actual = std::min(count, input.size());
    for (size_t i = 0; i < actual; ++i) out[i] = read();
    return actual;
  }
  size_t write(const uint8_t* bytes, size_t len) {
    if (len > static_cast<size_t>(write_capacity)) return 0;
    output.insert(output.end(), bytes, bytes + len);
    return len;
  }
  int availableForWrite() {
    return write_capacity;
  }
  void flush() {}
  std::deque<uint8_t> input;
  std::vector<uint8_t> output;
  int write_capacity = 64;
};
inline FakeArduinoSerial Serial;
using HardwareSerial = FakeArduinoSerial;
using HardwareSerialIMXRT = FakeArduinoSerial;
inline HardwareSerial Serial1, Serial2, Serial3, Serial4, Serial5, Serial6, Serial7, Serial8;

#ifdef JOSHUA_MIXED_ADC_REFERENCE
constexpr uint8_t A0 = 14;
constexpr int INPUT_DISABLE = 3;
inline volatile uint32_t ADC1_GC = 0, ADC1_GS = 0, ADC1_CFG = 0, ADC1_HC0 = 31, ADC1_HS = 0,
                         ADC1_R0 = 0;
#define ADC_GC_CAL (1u << 7)
#define ADC_GS_CALF (1u << 1)
#define ADC_GC_ADCO (1u << 6)
#define ADC_HS_COCO0 1u
#define ADC_CFG_MODE(n) (((n) & 3u) << 2)
#endif
