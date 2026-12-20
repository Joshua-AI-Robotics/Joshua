load("@rules_cc//cc:defs.bzl", "cc_library", "cc_test")

cc_library(
    name = "hidraw_transport",
    srcs = ["hidraw_transport.cc"],
    hdrs = ["hidraw_transport.h"],
    visibility = ["//robot/comm:__subpackages__"],
    deps = [
        "//robot/comm/interfaces:message_transport",
        "//robot/comm/proto:comm_cc_proto",
        "//utils:joshua_runtime",
        "@abseil-cpp//absl/status:status",
        "@abseil-cpp//absl/status:statusor",
        "@abseil-cpp//absl/strings",
        "@abseil-cpp//absl/types:span",
    ],
)

cc_test(
    name = "hidraw_transport_test",
    srcs = ["hidraw_transport_test.cc"],
    deps = [
        ":hidraw_transport",
        "//robot/comm/proto:comm_cc_proto",
        "@abseil-cpp//absl/status:status",
        "@googletest//:gtest_main",
    ],
)
