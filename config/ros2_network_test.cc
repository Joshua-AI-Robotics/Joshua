#include "config/ros2_network.h"

#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <string>

#include "gtest/gtest.h"

namespace config {
namespace {
using Network = Ros2NetworkConfig;

class NetworkTest : public testing::Test {
 protected:
  void SetUp() override {
    // This test binary owns its environment. Isolate it from the host ROS setup.
    for (const auto* key : {"ROS_DOMAIN_ID",
                            "ROS_LOCALHOST_ONLY",
                            "ROS_AUTOMATIC_DISCOVERY_RANGE",
                            "RMW_IMPLEMENTATION",
                            "ROS_DISCOVERY_SERVER",
                            "ROS_SUPER_CLIENT",
                            "ROS_STATIC_PEERS",
                            "FASTRTPS_DEFAULT_PROFILES_FILE",
                            "FASTDDS_DEFAULT_PROFILES_FILE"}) {
      ASSERT_EQ(unsetenv(key), 0);
    }
  }
  Network settings;
};

TEST_F(NetworkTest, InheritLeavesMiddlewareAloneAndRestoresExplicitDomain) {
  ASSERT_EQ(setenv("RMW_IMPLEMENTATION", "other", 1), 0);
  ASSERT_EQ(setenv("ROS_DOMAIN_ID", "12", 1), 0);
  auto inherited = Ros2NetworkEnvironment::Prepare(settings);
  ASSERT_TRUE(inherited.ok());
  EXPECT_TRUE((*inherited)->variables().empty());
  settings.set_domain_id(0);
  {
    auto env = Ros2NetworkEnvironment::Prepare(settings);
    ASSERT_TRUE(env.ok());
    ASSERT_TRUE((*env)->Apply().ok());
    EXPECT_STREQ(getenv("ROS_DOMAIN_ID"), "0");
    EXPECT_STREQ(getenv("RMW_IMPLEMENTATION"), "other");
  }
  EXPECT_STREQ(getenv("ROS_DOMAIN_ID"), "12");
}

TEST_F(NetworkTest, ManagedModesSetDiscoveryRangeAndRestoreEnvironment) {
  for (auto mode : {Network::AUTOMATIC, Network::LOCALHOST}) {
    settings.set_discovery(mode);
    auto env = Ros2NetworkEnvironment::Prepare(settings);
    ASSERT_TRUE(env.ok()) << env.status();
    ASSERT_TRUE((*env)->Apply().ok());
    EXPECT_STREQ(getenv("ROS_LOCALHOST_ONLY"), mode == Network::LOCALHOST ? "1" : "0");
    EXPECT_STREQ(getenv("ROS_AUTOMATIC_DISCOVERY_RANGE"),
                 mode == Network::LOCALHOST ? "LOCALHOST" : "SUBNET");
  }
  EXPECT_EQ(getenv("ROS_LOCALHOST_ONLY"), nullptr);
  EXPECT_EQ(getenv("FASTDDS_DEFAULT_PROFILES_FILE"), nullptr);
}

TEST_F(NetworkTest, StaticProfileUsesInheritedDomainAndLivesUntilOwnerExits) {
  ASSERT_EQ(setenv("ROS_DOMAIN_ID", "2", 1), 0);
  settings.set_discovery(Network::STATIC_PEERS);
  settings.add_peers("192.0.2.8");
  settings.set_participant_scan_count(2);
  std::string path;
  {
    auto owner = Ros2NetworkEnvironment::Prepare(settings);
    ASSERT_TRUE(owner.ok()) << owner.status();
    ASSERT_TRUE((*owner)->Apply().ok());
    path = (*owner)->variables().at("FASTDDS_DEFAULT_PROFILES_FILE");
    EXPECT_STREQ(getenv("FASTRTPS_DEFAULT_PROFILES_FILE"), path.c_str());
    EXPECT_STREQ(getenv("ROS_AUTOMATIC_DISCOVERY_RANGE"), "SYSTEM_DEFAULT");
    std::ifstream file(path);
    const std::string xml{std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>()};
    EXPECT_NE(xml.find("127.0.0.1</address><port>7910<"), std::string::npos);
    EXPECT_NE(xml.find("192.0.2.8</address><port>7912<"), std::string::npos);
    EXPECT_EQ(xml.find("<port>7914<"), std::string::npos);
    {
      auto child = Ros2NetworkEnvironment::Prepare(settings);
      ASSERT_TRUE(child.ok());
      EXPECT_EQ((*child)->variables().at("FASTDDS_DEFAULT_PROFILES_FILE"), path);
    }
    EXPECT_TRUE(std::filesystem::exists(path));
    settings.set_domain_id(3);
    EXPECT_FALSE(Ros2NetworkEnvironment::Prepare(settings).ok());
  }
  EXPECT_FALSE(std::filesystem::exists(std::filesystem::path(path).parent_path()));
}

TEST_F(NetworkTest, ExportKeepsAnIndependentProfileWithoutApplyingIt) {
  settings.set_discovery(Network::AUTOMATIC);
  auto owner = Ros2NetworkEnvironment::Prepare(settings);
  ASSERT_TRUE(owner.ok());
  ASSERT_TRUE((*owner)->Apply().ok());
  const auto original = (*owner)->variables().at("FASTDDS_DEFAULT_PROFILES_FILE");
  std::filesystem::path exported;
  {
    auto env = Ros2NetworkEnvironment::Prepare(settings, std::getenv("TEST_TMPDIR"), false);
    ASSERT_TRUE(env.ok());
    exported = (*env)->variables().at("FASTDDS_DEFAULT_PROFILES_FILE");
    EXPECT_NE(exported, std::filesystem::path(original));
    (*env)->KeepFiles();
  }
  EXPECT_TRUE(std::filesystem::is_regular_file(exported));
  EXPECT_STREQ(getenv("FASTDDS_DEFAULT_PROFILES_FILE"), original.c_str());
}

TEST_F(NetworkTest, RejectsIncompatibleEnvironmentBeforeApplying) {
  settings.set_discovery(Network::STATIC_PEERS);
  settings.add_peers("192.0.2.1");
  settings.set_participant_scan_count(55);
  for (const auto* domain : {"1x", "102", "101"}) {
    ASSERT_EQ(setenv("ROS_DOMAIN_ID", domain, 1), 0);
    EXPECT_FALSE(Ros2NetworkEnvironment::Prepare(settings).ok());
  }
  settings.set_domain_id(1);
  for (const auto* key : {"RMW_IMPLEMENTATION",
                          "ROS_DISCOVERY_SERVER",
                          "ROS_SUPER_CLIENT",
                          "ROS_STATIC_PEERS",
                          "FASTRTPS_DEFAULT_PROFILES_FILE",
                          "FASTDDS_DEFAULT_PROFILES_FILE"}) {
    ASSERT_EQ(setenv(key, "conflict", 1), 0);
    EXPECT_FALSE(Ros2NetworkEnvironment::Prepare(settings).ok()) << key;
    ASSERT_EQ(unsetenv(key), 0);
  }
  EXPECT_STREQ(getenv("ROS_DOMAIN_ID"), "101");
}
}  // namespace
}  // namespace config
