load("@rules_python//python:defs.bzl", "py_binary", "py_library", "py_test")
load("//:requirements.bzl", "requirement")
load("//ai/models:requirements.bzl", "model_requirement")

py_library(
    name = "samples",
    srcs = ["samples.py"],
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

exports_files(
    ["testdata/coffee.jpg"],
    visibility = ["//tools/mcp:__pkg__"],
)

genrule(
    name = "yolox_weights",
    srcs = ["@opencv_yolox//file"],
    outs = ["yolox.onnx"],
    cmd = "cp $< $@",
)

py_library(
    name = "localization",
    srcs = ["localization.py"],
    data = [
        "YOLOX_LICENSE",
        ":yolox_weights",
    ],
    deps = ["//ai/models/decisions:adapter"] + requirement("numpy") + requirement("opencv-python") + requirement("pillow"),
)

py_binary(
    name = "head_replay",
    srcs = ["head_replay.py"],
    data = [
        "head_trace.json",
        "//ai/models/decisions:model.textproto",
        "//config:joshua_validate_config",
        "//config/config_preset:config_presets",
    ],
    visibility = ["//tools/mcp:__pkg__"],
    deps = [
        ":bag",
        ":localization",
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
    srcs = ["head_replay_test.py"],
    data = [":head_replay"],
    deps = [
        ":bag",
        ":head_replay",
        ":localization",
        "//ai/inference:motor_policy",
        "//config/proto:config_py_proto",
        "//robot/perception/proto:perception_packet_py_proto",
        "//ros2/utils:ros_python_paths_py",
    ] + requirement("protobuf") + model_requirement("decisions", "httpx2") + model_requirement("decisions", "openai"),
)
