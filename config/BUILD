load("@rules_cc//cc:defs.bzl", "cc_binary", "cc_library", "cc_test")
load("@rules_python//python:defs.bzl", "py_test")

cc_library(
    name = "config_utils",
    hdrs = ["config_utils.h"],
    visibility = ["//visibility:public"],
    deps = [
        "//config/proto:config_cc_proto",
        "@abseil-cpp//absl/status:status",
        "@abseil-cpp//absl/strings",
        "@glog",
        "@protobuf",
    ],
)

cc_library(
    name = "validation",
    srcs = ["validation.cc"],
    hdrs = ["validation.h"],
    visibility = ["//visibility:public"],
    deps = [
        "//config/proto:config_cc_proto",
        "//robot/board/factory:board_resolver",
        "//robot/board/feetech_bus:feetech_protocol",
        "//robot/board/joshua_wire:coordinator_policy",
        "//robot/comm/factory:comm_config_validation",
        "//robot/comm/serial:serial_config_validation",
        "//robot/comm/serial:serial_device_identity",
        "//robot/perception/audio:audio_config",
        "//ros2/utils:packet_parser",
        "//utils:robot_time",
        "//utils:status_macros",
        "@abseil-cpp//absl/status:status",
        "@abseil-cpp//absl/status:statusor",
        "@abseil-cpp//absl/strings",
    ],
)

cc_test(
    name = "validation_test",
    srcs = ["validation_test.cc"],
    deps = [
        ":validation",
        "//config/proto:config_cc_proto",
        "//ros2/utils:packet_parser",
        "@abseil-cpp//absl/status:status",
        "@googletest//:gtest_main",
        "@protobuf",
    ],
)

cc_library(
    name = "config_validation_cli",
    srcs = ["config_validation_cli.cc"],
    hdrs = ["config_validation_cli.h"],
    visibility = ["//visibility:public"],
    deps = [
        ":config_utils",
        ":validation",
        "//config/proto:config_cc_proto",
        "@abseil-cpp//absl/status:status",
        "@abseil-cpp//absl/status:statusor",
        "@glog",
        "@protobuf",
    ],
)

cc_binary(
    name = "joshua_validate_config",
    srcs = ["validation_main.cc"],
    visibility = ["//visibility:public"],
    deps = [
        ":config_validation_cli",
        "@glog",
    ],
)

cc_test(
    name = "config_validation_cli_test",
    srcs = ["config_validation_cli_test.cc"],
    deps = [
        ":config_utils",
        ":config_validation_cli",
        "@abseil-cpp//absl/status:status",
        "@googletest//:gtest_main",
    ],
)

genquery(
    name = "validation_dependency_graph",
    expression = "deps(//config:joshua_validate_config)",
    scope = ["//config:joshua_validate_config"],
)

py_test(
    name = "validation_cli_test",
    srcs = ["validation_cli_test.py"],
    data = [
        ":joshua_validate_config",
        ":validation_dependency_graph",
    ],
)

cc_library(
    name = "inspection_cli",
    srcs = ["inspection_cli.cc"],
    hdrs = ["inspection_cli.h"],
    visibility = ["//visibility:public"],
    deps = [
        ":config_validation_cli",
        ":validation",
        "//launcher:version",
        "//robot/action/factory:action_factory",
        "//robot/board/factory:board_factory",
        "//robot/comm/factory:comm_factory",
        "//robot/perception/factory:perception_factory",
        "@glog",
        "@protobuf",
    ],
)

cc_binary(
    name = "joshua_inspect_config",
    srcs = ["inspection_main.cc"],
    visibility = ["//visibility:public"],
    deps = [
        ":inspection_cli",
        "@glog",
    ],
)

cc_library(
    name = "ros2_network",
    srcs = ["ros2_network.cc"],
    hdrs = ["ros2_network.h"],
    visibility = ["//visibility:public"],
    deps = [
        ":validation",
        "//config/proto:config_cc_proto",
        "@abseil-cpp//absl/status:status",
        "@abseil-cpp//absl/status:statusor",
        "@glog",
    ],
)

cc_binary(
    name = "ros2_network_export",
    srcs = ["ros2_network_main.cc"],
    visibility = ["//visibility:public"],
    deps = [
        ":config_utils",
        ":ros2_network",
        "@gflags",
        "@glog",
        "@protobuf",
    ],
)

cc_test(
    name = "ros2_network_test",
    srcs = ["ros2_network_test.cc"],
    deps = [
        ":ros2_network",
        "//config/proto:config_cc_proto",
        "@googletest//:gtest_main",
    ],
)
