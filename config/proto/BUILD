load("@rules_cc//cc:defs.bzl", "cc_proto_library")
load("@rules_proto//proto:defs.bzl", "proto_library")
load("@rules_python//python:proto.bzl", "py_proto_library")

# proto definitions.
proto_library(
    name = "config_proto",
    srcs = ["config.proto"],
    visibility = ["//visibility:public"],
    deps = [
        ":ai_proto",
        ":robot_clock_proto",
        ":robot_proto",
        "//simulation/proto:simulation_proto",
    ],
)

proto_library(
    name = "robot_clock_proto",
    srcs = ["robot_clock.proto"],
    visibility = ["//visibility:public"],
)

cc_proto_library(
    name = "robot_clock_cc_proto",
    visibility = ["//visibility:public"],
    deps = [":robot_clock_proto"],
)

proto_library(
    name = "robot_proto",
    srcs = ["robot.proto"],
    visibility = ["//visibility:public"],
    deps = [
        "//robot/action/proto:action_proto",
        "//robot/board/proto:board_proto",
        "//robot/perception/proto:perception_proto",
        "//ros2/proto:trajectory_proto",
    ],
)

proto_library(
    name = "ai_proto",
    srcs = ["ai.proto"],
    visibility = ["//visibility:public"],
    deps = [
        "//ai/inference/proto:named_action_policy_proto",
        "//ai/proto:ai_model_proto",
        "//ai/proto:data_store_proto",
    ],
)

proto_library(
    name = "physical_layout_proto",
    srcs = ["physical_layout.proto"],
    visibility = ["//visibility:public"],
)

# cc proto definitions.
cc_proto_library(
    name = "config_cc_proto",
    visibility = ["//visibility:public"],
    deps = [":config_proto"],
)

cc_proto_library(
    name = "robot_cc_proto",
    visibility = ["//visibility:public"],
    deps = [":robot_proto"],
)

cc_proto_library(
    name = "ai_cc_proto",
    visibility = ["//visibility:public"],
    deps = [":ai_proto"],
)

cc_proto_library(
    name = "physical_layout_cc_proto",
    visibility = ["//visibility:public"],
    deps = [":physical_layout_proto"],
)

# py proto definitions.
py_proto_library(
    name = "config_py_proto",
    visibility = ["//visibility:public"],
    deps = [":config_proto"],
)
