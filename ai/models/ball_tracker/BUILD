load("@rules_proto//proto:defs.bzl", "proto_library")
load("@rules_python//python:defs.bzl", "py_library", "py_test")
load("@rules_python//python:proto.bzl", "py_proto_library")
load("//:requirements.bzl", "requirement")

package(default_visibility = ["//visibility:public"])

exports_files(["model.textproto"])

proto_library(
    name = "ball_tracker_config_proto",
    srcs = ["ball_tracker_config.proto"],
)

py_proto_library(
    name = "ball_tracker_config_py_proto",
    visibility = ["//visibility:public"],
    deps = [":ball_tracker_config_proto"],
)

py_library(
    name = "adapter",
    srcs = ["adapter.py"],
    data = ["model.textproto"],
    deps = [
        "//ai/inference:adapter",
        "//ai/inference:types",
        "//ai/proto:ai_model_py_proto",
        "//config/proto:config_py_proto",
        "//ros2/proto:ros2_data_type_py_proto",
    ] + requirement("numpy") + requirement("opencv-python") + requirement("protobuf"),
)

py_test(
    name = "adapter_test",
    srcs = ["adapter_test.py"],
    deps = [
        ":adapter",
        "//ai/inference:types",
        "//ai/proto:ai_model_py_proto",
        "//config/proto:config_py_proto",
        "//ros2/proto:ros2_data_type_py_proto",
    ] + requirement("numpy") + requirement("opencv-python") + requirement("protobuf"),
)
