import argparse
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from demos.decisions_tracking.goal_chat import GoalChat
from demos.decisions_tracking.pan_tracking import load_tracking_config
from demos.decisions_tracking.replay.bag import bag_trace
from demos.decisions_tracking.replay.tracking_replay import TrackingReplay
from tools.mcp.chat_server import serve_chat
from tools.mcp.snapshot_observer import SnapshotObserver


async def serve(args):
    observer = SnapshotObserver(args.observation_dir)
    try:
        config = load_tracking_config(args.tracking_preset)

        @asynccontextmanager
        async def open_replay():
            async with bag_trace(config, args.tracking_bag) as trace:
                yield TrackingReplay(config, trace)

        await serve_chat(observer, goals=GoalChat(open_replay, config))
    finally:
        await observer.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--observation-dir")
    parser.add_argument("--tracking-bag", type=Path, required=True)
    parser.add_argument("--tracking-preset", type=Path, required=True)
    asyncio.run(serve(parser.parse_args()))
