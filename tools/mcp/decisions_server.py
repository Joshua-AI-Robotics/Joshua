import argparse
import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from openai import AsyncOpenAI

from ai.inference.manifest import repo_root
from tools.decisions.bag import bag_trace
from tools.decisions.tracking_replay import TrackingReplay, load_tracking_config
from tools.mcp.decisions_chat_router import DecisionsRequests
from tools.mcp.goal_chat import GoalChat
from tools.mcp.snapshot_observer import SnapshotObserver


def make_server(requests):
    app = Server("joshua-decisions")
    tool = types.Tool(
        name="request_decision",
        description=(
            "Send the operator's whole Joshua request verbatim. Decisions chooses the "
            "route. Display the reply. Start sequence at 1 per connection, increment "
            "for each new turn, and reuse the sequence and text to retry."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "text": {"type": "string", "minLength": 1, "maxLength": 2000},
                "sequence": {"type": "integer", "minimum": 1},
            },
            "required": ["text", "sequence"],
            "additionalProperties": False,
        },
        annotations=types.ToolAnnotations(
            readOnlyHint=requests.replay is None and requests.goals is None,
            destructiveHint=False,
            openWorldHint=True,
            idempotentHint=True,
        ),
    )

    if requests.goals is not None:
        tool.description += (
            " Inspect the camera and joint, request a single step, or start, "
            "change, stop, or inspect a goal."
        )

    can_cancel = requests.replay is not None or requests.goals is not None
    stop = types.Tool(
        name="stop_decision",
        description="Cancel a pending chat turn locally using its sequence.",
        inputSchema={
            "type": "object",
            "properties": {"sequence": {"type": "integer", "minimum": 1}},
            "required": ["sequence"],
            "additionalProperties": False,
        },
        annotations=types.ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            openWorldHint=False,
            idempotentHint=True,
        ),
    )

    @app.list_tools()
    async def list_tools():
        return [tool, stop] if can_cancel else [tool]

    @app.call_tool()
    async def call_tool(name, arguments):
        if name == stop.name and can_cancel:
            status = requests.stop(arguments["sequence"])
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=status)],
                structuredContent={"sequence": arguments["sequence"], "status": status},
            )
        if name != tool.name:
            raise ValueError("Unknown tool.")
        report = await requests.request(**arguments)
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=report["reply"])],
            structuredContent=report,
            isError=report["outcome"] in {"failed", "timeout"},
        )

    return app


async def serve_chat(observer=None, *, replay=None, goals=None):
    try:
        async with AsyncOpenAI(
            api_key=os.environ["OPENAI_API_KEY"],
            base_url="https://api.openai.com/v1",
            timeout=18,
            max_retries=0,
        ) as api:
            requests = DecisionsRequests(api, observer, replay=replay, goals=goals)
            app = make_server(requests)
            try:
                async with stdio_server() as (reader, writer):
                    await app.run(reader, writer, app.create_initialization_options())
            finally:
                requests.bind_replay(None)
    finally:
        if goals is not None:
            await goals.close()


async def serve(args):
    observer = SnapshotObserver(args.observation_dir)
    try:
        replay = None
        if args.head_replay:
            from tools.mcp.head_replay import HeadReplay

            replay = HeadReplay.load()
        goals = None
        if args.tracking_bag:
            config = load_tracking_config(
                args.tracking_preset
                or repo_root()
                / "config/config_preset/example/decisions_tracking_hardware.pbtxt"
            )

            @asynccontextmanager
            async def open_replay():
                async with bag_trace(config, args.tracking_bag) as trace:
                    yield TrackingReplay(config, trace)

            goals = GoalChat(open_replay, config)
        await serve_chat(observer, replay=replay, goals=goals)
    finally:
        await observer.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--observation-dir")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--head-replay", action="store_true")
    mode.add_argument("--tracking-bag", type=Path)
    parser.add_argument("--tracking-preset", type=Path)
    args = parser.parse_args()
    if args.tracking_preset and not args.tracking_bag:
        parser.error("--tracking-preset requires --tracking-bag")
    asyncio.run(serve(args))
