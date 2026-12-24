"""Read-only runtime observation MCP contract and snapshot containment tests."""

import asyncio
import copy
import importlib.util
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from tools.mcp import inspection_server
from tools.mcp.snapshot_observer import SnapshotObserver

RUNFILES = Path(os.environ["TEST_SRCDIR"]) / os.environ["TEST_WORKSPACE"]
SERVER = RUNFILES / "tools/mcp/observation_server"
FIXTURE = RUNFILES / "launcher/node_manager/observation_fixture"


class ObservationContractTest(unittest.TestCase):
    def test_runtime_observer_interface_has_three_async_methods(self):
        spec = importlib.util.find_spec("tools.mcp.interfaces")
        self.assertIsNotNone(spec, "RuntimeObserver API is missing")
        import inspect

        from tools.mcp.interfaces import RuntimeObserver

        names = ("get_runtime_status", "get_recent_logs", "get_feedback")
        self.assertEqual(set(RuntimeObserver.__abstractmethods__), set(names))
        for name in names:
            self.assertTrue(inspect.iscoroutinefunction(getattr(RuntimeObserver, name)))


class ObservationServerOptionsTest(unittest.TestCase):
    def test_empty_camera_options_are_rejected_before_stdio(self):
        for args in (
            ["--ros-config", ""],
            ["--image-observer", "", "--camera-id", "", "--ros-config", ""],
        ):
            with self.subTest(args=args), patch.object(
                inspection_server, "run_stdio"
            ) as run:
                with self.assertRaises(SystemExit) as error:
                    inspection_server.main(["--config-root", ".", *args])
                self.assertEqual(error.exception.code, 2)
                run.assert_not_called()

    def test_config_root_alone_starts_without_camera(self):
        with patch.object(inspection_server, "run_stdio") as run:
            self.assertEqual(inspection_server.main(["--config-root", "."]), 0)
            run.assert_awaited_once()
            self.assertIsNone(run.await_args.args[1])


class ObservationServerCatalogTest(unittest.IsolatedAsyncioTestCase):
    async def test_default_catalog_exposes_only_runtime_observation_tools(self):
        params = StdioServerParameters(
            command=str(SERVER),
            args=[],
            env={"LD_LIBRARY_PATH": os.environ.get("LD_LIBRARY_PATH", "")},
        )
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                initialized = await client.initialize()
                self.assertEqual(initialized.serverInfo.name, "joshua-observation")
                tools = (await client.list_tools()).tools
                self.assertEqual(
                    {t.name for t in tools},
                    {"get_runtime_status", "get_recent_logs", "get_feedback"},
                )
                self.assertTrue(all(t.annotations.readOnlyHint for t in tools))
                self.assertTrue(all(t.outputSchema for t in tools))
                status = await client.call_tool("get_runtime_status", {})
                self.assertTrue(status.isError)
                self.assertEqual(status.structuredContent["status_code"], "UNAVAILABLE")
                for removed in (
                    "list_supported_components",
                    "list_supported_hardware",
                    "list_hardware_test_records",
                    "query_hardware_catalog",
                    "validate_config",
                    "list_devices",
                    "describe_device",
                    "\u6f22" * 12000,
                ):
                    result = await client.call_tool(removed, {})
                    self.assertTrue(result.isError, removed[:32])
                    self.assertIsNone(result.structuredContent, removed[:32])
                    raw_text = result.content[0].text
                    self.assertLessEqual(len(raw_text.encode("utf-8")), 65536)
                    payload = json.loads(raw_text)
                    self.assertEqual(
                        payload["status_code"], "INVALID_ARGUMENT", removed[:32]
                    )
                for name, args in (
                    ("get_recent_logs", {"min_level": []}),
                    ("get_feedback", {"sensor_id": []}),
                    ("get_feedback", {"sensor_id": ""}),
                    ("get_feedback", {"sensor_id": "bad\x00id"}),
                ):
                    result = await client.call_tool(name, args)
                    self.assertTrue(result.isError, (name, args))
                    self.assertEqual(
                        result.structuredContent["status_code"],
                        "INVALID_ARGUMENT",
                        (name, args),
                    )


class SnapshotBehaviorTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.reader = SnapshotObserver(self.directory.name)
        self.addAsyncCleanup(self.reader.aclose)
        self.fixture = await asyncio.create_subprocess_exec(
            str(FIXTURE),
            self.directory.name,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=None,
            env={**os.environ, "ROS_LOCALHOST_ONLY": "1", "ROS_DOMAIN_ID": "143"},
        )
        self.addAsyncCleanup(self.stop_fixture)
        await self.until(lambda r: r["data"].get("state") == "available")

    async def stop_fixture(self):
        if self.fixture.returncode is None:
            self.fixture.stdin.write(b"exit\n")
            await self.fixture.stdin.drain()
            try:
                await asyncio.wait_for(self.fixture.wait(), 3)
            except asyncio.TimeoutError:
                self.fixture.kill()
                await self.fixture.wait()

    async def mode(self, mode):
        self.fixture.stdin.write(mode.encode() + b"\n")
        await self.fixture.stdin.drain()

    async def until(self, predicate, timeout=8, read=None):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            result = await (read() if read else self.reader.get_feedback("encoder"))
            if predicate(result):
                return result
            await asyncio.sleep(0.05)
        self.fail(
            f"Observation condition timed out: status={result.get('status_code')}, "
            f"availability={result.get('availability')}, "
            f"state={result.get('data', {}).get('state')}; "
            f"fixture exit {self.fixture.returncode}"
        )

    async def test_real_ros_observer_snapshot_sdk_and_source_rejection(self):
        args = [
            "--observation-dir",
            self.directory.name,
        ]
        async with stdio_client(
            StdioServerParameters(
                command=str(SERVER),
                args=args,
                # The Docker entrypoint sources ROS; the SDK otherwise strips
                # its shared-library path from the server/helper environment.
                env={"LD_LIBRARY_PATH": os.environ.get("LD_LIBRARY_PATH", "")},
            )
        ) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                result = await client.call_tool(
                    "get_feedback", {"sensor_id": "encoder"}
                )
                self.assertFalse(result.isError, result)
                sample = result.structuredContent["data"]["sample"]
                self.assertEqual(sample["position"], 0.75)
                self.assertEqual(sample["units"], "radians")
                self.assertIn(len(sample["publisher_gid"]), (32, 48))
                self.assertEqual(sample["acquisition_freshness"], "unknown")
                result = await client.call_tool("get_runtime_status", {})
                self.assertEqual(
                    result.structuredContent["data"]["config"]["name"],
                    "observation-fixture",
                )
                await asyncio.sleep(0.2)
                result = await client.call_tool("get_recent_logs", {})
                self.assertTrue(result.structuredContent["data"]["entries"], result)
                self.assertEqual(
                    result.structuredContent["data"]["entries"][0][
                        "runtime_association"
                    ],
                    "runtime_association_unverified",
                )
                self.assertIn(
                    "한글", result.structuredContent["data"]["entries"][0]["message"]
                )
                result = await client.call_tool("get_recent_logs", {"min_level": []})
                self.assertEqual(
                    result.structuredContent["status_code"], "INVALID_ARGUMENT"
                )
        old = (await self.reader.get_feedback("encoder"))["data"]["sample"][
            "publisher_gid"
        ]
        await self.mode("restart_silent")
        await self.until(
            lambda r: r["data"].get("state") == "unavailable"
            and r["data"].get("sample") is None
        )
        await self.mode("normal")
        changed = await self.until(lambda r: r["data"].get("state") == "available")
        self.assertNotEqual(changed["data"]["sample"]["publisher_gid"], old)
        await self.mode("invalid")
        await self.until(lambda r: r["data"].get("state") == "invalid")
        await self.mode("ambiguous")
        await self.until(
            lambda r: r["data"].get("state") in {"ambiguous", "invalid"}
            and r["data"].get("sample") is None
        )
        await self.mode("wrong")
        await self.until(lambda r: r["data"].get("state") == "wrong_publisher")
        await self.mode("normal")
        await self.until(lambda r: r["data"].get("state") == "available")
        await self.mode("missing")
        await self.until(
            lambda r: r["data"].get("state") == "missing_publisher"
            and r["data"].get("sample") is None
        )

    async def test_gid_storage_sizes_are_bounded(self):
        await self.stop_fixture()
        path = Path(self.directory.name, "snapshot.json")
        original = json.loads(path.read_text())
        observed = original["feedback"]["sample"]["publisher_gid"]
        self.assertIn(len(observed), (32, 48))
        print(f"Observed ROS publisher GID: {len(observed) // 2} bytes")
        for gid in (observed[:32], observed.ljust(48, "0")):
            with self.subTest(valid_gid_length=len(gid)):
                snapshot = copy.deepcopy(original)
                snapshot["feedback"]["sample"]["publisher_gid"] = gid
                path.write_text(json.dumps(snapshot))
                result = await self.reader.get_feedback("encoder")
                self.assertEqual(result["status_code"], "OK", result)
                self.assertEqual(result["data"]["sample"]["publisher_gid"], gid)
        for gid in (
            "",
            "a" * 30,
            "a" * 34,
            "a" * 46,
            "a" * 50,
            "A" * 32,
            "g" * 48,
            None,
            [],
        ):
            with self.subTest(invalid_gid=gid):
                snapshot = copy.deepcopy(original)
                snapshot["feedback"]["sample"]["publisher_gid"] = gid
                path.write_text(json.dumps(snapshot))
                self.assertEqual(
                    (await self.reader.get_feedback("encoder"))["status_code"],
                    "DATA_LOSS",
                )

    async def test_untrusted_log_fields_preserve_status(self):
        for mode in ("bad_log", "bad_level"):
            before = await self.reader.get_runtime_status()
            dropped = (await self.reader.get_recent_logs())["data"]["dropped"]
            await self.mode(mode)
            await self.until(
                lambda r: r["status_code"] == "OK" and r["data"]["dropped"] > dropped,
                read=self.reader.get_recent_logs,
            )
            current = await self.reader.get_runtime_status()
            self.assertEqual(current["status_code"], "OK")
            self.assertGreater(
                current["snapshot_sequence"], before["snapshot_sequence"]
            )
            self.assertEqual(
                (await self.reader.get_feedback("encoder"))["data"]["state"],
                "available",
            )

    async def test_escaped_size_preserves_status(self):
        await self.mode("escaped_burst")
        # Wait for a full retained ring, including JSON escaping and process facts.
        await self.until(
            lambda r: r["data"].get("cursor", {}).get("sequence", 0) > 64,
            read=self.reader.get_recent_logs,
        )
        current = await self.reader.get_runtime_status()
        self.assertEqual(current["availability"], "fresh")
        self.assertLessEqual(
            Path(self.directory.name, "snapshot.json").stat().st_size, 65536
        )

    async def test_oversized_position_integer_returns_data_loss_for_each_tool(self):
        await self.stop_fixture()
        path = Path(self.directory.name, "snapshot.json")
        original = json.loads(path.read_text())
        for position in (10**400, -(10**400)):
            bad = copy.deepcopy(original)
            bad["feedback"]["sample"]["position"] = position
            path.write_text(json.dumps(bad))
            for operation, arguments in (
                (self.reader.get_runtime_status, ()),
                (self.reader.get_recent_logs, ()),
                (self.reader.get_feedback, ("encoder",)),
            ):
                with self.subTest(position_sign=position > 0, tool=operation.__name__):
                    report = await operation(*arguments)
                    self.assertEqual(report["status_code"], "DATA_LOSS")
                    self.assertEqual(report["availability"], "unavailable")
        path.write_text(json.dumps(original))
        self.assertEqual((await self.reader.get_runtime_status())["status_code"], "OK")

    async def test_snapshot_rejection_freshness_cursor_and_directory_pinning(self):
        await self.mode("burst")
        await self.until(
            lambda r: r["data"].get("retention_gap", 0) > 0,
            read=self.reader.get_recent_logs,
        )
        await self.stop_fixture()
        path = Path(self.directory.name, "snapshot.json")
        original = json.loads(path.read_text())
        self.assertLessEqual(path.stat().st_size, 65536)
        for key, val in (
            ("boot_id", "other-boot"),
            ("time_namespace", "time:[different]"),
            (
                "captured_boottime_ns",
                str(time.clock_gettime_ns(time.CLOCK_BOOTTIME) + 10**12),
            ),
            ("phase", "ready"),
            ("feedback", []),
            ("processes", {}),
        ):
            bad = copy.deepcopy(original)
            bad[key] = val
            path.write_text(json.dumps(bad))
            self.assertEqual(
                (await self.reader.get_runtime_status())["status_code"],
                "DATA_LOSS",
                key,
            )
        path.write_text(json.dumps(original))
        logs = await self.reader.get_recent_logs(limit=1)
        self.assertEqual(len(logs["data"]["entries"]), 1)
        self.assertGreater(logs["data"]["retention_gap"], 0)
        first = logs["data"]["entries"][0]["sequence"]
        second = await self.reader.get_recent_logs(logs["data"]["cursor"], limit=1)
        self.assertEqual(second["data"]["entries"][0]["sequence"], first + 1)
        filtered = await self.reader.get_recent_logs(min_level="FATAL")
        self.assertEqual(
            filtered["data"]["cursor"]["sequence"], original["logs"]["latest_sequence"]
        )
        future = await self.reader.get_recent_logs(
            {
                "instance_id": original["instance_id"],
                "sequence": original["logs"]["latest_sequence"] + 1,
            }
        )
        self.assertEqual(future["status_code"], "INVALID_ARGUMENT")
        reset = await self.reader.get_recent_logs(
            {"instance_id": "previous-run", "sequence": 999999}
        )
        self.assertTrue(reset["data"]["cursor_reset"])
        # Default 3.0s freshness threshold keeps a 2.5s snapshot fresh.
        async with stdio_client(
            StdioServerParameters(
                command=str(SERVER),
                args=["--observation-dir", self.directory.name],
                env={"LD_LIBRARY_PATH": os.environ.get("LD_LIBRARY_PATH", "")},
            )
        ) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                mid_age = copy.deepcopy(original)
                mid_age["captured_boottime_ns"] = str(
                    time.clock_gettime_ns(time.CLOCK_BOOTTIME) - 2_500_000_000
                )
                for entry in mid_age["logs"]["entries"]:
                    entry["receipt_boottime_ns"] = mid_age["captured_boottime_ns"]
                mid_age["feedback"]["sample"]["receipt_boottime_ns"] = mid_age[
                    "captured_boottime_ns"
                ]
                path.write_text(json.dumps(mid_age))
                mid = await client.call_tool("get_runtime_status", {})
                self.assertEqual(mid.structuredContent["availability"], "fresh")
        stale = copy.deepcopy(original)
        stale["captured_boottime_ns"] = str(
            time.clock_gettime_ns(time.CLOCK_BOOTTIME) - 4_000_000_000
        )
        # Source receipt times must remain internally ordered.
        for entry in stale["logs"]["entries"]:
            entry["receipt_boottime_ns"] = stale["captured_boottime_ns"]
        stale["feedback"]["sample"]["receipt_boottime_ns"] = stale[
            "captured_boottime_ns"
        ]
        path.write_text(json.dumps(stale))
        self.assertEqual(
            (await self.reader.get_runtime_status())["availability"], "stale"
        )
        self.assertEqual(
            (await self.reader.get_feedback("encoder"))["data"]["state"], "stale"
        )
        malformed = [
            ("observation", "state", "ready"),
            ("observation", "error", []),
            ("feedback", "state", "ready"),
            ("feedback", "source", []),
            ("logs", "entries", {}),
            ("logs", "latest_sequence", []),
            ("config", "source", {}),
        ]
        for outer, key, value in malformed:
            bad = copy.deepcopy(original)
            bad[outer][key] = value
            path.write_text(json.dumps(bad))
            self.assertEqual(
                (await self.reader.get_runtime_status())["status_code"],
                "DATA_LOSS",
                (outer, key),
            )
        bad = copy.deepcopy(original)
        bad["feedback"]["sample"]["position"] = []
        path.write_text(json.dumps(bad))
        self.assertEqual(
            (await self.reader.get_runtime_status())["status_code"], "DATA_LOSS"
        )
        path.write_text(json.dumps(original))
        path.chmod(0o644)
        self.assertEqual(
            (await self.reader.get_runtime_status())["status_code"], "DATA_LOSS"
        )
        path.chmod(0o600)
        link = path.with_name("hardlink")
        link.hardlink_to(path)
        self.assertEqual(
            (await self.reader.get_runtime_status())["status_code"], "DATA_LOSS"
        )
        link.unlink()
        path.write_text("x" * 65537)
        self.assertEqual(
            (await self.reader.get_runtime_status())["status_code"], "DATA_LOSS"
        )
        path.unlink()
        path.symlink_to("/etc/passwd")
        self.assertEqual(
            (await self.reader.get_runtime_status())["status_code"], "DATA_LOSS"
        )
        path.unlink()
        os.mkfifo(path)
        self.assertEqual(
            (await self.reader.get_runtime_status())["status_code"], "DATA_LOSS"
        )
        path.unlink()
        path.write_text(json.dumps(original))
        path.chmod(0o600)
        renamed = self.directory.name + "-renamed"
        os.rename(self.directory.name, renamed)
        os.mkdir(self.directory.name, 0o700)
        try:
            self.assertEqual(
                (await self.reader.get_runtime_status())["instance_id"],
                original["instance_id"],
            )
        finally:
            os.rmdir(self.directory.name)
            os.rename(renamed, self.directory.name)


class ObservationContainmentTest(unittest.IsolatedAsyncioTestCase):
    async def test_init_failure_and_output_failure_still_reap_fake_child(self):
        for fail_init in (True, False):
            with self.subTest(
                fail_init=fail_init
            ), tempfile.TemporaryDirectory() as directory:
                reader = SnapshotObserver(directory)
                try:
                    process = await asyncio.create_subprocess_exec(
                        str(FIXTURE),
                        directory,
                        *(["fail_init"] if fail_init else []),
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL,
                        env={
                            **os.environ,
                            "ROS_LOCALHOST_ONLY": "1",
                            "ROS_DOMAIN_ID": "144",
                        },
                    )
                    try:
                        if not fail_init:
                            process.stdin.write(b"block_output\n")
                            await process.stdin.drain()
                        self.assertEqual(
                            await asyncio.wait_for(process.stdout.readline(), 6),
                            b"REAPED\n",
                        )
                        self.assertIsNone(process.returncode)
                        if not fail_init:
                            self.assertTrue(Path(directory, "snapshot.json").is_dir())
                            process.stdin.write(b"restore_output\n")
                            await process.stdin.drain()
                        end = time.monotonic() + 6
                        while time.monotonic() < end:
                            result = await reader.get_runtime_status()
                            if result["data"].get("exits"):
                                break
                            await asyncio.sleep(0.05)
                        self.assertEqual(result["data"]["processes"], [])
                        self.assertEqual(result["data"]["exits"][0]["exit_code"], 0)
                        if fail_init:
                            self.assertEqual(
                                result["data"]["observation"]["state"], "disabled"
                            )
                            feedback = await reader.get_feedback("encoder")
                            self.assertEqual(feedback["data"]["state"], "unavailable")
                            self.assertIsNone(feedback["data"]["sample"])
                        process.stdin.write(b"exit\n")
                        await process.stdin.drain()
                        self.assertEqual(await asyncio.wait_for(process.wait(), 3), 0)
                    finally:
                        if process.returncode is None:
                            process.kill()
                            await process.wait()
                finally:
                    await reader.aclose()

    async def test_preflight_rejects_unsafe_directory_and_lease_before_fork(self):
        with tempfile.TemporaryDirectory() as directory:
            for kind in ("symlink", "fifo", "public", "leased"):
                lease = Path(directory, ".producer.lock")
                if kind == "symlink":
                    lease.symlink_to("/dev/null")
                elif kind == "fifo":
                    os.mkfifo(lease)
                elif kind == "public":
                    os.chmod(directory, 0o755)
                else:
                    import fcntl

                    lease.write_text("")
                    lease.chmod(0o600)
                    held = lease.open("w")
                    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                process = await asyncio.create_subprocess_exec(
                    str(FIXTURE),
                    directory,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                output, _ = await asyncio.wait_for(process.communicate(), 3)
                self.assertEqual(process.returncode, 3, kind)
                self.assertNotIn(b"REAPED", output)
                if kind == "public":
                    os.chmod(directory, 0o700)
                else:
                    if kind == "leased":
                        held.close()
                    lease.unlink()


if __name__ == "__main__":
    unittest.main()
