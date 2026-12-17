import os
import secrets
import select
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path


class TrajectoryStartupTest(unittest.TestCase):
    def test_production_binary_becomes_ready_without_hardware(self):
        binary = (
            Path(os.environ["TEST_SRCDIR"])
            / os.environ["TEST_WORKSPACE"]
            / "ros2/trajectory_publisher"
        )
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "runtime.pbtxt"
            config.write_text("general { operation_mode: MODE_TEST }")
            read_fd, write_fd = os.pipe()
            try:
                with tempfile.TemporaryFile() as output:
                    child = subprocess.Popen(
                        [str(binary), "trajectory_startup", "901", str(config)],
                        pass_fds=(write_fd,),
                        env=dict(
                            os.environ,
                            JOSHUA_READY_FD=str(write_fd),
                            ROS_DOMAIN_ID=str(10 + secrets.randbelow(20)),
                            ROS_LOCALHOST_ONLY="1",
                            ROS_LOG_DIR=directory,
                        ),
                        stdout=output,
                        stderr=output,
                    )
                    os.close(write_fd)
                    write_fd = None
                    try:
                        readable, _, _ = select.select([read_fd], [], [], 10)
                        ready = os.read(read_fd, 1) if readable else b""
                    finally:
                        if child.poll() is None:
                            child.send_signal(signal.SIGINT)
                        try:
                            child.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            child.kill()
                            child.wait(timeout=5)
                            self.fail("Trajectory node failed to stop")
                    output.seek(0)
                    self.assertEqual(
                        ready, b"R", output.read(8192).decode(errors="replace")
                    )
                    self.assertEqual(child.returncode, 0)
            finally:
                os.close(read_fd)
                if write_fd is not None:
                    os.close(write_fd)


if __name__ == "__main__":
    unittest.main()
