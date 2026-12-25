#include "robot/board/joshua_wire/peripheral_backend.h"

#include "gtest/gtest.h"
#include "robot/board/peripheral/peripheral_group.h"

namespace robot::board {
namespace {
TEST(WirePeripheralBackendTest, CloseRetriesRejectedDisableBeforeRelease) {
  bool enabled = false;
  bool configured = false;
  unsigned disable_attempts = 0;
  unsigned releases = 0;
  auto exchange = [&](uint8_t,
                      uint8_t op,
                      const std::vector<uint8_t>& data) -> absl::StatusOr<std::vector<uint8_t>> {
    if (op == JW_PERIPHERAL_CONFIGURE) {
      configured = true;
      return data;
    }
    if (op == JW_PERIPHERAL_ENABLE) enabled = true;
    if (op == JW_PERIPHERAL_DISABLE) {
      if (++disable_attempts == 1)
        return absl::ResourceExhaustedError("Coordinator admission rejected");
      enabled = false;
    }
    if (op == JW_PERIPHERAL_RELEASE) {
      EXPECT_FALSE(enabled);
      ++releases;
      configured = false;
    }
    return std::vector<uint8_t>{};
  };
  PeripheralResource resource;
  resource.config.set_name("pwm");
  resource.config.set_function_id(192);
  resource.config.mutable_pwm()->set_frequency_hz(1000);
  resource.config.mutable_pwm()->set_initial_duty_cycle(0.25);
  PinInfo pin{};
  pin.firmware_pin = 4;
  resource.pins.push_back(pin);
  auto group = PeripheralGroup::Open({resource}, MakeJoshuaWirePeripheralBackend(exchange));
  ASSERT_TRUE(group.ok()) << group.status();
  auto pwm = (*group)->Get<PwmOutput>("pwm");
  ASSERT_TRUE(pwm.ok());
  ASSERT_TRUE((*pwm)->Enable().ok());
  EXPECT_EQ((*pwm)->Close().code(), absl::StatusCode::kResourceExhausted);
  EXPECT_EQ(disable_attempts, 1u);
  EXPECT_TRUE(enabled);
  EXPECT_TRUE(configured);
  EXPECT_EQ(releases, 0u);
  EXPECT_FALSE((*pwm)->Enable().ok());
  ASSERT_TRUE((*pwm)->Close().ok());
  EXPECT_EQ(disable_attempts, 2u);
  EXPECT_EQ(releases, 1u);
  EXPECT_FALSE(enabled);
  EXPECT_FALSE(configured);
  EXPECT_TRUE((*pwm)->Close().ok());
  EXPECT_EQ(releases, 1u);
}
}  // namespace
}  // namespace robot::board
