load("@rules_python//python:defs.bzl", "py_binary", "py_library", "py_test")
load("//:requirements.bzl", "requirement")
load("//ai/models:requirements.bzl", "model_requirement")

exports_files(
    ["tracking_trace.json"],
    visibility = ["//tools/mcp:__pkg__"],
)

py_library(
    name = "samples",
    srcs = ["sample_validation.py"],
    deps = ["//ros2/proto:ros2_data_type_py_proto"],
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
        ":samples",
        "//ai/inference:manifest",
        "//robot/perception/proto:perception_packet_py_proto",
    ],
)

py_library(
    name = "pan_tracking",
    srcs = ["pan_tracking.py"],
    data = [
        "//ai/models/openai_decisions:model.textproto",
        "//config:joshua_validate_config",
    ],
    visibility = ["//tools/mcp:__pkg__"],
    deps = [
        ":samples",
        "//ai/inference:manifest",
        "//ai/inference:named_action_policy",
        "//ai/inference:runtime",
        "//ai/inference/proto:named_action_policy_py_proto",
        "//ai/models:registry",
        "//ai/models/openai_decisions:adapter",
        "//config/proto:config_py_proto",
    ] + requirement("protobuf") + requirement("pillow"),
)

py_library(
    name = "tracking_replay",
    srcs = ["tracking_replay.py"],
    visibility = ["//tools/mcp:__pkg__"],
    deps = [
        ":pan_tracking",
        ":samples",
        "//ai/inference:named_action_policy",
        "//robot/perception/proto:perception_packet_py_proto",
        "//tools/mcp:decisions_request",
        "//tools/mcp:goal_chat",
    ] + requirement("protobuf") + model_requirement("openai_decisions", "httpx2") + model_requirement("openai_decisions", "openai"),
)

py_binary(
    name = "head_replay",
    srcs = ["head_replay.py"],
    data = [
        "tracking_trace.json",
        "//config/config_preset:example/decisions_tracking_simulation.pbtxt",
    ],
    deps = [
        ":bag",
        ":pan_tracking",
        ":tracking_replay",
        "//ai/inference:manifest",
    ],
)

py_test(
    name = "head_replay_test",
    srcs = ["tracking_replay_test.py"],
    data = [":head_replay"],
    main = "tracking_replay_test.py",
    deps = [
        ":bag",
        ":pan_tracking",
        ":tracking_replay",
        "//config/proto:config_py_proto",
        "//robot/perception/proto:perception_packet_py_proto",
        "//ros2/utils:ros_python_paths_py",
    ] + requirement("protobuf") + model_requirement("openai_decisions", "httpx2") + model_requirement("openai_decisions", "openai"),
)

py_library(
    name = "pan_command",
    srcs = ["pan_command.py"],
    deps = [
        "//ai/inference:named_action_policy",
        "//ai/inference/proto:named_action_policy_py_proto",
        "//robot/action/proto:action_py_proto",
    ],
)

_AV = select({
    "@rules_python//python/config_settings:is_python_3.12": ["@joshua_pip_video_312//av"],
    "//conditions:default": ["@joshua_pip_video//av"],
})

py_test(
    name = "pan_bus_test",
    srcs = [
        "pan_bus_test.py",
        "sts_bus_fixture.py",
    ],
    data = [
        "testdata/pan_bus.pbtxt",
        ":hardware_demo",
        "//ai/models/openai_decisions:model.textproto",
        "//config/config_preset:example/decisions_tracking_hardware.pbtxt",
        "//config/config_preset:example/decisions_tracking_simulation.pbtxt",
        "//ros2:actuator_subscriber",
        "//ros2:board_pubsub",
    ],
    deps = [
        ":hardware_demo",
        ":live_pan_tracking",
        ":pan_command",
        ":pan_panel",
        ":pan_recording",
        "//ai/inference:host",
        "//ai/inference:named_action_policy",
        "//ai/inference/proto:named_action_policy_py_proto",
        "//ai/models:registry",
        "//ai/models/openai_decisions:adapter",
        "//config/proto:config_py_proto",
        "//robot/perception/proto:perception_packet_py_proto",
        "//ros2/utils:ros_python_paths_py",
    ] + _AV + requirement("aiohttp") + requirement("protobuf") + model_requirement("openai_decisions", "httpx2") + model_requirement("openai_decisions", "openai"),
)

py_library(
    name = "live_pan_tracking",
    srcs = [
        "live_pan_tracking.py",
        "ros_pan.py",
    ],
    deps = [
        ":pan_command",
        ":pan_tracking",
        ":samples",
        "//ai/inference:host",
        "//ai/inference:named_action_policy",
    ],
)

py_test(
    name = "live_pan_tracking_test",
    srcs = ["live_pan_tracking_test.py"],
    data = [
        "tracking_trace.json",
        "//config/config_preset:example/decisions_tracking_hardware.pbtxt",
        "//config/config_preset:example/decisions_tracking_simulation.pbtxt",
    ],
    deps = [
        ":live_pan_tracking",
        ":tracking_replay",
        "//ai/inference:manifest",
        "//config/proto:config_py_proto",
        "//robot/perception/proto:perception_packet_py_proto",
    ] + requirement("pillow") + requirement("protobuf") + model_requirement("openai_decisions", "httpx2") + model_requirement("openai_decisions", "openai"),
)

py_binary(
    name = "hardware_demo",
    srcs = ["hardware_demo.py"],
    deps = [
        ":live_pan_tracking",
        ":pan_command",
        ":pan_panel",
        ":pan_tracking",
        ":samples",
        "//ai/inference:host",
        "//config/proto:config_py_proto",
        "//ros2/proto:ros2_data_type_py_proto",
        "//ros2/utils:ros_python_paths_py",
        "//tools/mcp:decisions_request",
        "//tools/mcp:goal_chat",
    ] + requirement("aiohttp") + requirement("numpy") + model_requirement("openai_decisions", "openai"),
)

py_binary(
    name = "simulation_chat",
    srcs = ["simulation_chat.py"],
    data = [
        "//config/config_preset:example/decisions_tracking_simulation.pbtxt",
        "//simulation:sim_models",
    ],
    deps = [
        ":pan_tracking",
        "//ai/inference:manifest",
        "//ai/inference:named_action_policy",
        "//config/proto:config_py_proto",
        "//robot/perception/proto:perception_packet_py_proto",
        "//simulation/mujoco:engine",
        "//simulation/proto:simulation_py_proto",
        "//tools/mcp:chat_server",
        "//tools/mcp:goal_chat",
    ] + requirement("mujoco"),
)

py_test(
    name = "tracking_simulation_test",
    srcs = ["tracking_simulation_test.py"],
    data = [
        "tracking_trace.json",
        "//config/config_preset:example/decisions_tracking_simulation.pbtxt",
        "//simulation:sim_models",
    ],
    deps = [
        ":pan_tracking",
        ":simulation_chat",
        ":tracking_replay",
        "//ai/inference:manifest",
        "//ai/inference:named_action_policy",
        "//ai/inference:policy_session",
        "//config/proto:config_py_proto",
        "//robot/action/proto:action_packet_py_proto",
        "//simulation/mujoco:engine",
    ] + requirement("numpy") + model_requirement("openai_decisions", "httpx2") + model_requirement("openai_decisions", "openai"),
)

py_binary(
    name = "pan_panel",
    srcs = ["pan_panel.py"],
    data = [
        "pan_panel.html",
        "tab_capture.js",
    ],
    deps = [
        ":live_pan_tracking",
        ":pan_command",
        ":pan_recording",
        ":pan_tracking",
        ":samples",
        "//ai/inference:named_action_policy",
        "//robot/perception/proto:perception_packet_py_proto",
        "//ros2/utils:ros_python_paths_py",
    ] + requirement("aiohttp") + requirement("numpy") + requirement("pillow") + requirement("protobuf"),
)

exports_files(["requirements.lock"])

py_library(
    name = "pan_recording",
    srcs = ["pan_recording.py"],
    deps = [
        ":pan_tracking",
    ] + requirement("numpy") + requirement("pillow") + _AV,
)
