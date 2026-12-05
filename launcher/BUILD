load("@rules_cc//cc:defs.bzl", "cc_binary", "cc_library")
load("@rules_pkg//:pkg.bzl", "pkg_tar")
load("@rules_python//python:defs.bzl", "py_test")

genrule(
    name = "version_h",
    srcs = ["//:VERSION"],
    outs = ["version.h"],
    cmd = """VERSION=$$(tr -d '\\n\\r' < '$(location //:VERSION)'); \
cat > '$@' <<EOF
#ifndef JOSHUA_LAUNCHER_VERSION_H_
#define JOSHUA_LAUNCHER_VERSION_H_
#define JOSHUA_VERSION "$$VERSION"
#endif
EOF""",
)

cc_library(
    name = "version",
    hdrs = [":version_h"],
    includes = ["."],
    visibility = ["//visibility:public"],
)

cc_library(
    name = "simulation_launcher",
    srcs = ["simulation_launcher.cc"],
    hdrs = ["simulation_launcher.h"],
    deps = [
        "//launcher/node_manager",
        "//utils:joshua_runtime",
    ],
)

cc_binary(
    name = "joshua_main",
    srcs = ["joshua_main.cc"],
    data = [
        "//config/config_preset:config_presets",
        "//ros2:actuator_subscriber",
        "//ros2:audio_publisher",
        "//ros2:board_pubsub",
        "//ros2:camera_publisher",
        "//ros2:data_subscriber",
        "//ros2:inference",
        "//ros2:lidar_publisher",
        "//ros2:position_publisher",
        "//ros2:trajectory_publisher",
        "//simulation",
        "//simulation:sim_models",
    ],
    visibility = ["//visibility:public"],
    deps = [
        ":simulation_launcher",
        ":version",
        "//launcher/node_manager",
        "//utils:joshua_runtime",
        "@gflags",
        "@glog",
    ],
)

py_test(
    name = "joshua_main_cli_test",
    srcs = ["joshua_main_cli_test.py"],
    data = [":joshua_main"],
)

# Package the native binary and runtime libs into a tar archive
pkg_tar(
    name = "joshua_main_pkg",
    srcs = [
        ":joshua_main",
        "//:VERSION",
        "//config/config_preset:config_presets",
        "//ros2:ros2_node_wrapper.sh",
    ],
    extension = "tar.gz",
    include_runfiles = True,
    mode = "0755",
    package_dir = "joshua_main",
    visibility = ["//visibility:public"],
)

cc_binary(
    name = "joshua_stepper",
    srcs = ["joshua_main.cc"],
    data = [
        "//config/config_preset:config_presets",
        "//ros2:actuator_subscriber",
        "//ros2:trajectory_publisher",
    ],
    visibility = ["//visibility:public"],
    deps = [
        ":simulation_launcher",
        ":version",
        "//launcher/node_manager",
        "//utils:joshua_runtime",
        "@gflags",
        "@glog",
    ],
)

pkg_tar(
    name = "joshua_stepper_pkg",
    srcs = [
        ":joshua_stepper",
        "//:VERSION",
        "//config/config_preset:config_presets",
        "//ros2:ros2_node_wrapper.sh",
    ],
    extension = "tar.gz",
    include_runfiles = True,
    mode = "0755",
    package_dir = "joshua_stepper",
    visibility = ["//visibility:public"],
)
