load("@rules_proto//proto:defs.bzl", "proto_library")
load("@rules_python//python:defs.bzl", "py_library", "py_test")
load("//:requirements.bzl", "requirement")
load("//ai/models:requirements.bzl", "model_requirement")

package(default_visibility = ["//visibility:public"])

exports_files([
    "model.textproto",
    "requirements.in",
    "requirements.lock",
    "requirements_3.12.lock",
])

proto_library(
    name = "openai_decisions_config_proto",
    srcs = ["openai_decisions_config.proto"],
    deps = ["//ai/inference/proto:named_action_policy_proto"],
)

py_library(
    name = "choice",
    srcs = ["choice.py"],
)

py_library(
    name = "client",
    srcs = ["client.py"],
    deps = [":choice"] + model_requirement("openai_decisions", "openai"),
)

py_library(
    name = "agent",
    srcs = ["agent.py"],
    deps = [
        ":client",
        "//ai/inference:agent",
    ],
)

py_library(
    name = "adapter",
    srcs = ["adapter.py"],
    deps = [
        ":client",
        "//ai/inference:named_action_policy",
        "//ai/inference:runtime",
        "//ai/inference/proto:named_action_policy_py_proto",
    ] + requirement("pillow") + model_requirement("openai_decisions", "openai"),
)

py_test(
    name = "agent_test",
    srcs = ["tests/agent_test.py"],
    main = "tests/agent_test.py",
    deps = [
        ":agent",
        ":client",
        "//ai/inference:agent",
    ],
)

py_test(
    name = "adapter_test",
    srcs = ["tests/adapter_test.py"],
    data = [
        "model.textproto",
        "tests/testdata/decisions_indexer_replay.pbtxt",
        "//config:joshua_validate_config",
    ],
    main = "tests/adapter_test.py",
    deps = [
        ":adapter",
        ":client",
        "//ai/inference:named_action_policy",
        "//ai/models:registry",
        "//config/proto:config_py_proto",
        "//robot/action/proto:action_packet_py_proto",
    ] + requirement("protobuf") + model_requirement("openai_decisions", "httpx2") + model_requirement("openai_decisions", "openai"),
)
