#include "robot/board/cheeky_launcher/cheeky_launcher_board.h"

#include <cstdint>
#include <memory>
#include <vector>

#include "absl/status/status.h"
#include "gtest/gtest.h"
#include "robot/board/proto/board.pb.h"
#include "robot/comm/factory/comm_factory.h"
#include "robot/comm/proto/comm.pb.h"
#include "robot/comm/testing/fake_transports.h"

namespace robot::board {
namespace {

robot::board::Board MakeCheekyBoard(uint32_t vendor_id = kCheekyDreamLinkVendorId,
                                    uint32_t product_id = kCheekyDreamLinkProductId) {
  robot::board::Board board;
  board.set_name("cheeky");
  board.set_board_type(BoardType::CHEEKY_LAUNCHER);
  auto* comm = board.mutable_comm();
  comm->set_comm_type(robot::comm::CommType::USB_HID);
  comm->set_transport_type(robot::comm::TransportType::MESSAGE);
  comm->mutable_usb_hid_config()->set_vendor_id(vendor_id);
  comm->mutable_usb_hid_config()->set_product_id(product_id);

  auto* pan = board.add_channels();
  pan->set_index(0);
  pan->set_drive(DriveInterface::USB_HID_AXIS);
  pan->mutable_cheeky_channel()->set_role(CheekyLauncherRole::CHEEKY_ROLE_PAN);

  auto* tilt = board.add_channels();
  tilt->set_index(1);
  tilt->set_drive(DriveInterface::USB_HID_AXIS);
  tilt->mutable_cheeky_channel()->set_role(CheekyLauncherRole::CHEEKY_ROLE_TILT);

  auto* fire = board.add_channels();
  fire->set_index(2);
  fire->set_drive(DriveInterface::USB_HID_TRIGGER);
  fire->mutable_cheeky_channel()->set_role(CheekyLauncherRole::CHEEKY_ROLE_FIRE);
  return board;
}

class CheekyLauncherBoardTest : public ::testing::Test {
 protected:
  void SetUp() override {
    transport_ = std::make_shared<robot::comm::testing::FakeMessageTransport>();
    robot::comm::CommFactory::SetCommTransportFactoryForTesting(
        [this](const robot::comm::Comm&) -> absl::StatusOr<robot::comm::CommTransport> {
          return robot::comm::CommTransport{
              std::static_pointer_cast<robot::comm::MessageTransport>(transport_)};
        });
  }

  void TearDown() override {
    robot::comm::CommFactory::SetCommTransportFactoryForTesting(nullptr);
  }

  std::shared_ptr<robot::comm::testing::FakeMessageTransport> transport_;
};

TEST_F(CheekyLauncherBoardTest, DreamLinkInitSendsStopReportAndCombinesChannelBits) {
  CheekyLauncherBoard board;
  ASSERT_TRUE(board.Init(MakeCheekyBoard()).ok());
  ASSERT_EQ(transport_->sent.size(), 1u);
  EXPECT_EQ(transport_->sent.back(), (std::vector<uint8_t>{0x00, 0x00}));

  auto pan = board.OpenChannel(0);
  auto tilt = board.OpenChannel(1);
  auto fire = board.OpenChannel(2);
  ASSERT_TRUE(pan.ok() && tilt.ok() && fire.ok());

  EXPECT_EQ((*pan)->SetTarget(TargetMode::kVelocity, 1.0f).code(),
            absl::StatusCode::kFailedPrecondition);

  ASSERT_TRUE((*pan)->Enable().ok());
  ASSERT_TRUE((*tilt)->Enable().ok());
  ASSERT_TRUE((*fire)->Enable().ok());

  ASSERT_TRUE((*pan)->SetTarget(TargetMode::kVelocity, -1.0f).ok());
  EXPECT_EQ(transport_->sent.back(), (std::vector<uint8_t>{0x00, kCheekyCmdLeft}));

  ASSERT_TRUE((*tilt)->SetTarget(TargetMode::kVelocity, 1.0f).ok());
  EXPECT_EQ(transport_->sent.back(), (std::vector<uint8_t>{0x00, kCheekyCmdLeft | kCheekyCmdUp}));

  ASSERT_TRUE((*fire)->SetTarget(TargetMode::kVelocity, 1.0f).ok());
  EXPECT_EQ(transport_->sent.back(),
            (std::vector<uint8_t>{0x00, kCheekyCmdLeft | kCheekyCmdUp | kCheekyCmdFire}));

  ASSERT_TRUE((*pan)->Disable().ok());
  EXPECT_EQ(transport_->sent.back(), (std::vector<uint8_t>{0x00, kCheekyCmdUp | kCheekyCmdFire}));

  ASSERT_TRUE(board.Teardown().ok());
  EXPECT_EQ(transport_->sent.back(), (std::vector<uint8_t>{0x00, 0x00}));
}

TEST_F(CheekyLauncherBoardTest, ThunderUsesNineByteHidrawReportFormat) {
  CheekyLauncherBoard board;
  ASSERT_TRUE(board.Init(MakeCheekyBoard(kCheekyThunderVendorId, kCheekyThunderProductId)).ok());
  EXPECT_EQ(transport_->sent.back(),
            (std::vector<uint8_t>{0x00, 0x02, kCheekyCmdStop, 0, 0, 0, 0, 0, 0}));

  auto pan = board.OpenChannel(0);
  ASSERT_TRUE(pan.ok());
  ASSERT_TRUE((*pan)->Enable().ok());
  ASSERT_TRUE((*pan)->SetTarget(TargetMode::kVelocity, 1.0f).ok());
  EXPECT_EQ(transport_->sent.back(),
            (std::vector<uint8_t>{0x00, 0x02, kCheekyCmdRight, 0, 0, 0, 0, 0, 0}));

  ASSERT_TRUE(board.EmergencyStop().ok());
  EXPECT_EQ(transport_->sent.back(),
            (std::vector<uint8_t>{0x00, 0x02, kCheekyCmdStop, 0, 0, 0, 0, 0, 0}));
}

TEST_F(CheekyLauncherBoardTest, RejectsUnsupportedModesAndInvalidConfigs) {
  CheekyLauncherBoard board;
  ASSERT_TRUE(board.Init(MakeCheekyBoard()).ok());
  auto pan = board.OpenChannel(0);
  auto fire = board.OpenChannel(2);
  ASSERT_TRUE(pan.ok() && fire.ok());
  ASSERT_TRUE((*pan)->Enable().ok());
  ASSERT_TRUE((*fire)->Enable().ok());

  EXPECT_EQ((*pan)->SetTarget(TargetMode::kPosition, 10.0f).code(),
            absl::StatusCode::kUnimplemented);
  EXPECT_EQ((*pan)->SetTarget(TargetMode::kTorque, 1.0f).code(), absl::StatusCode::kUnimplemented);
  EXPECT_EQ((*pan)->ReadFeedback().status().code(), absl::StatusCode::kUnimplemented);
  EXPECT_EQ((*fire)->SetTarget(TargetMode::kVelocity, -1.0f).code(),
            absl::StatusCode::kInvalidArgument);

  CheekyLauncherBoard bad_board;
  auto duplicate = MakeCheekyBoard();
  duplicate.mutable_channels(1)->mutable_cheeky_channel()->set_role(
      CheekyLauncherRole::CHEEKY_ROLE_PAN);
  EXPECT_EQ(bad_board.Init(duplicate).code(), absl::StatusCode::kInvalidArgument);
}

}  // namespace
}  // namespace robot::board
