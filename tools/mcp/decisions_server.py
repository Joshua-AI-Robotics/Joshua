import argparse
import asyncio

from tools.mcp.chat_server import serve_chat
from tools.mcp.snapshot_observer import SnapshotObserver


async def serve(observation_dir):
    observer = SnapshotObserver(observation_dir)
    try:
        await serve_chat(observer)
    finally:
        await observer.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--observation-dir")
    asyncio.run(serve(parser.parse_args().observation_dir))
