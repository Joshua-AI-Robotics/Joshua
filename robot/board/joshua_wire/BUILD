load("@rules_cc//cc:defs.bzl", "cc_binary", "cc_library", "cc_test")
load("//:system_ros2_rules.bzl", "ros2_cpp_test")

cc_library(
    name = "joshua_wire_board",
    srcs = ["joshua_wire_board.cc"],
    hdrs = ["joshua_wire_board.h"],
    visibility = ["//visibility:public"],
    deps = [
        ":joshua_wire_coordinator",
        ":joshua_wire_session",
        ":peripheral_backend",
        "//firmware/common:joshua_watchdogs",
        "//firmware/common:joshua_wire_peripheral",
        "//firmware/common:joshua_wire_profiles",
        "//robot/board/interfaces:board_interfaces",
        "//robot/board/peripheral:board_resources",
        "//robot/board/peripheral:peripheral_group",
        "//robot/board/pin:pin_resource",
        "//robot/board/proto:board_cc_proto",
        "//robot/comm/factory:comm_factory",
        "//robot/comm/interfaces:message_transport",
        "//robot/comm/proto:comm_cc_proto",
        "//utils:joshua_runtime",
        "//utils:scope_exit",
        "//utils:status_macros",
        "@abseil-cpp//absl/status:status",
        "@abseil-cpp//absl/status:statusor",
        "@abseil-cpp//absl/strings",
        "@abseil-cpp//absl/time",
    ],
)

ros2_cpp_test(
    name = "mixed_binding_test",
    srcs = ["mixed_binding_test.cc"],
    data = [
        "//config/config_preset:config_presets",
        "//tools/serial:record_scalar",
    ],
    deps = [
        ":serial_validation",
        "//config:config_utils",
        "//config:validation",
        "//firmware/common:joshua_mixed_serial",
        "//firmware/common:joshua_wire_stream",
        "//firmware/common:mixed_test_firmware",
        "//robot/board/factory:board_factory",
        "//robot/comm/factory:comm_factory",
        "//robot/perception/factory:perception_factory",
        "//ros2:actuator_subscriber_test_source",
        "//ros2:board_pubsub_test_source",
        "//utils:joshua_runtime",
        "@googletest//:gtest_main",
        "@ros2_deps//:cpp_std_msgs",
        "@ros2_deps//:cpp_std_srvs",
        "@ros2_deps//:rclcpp",
    ],
)

cc_test(
    name = "firmware_binding_test",
    srcs = ["firmware_binding_test.cc"],
    data = ["//config/config_preset:config_presets"],
    deps = [
        "//config:config_utils",
        "//firmware/common:joshua_wire_stream",
        "//firmware/common:peripheral_test_firmware",
        "//firmware/common:stepdir_test_firmware",
        "//robot/board/factory:board_factory",
        "//robot/board/joshua_wire/testing:board_config",
        "//robot/comm/factory:comm_factory",
        "@googletest//:gtest_main",
    ],
)

cc_library(
    name = "joshua_wire_session",
    srcs = ["joshua_wire_session.cc"],
    hdrs = ["joshua_wire_session.h"],
    visibility = ["//robot/board:__subpackages__"],
    deps = [
        "//firmware/common:joshua_wire",
        "//firmware/common:joshua_wire_commands",
        "//firmware/common:joshua_wire_peripheral",
        "//firmware/common:joshua_wire_profiles",
        "//firmware/common:joshua_wire_sensor_stream",
        "//robot/comm/interfaces:correlated_cyclic_transport",
        "//robot/comm/interfaces:message_transport",
        "//utils:scope_exit",
        "//utils:status_macros",
        "@abseil-cpp//absl/cleanup",
        "@abseil-cpp//absl/status:status",
        "@abseil-cpp//absl/status:statusor",
        "@abseil-cpp//absl/time",
        "@abseil-cpp//absl/types:span",
    ],
)

cc_test(
    name = "joshua_wire_board_test",
    srcs = ["joshua_wire_board_test.cc"],
    deps = [
        ":joshua_wire_board",
        "//robot/board/joshua_wire/testing:fake_joshua_wire_transport",
        "//robot/board/proto:board_cc_proto",
        "//robot/comm/factory:comm_factory",
        "//robot/comm/proto:comm_cc_proto",
        "@abseil-cpp//absl/status:status",
        "@googletest//:gtest_main",
    ],
)

cc_test(
    name = "joshua_wire_session_test",
    srcs = ["joshua_wire_session_test.cc"],
    deps = [
        ":joshua_wire_board",
        ":joshua_wire_session",
        "//firmware/am243/joshua_dual_transport:software_backend",
        "//firmware/common:joshua_ethercat_profile",
        "//firmware/common:joshua_wire_endpoint",
        "//firmware/common:joshua_wire_profiles",
        "//firmware/common:joshua_wire_sensor_stream",
        "//firmware/common/soes:joshua_ethercat_soes",
        "//robot/comm/factory:comm_factory",
        "@abseil-cpp//absl/time",
        "@googletest//:gtest_main",
        "@soes",
    ],
)

cc_binary(
    name = "joshua_wire_smoke",
    srcs = ["joshua_wire_smoke.cc"],
    deps = [
        ":serial_validation",
        "//config:config_utils",
        "//firmware/common:joshua_wire",
        "//robot/comm/factory:comm_factory",
        "//utils:status_macros",
        "@abseil-cpp//absl/strings",
        "@gflags",
    ],
)

cc_library(
    name = "serial_validation",
    srcs = ["serial_validation.cc"],
    hdrs = ["serial_validation.h"],
    deps = [
        ":joshua_wire_session",
        "//firmware/common:joshua_wire_commands",
        "//robot/board/pin:pin_resource",
        "//robot/board/proto:board_cc_proto",
        "//robot/comm/interfaces:message_transport",
        "//robot/comm/proto:comm_cc_proto",
        "//robot/comm/serial:serial_config_validation",
        "//utils:status_macros",
        "@abseil-cpp//absl/status:status",
    ],
)

cc_test(
    name = "joshua_wire_smoke_test",
    srcs = ["joshua_wire_smoke_test.cc"],
    data = [":joshua_wire_smoke"],
    deps = [
        "//firmware/am243/joshua_dual_transport:software_backend",
        "//firmware/common:joshua_wire_endpoint",
        "@googletest//:gtest_main",
    ],
)

cc_test(
    name = "serial_validation_test",
    srcs = ["serial_validation_test.cc"],
    deps = [
        ":serial_validation",
        "//firmware/am243/joshua_dual_transport:software_backend",
        "//firmware/common:joshua_wire_endpoint",
        "@googletest//:gtest_main",
    ],
)

cc_library(
    name = "coordinator_policy",
    hdrs = ["coordinator_policy.h"],
    visibility = ["//visibility:public"],
    deps = [
        "//robot/board/proto:board_cc_proto",
        "@abseil-cpp//absl/status:status",
    ],
)

cc_library(
    name = "joshua_wire_coordinator",
    srcs = ["joshua_wire_coordinator.cc"],
    hdrs = ["joshua_wire_coordinator.h"],
    visibility = ["//visibility:public"],
    deps = [
        ":coordinator_policy",
        ":joshua_wire_session",
        "//firmware/common:joshua_wire",
        "//firmware/common:joshua_wire_profiles",
        "//firmware/common:joshua_wire_sensor_stream",
        "//robot/comm/interfaces:frame_stream_transport",
        "//utils:joshua_runtime",
        "//utils:status_macros",
    ],
)

cc_test(
    name = "joshua_wire_coordinator_test",
    srcs = ["joshua_wire_coordinator_test.cc"],
    deps = [
        ":joshua_wire_coordinator",
        "//firmware/common:joshua_wire_sensor_stream",
        "//firmware/common:joshua_wire_stream",
        "//robot/comm/factory:comm_factory",
        "//utils:joshua_runtime",
        "@googletest//:gtest_main",
    ],
)

cc_library(
    name = "peripheral_backend",
    srcs = ["peripheral_backend.cc"],
    hdrs = ["peripheral_backend.h"],
    deps = [
        ":peripheral_codec",
        "//firmware/common:joshua_wire_peripheral",
        "//robot/board/peripheral:peripheral_group",
        "//utils:status_macros",
    ],
)

cc_library(
    name = "peripheral_codec",
    srcs = ["peripheral_codec.cc"],
    hdrs = ["peripheral_codec.h"],
    visibility = ["//robot/board/peripheral:__pkg__"],
    deps = [
        "//firmware/common:joshua_wire_peripheral",
        "//robot/board/pin:peripheral_resource",
        "//utils:status_macros",
    ],
)

cc_test(
    name = "peripheral_backend_test",
    srcs = ["peripheral_backend_test.cc"],
    deps = [
        ":peripheral_backend",
        "//robot/board/peripheral:peripheral_group",
        "@googletest//:gtest_main",
    ],
)
