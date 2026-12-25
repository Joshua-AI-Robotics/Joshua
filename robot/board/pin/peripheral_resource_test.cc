#include "gtest/gtest.h"
#include "robot/board/peripheral/board_resources.h"
namespace robot::board {
namespace {
Board Config() {
  Board b;
  b.set_name("host");
  b.set_board_type(HOST_GPIO);
  auto* h = b.mutable_host_gpio_config();
  h->set_profile_id("raspberrypi/pi5");
  h->set_profile_version(1);
  return b;
}
BoardPeripheral* Pwm(Board* b, uint32_t physical, const char* name) {
  auto* p = b->add_peripherals();
  p->set_name(name);
  p->set_purpose("test PWM");
  p->mutable_pwm()->mutable_pin()->set_header_pin(physical);
  p->mutable_pwm()->set_frequency_hz(1000);
  p->mutable_pwm()->set_initial_duty_cycle(0);
  return p;
}
TEST(PeripheralResourceTest, RejectsSharedPwmChannelsAndGpioMuxConflicts) {
  auto b = Config();
  Pwm(&b, 8, "one");
  EXPECT_TRUE(ResolveBoardResources(b).ok());
  Pwm(&b, 12, "two");
  EXPECT_FALSE(ResolveBoardResources(b).ok());  // Both PWM0 channel 2.
  b = Config();
  Pwm(&b, 12, "one");
  auto* gpio = b.mutable_host_gpio_config()->add_pins();
  gpio->set_name("gpio");
  gpio->set_purpose("same physical pin");
  gpio->mutable_pin()->set_signal("J8.GPIO18");
  gpio->set_direction(DIGITAL_INPUT);
  EXPECT_FALSE(ResolveBoardResources(b).ok());
}
TEST(PeripheralResourceTest, RejectsSwappedOrinI2cControllers) {
  auto b = Config();
  b.mutable_host_gpio_config()->set_profile_id("nvidia/orin-nano-p3768");
  auto* p = b.add_peripherals();
  p->set_name("thermometer");
  p->set_purpose("temperature");
  auto* bus = p->mutable_i2c();
  bus->mutable_sda()->set_header_pin(3);
  bus->mutable_scl()->set_header_pin(5);
  auto* settings = bus->mutable_settings();
  settings->set_address(0x48);
  settings->set_timeout_ms(20);
  settings->set_device("/dev/i2c-7");
  settings->set_controller("i2c@c250000");
  EXPECT_TRUE(ResolveBoardResources(b).ok());
  settings->set_controller("i2c@c240000");
  EXPECT_FALSE(ResolveBoardResources(b).ok());
  bus->mutable_sda()->set_header_pin(27);
  bus->mutable_scl()->set_header_pin(28);
  EXPECT_TRUE(ResolveBoardResources(b).ok());
}
TEST(PeripheralResourceTest, RejectsWrongRoutesBeforeAcquisition) {
  auto b = Config();
  auto* p = b.add_peripherals();
  p->set_name("spi");
  p->set_purpose("SPI target");
  auto* s = p->mutable_spi();
  s->mutable_clock()->set_header_pin(23);
  s->mutable_mosi()->set_header_pin(19);
  s->mutable_miso()->set_header_pin(21);
  s->mutable_chip_select()->set_header_pin(24);
  s->mutable_settings()->set_device("/dev/spidev0.0");
  s->mutable_settings()->set_controller("spi@50000");
  s->mutable_settings()->set_speed_hz(1000000);
  s->mutable_settings()->set_chip_select_index(0);
  ASSERT_TRUE(ResolveBoardResources(b).ok());
  s->mutable_settings()->set_controller("spi@54000");
  EXPECT_FALSE(ResolveBoardResources(b).ok());
  s->mutable_settings()->set_controller("spi@50000");
  s->mutable_chip_select()->set_header_pin(11);
  EXPECT_FALSE(ResolveBoardResources(b).ok());
  s->mutable_chip_select()->set_header_pin(24);
  s->mutable_settings()->set_chip_select_index(1);
  EXPECT_FALSE(ResolveBoardResources(b).ok());
}
}  // namespace
}  // namespace robot::board

namespace robot::board {
namespace {
TEST(PeripheralResourceTest, McuValidationUsesNativeRoutesAndSharedTimerPolicy) {
  Board b;
  b.set_name("mcu");
  b.set_board_type(TEENSY41);
  b.mutable_pin_profile()->set_id("pjrc/teensy41");
  b.mutable_pin_profile()->set_version(1);
  auto* p = Pwm(&b, 8, "one");
  p->set_function_id(192);
  p->mutable_pwm()->mutable_pin()->set_firmware_pin(6);
  ASSERT_TRUE(ResolveBoardResources(b).ok());
  auto* second = b.add_peripherals();
  *second = *p;
  second->set_name("two");
  second->set_function_id(193);
  second->mutable_pwm()->mutable_pin()->set_firmware_pin(7);
  second->mutable_pwm()->set_frequency_hz(2000);
  EXPECT_FALSE(ResolveBoardResources(b).ok());
  second->mutable_pwm()->set_frequency_hz(1000);
  EXPECT_TRUE(ResolveBoardResources(b).ok());
  second->mutable_pwm()->mutable_pin()->set_firmware_pin(17);
  EXPECT_FALSE(ResolveBoardResources(b).ok());
  b.clear_peripherals();
  auto* d = b.add_peripherals();
  d->set_name("switch");
  d->set_purpose("input");
  d->set_function_id(192);
  d->mutable_digital()->mutable_pin()->set_firmware_pin(18);
  d->mutable_digital()->set_direction(DIGITAL_INPUT);
  EXPECT_FALSE(ResolveBoardResources(b).ok());  // MCU cannot preserve an unknown previous pull.
  d->mutable_digital()->set_bias(DIGITAL_BIAS_PULL_UP);
  EXPECT_TRUE(ResolveBoardResources(b).ok());
}
}  // namespace
}  // namespace robot::board
