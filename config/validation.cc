#include "config/validation.h"

#include <arpa/inet.h>

#include <cmath>
#include <cstdint>
#include <map>
#include <set>
#include <string>
#include <utility>
#include <vector>

#include "absl/strings/str_cat.h"
#include "re2/re2.h"
#include "robot/board/factory/board_resolver.h"
#include "robot/board/feetech_bus/feetech_protocol.h"
#include "robot/board/joshua_wire/coordinator_policy.h"
#include "robot/board/peripheral/board_resources.h"
#include "robot/board/pin/pin_resource.h"
#include "robot/comm/factory/comm_config_validation.h"
#include "robot/comm/serial/serial_config_validation.h"
#include "robot/comm/serial/serial_device_identity.h"
#include "robot/perception/audio/audio_config.h"
#include "ros2/utils/packet_parser.h"
#include "utils/robot_time.h"
#include "utils/status_macros.h"

namespace config {
namespace {

struct BoardChannelReference {
  std::string board_name;
  uint32_t channel;
};

struct DeviceResources {
  std::vector<BoardChannelReference> board_channels;
  std::vector<robot::comm::Comm> comms;
  std::vector<std::string> scalar_boards;
};

struct DeviceDependencies {
  std::string owner;
  ros2::node::Node node;
  DeviceResources resources;
};

struct Connection {
  std::string owner;
  uint32_t node_id;
  robot::comm::Comm comm;
};

absl::Status ValidateSensorConfig(const robot::perception::SinglePerception& sensor) {
  using robot::perception::SensorType;
  using robot::perception::SinglePerception;
  const std::string owner = absl::StrCat("Sensor '", sensor.sensor_name(), "'");
  if (!sensor.node().publishers().empty()) {
    const auto node = sensor.node().node_type();
    const auto kind = sensor.sensor_type();
    const bool supported =
        (node == ros2::node::CAMERA_PUBLISHER && kind == SensorType::IMAGE) ||
        (node == ros2::node::LIDAR_PUBLISHER && kind == SensorType::RANGE_SCAN) ||
        (node == ros2::node::POSITION_PUBLISHER && kind == SensorType::POSITION) ||
        (node == ros2::node::AUDIO_PUBLISHER && kind == SensorType::AUDIO) ||
        (node == ros2::node::BOARD_PUBSUB &&
         (kind == SensorType::POSITION || kind == SensorType::SCALAR));
    if (!supported)
      return absl::InvalidArgumentError(
          absl::StrCat(owner, ": node.node_type does not support configured sensor_type outputs"));
  }
  if (sensor.observation_policy().has_stale_after_ms() &&
      (!sensor.observation_policy().stale_after_ms() ||
       sensor.observation_policy().stale_after_ms() > INT32_MAX))
    return absl::InvalidArgumentError("Observation stale_after_ms must be 1..INT_MAX");
  for (const auto& p : sensor.node().publishers()) {
    if (p.observation_packet() && (p.ros2_data_type() != ros2::data_type::UINT8_MULTI_ARRAY ||
                                   sensor.sensor_type() == SensorType::AUDIO))
      return absl::InvalidArgumentError(
          "Observation packets require UINT8_MULTI_ARRAY and a supported source");
    if (!p.observation_packet() &&
        (((sensor.has_opencv_config() || sensor.has_libcamera_config()) &&
          p.ros2_data_type() != ros2::data_type::IMAGE) ||
         (sensor.has_lds01_config() && p.ros2_data_type() != ros2::data_type::POINTCLOUD2)))
      return absl::InvalidArgumentError("Observation output type does not match the source");
    if ((sensor.node().node_type() == ros2::node::CAMERA_PUBLISHER ||
         sensor.node().node_type() == ros2::node::LIDAR_PUBLISHER ||
         sensor.node().node_type() == ros2::node::POSITION_PUBLISHER ||
         sensor.node().node_type() == ros2::node::BOARD_PUBSUB) &&
        (!p.publish_rate_hz() || p.publish_rate_hz() > 1000))
      return absl::InvalidArgumentError("Observation publisher rate must be 1..1000 Hz");
  }
  if (sensor.sensor_name().empty()) {
    return absl::InvalidArgumentError("Sensor has no sensor_name.");
  }
  if (sensor.sensor_type() == SensorType::SENSOR_INVALID) {
    return absl::InvalidArgumentError(absl::StrCat(owner, " has no sensor_type."));
  }
  switch (sensor.sensor_config_case()) {
    case SinglePerception::kJoshuaWireScalarConfig: {
      const auto& c = sensor.joshua_wire_scalar_config();
      if (sensor.sensor_type() != SensorType::SCALAR ||
          sensor.node().node_type() != ros2::node::BOARD_PUBSUB || c.function_id() >= 255 ||
          !c.period_us() || sensor.node().publishers().empty() ||
          !sensor.node().subscriptions().empty())
        return absl::InvalidArgumentError(
            "Scalar streaming requires BOARD_PUBSUB, function/period and publishers");
      for (const auto& p : sensor.node().publishers())
        if (p.ros2_data_type() != ros2::data_type::UINT8_MULTI_ARRAY || p.topic().empty() ||
            !p.publish_rate_hz() || p.publish_rate_hz() > 1000)
          return absl::InvalidArgumentError(
              "Scalar publishes PerceptionPacket as UINT8_MULTI_ARRAY at 1..1000 Hz");
      return absl::OkStatus();
    }
    case SinglePerception::kSts3215EncoderConfig: {
      if (sensor.sensor_type() != SensorType::POSITION) {
        return absl::InvalidArgumentError(
            absl::StrCat(owner, ": sts3215_encoder_config requires POSITION sensor_type."));
      }
      return absl::OkStatus();
    }
    case SinglePerception::kAlsaAudioConfig:
      if (sensor.sensor_type() != SensorType::AUDIO ||
          sensor.node().node_type() != ros2::node::AUDIO_PUBLISHER) {
        return absl::InvalidArgumentError("ALSA requires AUDIO and AUDIO_PUBLISHER");
      }
      if (sensor.node().publishers().empty() || !sensor.node().subscriptions().empty())
        return absl::InvalidArgumentError("Audio requires publishers and no subscriptions");
      for (const auto& pub : sensor.node().publishers()) {
        if (pub.topic().empty() || pub.ros2_data_type() != ros2::data_type::UINT8_MULTI_ARRAY ||
            pub.publish_rate_hz() != 0)
          return absl::InvalidArgumentError(
              "Audio publishes protobuf packets as UINT8_MULTI_ARRAY; rate is determined by sample "
              "rate / chunk frames (publish_rate_hz must be 0)");
      }
      return robot::perception::ValidateAudioConfig(sensor.alsa_audio_config());
    case SinglePerception::kOpencvConfig:
      if (sensor.sensor_type() != SensorType::IMAGE) {
        return absl::InvalidArgumentError(
            absl::StrCat(owner, ": opencv_config requires IMAGE sensor_type."));
      }
      if (sensor.opencv_config().fourcc().size() != 4)
        return absl::InvalidArgumentError(
            absl::StrCat(owner, ": opencv_config.fourcc must contain exactly four characters"));
      return absl::OkStatus();
    case SinglePerception::kLibcameraConfig: {
      if (sensor.sensor_type() != SensorType::IMAGE) {
        return absl::InvalidArgumentError(
            absl::StrCat(owner, ": libcamera_config requires IMAGE sensor_type."));
      }
      const auto& c = sensor.libcamera_config();
      if (!c.width() || !c.height()) {
        return absl::InvalidArgumentError(
            absl::StrCat(owner, ": libcamera_config width and height must be positive."));
      }
      if (!c.fps() || c.fps() > 1000) {
        return absl::InvalidArgumentError(
            absl::StrCat(owner, ": libcamera_config.fps must be 1..1000."));
      }
      if (c.buffer_count() != 0 && (c.buffer_count() < 2 || c.buffer_count() > 16)) {
        return absl::InvalidArgumentError(
            absl::StrCat(owner, ": libcamera_config.buffer_count must be 0 or 2..16."));
      }
      return absl::OkStatus();
    }
    case SinglePerception::kLds01Config:
      if (sensor.sensor_type() != SensorType::RANGE_SCAN) {
        return absl::InvalidArgumentError(
            absl::StrCat(owner, ": lds01_config requires RANGE_SCAN sensor_type."));
      }
      if (!sensor.lds01_config().has_comm() ||
          sensor.lds01_config().comm().transport_type() != robot::comm::BYTE_STREAM) {
        return absl::InvalidArgumentError(
            absl::StrCat(owner, ": lds01_config requires BYTE_STREAM comm."));
      }
      return absl::OkStatus();
    case SinglePerception::SENSOR_CONFIG_NOT_SET:
    default:
      return absl::InvalidArgumentError(absl::StrCat(owner, " has no sensor_config."));
  }
}

absl::Status ValidateSensorConfigs(
    const robot::perception::Perception& perceptions,
    const google::protobuf::RepeatedPtrField<robot::board::Board>& boards) {
  std::set<std::string> audio_devices;
  for (const auto& sensor : perceptions.single_perceptions()) {
    if ((sensor.sensor_type() == robot::perception::AUDIO ||
         sensor.node().node_type() == ros2::node::AUDIO_PUBLISHER) &&
        !sensor.has_alsa_audio_config())
      return absl::InvalidArgumentError("Audio sensor/node requires alsa_audio_config");
    if (sensor.has_alsa_audio_config() &&
        !audio_devices.insert(sensor.alsa_audio_config().device()).second)
      return absl::InvalidArgumentError("Audio device must have a single capture owner");
    if (sensor.node().node_type() == ros2::node::BOARD_PUBSUB &&
        !sensor.has_joshua_wire_scalar_config() && !sensor.has_sts3215_encoder_config())
      return absl::InvalidArgumentError(
          "BOARD_PUBSUB requires board-backed position/scalar sensors");
    ABSL_RETURN_IF_ERROR(ValidateSensorConfig(sensor));
    if (sensor.has_sts3215_encoder_config()) {
      const auto& c = sensor.sts3215_encoder_config();
      ABSL_ASSIGN_OR_RETURN(auto resolved,
                            robot::board::ResolveChannelConfig(
                                boards, sensor.sensor_name(), c.board_name(), c.channel()));
      if (resolved.channel->drive() != robot::board::SERVO_BUS_UART)
        return absl::InvalidArgumentError("STS3215 position units require a servo-bus channel");
    }
  }
  return absl::OkStatus();
}

// Extract resources independently of validation. Sensor-specific field access is
// confined here; resource resolution and ownership checks stay generic.
absl::StatusOr<DeviceResources> CollectSensorDependencies(
    const robot::perception::SinglePerception& sensor) {
  using robot::perception::SinglePerception;
  switch (sensor.sensor_config_case()) {
    case SinglePerception::kJoshuaWireScalarConfig:
      return DeviceResources{{}, {}, {sensor.joshua_wire_scalar_config().board_name()}};
    case SinglePerception::kSts3215EncoderConfig: {
      const auto& config = sensor.sts3215_encoder_config();
      return DeviceResources{{{config.board_name(), config.channel()}}, {}};
    }
    case SinglePerception::kLds01Config:
      return DeviceResources{{}, {sensor.lds01_config().comm()}};
    case SinglePerception::kOpencvConfig:
    case SinglePerception::kLibcameraConfig:
    case SinglePerception::kAlsaAudioConfig:
      return DeviceResources{};
    default:
      return absl::InvalidArgumentError("Cannot collect dependencies without a sensor config.");
  }
}

absl::StatusOr<std::vector<DeviceDependencies>> CollectDeviceDependencies(
    const config::Robot& robot) {
  std::vector<DeviceDependencies> devices;
  for (const auto& action : robot.actions().single_actions()) {
    if (!action.has_actuator()) continue;
    const auto& actuator = action.actuator();
    devices.push_back({absl::StrCat("Actuator '", actuator.actuator_name(), "'"),
                       action.node(),
                       {{{actuator.board_name(), actuator.channel()}}, {}}});
  }
  for (const auto& sensor : robot.perceptions().single_perceptions()) {
    ABSL_ASSIGN_OR_RETURN(auto resources, CollectSensorDependencies(sensor));
    devices.push_back(
        {absl::StrCat("Sensor '", sensor.sensor_name(), "'"), sensor.node(), std::move(resources)});
  }
  return devices;
}

absl::Status ValidateNodeAssignments(const std::vector<DeviceDependencies>& devices) {
  std::map<uint32_t, ros2::node::NodeType> node_types;
  for (const auto& device : devices) {
    const auto type = device.node.node_type();
    if (type == ros2::node::NODE_INVALID || !ros2::node::NodeType_IsValid(type)) {
      return absl::InvalidArgumentError(absl::StrCat(device.owner, " has an invalid node_type."));
    }
    const auto [it, inserted] = node_types.emplace(device.node.id(), type);
    if (!inserted && it->second != type) {
      return absl::InvalidArgumentError(
          absl::StrCat("Node ", device.node.id(), " has conflicting node types."));
    }
  }
  return absl::OkStatus();
}

// Validate wire contracts without constructing any driver or opening devices.
absl::Status ValidateNumericEndpoints(const config::Robot& robot) {
  std::map<std::string, ros2::data_type::Ros2DataType> topic_types;
  auto check_topic = [&](std::string topic, ros2::data_type::Ros2DataType type) {
    if (topic.empty()) return absl::InvalidArgumentError("Numeric endpoint needs a topic");
    if (topic.front() != '/') topic = "/" + topic;
    const auto [it, inserted] = topic_types.emplace(topic, type);
    if (!inserted && it->second != type)
      return absl::InvalidArgumentError("Conflicting message types on topic " + topic);
    return absl::OkStatus();
  };
  for (const auto& sensor : robot.perceptions().single_perceptions()) {
    if ((sensor.node().node_type() != ros2::node::POSITION_PUBLISHER &&
         sensor.node().node_type() != ros2::node::BOARD_PUBSUB) ||
        sensor.sensor_type() != robot::perception::POSITION)
      continue;
    for (const auto& pub : sensor.node().publishers()) {
      if (!pub.observation_packet())
        ABSL_RETURN_IF_ERROR(ros2_utils::ValidatePositionMessageType(pub.ros2_data_type(), sensor));
      if (pub.publish_rate_hz() == 0)
        return absl::InvalidArgumentError("Position publisher requires a positive rate");
      ABSL_RETURN_IF_ERROR(check_topic(pub.topic(), pub.ros2_data_type()));
    }
  }
  std::set<std::pair<uint32_t, std::string>> control_names;
  std::set<std::pair<std::string, uint32_t>> controlled_channels;
  for (const auto& action : robot.actions().single_actions()) {
    if (action.node().node_type() != ros2::node::ACTUATOR_SUBSCRIBER &&
        action.node().node_type() != ros2::node::BOARD_PUBSUB)
      continue;
    const auto& actuator = action.actuator();
    const std::string key = actuator.actuator_name().empty()
                                ? "actuator_" + std::to_string(actuator.id())
                                : actuator.actuator_name();
    if (!control_names.emplace(action.node().id(), key).second ||
        !controlled_channels.emplace(actuator.board_name(), actuator.channel()).second)
      return absl::InvalidArgumentError(
          "Actuator channels and control service names require one owner");
    const auto& policy = actuator.control_policy();
    if ((policy.has_command_timeout_ms() &&
         (!policy.command_timeout_ms() || policy.command_timeout_ms() > INT32_MAX)) ||
        (policy.has_max_input_age_ms() &&
         (!policy.max_input_age_ms() || policy.max_input_age_ms() > INT32_MAX)))
      return absl::InvalidArgumentError("Control timeouts must be 1..INT_MAX milliseconds");
    std::set<std::string> sources;
    std::map<std::string, std::string> topic_sources;
    for (const auto& sub : action.node().subscriptions()) {
      const std::string source = sub.source_id().empty() ? "default" : sub.source_id();
      if (source.size() > 64 ||
          source.find_first_not_of("abcdefghijklmnopqrstuvwxyz0123456789_") != std::string::npos ||
          source[0] < 'a' || source[0] > 'z')
        return absl::InvalidArgumentError(
            "Command source must be a lowercase ROS identifier (1..64)");
      sources.insert(source);
      auto topic = sub.topic();
      if (!topic.empty() && topic.front() != '/') topic = "/" + topic;
      auto [owner, inserted] = topic_sources.emplace(topic, source);
      if (!inserted && owner->second != source)
        return absl::InvalidArgumentError("A command topic cannot represent multiple sources");
      if (policy.has_max_input_age_ms() && sub.ros2_data_type() != ros2::data_type::JOINT_STATE &&
          sub.ros2_data_type() != ros2::data_type::BOOL)
        return absl::InvalidArgumentError("Input age requires stamped JointState motion commands");
      ABSL_RETURN_IF_ERROR(ros2_utils::ValidateActionMessageType(sub, actuator));
      ABSL_RETURN_IF_ERROR(check_topic(sub.topic(), sub.ros2_data_type()));
      std::string field = "position";
      if (sub.ros2_data_type() != ros2::data_type::JOINT_STATE) {
        ABSL_ASSIGN_OR_RETURN(field, ros2_utils::ParseActionTypeFromTopic(sub.topic()));
      }
      if (field == "position" &&
          (!std::isfinite(actuator.operational_lower_limit()) ||
           !std::isfinite(actuator.operational_upper_limit()) ||
           actuator.operational_lower_limit() > actuator.operational_upper_limit() ||
           !std::isfinite(actuator.operational_upper_limit() - actuator.operational_lower_limit())))
        return absl::InvalidArgumentError("Invalid actuator operational limits");
    }
    const std::string selected =
        policy.initial_source().empty() ? "default" : policy.initial_source();
    if (!sources.empty() && !sources.count(selected))
      return absl::InvalidArgumentError("Initial command source has no configured subscription");
  }
  return absl::OkStatus();
}

// Every declared board reference is resolved, regardless of sensor measurement
// or driver type. Direct connections need no board reference.
absl::StatusOr<std::vector<Connection>> ResolveConnections(
    const google::protobuf::RepeatedPtrField<robot::board::Board>& boards,
    const std::vector<DeviceDependencies>& devices) {
  std::vector<Connection> connections;
  for (const auto& device : devices) {
    for (const auto& name : device.resources.scalar_boards) {
      ABSL_ASSIGN_OR_RETURN(auto board,
                            robot::board::ResolveBoardConfig(boards, device.owner, name));
      if (board->comm().transport_type() != robot::comm::FRAME_STREAM ||
          !board->joshua_wire_host_policy().telemetry_bytes_per_second())
        return absl::InvalidArgumentError(
            "Scalar board requires FRAME_STREAM and telemetry reservation");
      connections.push_back({device.owner, device.node.id(), board->comm()});
    }
    for (const auto& reference : device.resources.board_channels) {
      ABSL_ASSIGN_OR_RETURN(auto resolved,
                            robot::board::ResolveChannelConfig(
                                boards, device.owner, reference.board_name, reference.channel));
      connections.push_back({device.owner, device.node.id(), resolved.board->comm()});
    }
    for (const auto& comm : device.resources.comms) {
      connections.push_back({device.owner, device.node.id(), comm});
    }
  }
  return connections;
}

absl::Status ValidateSerialConnections(const std::vector<Connection>& connections) {
  std::map<std::string, std::pair<uint64_t, uint32_t>> physical_policies;
  std::map<std::string, robot::comm::SerialIoOptions> io_policies;
  std::map<std::string, std::pair<bool, robot::comm::SerialFrameOptions>> frame_policies;
  std::map<std::string, uint32_t> joshua_timeouts;
  for (const auto& connection : connections) {
    if (connection.comm.comm_type() != robot::comm::SERIAL) continue;
    ABSL_RETURN_IF_ERROR(robot::comm::ValidateSerialCommConfig(connection.comm));
    const auto& serial = connection.comm.serial_config();
    auto status = robot::comm::ValidateSerialConfig(serial);
    if (!status.ok()) {
      return absl::InvalidArgumentError(absl::StrCat(connection.owner, ": ", status.message()));
    }
    // Match CommFactory: all users share physical settings, but only JW users
    // select an exchange deadline. Adapter selection is local to each consumer.
    ABSL_ASSIGN_OR_RETURN(const auto device,
                          robot::comm::ResolveSerialDeviceIdentity(serial.port()));
    const auto physical_policy = std::make_pair(serial.baudrate(), serial.post_open_settle_ms());
    const auto [it, inserted] = physical_policies.emplace(device.key, physical_policy);
    if (!inserted && it->second != physical_policy)
      return absl::InvalidArgumentError("Serial port has conflicting baudrate/timing policy");
    const auto [io_it, io_inserted] =
        io_policies.emplace(device.key, robot::comm::SerialOptions(serial));
    if (!io_inserted && io_it->second != robot::comm::SerialOptions(serial))
      return absl::InvalidArgumentError("Serial port has conflicting I/O policy");
    const auto frames =
        std::make_pair(connection.comm.transport_type() == robot::comm::FRAME_STREAM,
                       robot::comm::SerialFramePolicyOptions(serial));
    const auto [frame_it, frame_inserted] = frame_policies.emplace(device.key, frames);
    if (!frame_inserted && frame_it->second != frames)
      return absl::InvalidArgumentError("Serial port has conflicting receive mode/frame policy");
    if (serial.message_adapter() == robot::comm::JOSHUA_WIRE && !frames.first) {
      const uint32_t timeout = serial.has_exchange_timeout_ms()
                                   ? serial.exchange_timeout_ms()
                                   : robot::comm::kDefaultSerialExchangeTimeoutMs;
      const auto [timeout_it, timeout_inserted] = joshua_timeouts.emplace(device.key, timeout);
      if (!timeout_inserted && timeout_it->second != timeout)
        return absl::InvalidArgumentError(
            "Serial port has conflicting JoshuaWire exchange timeouts");
    }
  }
  return absl::OkStatus();
}

absl::Status ValidateBusOwnership(const std::vector<Connection>& connections) {
  std::map<std::string, uint32_t> port_to_node_id;
  for (const auto& connection : connections) {
    // Both serial buses and EtherCAT NICs must have one node-process owner.
    const bool serial = connection.comm.comm_type() == robot::comm::SERIAL;
    const bool ethercat = connection.comm.comm_type() == robot::comm::ETHERCAT;
    if (!serial && !ethercat) continue;
    const std::string port =
        serial ? "Serial port '" + connection.comm.serial_config().port()
               : "EtherCAT NIC '" + connection.comm.ethercat_config().interface_name();
    std::string identity = port;
    if (serial) {
      ABSL_ASSIGN_OR_RETURN(
          const auto device,
          robot::comm::ResolveSerialDeviceIdentity(connection.comm.serial_config().port()));
      identity = device.key;
    }
    const auto [it, inserted] = port_to_node_id.emplace(identity, connection.node_id);
    if (!inserted && it->second != connection.node_id) {
      return absl::InvalidArgumentError(
          absl::StrCat(port,
                       "' is assigned to multiple node_ids (",
                       it->second,
                       " and ",
                       connection.node_id,
                       "); board consumers must run in the same process."));
    }
  }
  return absl::OkStatus();
}

absl::Status ValidateEthercatBoards(
    const google::protobuf::RepeatedPtrField<robot::board::Board>& boards) {
  std::map<std::string, std::string> policies;
  std::map<std::pair<std::string, uint32_t>, std::string> endpoints;
  for (const auto& board : boards) {
    const auto& comm = board.comm();
    if (comm.comm_type() != robot::comm::ETHERCAT) continue;
    const auto& ec = comm.ethercat_config();
    if (ec.interface_name().empty()) return absl::InvalidArgumentError("EtherCAT board has no NIC");
    const bool paired = comm.transport_type() == robot::comm::MESSAGE_AND_CYCLIC;
    if (paired) {
      ABSL_RETURN_IF_ERROR(robot::comm::ValidatePairedEthercatConfig(ec));
      if (board.protocol() != robot::board::JOSHUA_WIRE || board.has_am243_config())
        return absl::InvalidArgumentError(
            "Paired EtherCAT requires explicit JW and endpoint config in comm");
      if (!endpoints.emplace(std::make_pair(ec.interface_name(), ec.slave_index()), board.name())
               .second)
        return absl::InvalidArgumentError(
            "Multiple boards declare the same EtherCAT slave endpoint");
    } else {
      return absl::InvalidArgumentError(
          "Legacy TI-demo EtherCAT is retired; explicit JW with MESSAGE_AND_CYCLIC is required");
    }
    const std::string policy = std::to_string(comm.transport_type()) + ":" +
                               std::to_string(ec.process_data_mode()) + ":" +
                               ec.timing().SerializeAsString();
    const auto [it, added] = policies.emplace(ec.interface_name(), policy);
    if (!added && it->second != policy)
      return absl::InvalidArgumentError("EtherCAT NIC has conflicting profile or timing policies");
  }
  return absl::OkStatus();
}

absl::Status ValidateNamedActionPolicy(const ai::inference::NamedActionPolicy& policy,
                                       const std::string& path,
                                       bool simulation_only) {
  using Policy = ai::inference::NamedActionPolicy;
  if (policy.requirements().version() != 1)
    return absl::InvalidArgumentError(absl::StrCat(path, ".requirements.version must be 1"));
  if (policy.questions().empty())
    return absl::InvalidArgumentError(absl::StrCat(path, ".questions must contain a question"));

  std::map<std::string, Policy::Evidence::Kind> evidence;
  for (const auto& input : policy.requirements().evidence()) {
    if (input.name().empty() || !evidence.emplace(input.name(), input.kind()).second)
      return absl::InvalidArgumentError(
          absl::StrCat("Missing or duplicate evidence name: ", input.name()));
    if (!Policy::Evidence::Kind_IsValid(input.kind()) ||
        input.kind() == Policy::Evidence::KIND_UNSPECIFIED)
      return absl::InvalidArgumentError(
          absl::StrCat("Unsupported evidence kind for ", input.name()));
  }

  std::map<std::string, const Policy::Joint*> joints;
  for (const auto& joint : policy.requirements().joints()) {
    if (joint.name().empty() || !joints.emplace(joint.name(), &joint).second)
      return absl::InvalidArgumentError(
          absl::StrCat("Missing or duplicate policy joint: ", joint.name()));
    if (joint.mode() != Policy::Joint::ABSOLUTE_POSITION || joint.unit() != Policy::Joint::RADIANS)
      return absl::InvalidArgumentError(
          absl::StrCat("Expected absolute position in radians for ", joint.name()));
    if (!joint.has_minimum() || !joint.has_maximum() || !std::isfinite(joint.minimum()) ||
        !std::isfinite(joint.maximum()) || joint.minimum() >= joint.maximum())
      return absl::InvalidArgumentError(
          absl::StrCat("Invalid policy position limits for ", joint.name()));
  }

  std::set<std::string> questions;
  for (const auto& question : policy.questions()) {
    if (question.id().empty() || !questions.insert(question.id()).second ||
        (!question.has_operator_goal() && question.prompt().empty()))
      return absl::InvalidArgumentError(
          absl::StrCat("Expected unique question ID and instructions for ", question.id()));
    auto joint = joints.find(question.joint_name());
    if (joint == joints.end())
      return absl::InvalidArgumentError(
          absl::StrCat("Unknown joint for policy question ", question.id()));
    if (question.inputs().empty() || question.choices().empty())
      return absl::InvalidArgumentError(
          absl::StrCat("Missing inputs or choices for ", question.id()));
    if (question.has_tracking()) {
      const auto& tracking = question.tracking();
      if (tracking.has_calibration()) {
        const auto& cal = tracking.calibration();
        if (cal.native_unit().empty() || cal.native_unit() == "rad" || !cal.has_zero() ||
            !std::isfinite(cal.zero()) || !std::isfinite(cal.radians_per_unit()) ||
            cal.radians_per_unit() == 0)
          return absl::InvalidArgumentError("Invalid tracking encoder calibration");
      }
      if (tracking.has_horizontal_focal_length_widths() &&
          (!std::isfinite(tracking.horizontal_focal_length_widths()) ||
           tracking.horizontal_focal_length_widths() <= 0))
        return absl::InvalidArgumentError("Tracking focal length must be finite and positive");
      if (!tracking.max_sample_skew_ms())
        return absl::InvalidArgumentError("Tracking requires positive sample skew");
      if (!simulation_only && !tracking.has_max_displacement_rad())
        return absl::InvalidArgumentError(
            "Tracking requires max_displacement_rad outside hardware-free simulation");
      if (!std::isfinite(tracking.max_displacement_rad()) || tracking.max_displacement_rad() < 0)
        return absl::InvalidArgumentError("Tracking displacement must be finite and nonnegative");
    }
    std::set<std::string> inputs;
    for (const auto& input : question.inputs()) {
      if (!evidence.count(input) || !inputs.insert(input).second)
        return absl::InvalidArgumentError(
            absl::StrCat("Unknown or duplicate input for ", question.id(), ": ", input));
    }
    std::set<std::string> choices;
    for (const auto& choice : question.choices()) {
      if (choice.label().empty() || !choices.insert(choice.label()).second)
        return absl::InvalidArgumentError(
            absl::StrCat("Missing or duplicate choice for ", question.id()));
      switch (choice.outcome_case()) {
        case Policy::Choice::kNoCommand:
          if (!Policy::NoCommand::GoalEffect_IsValid(choice.no_command().goal_effect()) ||
              (!question.has_operator_goal() &&
               choice.no_command().goal_effect() != Policy::NoCommand::KEEP_GOAL))
            return absl::InvalidArgumentError("Invalid goal effect for no-motion choice");
          break;
        case Policy::Choice::kPosition:
          if (std::isfinite(choice.position()) && choice.position() >= joint->second->minimum() &&
              choice.position() <= joint->second->maximum())
            break;
          return absl::InvalidArgumentError(
              absl::StrCat("Position outside policy limits for ", choice.label()));
        case Policy::Choice::kPositionDelta:
          if (std::isfinite(choice.position_delta())) break;
          return absl::InvalidArgumentError(
              absl::StrCat("Nonfinite position_delta for ", choice.label()));
        default:
          return absl::InvalidArgumentError(absl::StrCat("Missing outcome for ", choice.label()));
      }
    }
    if (question.has_operator_goal()) {
      if (!question.has_tracking() || inputs != std::set<std::string>{"frame", "goal"} ||
          evidence.at("frame") != Policy::Evidence::RGB8 ||
          evidence.at("goal") != Policy::Evidence::JSON)
        return absl::InvalidArgumentError(
            "An operator goal requires a frame, goal text and joint feedback");
      bool has_hold = false, negative = false, positive = false;
      for (const auto& choice : question.choices()) {
        if (choice.has_no_command()) {
          has_hold |= choice.no_command().goal_effect() == Policy::NoCommand::KEEP_GOAL;
        } else if (choice.has_position_delta() && choice.position_delta() != 0) {
          negative |= choice.position_delta() < 0;
          positive |= choice.position_delta() > 0;
        } else {
          return absl::InvalidArgumentError(
              "An operator goal may only select a bounded step or no motion");
        }
      }
      if (!has_hold || !(negative || positive) || choices.size() > 255)
        return absl::InvalidArgumentError(
            "An operator goal requires a hold and a bounded step, with at most 255 choices");
      if (question.operator_goal().directional_tracking() &&
          (!negative || !positive || question.operator_goal().allow_measured_targets() ||
           (!simulation_only && !question.tracking().has_horizontal_focal_length_widths())))
        return absl::InvalidArgumentError(
            "Directional tracking requires both directions, no named targets and calibrated "
            "hardware camera geometry");
    }
  }
  return absl::OkStatus();
}

absl::Status ValidateStsTrackingEndpoints(
    const Robot& robot,
    const ai::models::SingleModel& model,
    const ai::inference::NamedActionPolicy::Question& question) {
  const auto& joint = question.joint_name();
  const robot::action::SingleAction* action_binding = nullptr;
  for (const auto& action : robot.actions().single_actions()) {
    if (!action.has_actuator() || action.actuator().actuator_name() != joint) continue;
    if (action_binding) return absl::InvalidArgumentError("Ambiguous tracking actuator: " + joint);
    action_binding = &action;
  }
  const bool sts_units = question.tracking().calibration().native_unit() == "sts3215_tick";
  const bool sts_actuator =
      action_binding && action_binding->actuator().motor_type() == robot::action::MOTOR_STS3215;
  if (!sts_units && !sts_actuator) return absl::OkStatus();
  if (!sts_actuator)
    return absl::InvalidArgumentError("Tracking requires a matching STS3215 actuator: " + joint);
  const auto& inputs = model.node().subscriptions();
  if (inputs.size() != 2 || inputs[0].topic().empty() || inputs[1].topic().empty() ||
      inputs[0].ros2_data_type() != ros2::data_type::UINT8_MULTI_ARRAY ||
      inputs[1].ros2_data_type() != ros2::data_type::UINT8_MULTI_ARRAY)
    return absl::InvalidArgumentError("Tracking requires camera and encoder packet inputs");
  if (action_binding->node().node_type() != ros2::node::BOARD_PUBSUB ||
      !action_binding->actuator().sts3215_config().hold_position_on_enable() ||
      action_binding->node().subscriptions_size() != 1)
    return absl::InvalidArgumentError("Tracking requires a board actuator with position hold: " +
                                      joint);
  const auto& command = action_binding->node().subscriptions(0);
  ABSL_ASSIGN_OR_RETURN(auto field, ros2_utils::ParseActionTypeFromTopic(command.topic()));
  if (field != "position" || command.ros2_data_type() != ros2::data_type::FLOAT32)
    return absl::InvalidArgumentError("Tracking requires a FLOAT32 position command: " + joint);

  auto topic = [](const std::string& name) {
    return !name.empty() && name.front() == '/' ? name : "/" + name;
  };
  const auto feedback = topic(inputs[1].topic());
  if (topic(inputs[0].topic()) == feedback)
    return absl::InvalidArgumentError("Tracking requires distinct camera and encoder topics");
  int matches = 0;
  for (const auto& sensor : robot.perceptions().single_perceptions()) {
    for (const auto& output : sensor.node().publishers()) {
      if (topic(output.topic()) != feedback) continue;
      const auto& encoder = sensor.sts3215_encoder_config();
      if (!output.observation_packet() || !sensor.has_sts3215_encoder_config() ||
          sensor.node().node_type() != ros2::node::BOARD_PUBSUB ||
          sensor.node().id() != action_binding->node().id() ||
          encoder.board_name() != action_binding->actuator().board_name() ||
          encoder.channel() != action_binding->actuator().channel())
        return absl::InvalidArgumentError(
            "Tracking encoder must share the actuator board and channel: " + feedback);
      ++matches;
    }
  }
  if (matches != 1)
    return absl::InvalidArgumentError("Tracking requires exactly one encoder publisher: " +
                                      feedback);
  return absl::OkStatus();
}

}  // namespace

absl::Status ValidateConfig(const config::Config& config) {
  ABSL_RETURN_IF_ERROR(ValidateRos2Network(config.general().ros2_network()));
  if (!config::General::Ros2LogMode_IsValid(config.general().ros2_log_mode()))
    return absl::InvalidArgumentError("Unknown general.ros2_log_mode");
  ABSL_RETURN_IF_ERROR(joshua::ValidateRobotClockConfig(config.general().robot_clock()));
  const bool simulation_only =
      config.general().operation_mode() == General::MODE_SIMULATION && !config.has_robot();
  if (config.ai().action_policy().has_named())
    ABSL_RETURN_IF_ERROR(ValidateNamedActionPolicy(
        config.ai().action_policy().named(), "ai.action_policy.named", simulation_only));
  const auto& models = config.ai().models();
  for (int i = 0; i < models.single_models_size(); ++i) {
    const auto& model = models.single_models(i);
    if ((model.model_type() == ai::models::OPENAI_DECISIONS) != model.has_openai_decisions_config())
      return absl::InvalidArgumentError(
          "OPENAI_DECISIONS requires a matching openai_decisions_config");
    if (!model.has_openai_decisions_config()) continue;
    const auto& settings = model.openai_decisions_config();
    if (settings.model() != "gpt-6-luna")
      return absl::InvalidArgumentError("openai_decisions_config.model must be gpt-6-luna");
    if (!settings.has_min_confidence() || !std::isfinite(settings.min_confidence()) ||
        settings.min_confidence() < 0 || settings.min_confidence() > 1)
      return absl::InvalidArgumentError("openai_decisions_config.min_confidence must be in [0,1]");
    if (settings.has_jpeg_quality() &&
        (settings.jpeg_quality() < 1 || settings.jpeg_quality() > 100))
      return absl::InvalidArgumentError("openai_decisions_config.jpeg_quality must be in [1,100]");
    if (settings.has_min_route_confidence() &&
        (!std::isfinite(settings.min_route_confidence()) || settings.min_route_confidence() < 0 ||
         settings.min_route_confidence() > 1))
      return absl::InvalidArgumentError(
          "openai_decisions_config.min_route_confidence must be in [0,1]");
    if (!settings.max_receipt_age_ms() || !settings.deadline_ms() || settings.max_attempts() < 1 ||
        settings.max_attempts() > 3)
      return absl::InvalidArgumentError(
          "OpenAI Decisions requires positive age and deadline, and 1..3 attempts");
    ABSL_RETURN_IF_ERROR(ValidateNamedActionPolicy(
        settings.policy(),
        absl::StrCat("ai.models.single_models[", i, "].openai_decisions_config.policy"),
        simulation_only));
    for (const auto& question : settings.policy().questions()) {
      if (question.has_operator_goal() && config.has_robot() &&
          config.general().operation_mode() == General::MODE_TEST)
        ABSL_RETURN_IF_ERROR(ValidateStsTrackingEndpoints(config.robot(), model, question));
      if (question.choices_size() < 2 || question.choices_size() > 255)
        return absl::InvalidArgumentError("An OpenAI Decisions question requires 2..255 choices");
      static const RE2 non_whitespace(R"([^\p{Z}\x09-\x0D\x1C-\x1F\x{85}])");
      for (const auto& choice : question.choices()) {
        if (!RE2::PartialMatch(choice.label(), non_whitespace))
          return absl::InvalidArgumentError("An OpenAI Decisions choice requires a nonblank label");
      }
    }
  }
  const auto& robot = config.robot();
  ABSL_RETURN_IF_ERROR(ValidateEthercatBoards(robot.boards()));
  const robot::board::HostGpioBoardConfig* gpio_profile = nullptr;
  std::map<std::string, const robot::board::Board*> gpio_claims;
  for (const auto& board : robot.boards()) {
    ABSL_ASSIGN_OR_RETURN(const auto resources, robot::board::ResolveBoardResources(board));
    if (board.board_type() == robot::board::HOST_GPIO) {
      for (const auto& p : resources.peripherals)
        for (const auto& c : p.claims) {
          const auto [it, inserted] = gpio_claims.emplace(c.identity, &board);
          if (!inserted && it->second != &board)
            return absl::InvalidArgumentError("Multiple host boards claim peripheral resource " +
                                              c.identity);
        }
      ABSL_RETURN_IF_ERROR(
          robot::board::ResolveBoardConfig(robot.boards(), "HOST_GPIO", board.name()).status());
      const auto& pins = resources.pins;
      const auto& gpio = board.host_gpio_config();
      if (gpio_profile && (gpio_profile->profile_id() != gpio.profile_id() ||
                           gpio_profile->profile_version() != gpio.profile_version()))
        return absl::InvalidArgumentError(
            "HOST_GPIO boards must share one host profile and version");
      gpio_profile = &gpio;
      for (const auto& pin : pins)
        if (!gpio_claims.emplace(pin.identity(), &board).second)
          return absl::InvalidArgumentError("Multiple boards claim GPIO " + pin.identity());
    } else if (board.has_host_gpio_config()) {
      return absl::InvalidArgumentError("host_gpio_config requires HOST_GPIO");
    }
    if (board.board_type() == robot::board::FEETECH_BUS) {
      for (const auto& channel : board.channels()) {
        if (!robot::board::feetech::IsValidServoId(channel.servo_bus().servo_id()))
          return absl::InvalidArgumentError(
              absl::StrCat("Feetech board '",
                           board.name(),
                           "' channel ",
                           channel.index(),
                           " requires servo_bus.servo_id in [1, 253]"));
      }
    }
    ABSL_RETURN_IF_ERROR(robot::board::ValidateWatchdogPolicy(board));
    if (board.has_joshua_wire_host_policy()) {
      if (board.comm().comm_type() != robot::comm::SERIAL ||
          board.comm().transport_type() != robot::comm::FRAME_STREAM ||
          (board.board_type() != robot::board::TEENSY41 &&
           board.board_type() != robot::board::ESP32 && board.board_type() != robot::board::AM243))
        return absl::InvalidArgumentError(
            "JoshuaWire host policy requires a Joshua FRAME_STREAM board");
      ABSL_RETURN_IF_ERROR(robot::board::ValidateCoordinatorPolicy(
          robot::board::ResolveCoordinatorPolicy(board.joshua_wire_host_policy())));
    }
    if (board.has_am243_config())
      return absl::InvalidArgumentError(
          "Legacy am243_config is retired; endpoint fields belong in comm.ethercat_config");
  }
  for (const auto& action : robot.actions().single_actions()) {
    const auto& actuator = action.actuator();
    const auto& sts = actuator.sts3215_config();
    if (sts.hold_position_on_enable()) {
      ABSL_ASSIGN_OR_RETURN(
          auto channel,
          robot::board::ResolveChannelConfig(
              robot.boards(), actuator.actuator_name(), actuator.board_name(), actuator.channel()));
      if (action.action_type() != robot::action::ACTUATOR ||
          actuator.motor_type() != robot::action::MOTOR_STS3215 ||
          channel.board->board_type() != robot::board::FEETECH_BUS ||
          channel.channel->drive() != robot::board::SERVO_BUS_UART ||
          !channel.channel->has_servo_bus() ||
          (sts.servo_id() && sts.servo_id() != channel.channel->servo_bus().servo_id()))
        return absl::InvalidArgumentError(
            "Position hold requires a matching Feetech STS3215 channel");
      if (!(0 <= actuator.operational_lower_limit() &&
            actuator.operational_lower_limit() < actuator.operational_upper_limit() &&
            actuator.operational_upper_limit() <= 4095) ||
          !sts.move_speed() || sts.move_speed() > 32767)
        return absl::InvalidArgumentError(
            "STS3215 position hold requires single-turn limits and positive speed");
    }
    if (action.node().node_type() == ros2::node::BOARD_PUBSUB &&
        (!action.has_actuator() || action.action_type() != robot::action::ACTUATOR ||
         (action.actuator().motor_type() != robot::action::MOTOR_STS3215 &&
          action.actuator().motor_type() != robot::action::MOTOR_STEPPER_NEMA17) ||
         (action.actuator().motor_type() == robot::action::MOTOR_STEPPER_NEMA17 &&
          !action.actuator().stepper_config().require_explicit_enable())))
      return absl::InvalidArgumentError(
          "BOARD_PUBSUB requires a supported actuator with disabled startup");
    if (action.has_actuator() && (action.actuator().motor_type() == robot::action::MOTOR_TI_DEMO ||
                                  action.actuator().has_am243_ethercat_config()))
      return absl::InvalidArgumentError(
          "Legacy TI-demo motor/actuator config is retired; configure a supported motor");
  }
  ABSL_RETURN_IF_ERROR(ValidateNumericEndpoints(robot));
  ABSL_RETURN_IF_ERROR(ValidateSensorConfigs(robot.perceptions(), robot.boards()));
  ABSL_ASSIGN_OR_RETURN(auto devices, CollectDeviceDependencies(robot));
  ABSL_RETURN_IF_ERROR(ValidateNodeAssignments(devices));
  ABSL_ASSIGN_OR_RETURN(auto connections, ResolveConnections(robot.boards(), devices));
  ABSL_RETURN_IF_ERROR(ValidateSerialConnections(connections));
  ABSL_RETURN_IF_ERROR(ValidateBusOwnership(connections));
  return absl::OkStatus();
}

absl::Status ValidateRos2Network(const Ros2NetworkConfig& config) {
  using Network = Ros2NetworkConfig;
  const auto Invalid = [](const std::string& message) {
    return absl::InvalidArgumentError("general.ros2_network: " + message);
  };
  if (!Network::Discovery_IsValid(config.discovery())) return Invalid("unknown discovery mode");
  // Conservative Linux ROS domain range. Static discovery also checks that
  // its participant range stays below the default ephemeral UDP ports.
  if (config.has_domain_id() && config.domain_id() > 101) {
    return Invalid("domain_id must be in [0, 101]");
  }
  if (config.discovery() != Network::STATIC_PEERS) {
    if (!config.peers().empty() || config.has_participant_scan_count()) {
      return Invalid("peers and participant_scan_count require STATIC_PEERS");
    }
    return absl::OkStatus();
  }
  if (config.peers().empty()) return Invalid("STATIC_PEERS requires at least one peer");
  if (ParticipantScanCount(config) == 0 || ParticipantScanCount(config) > 120) {
    return Invalid("participant_scan_count must be in [1, 120]");
  }
  if (config.has_domain_id() &&
      7411 + 250 * config.domain_id() + 2 * (ParticipantScanCount(config) - 1) >= 32768) {
    return Invalid("domain_id and participant_scan_count overlap Linux ephemeral UDP ports");
  }
  for (const auto& peer : config.peers()) {
    in_addr address{};
    if (inet_pton(AF_INET, peer.c_str(), &address) != 1 || peer.find('\0') != std::string::npos) {
      return Invalid("peer must be a unicast IPv4 address: " + peer);
    }
    const auto ip = ntohl(address.s_addr);
    if ((ip >> 24) == 0 || (ip >> 24) >= 224) {
      return Invalid("peer must be a unicast IPv4 address: " + peer);
    }
  }
  return absl::OkStatus();
}

}  // namespace config
