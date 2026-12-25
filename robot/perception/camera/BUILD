load("@rules_cc//cc:defs.bzl", "cc_library", "cc_test")

exports_files(["cv_camera.cc"])

config_setting(
    name = "with_libcamera",
    define_values = {"enable_libcamera": "true"},
    visibility = ["//visibility:public"],
)

cc_library(
    name = "cv_camera",
    srcs = ["cv_camera.cc"],
    hdrs = ["cv_camera.h"],
    visibility = ["//visibility:public"],
    deps = [
        "//robot/perception/interfaces:camera_interface",
        "//robot/perception/proto:perception_cc_proto",
        "//robot/perception/proto:perception_packet_cc_proto",
        "@abseil-cpp//absl/status:status",
        "@abseil-cpp//absl/status:statusor",
        "@glog",
        "@local_deps//:core",
        "@local_deps//:imgcodecs",
        "@local_deps//:videoio",
    ],
)

cc_test(
    name = "cv_camera_test",
    srcs = ["cv_camera_test.cc"],
    deps = [
        ":cv_camera",
        "//robot/perception/proto:perception_cc_proto",
        "@googletest//:gtest_main",
        "@local_deps//:videoio",
    ],
)

cc_library(
    name = "libcamera_camera",
    srcs = select({
        ":with_libcamera": ["libcamera_camera.cc"],
        "//conditions:default": [],
    }),
    hdrs = select({
        ":with_libcamera": ["libcamera_camera.h"],
        "//conditions:default": [],
    }),
    defines = select({
        ":with_libcamera": ["JOSHUA_ENABLE_LIBCAMERA"],
        "//conditions:default": [],
    }),
    visibility = ["//visibility:public"],
    deps = select({
        ":with_libcamera": [
            "//robot/perception/interfaces:camera_interface",
            "//robot/perception/proto:perception_cc_proto",
            "//robot/perception/proto:perception_packet_cc_proto",
            "@abseil-cpp//absl/status:status",
            "@abseil-cpp//absl/status:statusor",
            "@abseil-cpp//absl/strings",
            "@glog",
            "@local_deps//:libcamera",
        ],
        "//conditions:default": [],
    }),
)

cc_test(
    name = "libcamera_camera_test",
    srcs = ["libcamera_camera_test.cc"],
    target_compatible_with = select({
        ":with_libcamera": [],
        "//conditions:default": ["@platforms//:incompatible"],
    }),
    deps = [
        ":libcamera_camera",
        "//robot/perception/proto:perception_cc_proto",
        "@abseil-cpp//absl/status:status",
        "@googletest//:gtest_main",
    ],
)
