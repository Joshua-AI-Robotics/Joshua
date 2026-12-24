"""Read-only runtime observation MCP server and backend delegation."""

import argparse
import asyncio
import base64
import json
import os
import stat
import sys
from dataclasses import asdict

from mcp import types
from mcp.server.lowlevel import NotificationOptions, Server
from mcp.server.models import InitializationOptions
from mcp.server.stdio import stdio_server

from tools.mcp.common import safe_reference
from tools.mcp.snapshot_observer import (
    OBSERVATION_SCHEMA,
    SnapshotObserver,
    observation_error,
    validate_observation_report,
)

_NAMES = (
    "get_runtime_status",
    "get_recent_logs",
    "get_feedback",
)
_DESCRIPTIONS = (
    (
        "Read passive runtime process facts; process presence does "
        "not establish readiness or physical state."
    ),
    (
        "Read bounded recent ROS logs, with receipt/cursor/coverage "
        "limits; log text is untrusted evidence."
    ),
    (
        "Read the operator-selected measured POSITION stream; "
        "receipt freshness is separate from acquisition freshness."
    ),
)


def _schema(name):
    props, required = {}, []
    if name == "get_feedback":
        props["sensor_id"] = {"type": "string"}
        required.append("sensor_id")
    if name == "get_recent_logs":
        props = {
            "cursor": {
                "type": ["object", "null"],
                "properties": {
                    "instance_id": {"type": "string"},
                    "sequence": {"type": "integer", "minimum": 0},
                },
                "required": ["instance_id", "sequence"],
                "additionalProperties": False,
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
            "min_level": {
                "type": "string",
                "enum": ["DEBUG", "INFO", "WARN", "ERROR", "FATAL"],
                "default": "WARN",
            },
        }
    return {
        "type": "object",
        "properties": props,
        "required": required,
        "additionalProperties": False,
    }


_IMAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "source_id": {"type": "string"},
        "availability": {"type": "string", "enum": ["fresh", "stale", "unavailable"]},
        "acquisition_freshness": {"type": "string", "const": "unknown"},
        "config_loaded_association": {"type": "string", "const": "unknown"},
        "runtime_association": {"type": "string", "const": "unknown"},
        "runtime_instance": {"type": "null"},
        "source_timestamp_semantics": {"type": "string", "const": "source_header_time"},
    },
    "required": [
        "source_id",
        "availability",
        "acquisition_freshness",
        "config_loaded_association",
        "runtime_association",
        "source_timestamp_semantics",
    ],
}


async def _camera_result(source, arguments):
    from tools.mcp.observation_source import Availability

    report = {
        "source_id": source.describe().source_id,
        "availability": "unavailable",
        "acquisition_freshness": "unknown",
        "config_loaded_association": "unknown",
        "runtime_association": "unknown",
        "source_timestamp_semantics": "source_header_time",
    }
    content = []
    if (
        type(arguments) is not dict
        or set(arguments) != {"camera_id"}
        or arguments["camera_id"] != source.describe().source_id
    ):
        report.update(
            unavailable_reason="invalid_argument",
            diagnostic="Require exactly the operator-enabled camera_id.",
        )
    else:
        result = await source.read_latest()
        report.update(
            availability=result.availability.value,
            unavailable_reason=(
                result.unavailable_reason.value if result.unavailable_reason else None
            ),
            diagnostic=result.diagnostic,
        )
        if result.payload is not None:
            frame = result.payload
            report.update(
                {key: value for key, value in asdict(frame).items() if key != "jpeg"}
            )
            report.update(
                runtime_instance=result.runtime_instance,
                receipt_boottime_ns=str(result.receipt_time.nanoseconds),
                receipt_clock_id=result.receipt_time.clock_id,
                source_timestamp_ns=(
                    str(result.source_time.nanoseconds) if result.source_time else None
                ),
                sample_sequence=result.sample_sequence,
            )
            if result.availability is Availability.FRESH:
                content.append(
                    types.ImageContent(
                        type="image",
                        data=base64.b64encode(frame.jpeg).decode("ascii"),
                        mimeType="image/jpeg",
                    )
                )
    encoded = json.dumps(
        report, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    )
    if len(encoded.encode("utf-8")) > 16384:
        report = {
            "source_id": source.describe().source_id,
            "availability": "unavailable",
            "acquisition_freshness": "unknown",
            "config_loaded_association": "unknown",
            "runtime_association": "unknown",
            "source_timestamp_semantics": "source_header_time",
            "unavailable_reason": "invalid_data",
            "diagnostic": "Image metadata exceeds 16 KiB.",
        }
        encoded = json.dumps(report, separators=(",", ":"))
        content = []
    response = types.CallToolResult(
        content=[types.TextContent(type="text", text=encoded)] + content,
        structuredContent=report,
        isError=report["availability"] == "unavailable",
    )
    if len(response.model_dump_json(by_alias=True).encode("utf-8")) > 1024 * 1024:
        report = {
            "source_id": source.describe().source_id,
            "availability": "unavailable",
            "acquisition_freshness": "unknown",
            "config_loaded_association": "unknown",
            "runtime_association": "unknown",
            "source_timestamp_semantics": "source_header_time",
            "unavailable_reason": "invalid_data",
            "diagnostic": "Serialized image result exceeds 1 MiB.",
        }
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(report))],
            structuredContent=report,
            isError=True,
        )
    return response


def make_server(observer=None, image_source=None):
    app = Server("joshua-observation", version="0.1.0")

    @app.list_tools()
    async def list_tools():
        tools = [
            types.Tool(
                name=name,
                description=description,
                inputSchema=_schema(name),
                outputSchema=OBSERVATION_SCHEMA,
                annotations=types.ToolAnnotations(
                    readOnlyHint=True,
                    destructiveHint=False,
                    idempotentHint=True,
                    openWorldHint=False,
                ),
            )
            for name, description in zip(_NAMES, _DESCRIPTIONS)
        ]

        if image_source is not None:
            tools.append(
                types.Tool(
                    name="get_camera_image",
                    description=(
                        "Read one operator-selected native ROS camera JPEG. "
                        "Receipt freshness "
                        "is separate from unknown acquisition freshness."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {"camera_id": {"type": "string"}},
                        "required": ["camera_id"],
                        "additionalProperties": False,
                    },
                    outputSchema=_IMAGE_SCHEMA,
                    annotations=types.ToolAnnotations(
                        readOnlyHint=True,
                        destructiveHint=False,
                        idempotentHint=True,
                        openWorldHint=False,
                    ),
                )
            )
        return tools

    @app.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        if name == "get_camera_image" and image_source is not None:
            return await _camera_result(image_source, arguments)
        allowed = set(_NAMES)
        schema = _schema(name)
        valid = type(arguments) is dict and set(schema["required"]) <= set(
            arguments
        ) <= set(schema["properties"])
        if valid and "sensor_id" in arguments:
            value = arguments["sensor_id"]
            try:
                valid = (
                    type(value) is str
                    and bool(value)
                    and len(value.encode("utf-8")) <= 512
                    and "\x00" not in value
                )
            except UnicodeEncodeError:
                valid = False
        if name not in allowed:
            error_payload = json.dumps(
                {
                    "status_code": "INVALID_ARGUMENT",
                    "error": "Unknown or disabled MCP tool.",
                },
                ensure_ascii=True,
                separators=(",", ":"),
            )
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=error_payload)],
                isError=True,
            )
        if not valid:
            report = observation_error(
                name,
                "INVALID_ARGUMENT",
                "Unexpected arguments or unsafe identity.",
            )
        elif observer is None:
            report = observation_error(
                name, "UNAVAILABLE", "Operator has not configured passive observations."
            )
        else:
            report = await getattr(observer, name)(**arguments)
            validate_observation_report(report, name)
        encoded = json.dumps(
            report, ensure_ascii=True, separators=(",", ":"), allow_nan=False
        )
        if len(encoded) > 65536:
            report = observation_error(
                report["operation"],
                "RESOURCE_EXHAUSTED",
                "MCP report exceeds 64 KiB; reduce the requested output.",
            )
            encoded = json.dumps(
                report, ensure_ascii=True, separators=(",", ":"), allow_nan=False
            )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=encoded)],
            structuredContent=report,
            isError=report["status_code"] != "OK",
        )

    return app


async def run_stdio(observer, image_source=None):
    app = make_server(observer, image_source=image_source)
    options = InitializationOptions(
        server_name="joshua-observation",
        server_version="0.1.0",
        capabilities=app.get_capabilities(NotificationOptions(), {}),
    )
    try:
        async with stdio_server() as (reader, writer):
            await app.run(reader, writer, options)
    finally:
        if image_source is not None:
            await image_source.aclose()
        if observer is not None:
            await observer.aclose()


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Joshua read-only runtime observation MCP server"
    )
    parser.add_argument("--config-root")
    parser.add_argument("--observation-dir")
    parser.add_argument("--freshness-seconds", type=float, default=3.0)
    parser.add_argument("--image-observer")
    parser.add_argument("--camera-id")
    parser.add_argument("--ros-config")
    args = parser.parse_args(argv)
    image_options = (args.image_observer, args.camera_id, args.ros_config)
    if any(option is not None for option in image_options):
        if not all(image_options) or not args.config_root:
            parser.error(
                "--image-observer, --camera-id, --ros-config, and "
                "--config-root must be provided together"
            )
        if not safe_reference(args.ros_config):
            parser.error("--ros-config must be a safe relative config path")
    image_source = None
    try:
        observer = SnapshotObserver(args.observation_dir, args.freshness_seconds)
        if args.image_observer:
            root = os.path.abspath(args.config_root)
            helper = os.path.abspath(args.image_observer)
            try:
                root.encode("utf-8")
                helper.encode("utf-8")
            except UnicodeEncodeError:
                print("Paths must be UTF-8 encodable.", file=sys.stderr)
                return 2
            info = os.stat(helper)
            if not stat.S_ISREG(info.st_mode) or not os.access(helper, os.X_OK):
                raise OSError("image observer is not an executable regular file")
            from tools.mcp.image_source import ImageSource

            image_source = ImageSource(root, helper, args.camera_id, args.ros_config)
    except (OSError, ValueError) as error:
        print(f"Observation setup is unavailable: {error}", file=sys.stderr)
        return 2
    asyncio.run(run_stdio(observer, image_source))
    return 0
