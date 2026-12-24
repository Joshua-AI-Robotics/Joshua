load("@rules_proto//proto:defs.bzl", "proto_library")

package(default_visibility = ["//visibility:public"])

# Compatibility inputs only. No SmolVLA adapter is registered.
exports_files([
    "requirements.lock",
    "requirements_3.12.lock",
])

proto_library(
    name = "smolvla_config_proto",
    srcs = ["smolvla_config.proto"],
)
