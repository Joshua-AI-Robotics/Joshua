load("@rules_python//python:defs.bzl", "py_binary", "py_library", "py_test")
load("//:requirements.bzl", "requirement")
load("//ai/models:requirements.bzl", "model_requirement")
load("//tools/mcp:requirements.bzl", "mcp_requirement")

py_library(
    name = "goal_chat",
    srcs = ["goal_chat.py"],
    deps = [
        "//ai/inference:agent",
        "//ai/inference:goals",
        "//ai/inference:named_action_policy",
    ],
)

py_library(
    name = "samples",
    srcs = ["sample_validation.py"],
    deps = ["//ros2/proto:ros2_data_type_py_proto"],
)

py_binary(
    name = "bag_reader",
    srcs = ["replay/bag_reader.py"],
    main = "replay/bag_reader.py",
    deps = [
        ":samples",
        "//robot/perception/proto:perception_packet_py_proto",
        "//ros2/utils:ros_python_paths_py",
    ],
)

py_library(
    name = "bag",
    srcs = ["replay/bag.py"],
    data = [":bag_reader"],
    deps = [
        ":samples",
        "//ai/inference:manifest",
        "//robot/perception/proto:perception_packet_py_proto",
    ],
)

py_library(
    name = "pan_policy",
    srcs = ["pan_policy.py"],
    deps = [
        "//ai/inference:named_action_policy",
        "//ai/inference/proto:named_action_policy_py_proto",
    ],
)

py_library(
    name = "pan_tracking",
    srcs = ["pan_tracking.py"],
    data = [
        "//ai/models/openai_decisions:model.textproto",
        "//config:joshua_validate_config",
    ],
    deps = [
        ":pan_policy",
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
    srcs = ["replay/tracking_replay.py"],
    deps = [
        ":goal_chat",
        ":pan_tracking",
        ":samples",
        "//ai/inference:named_action_policy",
        "//robot/perception/proto:perception_packet_py_proto",
        "//tools/mcp:decisions_request",
    ] + requirement("protobuf") + model_requirement("openai_decisions", "httpx2") + model_requirement("openai_decisions", "openai"),
)

py_binary(
    name = "head_replay",
    srcs = ["replay/head_replay.py"],
    data = [
        "config/decisions_tracking_simulation.pbtxt",
        "replay/tracking_trace.json",
    ],
    main = "replay/head_replay.py",
    deps = [
        ":bag",
        ":pan_tracking",
        ":tracking_replay",
        "//ai/inference:manifest",
    ],
)

py_test(
    name = "head_replay_test",
    srcs = ["tests/tracking_replay_test.py"],
    data = [":head_replay"],
    main = "tests/tracking_replay_test.py",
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
    srcs = ["hardware/pan_command.py"],
    deps = [
        ":pan_policy",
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
        "tests/pan_bus_test.py",
        "tests/sts_bus_fixture.py",
    ],
    data = [
        "config/decisions_tracking_hardware.pbtxt",
        "config/decisions_tracking_simulation.pbtxt",
        "tests/testdata/pan_bus.pbtxt",
        ":hardware_demo",
        "//ai/models/openai_decisions:model.textproto",
        "//ros2:actuator_subscriber",
        "//ros2:board_pubsub",
    ],
    main = "tests/pan_bus_test.py",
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
        "hardware/live_pan_tracking.py",
        "hardware/ros_pan.py",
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
    srcs = ["tests/live_pan_tracking_test.py"],
    data = [
        "config/decisions_tracking_hardware.pbtxt",
        "config/decisions_tracking_simulation.pbtxt",
        "replay/tracking_trace.json",
    ],
    main = "tests/live_pan_tracking_test.py",
    deps = [
        ":live_pan_tracking",
        ":pan_tracking",
        ":tracking_replay",
        "//ai/inference:manifest",
        "//config/proto:config_py_proto",
        "//robot/perception/proto:perception_packet_py_proto",
    ] + requirement("pillow") + requirement("protobuf") + model_requirement("openai_decisions", "httpx2") + model_requirement("openai_decisions", "openai"),
)

py_binary(
    name = "hardware_demo",
    srcs = ["hardware/hardware_demo.py"],
    main = "hardware/hardware_demo.py",
    deps = [
        ":goal_chat",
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
    ] + requirement("aiohttp") + requirement("numpy") + model_requirement("openai_decisions", "openai"),
)

py_binary(
    name = "simulation_chat",
    srcs = ["simulation/simulation_chat.py"],
    data = [
        "config/decisions_tracking_simulation.pbtxt",
        "simulation/scene.xml",
    ],
    main = "simulation/simulation_chat.py",
    deps = [
        ":goal_chat",
        ":pan_tracking",
        "//ai/inference:manifest",
        "//ai/inference:named_action_policy",
        "//config/proto:config_py_proto",
        "//robot/perception/proto:perception_packet_py_proto",
        "//simulation/mujoco:engine",
        "//simulation/proto:simulation_py_proto",
        "//tools/mcp:chat_server",
    ] + requirement("mujoco"),
)

py_test(
    name = "tracking_simulation_test",
    srcs = ["tests/tracking_simulation_test.py"],
    data = [
        "config/decisions_tracking_simulation.pbtxt",
        "replay/tracking_trace.json",
        "simulation/scene.xml",
    ],
    main = "tests/tracking_simulation_test.py",
    deps = [
        ":pan_policy",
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
    srcs = ["ui/pan_panel.py"],
    data = [
        "ui/pan_panel.html",
        "ui/tab_capture.js",
    ],
    main = "ui/pan_panel.py",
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

py_library(
    name = "pan_recording",
    srcs = ["ui/pan_recording.py"],
    deps = [
        ":pan_tracking",
    ] + requirement("numpy") + requirement("pillow") + _AV,
)

py_binary(
    name = "tracking_server",
    srcs = ["replay/tracking_server.py"],
    main = "replay/tracking_server.py",
    deps = [
        ":bag",
        ":goal_chat",
        ":pan_tracking",
        ":tracking_replay",
        "//tools/mcp:chat_server",
        "//tools/mcp:observation_server_lib",
    ],
)

py_test(
    name = "tracking_chat_test",
    srcs = ["tests/tracking_chat_test.py"],
    data = [
        "config/decisions_tracking_simulation.pbtxt",
        "replay/tracking_trace.json",
        ":tracking_server",
    ],
    main = "tests/tracking_chat_test.py",
    deps = [
        ":goal_chat",
        ":pan_tracking",
        ":tracking_replay",
        "//ai/inference:agent",
        "//ai/inference:manifest",
        "//tools/mcp:chat_server",
        "//tools/mcp:decisions_fixture",
        "//tools/mcp:decisions_request",
        "//tools/mcp:observation_server_lib",
    ] + mcp_requirement("mcp") + model_requirement("openai_decisions", "httpx2") + model_requirement("openai_decisions", "openai"),
)
