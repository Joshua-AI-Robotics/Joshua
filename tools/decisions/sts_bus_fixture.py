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
        self.goals = []
        self.torque_writes = []
        self.reject_disable = False
        self.error = None
        self.closed = threading.Event()
        self.thread = threading.Thread(target=self.serve)
        self.thread.start()

    def advance(self, max_ticks):
        if self.torque and self.goals:
            distance = self.goals[-1] - self.position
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
                56: self.position.to_bytes(2, "little"),
            }
            value = registers[args[0]]
            assert len(value) == args[1]
            return 0, value
        assert op == 3
        if args[0] == 40:
            assert args[1:] in (b"\x00", b"\x01")
            if args[1] == 0 and self.reject_disable:
                return 1, b""
            self.torque = bool(args[1])
            self.torque_writes.append(self.torque)
        else:
            assert args[0] == 42 and len(args) == 7
            assert self.torque
            self.goals.append(int.from_bytes(args[1:3], "little"))
        return 0, b""
