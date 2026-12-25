import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

BINARY = (
    Path(os.environ["TEST_SRCDIR"])
    / os.environ["TEST_WORKSPACE"]
    / "config/joshua_validate_config"
)
FIELDS = {
    "schema_version",
    "scope",
    "config_path",
    "stage",
    "result",
    "status_code",
    "message",
    "limitations",
}


class ValidationCliTest(unittest.TestCase):
    def run_validator(self, *args, input_path=None):
        completed = subprocess.run([str(BINARY), *args], capture_output=True)
        if input_path is None:
            return completed, None
        self.assertEqual(completed.stdout.count(b"\n"), 1)
        report = json.loads(completed.stdout)
        self.assertEqual(set(report), FIELDS)
        self.assertEqual(report["config_path"], str(input_path))
        self.assertEqual(report["scope"], "config_integrity")
        self.assertEqual(report["schema_version"], 1)
        return completed, report

    def test_empty_and_malformed(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.pbtxt"
            path.write_text("")
            process, report = self.run_validator("--config", str(path), input_path=path)
            self.assertEqual(process.returncode, 0)
            self.assertEqual(
                (report["stage"], report["result"], report["status_code"]),
                ("integrity", "valid", "OK"),
            )
            path.write_text("unknown_field: 1")
            process, report = self.run_validator("--config", str(path), input_path=path)
            self.assertEqual(process.returncode, 1)
            self.assertEqual((report["stage"], report["result"]), ("load", "invalid"))

    def test_retired_policy_fields_point_to_named_replay(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "policy.pbtxt"
            for name in ("motor_policy", "named_action_policy"):
                for field in (
                    f"{name} {{ requirements {{ version: 1 }} }}",
                    f"{name}: < requirements {{ version: 0 }} >",
                    f"action_policy {{ named {{}} }} {name} {{}}",
                ):
                    with self.subTest(field=field):
                        path.write_text(f"ai {{ {field} }}")
                        process, report = self.run_validator(
                            "--config", str(path), input_path=path
                        )
                        self.assertEqual(process.returncode, 1)
                        self.assertEqual(report["stage"], "load")
                        self.assertEqual(report["status_code"], "INVALID_ARGUMENT")
                        self.assertIn(
                            f"Replace ai.{name} with ai.action_policy.named",
                            report["message"],
                        )
                path.write_text(f"ai {{ models {{ {name} {{}} }} }}")
                process, report = self.run_validator(
                    "--config", str(path), input_path=path
                )
                self.assertEqual((process.returncode, report["stage"]), (1, "load"))
                self.assertIn(name, report["message"])
                self.assertNotIn("ai.action_policy.named", report["message"])
                path.write_text(f'ai {{}} # {name} {{}}\ngeneral {{ name: "{name}" }}')
                process, report = self.run_validator(
                    "--config", str(path), input_path=path
                )
                self.assertEqual(process.returncode, 0)
                self.assertEqual(report["result"], "valid")

    def test_esp32_pwm_frequency_respects_native_resolution(self):
        preset = BINARY.parent / "config_preset/example/esp32_peripherals.pbtxt"
        source = preset.read_text()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "esp32.pbtxt"
            for frequency, expected in [(1000, 0), (19531, 0), (19532, 1), (100000, 1)]:
                with self.subTest(frequency=frequency):
                    path.write_text(
                        source.replace(
                            "frequency_hz: 1000 initial_duty_cycle",
                            f"frequency_hz: {frequency} initial_duty_cycle",
                            1,
                        )
                    )
                    process, report = self.run_validator(
                        "--config", str(path), input_path=path
                    )
                    self.assertEqual(process.returncode, expected, report)

    def test_camera_pixel_format_is_checked_before_launch(self):
        config = """robot { perceptions { single_perceptions {
          sensor_name: "camera" sensor_type: IMAGE
          node { id: 1 node_type: CAMERA_PUBLISHER }
          opencv_config { id: 0 width: 640 height: 480 fps: 30 FORMAT }
        } } }"""
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "camera.pbtxt"
            for pixel_format in (None, "", "MJP", "MJPG-extra", "MJPG", "YUYV"):
                with self.subTest(pixel_format=pixel_format):
                    field = "" if pixel_format is None else f'fourcc: "{pixel_format}"'
                    path.write_text(config.replace("FORMAT", field))
                    process, report = self.run_validator(
                        "--config", str(path), input_path=path
                    )
                    expected = (
                        (0, "integrity", "valid", "OK")
                        if pixel_format in ("MJPG", "YUYV")
                        else (1, "integrity", "invalid", "INVALID_ARGUMENT")
                    )
                    self.assertEqual(
                        (
                            process.returncode,
                            report["stage"],
                            report["result"],
                            report["status_code"],
                        ),
                        expected,
                    )
                    if process.returncode:
                        self.assertIn("opencv_config.fourcc", report["message"])

    def test_parser_detail_is_bounded_and_has_public_location(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "bad.pbtxt"
            path.write_text("\nunknown_field: 1\n")
            process, report = self.run_validator("--config", str(path), input_path=path)
            self.assertEqual((process.returncode, report["stage"]), (1, "load"))
            self.assertIn("line 2, column 1", report["message"])
            self.assertIn("unknown_field", report["message"])
            self.assertNotIn("/proc/self/fd", report["message"])
            self.assertLessEqual(len(report["message"].encode()), 8192)

    def test_root_descriptor_mode_confines_relative_request(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "root"
            root.mkdir()
            (root / "inside").mkdir()
            (root / "inside/config.pbtxt").write_text("")
            (root / "link.pbtxt").symlink_to(root / "inside/config.pbtxt")
            outside = Path(temp) / "outside.pbtxt"
            outside.write_text("unknown_field: 1")
            (root / "escape.pbtxt").symlink_to(outside)
            fd = os.open(root, os.O_PATH | os.O_DIRECTORY)
            try:

                def run(reference):
                    process = subprocess.run(
                        [
                            str(BINARY),
                            "--config-root-fd",
                            str(fd),
                            "--config",
                            reference,
                        ],
                        pass_fds=(fd,),
                        capture_output=True,
                    )
                    return process, json.loads(process.stdout)

                valid, report = run("inside/config.pbtxt")
                self.assertEqual(
                    (valid.returncode, report["config_path"], report["result"]),
                    (0, "inside/config.pbtxt", "valid"),
                )
                for reference in (
                    "link.pbtxt",
                    "escape.pbtxt",
                    "../outside.pbtxt",
                    "/etc/passwd",
                    "inside/./config.pbtxt",
                ):
                    with self.subTest(reference=reference):
                        process, report = run(reference)
                        self.assertEqual(
                            (
                                process.returncode,
                                report["stage"],
                                report["status_code"],
                            ),
                            (1, "input", "INVALID_ARGUMENT"),
                        )
            finally:
                os.close(fd)

    def test_root_mode_rejects_filesystem_hazards_and_preserves_pinned_root(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "root"
            root.mkdir()
            (root / "nested").mkdir()
            (root / "nested/valid.pbtxt").write_text("")
            (root / "dir_link").symlink_to(root / "nested", target_is_directory=True)
            os.mkfifo(root / "pipe.pbtxt")
            fd = os.open(root, os.O_PATH | os.O_DIRECTORY)
            try:

                def check(reference):
                    process = subprocess.run(
                        [
                            str(BINARY),
                            "--config-root-fd",
                            str(fd),
                            "--config",
                            reference,
                        ],
                        pass_fds=(fd,),
                        capture_output=True,
                    )
                    return process, json.loads(process.stdout)

                for reference, status in (
                    ("dir_link/valid.pbtxt", "INVALID_ARGUMENT"),
                    ("pipe.pbtxt", "INVALID_ARGUMENT"),
                    ("nested", "INVALID_ARGUMENT"),
                    ("missing.pbtxt", "NOT_FOUND"),
                    ("x" * 300, "INVALID_ARGUMENT"),
                ):
                    with self.subTest(reference=reference[:30]):
                        process, report = check(reference)
                        self.assertEqual(
                            (
                                process.returncode,
                                report["stage"],
                                report["status_code"],
                            ),
                            (1, "input", status),
                        )
                root.rename(Path(temp) / "original")
                root.mkdir()
                (root / "nested").mkdir()
                (root / "nested/valid.pbtxt").write_text("unknown_field: 1")
                process, report = check("nested/valid.pbtxt")
                self.assertEqual((process.returncode, report["result"]), (0, "valid"))
            finally:
                os.close(fd)

    def test_parser_detail_truncates_long_input_derived_error(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "long.pbtxt"
            path.write_text("unknown_" + "x" * 12000 + ": 1")
            process, report = self.run_validator("--config", str(path), input_path=path)
            self.assertEqual((process.returncode, report["stage"]), (1, "load"))
            self.assertIn("line 1, column 1", report["message"])
            self.assertIn("[truncated]", report["message"])
            self.assertLessEqual(len(report["message"].encode("utf-8")), 8192)
            self.assertEqual(process.stdout.count(b"\n"), 1)
            self.assertNotIn("/proc/self/fd", report["message"])

    def test_missing_and_nonregular_inputs(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "missing.pbtxt"
            process, report = self.run_validator("--config", str(path), input_path=path)
            self.assertEqual(
                (process.returncode, report["stage"], report["result"]),
                (1, "input", "not_run"),
            )
            process, report = self.run_validator("--config", temp, input_path=temp)
            self.assertEqual((process.returncode, report["stage"]), (1, "input"))
            process, report = self.run_validator(
                "--config", "/dev/null", input_path="/dev/null"
            )
            self.assertEqual((process.returncode, report["stage"]), (1, "input"))
            process, report = self.run_validator(
                "--config", "/proc/self/cmdline", input_path="/proc/self/cmdline"
            )
            self.assertEqual((process.returncode, report["stage"]), (1, "input"))
            fifo = Path(temp) / "fifo"
            os.mkfifo(fifo)
            process, report = self.run_validator("--config", str(fifo), input_path=fifo)
            self.assertEqual((process.returncode, report["stage"]), (1, "input"))

    def test_usage_and_symlink(self):
        process, report = self.run_validator("--unknown")
        self.assertEqual(process.returncode, 2)
        self.assertEqual(json.loads(process.stdout)["stage"], "arguments")
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "target.pbtxt"
            target.write_text("")
            link = Path(temp) / "link.pbtxt"
            link.symlink_to(target)
            process, report = self.run_validator(
                "--config=" + str(link), input_path=link
            )
            self.assertEqual((process.returncode, report["result"]), (0, "valid"))

    def test_integrity_references_and_declared_nonexistent_device(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.pbtxt"
            path.write_text(
                """
robot {
  perceptions { single_perceptions {
    node { id: 1 node_type: POSITION_PUBLISHER }
    sensor_name: "joint"
    sensor_type: POSITION
    sts3215_encoder_config { board_name: "missing" channel: 1 }
  }}
}
""",
            )
            process, report = self.run_validator("--config", str(path), input_path=path)
            self.assertEqual(
                (
                    process.returncode,
                    report["stage"],
                    report["result"],
                    report["status_code"],
                ),
                (1, "integrity", "invalid", "NOT_FOUND"),
            )
            path.write_text(
                """
robot {
  perceptions { single_perceptions {
    node { id: 1 node_type: LIDAR_PUBLISHER }
    sensor_name: "scan"
    sensor_type: RANGE_SCAN
    lds01_config { comm {
      comm_type: SERIAL
      transport_type: BYTE_STREAM
      serial_config { port: "/dev/joshua-nonexistent-robot" baudrate: 230400 }
    }}
  }}
}
""",
            )
            process, report = self.run_validator("--config", str(path), input_path=path)
            self.assertEqual((process.returncode, report["result"]), (0, "valid"))

    def test_bus_conflict(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "conflict.pbtxt"
            path.write_text(
                """
robot {
  boards {
    name: "bus"
    board_type: FEETECH_BUS
    comm { comm_type: SERIAL transport_type: MESSAGE
      serial_config { port: "/dev/joshua-nonexistent-bus" baudrate: 1000000 }}
    channels { index: 1 drive: SERVO_BUS_UART servo_bus { servo_id: 1 }}
  }
  perceptions {
    single_perceptions {
      node { id: 1 node_type: POSITION_PUBLISHER }
      sensor_name: "one" sensor_type: POSITION
      sts3215_encoder_config { board_name: "bus" channel: 1 }
    }
    single_perceptions {
      node { id: 2 node_type: POSITION_PUBLISHER }
      sensor_name: "two" sensor_type: POSITION
      sts3215_encoder_config { board_name: "bus" channel: 1 }
    }
  }
}
""",
            )
            process, report = self.run_validator("--config", str(path), input_path=path)
            self.assertEqual(
                (process.returncode, report["stage"], report["status_code"]),
                (1, "integrity", "INVALID_ARGUMENT"),
            )

    def test_usage_invalid_utf8_and_stderr_only_diagnostics(self):
        for args in [(), ("--config",), ("--config=a", "--config=b"), ("--other",)]:
            with self.subTest(args=args):
                process, _ = self.run_validator(*args)
                self.assertEqual(
                    (process.returncode, json.loads(process.stdout)["stage"]),
                    (2, "arguments"),
                )
        invalid_fd, _ = self.run_validator(
            "--config-root-fd", "999999", "--config", "file.pbtxt"
        )
        self.assertEqual(invalid_fd.returncode, 2)
        self.assertEqual(json.loads(invalid_fd.stdout)["stage"], "arguments")
        help_result, _ = self.run_validator("--help")
        self.assertEqual(help_result.returncode, 0)
        self.assertIn(b"Usage:", help_result.stdout)
        bad_path = subprocess.run(
            [os.fsencode(str(BINARY)), b"--config", b"/tmp/\xff"], capture_output=True
        )
        self.assertEqual(
            (bad_path.returncode, json.loads(bad_path.stdout)["stage"]), (1, "input")
        )
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "bad.pbtxt"
            path.write_text("unknown_field: 1")
            process, _ = self.run_validator("--config", str(path), input_path=path)
            self.assertTrue(process.stderr)
            self.assertEqual(process.stdout.count(b"\n"), 1)

    def test_dependency_graph_excludes_runtime_and_hardware(self):
        graph = (
            (
                Path(os.environ["TEST_SRCDIR"])
                / os.environ["TEST_WORKSPACE"]
                / "config/validation_dependency_graph"
            )
            .read_text()
            .splitlines()
        )
        self.assertIn("//config:validation", graph)
        for label in graph:
            with self.subTest(label=label):
                self.assertFalse(
                    label.startswith(
                        (
                            "//launcher:",
                            "//launcher/",
                            "//firmware:",
                        )
                    )
                )
                if label.startswith("//firmware/"):
                    self.assertIn(
                        label,
                        {
                            "//firmware/common:joshua_wire_ethercat",
                            "//firmware/common:joshua_wire_ethercat.h",
                            "//firmware/common:joshua_wire_peripheral",
                            "//firmware/common:joshua_wire_peripheral.c",
                            "//firmware/common:joshua_wire_peripheral.h",
                            "//firmware/common:joshua_wire",
                            "//firmware/common:joshua_wire.c",
                            "//firmware/common:joshua_wire.h",
                            "//firmware/common:joshua_wire_commands",
                            "//firmware/common:joshua_wire_commands.c",
                            "//firmware/common:joshua_wire_commands.h",
                        },
                        "validator depends on firmware execution",
                    )
                if label.startswith("//simulation:"):
                    self.fail("validator depends on simulation runtime")
                if label.startswith("//robot/board/factory:"):
                    self.assertIn(
                        label,
                        {
                            "//robot/board/factory:board_resolver",
                            "//robot/board/factory:board_resolver.cc",
                            "//robot/board/factory:board_resolver.h",
                        },
                    )
                if label.startswith("//robot/board/joshua_wire:"):
                    self.assertIn(
                        label,
                        {
                            "//robot/board/joshua_wire:coordinator_policy",
                            "//robot/board/joshua_wire:coordinator_policy.h",
                            "//robot/board/joshua_wire:peripheral_codec",
                            "//robot/board/joshua_wire:peripheral_codec.cc",
                            "//robot/board/joshua_wire:peripheral_codec.h",
                        },
                        "validator depends on the MCU runtime coordinator",
                    )
                if label.startswith("//robot/comm/") and "/proto:" not in label:
                    # These helpers check protobuf fields without opening a bus.
                    # Keep the allowlist exact so transports remain excluded.
                    self.assertIn(
                        label,
                        {
                            "//robot/comm/factory:comm_config_validation",
                            "//robot/comm/linux_bus:bus_validation",
                            "//robot/comm/linux_bus:bus_validation.h",
                            "//robot/comm/factory:comm_config_validation.h",
                            "//robot/comm/serial:serial_config_validation",
                            "//robot/comm/serial:serial_config_validation.h",
                            "//robot/comm/serial:serial_device_identity",
                            "//robot/comm/serial:serial_device_identity.cc",
                            "//robot/comm/serial:serial_device_identity.h",
                            "//robot/comm/serial:serial_io_options",
                            "//robot/comm/serial:serial_io_options.h",
                            "//robot/comm/serial:serial_frame_options",
                            "//robot/comm/serial:serial_frame_options.h",
                        },
                        "validator depends on hardware communication implementation",
                    )
                if label.startswith("//robot/perception/") and "/proto:" not in label:
                    self.assertIn(
                        label,
                        {
                            "//robot/perception/audio:audio_config",
                            "//robot/perception/audio:audio_config.h",
                        },
                        "validator depends on perception implementation",
                    )
                if label.startswith("//robot/action/") and "/proto:" not in label:
                    self.fail("validator depends on action implementation")

    def test_size_boundary_and_escaping(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'a"\tconfig.pbtxt'
            path.write_bytes(b" " * (10 * 1024 * 1024))
            process, report = self.run_validator("--config", str(path), input_path=path)
            self.assertEqual((process.returncode, report["result"]), (0, "valid"))
            with path.open("ab") as stream:
                stream.write(b" ")
            process, report = self.run_validator("--config", str(path), input_path=path)
            self.assertEqual((process.returncode, report["stage"]), (1, "input"))
            self.assertEqual(process.stdout.count(b"\n"), 1)


if __name__ == "__main__":
    unittest.main()
