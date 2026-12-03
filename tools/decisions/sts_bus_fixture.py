import os
import select
import threading
import tty


class SimulatedSts:
    def __init__(self):
        self.master, self.slave = os.openpty()
        tty.setraw(self.slave)
        self.port = os.ttyname(self.slave)
        self.torque = False
        self.position = 2048
        self.goal = 0
        self.goal_speed = 0
        self.limits = (655, 3269)
        self.mode = 0
        self.velocity = 0
        self.goal_engages_torque = False
        self.ignore_goal = False
        self.reset_goal_on_enable = False
        self.energized_goals = []
        self.goals = []
        self.torque_writes = []
        self.reject_disable = False
        self.error = None
        self.closed = threading.Event()
        self.thread = threading.Thread(target=self.serve)
        self.thread.start()

    def advance(self, max_ticks):
        if self.torque:
            distance = self.goal - self.position
            self.position += max(-max_ticks, min(max_ticks, distance))
        return self.position

    def close(self):
        self.closed.set()
        self.thread.join()
        os.close(self.master)
        os.close(self.slave)
        if self.error:
            raise self.error

    def serve(self):
        buffer = bytearray()
        try:
            while not self.closed.is_set():
                if not select.select([self.master], [], [], 0.05)[0]:
                    continue
                buffer.extend(os.read(self.master, 1024))
                while len(buffer) >= 4 and len(buffer) >= 4 + buffer[3]:
                    size = 4 + buffer[3]
                    packet = bytes(buffer[:size])
                    del buffer[:size]
                    assert (
                        packet[:3] == b"\xff\xff\x01" and sum(packet[2:]) % 256 == 255
                    )
                    status, data = self.respond(packet[4], packet[5:-1])
                    reply = bytes([1, len(data) + 2, status]) + data
                    os.write(
                        self.master, b"\xff\xff" + reply + bytes([~sum(reply) & 255])
                    )
        except Exception as exc:
            self.error = exc

    def respond(self, op, args):
        if op == 1 and not args:
            return 0, b""
        if op == 2:
            registers = {
                3: bytes([9, 3]),
                8: bytes([1]),
                9: b"".join(limit.to_bytes(2, "little") for limit in self.limits),
                33: bytes([self.mode]),
                40: bytes([int(self.torque)]),
                42: self.goal.to_bytes(2, "little")
                + bytes(2)
                + self.goal_speed.to_bytes(2, "little"),
                56: (
                    self.position.to_bytes(2, "little")
                    + self.velocity.to_bytes(2, "little")
                )[: args[1]],
            }
            value = registers[args[0]]
            assert len(value) == args[1]
            return 0, value
        assert op == 3
        if args[0] == 40:
            assert args[1:] in (b"\x00", b"\x01")
            if args[1] == 0 and self.reject_disable:
                return 1, b""
            if args[1] and not self.torque:
                if self.reset_goal_on_enable:
                    self.goal = 0
                self.energized_goals.append(self.goal)
            self.torque = bool(args[1])
            self.torque_writes.append(self.torque)
        else:
            assert args[0] == 42 and len(args) == 7
            target = int.from_bytes(args[1:3], "little")
            self.goals.append(target)
            if not self.ignore_goal:
                self.goal = target
                self.goal_speed = int.from_bytes(args[5:7], "little")
                if self.goal_engages_torque and not self.torque:
                    self.torque = True
                    self.energized_goals.append(target)
        return 0, b""
