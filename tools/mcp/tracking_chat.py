import asyncio
import copy
import re

from tools.mcp.head_replay import NO_MOTION, target_words


class TrackingChat:
    def __init__(self, open_replay):
        self.open_replay = open_replay
        self.replay = None
        self.task = None
        self.start_lock = asyncio.Lock()
        self.closing = False

    @staticmethod
    def command(text):
        command = " ".join(text.casefold().split()).rstrip(".!").removeprefix("please ")
        directive = re.sub(r"^(?:could|can|would) you (?:please )?", "", command)
        if NO_MOTION.match(directive) or (
            directive.startswith("track ") and NO_MOTION.search(directive)
        ):
            return "stop tracking"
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
            if self.closing or self.task.cancelled():
                state = "Tracking stopped."
            elif self.task.done():
                error = self.task.exception()
                if error is not None:
                    report["outcome"] = "failed"
                    return f"Tracking playback failed: {error}"
                state = "Playback finished."
            elif self.replay is None:
                state = "Opening the recording."
            elif self.replay.target:
                state = f"Tracking {self.replay.target}."
            else:
                state = "Tracking stopped."
            report["last_result"] = next(
                (
                    copy.deepcopy(row)
                    for row in (
                        reversed(self.replay.rows.values()) if self.replay else ()
                    )
                    if "outcome" in row
                ),
                None,
            )
            return state
        match = re.fullmatch(r"track(?:\s+(.+))?", command)
        if match is None:
            return None
        description = re.sub(r"^(?:the|a|an)(?:\s+|$)", "", match[1] or "")
        target = target_words(description, command)
        if not target:
            report.update(route="clarify", outcome="unbound_target")
            return "Which object should I track?"
        async with self.start_lock:
            if self.closing:
                await self.close()
            if self.task is None or self.task.done():
                if self.task is not None and not self.task.cancelled():
                    self.task.exception()
                self.replay = None
                self.closing = False
                ready = asyncio.get_running_loop().create_future()
                task = self.task = asyncio.create_task(
                    self._play(target, api, admissible, ready)
                )
                try:
                    await asyncio.wait(
                        (task, ready), return_when=asyncio.FIRST_COMPLETED
                    )
                except asyncio.CancelledError:
                    await self.close()
                    raise
                if self.replay is None:
                    try:
                        task.result()
                    except asyncio.TimeoutError:
                        raise
                    except (OSError, ValueError, RuntimeError) as exc:
                        report.update(route="track", outcome="failed")
                        return f"Could not open the tracking recording: {exc}"
            else:
                if not admissible():
                    raise asyncio.TimeoutError()
                self.replay.set_target(target)
            report.update(
                route="track", target=target, goal_revision=self.replay.goal_revision
            )
        return f"Tracking {target} in the recording."

    async def _play(self, target, api, admissible, ready):
        async with self.open_replay() as replay:
            if not admissible():
                raise asyncio.TimeoutError()
            replay.set_target(target)
            self.replay = replay
            ready.set_result(None)
            return await replay.run(api)

    async def close(self):
        task = self.task
        if task is not None:
            self.stop()
            if not self.closing:
                self.closing = True
                task.cancel()
            await asyncio.shield(asyncio.gather(task, return_exceptions=True))
