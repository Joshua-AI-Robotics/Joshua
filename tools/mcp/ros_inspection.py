import json
import math
import os
import re

from tools.mcp.config_validation_server import STATUS_CODES, _unique_pairs

OPERATIONS = {
    "list_ros_topics": "Discover live ROS topics and their advertised types.",
    "get_ros_topic_info": (
        "Inspect live publisher/subscriber identities and QoS for a ROS topic."
    ),
    "read_ros_topic_once": (
        "Read one bounded live ROS message using a best-effort volatile subscription."
    ),
}
LIMITATIONS = [
    "Discovery is a bounded, non-atomic graph snapshot in the operator-selected "
    "ROS domain.",
    "Graph endpoints are not authenticated hardware or verified Joshua "
    "run/config identity.",
    "Reads receive new best-effort volatile samples, not retained history; "
    "acquisition freshness is unknown.",
    "DDS and deserialization may allocate before application limits; "
    "these are not strict process memory bounds.",
]
REPORT_SCHEMA = {
    "type": "object",
    "properties": {
        "schema_version": {"type": "integer", "const": 1},
        "scope": {"type": "string", "const": "ros_inspection"},
        "operation": {"type": "string", "enum": list(OPERATIONS)},
        "status_code": {"type": "string", "enum": sorted(STATUS_CODES)},
        "message": {"type": "string"},
        "domain_id": {"type": "integer", "minimum": 0, "maximum": 232},
        "data": {"type": "object"},
        "limitations": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "schema_version",
        "scope",
        "operation",
        "status_code",
        "message",
        "domain_id",
        "data",
        "limitations",
    ],
    "additionalProperties": False,
}


def input_schema(operation):
    properties = {}
    required = []
    if operation != "list_ros_topics":
        properties["topic"] = {"type": "string", "maxLength": 256, "pattern": "^/"}
        required.append("topic")
    if operation == "read_ros_topic_once":
        properties["timeout_seconds"] = {
            "type": "number",
            "minimum": 0.1,
            "maximum": 5.0,
            "default": 3.0,
        }
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def valid_arguments(operation, arguments):
    if operation not in OPERATIONS or type(arguments) is not dict:
        return False
    schema = input_schema(operation)
    if not set(schema["required"]) <= set(arguments) <= set(schema["properties"]):
        return False
    if "topic" in arguments:
        topic = arguments["topic"]
        if (
            type(topic) is not str
            or len(topic) > 256
            or not re.fullmatch(
                r"/(?:[A-Za-z_][A-Za-z_0-9]*)(?:/[A-Za-z_][A-Za-z_0-9]*)*", topic
            )
        ):
            return False
    timeout = arguments.get("timeout_seconds", 3.0)
    return (
        type(timeout) in (int, float)
        and math.isfinite(timeout)
        and 0.1 <= timeout <= 5.0
    )


def ros_report(operation, status_code, message="", domain_id=0, data=None):
    return dict(
        schema_version=1,
        scope="ros_inspection",
        operation=operation,
        status_code=status_code,
        message=message,
        domain_id=domain_id,
        data=data if data is not None else {},
        limitations=list(LIMITATIONS),
    )


class RosInspector:
    def __init__(self, service, executable):
        domain = os.environ.get("ROS_DOMAIN_ID", "0")
        if not re.fullmatch(r"[0-9]{1,3}", domain) or int(domain) > 232:
            raise ValueError("ROS_DOMAIN_ID must be an integer from 0 to 232")
        self.domain_id = int(domain)
        self.service = service
        self.executable = os.path.abspath(executable)
        if not os.path.isfile(self.executable) or not os.access(
            self.executable, os.X_OK
        ):
            raise ValueError("ROS inspector must be an executable regular file")

    async def query(self, operation, arguments):
        if not valid_arguments(operation, arguments):
            return ros_report(
                operation,
                "INVALID_ARGUMENT",
                "Invalid ROS inspection arguments.",
                self.domain_id,
            )
        args = ["--operation", operation, "--domain-id", str(self.domain_id)]
        if operation == "read_ros_topic_once":
            args += ["--timeout-seconds", str(arguments.get("timeout_seconds", 3.0))]
        if "topic" in arguments:
            args += ["--topic", arguments["topic"]]

        def parse(stdout, exit_code, _):
            try:
                report = json.loads(stdout, object_pairs_hook=_unique_pairs)
                if (
                    type(report) is not dict
                    or set(report) != set(REPORT_SCHEMA["required"])
                    or type(report["schema_version"]) is not int
                    or report["schema_version"] != 1
                    or report["scope"] != "ros_inspection"
                    or report["operation"] != operation
                    or type(report["domain_id"]) is not int
                    or report["domain_id"] != self.domain_id
                    or report["status_code"] not in STATUS_CODES
                    or type(report["message"]) is not str
                    or type(report["data"]) is not dict
                    or report["limitations"] != LIMITATIONS
                    or exit_code != (0 if report["status_code"] == "OK" else 1)
                ):
                    raise ValueError("Invalid ROS inspection report")
                json.dumps(report, allow_nan=False)
                return report
            except (TypeError, RecursionError) as error:
                raise ValueError("Invalid ROS inspection report") from error

        report = await self.service.run_helper(
            None,
            helper=self.executable,
            helper_args=tuple(args),
            report_parser=parse,
            no_config=True,
        )
        if report.get("scope") != "ros_inspection":
            return ros_report(
                operation,
                report["status_code"],
                "ROS inspection helper: " + report["message"],
                self.domain_id,
            )
        return report
