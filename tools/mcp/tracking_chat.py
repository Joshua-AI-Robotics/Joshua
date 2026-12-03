import asyncio
import copy
import re

from tools.mcp.head_replay import NO_MOTION, target_words


class TrackingChat:
    def __init__(self, open_replay):
        self.open_replay = open_replay
        self.replay = None
        self.task = None

    @staticmethod
    def command(text):
        command = text.strip().rstrip(".!").casefold()
        if command.startswith("please "):
            command = command[7:]
        return command

    def stop(self):
        if self.replay is not None:
            self.replay.set_target(None)

    async def handle(self, text, report, api, admissible):
        command = self.command(text)
        if command == "stop tracking":
            self.stop()
            report["route"] = "stop_tracking"
            return "Tracking stopped."
        if command == "tracking status":
            report["route"] = "tracking_status"
            if self.task is None:
                return "Tracking has not started."
            if self.task.done():
                if self.task.cancelled() or self.task.exception() is not None:
                    report["outcome"] = "failed"
                    return "Tracking playback failed."
                state = "Playback finished."
            elif self.replay.target:
                state = f"Tracking {self.replay.target}."
            else:
                state = "Tracking stopped."
            report["last_result"] = next(
                (
                    copy.deepcopy(row)
                    for row in reversed(self.replay.rows.values())
                    if "outcome" in row
                ),
                None,
            )
            return state
        match = re.fullmatch(r"track(?:\s+(?:(?:the|a|an)\s+)?(.+))?", command)
        if match is None:
            return None
        target = target_words(match[1], text)
        if not target or NO_MOTION.search(text):
            report.update(route="clarify", outcome="unbound_target")
            return "Which object should I track?"
        start = self.task is None or self.task.done()
        replay = self.replay
        if start:
            if self.task is not None and not self.task.cancelled():
                self.task.exception()
            try:
                replay = await asyncio.to_thread(self.open_replay)
            except (OSError, ValueError, RuntimeError) as exc:
                report.update(route="track", outcome="failed")
                return f"Could not open the tracking recording: {exc}"
        if not admissible():
            raise asyncio.TimeoutError()
        replay.set_target(target)
        if start:
            self.replay = replay
            self.task = asyncio.create_task(replay.run(api))
        report.update(
            route="track", target=target, goal_revision=self.replay.goal_revision
        )
        return f"Tracking {target} in the recording."

    async def close(self):
        if self.task is not None:
            self.replay.set_target(None)
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
