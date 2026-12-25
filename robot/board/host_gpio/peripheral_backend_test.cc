#include "robot/board/host_gpio/peripheral_backend.h"

#include <map>

#include "gtest/gtest.h"
namespace robot::board {
namespace {
class System final : public PeripheralSystem {
 public:
  std::vector<std::string> chips{"/sys/pwmchip7"};
  const std::string base = "/sys/pwmchip7/pwm0/";
  std::map<std::string, std::string> values{
      {base + "enable", "0"}, {base + "period", "0"}, {base + "duty_cycle", "0"}};
  bool exported = false;
  std::string fail;
  std::vector<std::string> writes;
  std::vector<std::string> PwmChips() override {
    return chips;
  }
  absl::StatusOr<PeripheralControllerIdentity> Controller(const std::string&, bool) override {
    return PeripheralControllerIdentity{"pwm@98000", {}};
  }
  absl::StatusOr<std::string> Read(const std::string& path) override {
    if (path.size() >= 5 && path.compare(path.size() - 5, 5, "/npwm") == 0) return "4\n";
    return values.at(path) + "\n";
  }
  bool Exists(const std::string&) override {
    return exported;
  }
  absl::Status Write(const std::string& path, const std::string& value) override {
    writes.push_back(path + "=" + value);
    if (!fail.empty() && path.find(fail) != std::string::npos)
      return absl::UnavailableError("injected write failure");
    if (path.find("/unexport") != std::string::npos)
      exported = false;
    else if (path.find("/export") != std::string::npos)
      exported = true;
    if (path.compare(0, base.size(), base) == 0) {
      if (path != base + "period" && values[base + "period"] == "0")
        return absl::InvalidArgumentError("Zero period");
      if (path == base + "period" &&
          (values[base + "enable"] != "0" ||
           std::stoull(values[base + "duty_cycle"]) > std::stoull(value)))
        return absl::InvalidArgumentError("Unsafe period change");
    }
    values[path] = value;
    return absl::OkStatus();
  }
};
PeripheralResource Config() {
  PeripheralResource r;
  r.config.set_name("fan");
  r.config.set_purpose("fan test");
  r.config.mutable_pwm()->set_frequency_hz(1000);
  r.config.mutable_pwm()->set_initial_duty_cycle(0.25);
  r.pins.push_back(*PinProfiles().front().FindPin(32).value());
  return r;
}
TEST(PwmBackendTest, InitializesDisabledAndReleasesEvenWithRetainedHandle) {
  auto io = std::make_shared<System>();
  auto backend = MakeLinuxPeripheralBackend(io);
  auto output = backend->Pwm(Config());
  ASSERT_TRUE(output.ok()) << output.status();
  EXPECT_EQ(io->values["/sys/pwmchip7/pwm0/enable"], "0");
  EXPECT_EQ(io->values["/sys/pwmchip7/pwm0/period"], "1000000");
  EXPECT_EQ(io->values["/sys/pwmchip7/pwm0/duty_cycle"], "250000");
  EXPECT_TRUE((*output)->Enable().ok());
  EXPECT_EQ(io->values["/sys/pwmchip7/pwm0/enable"], "1");
  EXPECT_FALSE((*output)->SetDutyCycle(1.1).ok());
  ASSERT_TRUE((*output)->Close().ok());
  EXPECT_FALSE(io->exported);
  EXPECT_FALSE((*output)->Enable().ok());
}
TEST(PwmBackendTest, DisablesAndClearsExistingDutyBeforeShorteningPeriod) {
  auto io = std::make_shared<System>();
  io->values[io->base + "enable"] = "1";
  io->values[io->base + "period"] = "2000000";
  io->values[io->base + "duty_cycle"] = "1500000";
  auto output = MakeLinuxPeripheralBackend(io)->Pwm(Config());
  ASSERT_TRUE(output.ok()) << output.status();
  EXPECT_EQ(io->values[io->base + "enable"], "0");
  EXPECT_EQ(io->values[io->base + "period"], "1000000");
  EXPECT_EQ(io->values[io->base + "duty_cycle"], "250000");
}
TEST(PwmBackendTest, DoesNotTakeExistingExportsAndRollsBackPartialConfiguration) {
  auto io = std::make_shared<System>();
  auto backend = MakeLinuxPeripheralBackend(io);
  io->exported = true;
  EXPECT_FALSE(backend->Pwm(Config()).ok());
  EXPECT_TRUE(io->writes.empty());
  io->exported = false;
  io->fail = "/period";
  EXPECT_FALSE(backend->Pwm(Config()).ok());
  EXPECT_FALSE(io->exported);
  io->fail.clear();
  io->chips.push_back("/sys/pwmchip8");
  const auto n = io->writes.size();
  EXPECT_FALSE(backend->Pwm(Config()).ok());
  EXPECT_EQ(io->writes.size(), n);
}
}  // namespace
}  // namespace robot::board
