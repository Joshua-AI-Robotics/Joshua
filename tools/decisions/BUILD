load("@rules_python//python:defs.bzl", "py_binary", "py_library", "py_test")
load("//:requirements.bzl", "requirement")
load("//ai/models:requirements.bzl", "model_requirement")

py_library(
    name = "samples",
    srcs = ["sample_validation.py"],
)

py_binary(
    name = "bag_reader",
    srcs = ["bag_reader.py"],
    deps = [
        ":samples",
        "//robot/perception/proto:perception_packet_py_proto",
        "//ros2/utils:ros_python_paths_py",
    ],
)

py_library(
    name = "bag",
    srcs = ["bag.py"],
    data = [":bag_reader"],
    visibility = ["//tools/mcp:__pkg__"],
    deps = [
        "//ai/inference:manifest",
        "//robot/perception/proto:perception_packet_py_proto",
        "//ros2/proto:ros2_data_type_py_proto",
    ],
)

py_binary(
    name = "head_replay",
    srcs = ["tracking_replay.py"],
    data = [
        "tracking_trace.json",
        "//ai/models/decisions:model.textproto",
        "//config:joshua_validate_config",
        "//config/config_preset:config_presets",
    ],
    main = "tracking_replay.py",
    visibility = ["//tools/mcp:__pkg__"],
    deps = [
        ":bag",
        ":samples",
        "//ai/inference:manifest",
        "//ai/inference:motor_policy",
        "//ai/inference/proto:motor_policy_py_proto",
        "//ai/models:registry",
        "//ai/models/decisions:adapter",
        "//config/proto:config_py_proto",
        "//robot/perception/proto:perception_packet_py_proto",
    ] + requirement("protobuf") + requirement("pillow") + model_requirement("decisions", "httpx2") + model_requirement("decisions", "openai"),
)

py_test(
    name = "head_replay_test",
    srcs = ["tracking_replay_test.py"],
    data = [":head_replay"],
    main = "tracking_replay_test.py",
    deps = [
        ":bag",
        ":head_replay",
        "//config/proto:config_py_proto",
        "//robot/perception/proto:perception_packet_py_proto",
        "//ros2/utils:ros_python_paths_py",
    ] + requirement("protobuf") + model_requirement("decisions", "httpx2") + model_requirement("decisions", "openai"),
)

py_library(
    name = "pan_command",
    srcs = ["pan_command.py"],
    deps = [
        "//ai/inference:motor_policy",
        "//ai/inference/proto:motor_policy_py_proto",
        "//robot/action/proto:action_py_proto",
    ],
)

py_test(
    name = "pan_bus_test",
    srcs = [
        "pan_bus_test.py",
        "sts_bus_fixture.py",
    ],
    data = [
        "testdata/pan_bus.pbtxt",
        "//ai/models/decisions:model.textproto",
        "//config/config_preset:config_presets",
        "//ros2:actuator_subscriber",
    ],
    deps = [
        ":pan_command",
        "//ai/inference:motor_policy",
        "//ai/inference/proto:motor_policy_py_proto",
        "//ai/models:registry",
        "//ai/models/decisions:adapter",
        "//config/proto:config_py_proto",
        "//ros2/utils:ros_python_paths_py",
    ] + requirement("numpy") + requirement("protobuf") + model_requirement("decisions", "httpx2") + model_requirement("decisions", "openai"),
)

py_library(
    name = "reference_target",
    srcs = ["reference_target.py"],
    deps = [
        "//ai/inference:motor_policy",
    ] + requirement("numpy") + requirement("opencv-python"),
)

py_binary(
    name = "reference_pan_replay",
    srcs = ["reference_pan_replay.py"],
    data = [
        "testdata/pan_bus.pbtxt",
        "//config/config_preset:config_presets",
    ],
    deps = [
        ":pan_command",
        ":reference_target",
        "//ai/inference:manifest",
        "//ai/inference:motor_policy",
        "//ai/inference/proto:motor_policy_py_proto",
        "//config/proto:config_py_proto",
        "//robot/action/proto:action_packet_py_proto",
    ] + requirement("pillow") + requirement("protobuf"),
)

py_test(
    name = "reference_pan_replay_test",
    srcs = ["reference_pan_replay_test.py"],
    deps = [
        ":reference_pan_replay",
        ":reference_target",
        "//ai/inference:manifest",
        "//ai/inference:motor_policy",
        "//config/proto:config_py_proto",
    ] + requirement("numpy") + requirement("pillow") + requirement("protobuf"),
)

py_library(
    name = "live_pan_tracking",
    srcs = ["live_pan_tracking.py"],
    deps = [
        ":head_replay",
        ":pan_command",
        "//ai/inference:motor_policy",
    ],
)

py_test(
    name = "live_pan_tracking_test",
    srcs = ["live_pan_tracking_test.py"],
    data = ["//config/config_preset:config_presets"],
    deps = [
        ":live_pan_tracking",
        "//ai/inference:manifest",
        "//config/proto:config_py_proto",
        "//robot/perception/proto:perception_packet_py_proto",
    ] + requirement("pillow") + requirement("protobuf") + model_requirement("decisions", "httpx2") + model_requirement("decisions", "openai"),
)

py_test(
    name = "tracking_simulation_test",
    srcs = ["tracking_simulation_test.py"],
    data = [
        "tracking_trace.json",
        "//config/config_preset:config_presets",
        "//simulation:sim_models",
    ],
    deps = [
        ":head_replay",
        "//ai/inference:manifest",
        "//config/proto:config_py_proto",
        "//simulation/mujoco:engine",
    ],
)
