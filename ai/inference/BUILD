load("@rules_python//python:defs.bzl", "py_library", "py_test")
load("//:requirements.bzl", "requirement")

package(default_visibility = ["//visibility:public"])

py_library(
    name = "agent",
    srcs = ["agent.py"],
)

py_library(
    name = "goals",
    srcs = ["goals.py"],
    deps = [":agent"],
)

py_library(
    name = "types",
    srcs = ["types.py"],
    deps = [
        "//ai/inference/proto:inference_py_proto",
    ] + requirement("protobuf"),
)

py_library(
    name = "adapter",
    srcs = ["adapter.py"],
    deps = [
        ":types",
        "//ai/proto:ai_model_py_proto",
        "//config/proto:config_py_proto",
    ] + requirement("protobuf"),
)

py_library(
    name = "manifest",
    srcs = ["manifest.py"],
    deps = [
        ":adapter",
        "//ai/inference/proto:model_manifest_py_proto",
        "//ai/proto:ai_model_py_proto",
    ] + requirement("protobuf"),
)

py_library(
    name = "observation_codec",
    srcs = ["observation_codec.py"],
    deps = [
        ":types",
        "//ros2:image_converter",
        "//ros2/proto:ros2_data_type_py_proto",
    ] + requirement("numpy"),
)

py_library(
    name = "runtime",
    srcs = ["runtime.py"],
    deps = [
        ":adapter",
        ":named_action_policy",
        ":policy_session",
        ":types",
    ],
)

py_library(
    name = "host",
    srcs = ["host.py"],
    deps = [
        ":adapter",
        ":observation_codec",
        ":runtime",
        ":types",
        "//ai/models:registry",
        "//ai/proto:ai_model_py_proto",
        "//config/proto:config_py_proto",
        "//robot/action/proto:action_py_proto",
        "//robot/perception/proto:perception_packet_py_proto",
        "//ros2:ros2_type_resolver",
        "//ros2/proto:ros2_data_type_py_proto",
        "//ros2/utils:qos_setting_py",
    ] + requirement("protobuf"),
)

py_test(
    name = "host_startup_test",
    srcs = ["tests/host_startup_test.py"],
    main = "tests/host_startup_test.py",
    deps = [
        ":adapter",
        ":host",
        ":named_action_policy",
        ":runtime",
        ":types",
        "//ai/inference/proto:named_action_policy_py_proto",
        "//ai/proto:ai_model_py_proto",
        "//config/proto:config_py_proto",
        "//robot/perception/proto:perception_packet_py_proto",
        "//ros2/proto:ros2_data_type_py_proto",
        "//ros2/utils:ros_python_paths_py",
    ],
)

py_library(
    name = "host_main",
    srcs = ["host_main.py"],
    deps = [
        ":host",
        "//ros2:node_runner_py",
        "//ros2/utils:ros_python_paths_py",
    ],
)

py_test(
    name = "model_loading_test",
    srcs = ["tests/model_loading_test.py"],
    data = [
        "//:requirements.lock",
        "//:requirements_3.12.lock",
        "//ai/models:locks",
        "//ai/models:manifests",
        "//ai/models:sources",
    ],
    main = "tests/model_loading_test.py",
    deps = [
        ":manifest",
        "//ai/models:registry",
        "//ai/proto:ai_model_py_proto",
        "//config/proto:config_py_proto",
    ] + requirement("protobuf"),
)

py_library(
    name = "named_action_policy",
    srcs = ["named_action_policy.py"],
    deps = [
        "//ai/inference/proto:named_action_policy_py_proto",
        "//robot/action/proto:action_packet_py_proto",
    ],
)

py_test(
    name = "named_action_policy_test",
    srcs = ["tests/named_action_policy_test.py"],
    data = [
        "testdata/rotary_gripper.pbtxt",
        "//config:joshua_validate_config",
    ],
    main = "tests/named_action_policy_test.py",
    deps = [
        ":named_action_policy",
        ":types",
        "//ai/inference/proto:named_action_policy_py_proto",
        "//ai/models/random_noise:adapter",
        "//config/proto:config_py_proto",
        "//robot/action/proto:action_packet_py_proto",
    ] + requirement("protobuf"),
)

py_library(
    name = "policy_session",
    srcs = ["policy_session.py"],
    deps = [":named_action_policy"],
)

py_test(
    name = "policy_session_test",
    srcs = ["tests/policy_session_test.py"],
    main = "tests/policy_session_test.py",
    deps = [
        ":named_action_policy",
        ":policy_session",
        "//robot/action/proto:action_packet_py_proto",
    ],
)

py_test(
    name = "agent_test",
    srcs = ["tests/agent_test.py"],
    main = "tests/agent_test.py",
    deps = [
        ":agent",
        ":goals",
    ],
)

py_test(
    name = "runtime_test",
    srcs = ["tests/runtime_test.py"],
    main = "tests/runtime_test.py",
    deps = [
        ":adapter",
        ":named_action_policy",
        ":runtime",
        ":types",
        "//ai/inference/proto:named_action_policy_py_proto",
        "//config/proto:config_py_proto",
    ],
)
