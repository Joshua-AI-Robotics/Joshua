# System ROS2 rules (using system-installed ROS2 libraries)
load("@rules_python//python:defs.bzl", "py_library")
load("//:requirements.bzl", "requirement")
load("//:system_ros2_rules.bzl", "ros2_cpp_binary", "ros2_cpp_library", "ros2_cpp_test", "ros2_py_binary")

package(default_visibility = ["//visibility:public"])

cc_library(
    name = "logging",
    srcs = ["logging.cc"],
    hdrs = ["logging.h"],
    deps = [
        "//config/proto:config_cc_proto",
        "@glog",
        "@ros2_deps//:rclcpp",
        "@ros2_deps//:rcutils",
    ],
)

cc_library(
    name = "node_runner",
    hdrs = ["node_runner.h"],
    data = [
        "//config/config_preset:config_presets",
    ],
    deps = [
        "//config:config_utils",
        "//config:validation",
        "//config/proto:config_cc_proto",
        "//robot/board/factory:board_factory",
        "//robot/comm/factory:comm_factory",
        "//ros2:logging",
        "//utils:joshua_runtime",
        "//utils:robot_time",
        "//utils:scope_exit",
        "@ros2_deps//:cpp_std_msgs",
        "@ros2_deps//:rclcpp",
    ],
)

py_library(
    name = "node_runner_py",
    srcs = [
        "node_runner.py",
    ],
    visibility = ["//visibility:public"],
    deps = [
        "//config/proto:config_py_proto",
        "//ros2/proto:trajectory_py_proto",
        "//ros2/utils:ros_python_paths_py",
        # rclpy is provided by the selected Docker image's ROS2 installation.
    ] + requirement("protobuf") + requirement("PyYAML"),
)

py_library(
    name = "ros2_type_resolver",
    srcs = [
        "ros2_type_resolver.py",
    ],
    visibility = ["//visibility:public"],
    deps = [
        "//ros2/proto:ros2_data_type_py_proto",
    ],
)

ros2_py_binary(
    name = "inference",
    srcs = [
        "inference.py",
    ],
    data = [
        "//ai/inference:inference_launcher",
        "//ai/models:manifests",
        "//ai/models:sources",
        "//config/config_preset:config_presets",
    ],
    main = "inference.py",
    set_up_ament = True,
    visibility = ["//visibility:public"],
    deps = [
        "//ai/inference:inference_launcher",
        "//config/proto:config_py_proto",
        "//ros2:node_runner_py",
        "//ros2/proto:trajectory_py_proto",
    ] + requirement("numpy") + requirement("protobuf") + requirement("PyYAML"),
    # rclpy is provided by the selected Docker image's ROS2 installation.
)

py_library(
    name = "image_converter",
    srcs = [
        "image_converter.py",
    ],
    visibility = ["//visibility:public"],
    deps = [
    ] + requirement("numpy"),
)

_CAMERA_PUBLISHER_DEPS = [
    ":acquisition_schedule",
    ":observation_publisher",
    "//utils:scope_exit",
    "//utils:status_macros",
    "//config/proto:config_cc_proto",
    "//robot/perception/factory:perception_factory",
    "//robot/perception/proto:perception_packet_cc_proto",
    "//ros2:logging",
    "//ros2:node_runner",
    "//ros2/proto:node_cc_proto",
    "//ros2/utils:packet_parser",
    "//ros2/utils:qos_setting",
    "//ros2/utils:robot_time_conversion",
    "//ros2/utils:robot_timer",
    "@ros2_deps//:cpp_sensor_msgs",
    "@ros2_deps//:cpp_std_msgs",
    "@ros2_deps//:rclcpp",
]

ros2_cpp_binary(
    name = "camera_publisher",
    srcs = ["camera_publisher.cc"],
    data = [
        "//config/config_preset:config_presets",
    ],
    set_up_ament = True,
    deps = _CAMERA_PUBLISHER_DEPS,
)

ros2_cpp_library(
    name = "camera_publisher_test_source",
    testonly = True,
    textual_hdrs = ["camera_publisher.cc"],
    visibility = ["//ros2:__pkg__"],
    deps = _CAMERA_PUBLISHER_DEPS,
)

ros2_cpp_test(
    name = "camera_publisher_test",
    srcs = ["camera_publisher_test.cc"],
    deps = [
        ":camera_publisher_test_source",
        "@googletest//:gtest_main",
    ],
)

_POSITION_PUBLISHER_DEPS = [
    ":acquisition_schedule",
    ":observation_publisher",
    "//utils:scope_exit",
    "//utils:status_macros",
    "//config/proto:config_cc_proto",
    "//robot/perception/factory:perception_factory",
    "//ros2:logging",
    "//ros2:node_runner",
    "//ros2/utils:packet_parser",
    "//ros2/utils:qos_setting",
    "//ros2/utils:robot_timer",
    "@ros2_deps//:rclcpp",
]

ros2_cpp_binary(
    name = "position_publisher",
    srcs = ["position_publisher.cc"],
    data = [
        "//config/config_preset:config_presets",
    ],
    set_up_ament = True,
    deps = _POSITION_PUBLISHER_DEPS,
)

ros2_cpp_library(
    name = "position_publisher_test_source",
    testonly = True,
    textual_hdrs = ["position_publisher.cc"],
    visibility = ["//ros2:__pkg__"],
    deps = _POSITION_PUBLISHER_DEPS,
)

_LIDAR_PUBLISHER_DEPS = [
    ":acquisition_schedule",
    ":observation_publisher",
    "//utils:scope_exit",
    "//utils:status_macros",
    "//config/proto:config_cc_proto",
    "//robot/perception/factory:perception_factory",
    "//robot/perception/proto:perception_cc_proto",
    "//robot/perception/proto:perception_packet_cc_proto",
    "//ros2:logging",
    "//ros2:node_runner",
    "//ros2/proto:node_cc_proto",
    "//ros2/utils:packet_parser",
    "//ros2/utils:qos_setting",
    "//ros2/utils:robot_time_conversion",
    "//ros2/utils:robot_timer",
    "@ros2_deps//:cpp_sensor_msgs",
    "@ros2_deps//:cpp_std_msgs",
    "@ros2_deps//:rclcpp",
]

ros2_cpp_binary(
    name = "lidar_publisher",
    srcs = ["lidar_publisher.cc"],
    data = [
        "//config/config_preset:config_presets",
    ],
    set_up_ament = True,
    deps = _LIDAR_PUBLISHER_DEPS,
)

ros2_cpp_library(
    name = "lidar_publisher_test_source",
    testonly = True,
    textual_hdrs = ["lidar_publisher.cc"],
    visibility = ["//ros2:__pkg__"],
    deps = _LIDAR_PUBLISHER_DEPS,
)

_ACTUATOR_SUBSCRIBER_DEPS = [
    "//config/proto:config_cc_proto",
    "//ros2:logging",
    "//ros2:node_runner",
    "//ros2/utils:actuator_commands",
    "@ros2_deps//:rclcpp",
]

ros2_cpp_binary(
    name = "actuator_subscriber",
    srcs = ["actuator_subscriber.cc"],
    data = ["//config/config_preset:config_presets"],
    set_up_ament = True,
    deps = _ACTUATOR_SUBSCRIBER_DEPS,
)

ros2_cpp_library(
    name = "actuator_subscriber_test_source",
    testonly = True,
    textual_hdrs = ["actuator_subscriber.cc"],
    visibility = [
        "//robot/board/joshua_wire:__pkg__",
        "//ros2:__pkg__",
    ],
    deps = _ACTUATOR_SUBSCRIBER_DEPS,
)

_BOARD_PUBSUB_DEPS = [
    ":acquisition_schedule",
    "//utils:scope_exit",
    "//utils:status_macros",
    ":logging",
    ":node_runner",
    ":observation_publisher",
    "//config/proto:config_cc_proto",
    "//ros2/utils:actuator_commands",
    "//robot/board/factory:board_factory",
    "//robot/perception/factory:perception_factory",
    "//ros2/utils:packet_parser",
    "//ros2/utils:qos_setting",
    "@abseil-cpp//absl/status:status",
    "@glog",
    "@ros2_deps//:cpp_std_msgs",
    "@ros2_deps//:cpp_std_srvs",
    "@ros2_deps//:rclcpp",
]

ros2_cpp_library(
    name = "board_pubsub_test_source",
    testonly = True,
    textual_hdrs = ["board_pubsub.cc"],
    visibility = [
        "//robot/board/joshua_wire:__pkg__",
        "//ros2:__pkg__",
    ],
    deps = _BOARD_PUBSUB_DEPS,
)

ros2_cpp_test(
    name = "board_pubsub_stop_test",
    srcs = ["board_pubsub_stop_test.cc"],
    deps = [
        ":board_pubsub_test_source",
        "//config/proto:config_cc_proto",
        "//robot/board/interfaces:board_interfaces",
        "@abseil-cpp//absl/status:status",
        "@googletest//:gtest_main",
        "@ros2_deps//:cpp_std_srvs",
        "@ros2_deps//:rclcpp",
    ],
)

ros2_cpp_binary(
    name = "trajectory_publisher",
    srcs = ["trajectory_publisher.cc"],
    data = ["//config/config_preset:config_presets"],
    set_up_ament = True,
    deps = [
        ":node_runner",
        "//config/proto:config_cc_proto",
        "//robot/action/proto:action_packet_cc_proto",
        "//ros2/proto:node_cc_proto",
        "//ros2/proto:ros2_data_type_cc_proto",
        "//ros2/utils:packet_parser",
        "//ros2/utils:qos_setting",
        "//ros2/utils:robot_time_conversion",
        "@ros2_deps//:cpp_sensor_msgs",
        "@ros2_deps//:cpp_std_msgs",
        "@ros2_deps//:rclcpp",
    ],
)

ros2_cpp_test(
    name = "trajectory_publisher_test",
    srcs = [
        "trajectory_publisher.cc",
        "trajectory_publisher_test.cc",
    ],
    defines = ["JOSHUA_NODE_TEST"],
    deps = [
        ":node_runner",
        "//config/proto:config_cc_proto",
        "//robot/action/proto:action_packet_cc_proto",
        "//ros2/proto:node_cc_proto",
        "//ros2/proto:ros2_data_type_cc_proto",
        "//ros2/utils:packet_parser",
        "//ros2/utils:qos_setting",
        "//ros2/utils:robot_time_conversion",
        "@googletest//:gtest_main",
        "@ros2_deps//:cpp_sensor_msgs",
        "@ros2_deps//:cpp_std_msgs",
        "@ros2_deps//:rclcpp",
    ],
)

ros2_py_binary(
    name = "data_subscriber",
    srcs = [
        "data_subscriber.py",
    ],
    data = [
        "//config/config_preset:config_presets",
    ],
    main = "data_subscriber.py",
    set_up_ament = True,
    deps = [
        "//ai/train:data_store",
        "//config/proto:config_py_proto",
        "//ros2:node_runner_py",
        "//ros2:ros2_type_resolver",
        "//ros2/proto:node_py_proto",
        "//ros2/proto:trajectory_py_proto",
        "//ros2/utils:qos_setting_py",
        # Note: rclpy and std_msgs are available via system Python when ROS2 is sourced
    ] + requirement("protobuf"),
)

genrule(
    name = "ros2_node_wrapper",
    srcs = ["ros2_node_wrapper_template.sh"],
    outs = ["ros2_node_wrapper.sh"],
    cmd = "cp $< $@ && chmod +x $@",
    visibility = ["//visibility:public"],
)

cc_test(
    name = "node_runner_test",
    srcs = ["node_runner_test.cc"],
    deps = [
        ":node_runner",
        "//config/proto:config_cc_proto",
        "@googletest//:gtest_main",
        "@ros2_deps//:rclcpp",
    ],
)

cc_test(
    name = "logging_test",
    srcs = ["logging_test.cc"],
    deps = [
        ":logging",
        "//config/proto:config_cc_proto",
        "@glog",
        "@googletest//:gtest_main",
        "@ros2_deps//:rclcpp",
        "@ros2_deps//:rcutils",
    ],
)

ros2_cpp_binary(
    name = "audio_publisher",
    srcs = ["audio_publisher.cc"],
    deps = [
        ":observation_publisher",
        "//config/proto:config_cc_proto",
        "//robot/perception/audio:audio_capture",
        "//robot/perception/factory:perception_factory",
        "//ros2:logging",
        "//ros2:node_runner",
        "//ros2/utils:qos_setting",
        "//ros2/utils:robot_timer",
        "@ros2_deps//:cpp_std_msgs",
    ],
)

ros2_cpp_binary(
    name = "board_pubsub",
    srcs = ["board_pubsub.cc"],
    data = ["//config/config_preset:config_presets"],
    set_up_ament = True,
    deps = _BOARD_PUBSUB_DEPS,
)

cc_test(
    name = "board_pubsub_test",
    srcs = ["board_pubsub_test.cc"],
    deps = [
        ":board_pubsub_test_source",
        "//robot/comm/factory:comm_factory",
        "//robot/comm/testing:fake_caller_sized_message_transport",
        "@googletest//:gtest_main",
        "@protobuf",
        "@ros2_deps//:cpp_sensor_msgs",
    ],
)

cc_library(
    name = "acquisition_schedule",
    hdrs = ["acquisition_schedule.h"],
    deps = [
        "//robot/perception/proto:perception_cc_proto",
        "//ros2/utils:robot_timer",
    ],
)

cc_library(
    name = "observation_publisher",
    hdrs = ["observation_publisher.h"],
    deps = [
        ":logging",
        "//config/proto:config_cc_proto",
        "//robot/perception/interfaces:observation_source",
        "//ros2/utils:packet_parser",
        "//ros2/utils:qos_setting",
        "//ros2/utils:robot_time_conversion",
        "//ros2/utils:robot_timer",
        "//utils:status_macros",
        "@ros2_deps//:cpp_sensor_msgs",
        "@ros2_deps//:cpp_std_msgs",
        "@ros2_deps//:rclcpp",
    ],
)

ros2_cpp_test(
    name = "perception_nodes_test",
    srcs = ["perception_nodes_test.cc"],
    deps = [
        ":board_pubsub_test_source",
        ":camera_publisher_test_source",
        ":lidar_publisher_test_source",
        ":position_publisher_test_source",
        "@googletest//:gtest_main",
    ],
)

ros2_cpp_test(
    name = "perception_shutdown_test",
    srcs = ["perception_shutdown_test.cc"],
    deps = [
        ":camera_publisher_test_source",
        "//launcher/node_manager",
        "@googletest//:gtest",
    ],
)

ros2_cpp_test(
    name = "actuator_subscriber_test",
    srcs = ["actuator_subscriber_test.cc"],
    deps = [
        ":actuator_subscriber_test_source",
        "//config:validation",
        "//config/proto:config_cc_proto",
        "//robot/board/factory:board_factory",
        "//robot/board/interfaces:board_interfaces",
        "@abseil-cpp//absl/status:status",
        "@googletest//:gtest_main",
        "@ros2_deps//:cpp_std_msgs",
        "@ros2_deps//:cpp_std_srvs",
        "@ros2_deps//:rclcpp",
    ],
)
