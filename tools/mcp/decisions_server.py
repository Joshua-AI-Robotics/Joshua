import argparse
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from ai.inference.manifest import repo_root
from tools.decisions.bag import bag_trace
from tools.decisions.pan_tracking import load_tracking_config
from tools.decisions.tracking_replay import TrackingReplay
from tools.mcp.chat_server import serve_chat
from tools.mcp.goal_chat import GoalChat
from tools.mcp.snapshot_observer import SnapshotObserver


async def serve(args):
    observer = SnapshotObserver(args.observation_dir)
    try:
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
        await serve_chat(observer, goals=goals)
    finally:
        await observer.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--observation-dir")
    parser.add_argument("--tracking-bag", type=Path)
    parser.add_argument("--tracking-preset", type=Path)
    args = parser.parse_args()
    if args.tracking_preset and not args.tracking_bag:
        parser.error("--tracking-preset requires --tracking-bag")
    asyncio.run(serve(args))
