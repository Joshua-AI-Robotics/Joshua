load("@rules_cc//cc:defs.bzl", "cc_library", "cc_test")

cc_library(
    name = "cheeky_launcher_board",
    srcs = ["cheeky_launcher_board.cc"],
    hdrs = ["cheeky_launcher_board.h"],
    visibility = ["//visibility:public"],
    deps = [
        "//robot/board/interfaces:board_interfaces",
        "//robot/board/proto:board_cc_proto",
        "//robot/comm/factory:comm_factory",
        "//robot/comm/interfaces:message_transport",
        "//utils:status_macros",
        "@abseil-cpp//absl/status:status",
        "@abseil-cpp//absl/status:statusor",
        "@abseil-cpp//absl/strings",
    ],
)

cc_test(
    name = "cheeky_launcher_board_test",
    srcs = ["cheeky_launcher_board_test.cc"],
    deps = [
        ":cheeky_launcher_board",
        "//robot/board/proto:board_cc_proto",
        "//robot/comm/factory:comm_factory",
        "//robot/comm/proto:comm_cc_proto",
        "//robot/comm/testing:fake_transports",
        "@abseil-cpp//absl/status:status",
        "@googletest//:gtest_main",
    ],
)
