"""Run the configured inference adapter in the current ROS Python environment."""

import sys

from ai.inference.host_main import main

if __name__ == "__main__":
    sys.exit(main())
