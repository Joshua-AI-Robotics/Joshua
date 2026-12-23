load("@rules_cc//cc:defs.bzl", "cc_proto_library")
load("@rules_proto//proto:defs.bzl", "proto_library")
load("@rules_python//python:proto.bzl", "py_proto_library")

package(default_visibility = ["//visibility:public"])

proto_library(
    name = "named_action_policy_proto",
    srcs = ["named_action_policy.proto"],
)

cc_proto_library(
    name = "named_action_policy_cc_proto",
    deps = [":named_action_policy_proto"],
)

py_proto_library(
    name = "named_action_policy_py_proto",
    deps = [":named_action_policy_proto"],
)

proto_library(
    name = "inference_proto",
    srcs = ["inference.proto"],
    deps = [":named_action_policy_proto"],
)

proto_library(
    name = "model_manifest_proto",
    srcs = ["model_manifest.proto"],
    deps = ["//ai/proto:ai_model_proto"],
)

py_proto_library(
    name = "inference_py_proto",
    visibility = ["//visibility:public"],
    deps = [":inference_proto"],
)

py_proto_library(
    name = "model_manifest_py_proto",
    visibility = ["//visibility:public"],
    deps = [":model_manifest_proto"],
)
