load("@rules_cc//cc:defs.bzl", "cc_library")

package(default_visibility = ["//visibility:public"])

cc_library(
    name = "board_resources",
    srcs = ["board_resources.cc"],
    hdrs = ["board_resources.h"],
    deps = [
        "//robot/board/joshua_wire:peripheral_codec",
        "//robot/board/pin:peripheral_resource",
        "//robot/board/pin:step_dir_resource",
        "//robot/comm/linux_bus:bus_validation",
        "//robot/comm/serial:serial_config_validation",
        "//utils:status_macros",
    ],
)

cc_library(
    name = "peripheral_group",
    srcs = ["peripheral_group.cc"],
    hdrs = [
        "peripheral_backend.h",
        "peripheral_group.h",
    ],
    deps = [
        "//robot/board/interfaces:board_interfaces",
        "//robot/board/pin:peripheral_resource",
        "//utils:status_macros",
    ],
)
