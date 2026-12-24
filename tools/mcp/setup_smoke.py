"""Bounded SDK stdio smoke for the prepared local runtime observation MCP server."""

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

EXPECTED_TOOLS = {
    "get_runtime_status",
    "get_recent_logs",
    "get_feedback",
}


async def smoke(artifacts, observation_dir=None):
    args = []
    if observation_dir is not None:
        args.extend(["--observation-dir", str(observation_dir)])
    params = StdioServerParameters(
        command=str(artifacts / "tools/mcp/observation_server"),
        args=args,
        env={"LD_LIBRARY_PATH": os.environ.get("LD_LIBRARY_PATH", "")},
    )
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as client:
            initialized = await client.initialize()
            tools = (await client.list_tools()).tools
            names = {tool.name for tool in tools}
            if names != EXPECTED_TOOLS or not all(
                tool.annotations and tool.annotations.readOnlyHint for tool in tools
            ):
                raise RuntimeError(
                    f"Unexpected read-only tool catalog: {sorted(names)}"
                )
            result = await client.call_tool("get_runtime_status", {})
            report = result.structuredContent
            if not report or report.get("scope") != "runtime_observation":
                raise RuntimeError(f"Runtime status contract failed: {report}")
            if observation_dir is None:
                if report.get("status_code") != "UNAVAILABLE":
                    raise RuntimeError(
                        f"Expected UNAVAILABLE without observation dir: {report}"
                    )
            else:
                if result.isError or report.get("status_code") != "OK":
                    raise RuntimeError(f"Runtime status failed: {report}")
            return {
                "ok": True,
                "protocol_version": initialized.protocolVersion,
                "server": initialized.serverInfo.name,
                "tools": sorted(names),
                "get_runtime_status": report["status_code"],
            }


async def bounded_smoke(artifacts, observation_dir=None):
    return await asyncio.wait_for(smoke(artifacts, observation_dir), timeout=25)


async def self_test(artifacts):
    report = await bounded_smoke(artifacts)
    fixture = artifacts / "launcher/node_manager/observation_fixture"
    with tempfile.TemporaryDirectory() as directory:
        process = await asyncio.create_subprocess_exec(
            str(fixture),
            directory,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            env={**os.environ, "ROS_LOCALHOST_ONLY": "1", "ROS_DOMAIN_ID": "145"},
        )
        try:
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                if (Path(directory) / "snapshot.json").is_file():
                    break
                await asyncio.sleep(0.05)
            live = await bounded_smoke(artifacts, Path(directory))
            if live["get_runtime_status"] != "OK":
                raise RuntimeError(f"Expected live OK status: {live}")
        finally:
            if process.returncode is None:
                process.stdin.write(b"exit\n")
                await process.stdin.drain()
                try:
                    await asyncio.wait_for(process.wait(), 3)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()
    report["live_fixture"] = live["get_runtime_status"]
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=Path("/opt/joshua-mcp"))
    parser.add_argument("--observation-dir", type=Path)
    parser.add_argument("--test", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    started = time.monotonic()
    try:
        if args.test:
            artifacts = Path(os.environ["TEST_SRCDIR"]) / os.environ["TEST_WORKSPACE"]
            report = asyncio.run(self_test(artifacts))
        else:
            report = asyncio.run(bounded_smoke(args.artifacts, args.observation_dir))
        report["duration_seconds"] = round(time.monotonic() - started, 3)
        print(json.dumps(report, sort_keys=True))
        return 0
    except Exception as error:
        print(f"MCP smoke failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
