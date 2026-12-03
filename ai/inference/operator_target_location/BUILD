load("@rules_cc//cc:defs.bzl", "cc_library")
load("@rules_python//python:defs.bzl", "py_library")

py_library(
    name = "instructions",
    srcs = ["instructions.py"],
    visibility = ["//ai/inference:__pkg__"],
)

cc_library(
    name = "validation",
    hdrs = ["validation.h"],
    visibility = ["//config:__pkg__"],
    deps = [
        "//ai/inference/proto:motor_policy_cc_proto",
        "@abseil-cpp//absl/status:status",
    ],
)
