import argparse
import asyncio
import json
from pathlib import Path

from ai.inference.manifest import repo_root
from tools.decisions.bag import bag_trace
from tools.decisions.pan_tracking import load_tracking_config
from tools.decisions.tracking_replay import run_demo


def main():
    root = repo_root()
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--preset",
        type=Path,
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--trace", type=Path, default=root / "tools/decisions/tracking_trace.json"
    )
    source.add_argument(
        "--bag",
        type=Path,
        help="Read the two preset observation topics from a ROS 2 bag",
    )
    parser.add_argument(
        "--live-decisions",
        action="store_true",
        help="Send recorded frames to the Decisions API during timed playback",
    )
    parser.add_argument("--goal", help="Operator goal for a standalone replay")
    args = parser.parse_args()
    if args.bag and not args.preset:
        parser.error(
            "--bag requires --preset with the recording's topics and calibration"
        )
    if args.bag and not args.live_decisions:
        parser.error("--bag requires --live-decisions to classify the recorded frames")
    config = load_tracking_config(
        args.preset
        or root / "config/config_preset/example/decisions_tracking_simulation.pbtxt"
    )

    async def replay():
        if args.bag:
            async with bag_trace(config, args.bag) as trace:
                return await run_demo(config, trace, True, args.goal)
        return await run_demo(
            config, json.loads(args.trace.read_text()), args.live_decisions, args.goal
        )

    for result in asyncio.run(replay()):
        print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
