load("@rules_cc//cc:defs.bzl", "cc_binary", "cc_library", "cc_test")

cc_library(
    name = "pin_source",
    srcs = [
        "pin_source.cc",
        "profiles/esp32_devkitc.cc",
        "profiles/jetson_orin_nano.cc",
        "profiles/mcu_pin_helpers.h",
        "profiles/pin_source_helpers.h",
        "profiles/pin_sources.h",
        "profiles/raspberry_pi5.cc",
        "profiles/teensy41.cc",
    ],
    hdrs = ["pin_source.h"],
    visibility = ["//visibility:public"],
    deps = [
        "@abseil-cpp//absl/status:status",
        "@abseil-cpp//absl/status:statusor",
        "@abseil-cpp//absl/strings",
    ],
)

cc_library(
    name = "pin_resource",
    srcs = [
        "mcu_wiring.cc",
        "pin_resource.cc",
    ],
    hdrs = ["pin_resource.h"],
    visibility = ["//visibility:public"],
    deps = [
        ":pin_source",
        "//robot/board/proto:board_cc_proto",
        "//utils:status_macros",
        "@abseil-cpp//absl/status:status",
        "@abseil-cpp//absl/status:statusor",
        "@abseil-cpp//absl/strings",
    ],
)

cc_test(
    name = "pin_resource_test",
    srcs = ["pin_resource_test.cc"],
    deps = [
        ":pin_resource",
        "//robot/board/peripheral:board_resources",
        "@googletest//:gtest_main",
    ],
)

cc_binary(
    name = "describe_pins",
    srcs = ["describe_pins.cc"],
    deps = [":pin_source"],
)

cc_test(
    name = "pin_source_test",
    srcs = ["pin_source_test.cc"],
    deps = [
        ":pin_source",
        "@googletest//:gtest_main",
    ],
)

cc_test(
    name = "mcu_pin_resource_test",
    srcs = ["mcu_pin_resource_test.cc"],
    deps = [
        ":pin_resource",
        "@googletest//:gtest_main",
    ],
)

cc_library(
    name = "peripheral_resource",
    srcs = ["peripheral_resource.cc"],
    hdrs = ["peripheral_resource.h"],
    visibility = ["//visibility:public"],
    deps = [
        ":pin_resource",
        "//utils:status_macros",
    ],
)

cc_test(
    name = "peripheral_resource_test",
    srcs = ["peripheral_resource_test.cc"],
    deps = [
        "//robot/board/peripheral:board_resources",
        "@googletest//:gtest_main",
    ],
)

cc_library(
    name = "step_dir_resource",
    srcs = ["step_dir_resource.cc"],
    hdrs = ["step_dir_resource.h"],
    visibility = ["//visibility:public"],
    deps = [
        ":pin_resource",
        "//utils:status_macros",
    ],
)
