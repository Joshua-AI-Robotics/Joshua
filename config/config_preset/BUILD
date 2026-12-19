exports_files(
    ["example/decisions_tracking_simulation.pbtxt"],
    visibility = [
        "//tools/decisions:__pkg__",
        "//tools/mcp:__pkg__",
    ],
)

exports_files(
    ["example/decisions_tracking_hardware.pbtxt"],
    visibility = ["//tools/decisions:__pkg__"],
)

filegroup(
    name = "config_presets",
    srcs = glob(["**/*.pbtxt"]),
    visibility = ["//visibility:public"],
)

cc_test(
    name = "config_preset_validation_test",
    srcs = ["config_preset_validation_test.cc"],
    data = [":config_presets"],
    deps = [
        "//config:config_utils",
        "//config:validation",
        "@googletest//:gtest_main",
    ],
)
