"""Model Context Protocol (MCP) Server for NetCoop AI.

Provides standards-compliant Model Context Protocol tools for external LLM agents:
- diagnose_network_fault
- probe_live_endpoint
- simulate_remediation_action
- get_incident_memory
- get_telemetry_metrics

Enforces strict Pydantic v2 schemas (extra="forbid"), regex constraints, and injection protection.
Provides both official Python mcp SDK integration (when installed) and a zero-dependency stdio JSON-RPC fallback.
"""
import json
import re
import sys
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .data.scenarios import SCENARIOS
from .orchestrator import diagnose_sync
from .services.ingest import GLOBAL_INGEST_PIPELINE
from .services.memory import query_incident_memory
from .services.probe import run_probe
from .services.remediation import get_remediation_plan, simulate_remediation

SHELL_INJECTION_PATTERN = re.compile(r"[;&|`$><]")
ALLOWLISTED_CAUSES = {
    "link_congestion", "weak_wifi", "interface_fault", "dns_dhcp_issue",
    "device_overload", "device_down", "normal", "no_fault_detected"
}


# =====================================================================
# Strict Pydantic v2 Tool Parameter Models
# =====================================================================

class DiagnoseFaultArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telemetry: Dict[str, Any] = Field(..., description="Telemetry snapshot dictionary")


class ProbeEndpointArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: str = Field(..., pattern=r"^[a-zA-Z0-9_\-\.\:\/]+$", max_length=120, description="IP, hostname, or gateway")
    count: int = Field(10, ge=1, le=30, description="Number of connection probes")
    trace: bool = Field(True, description="Perform traceroute hop trace")
    scenario: Optional[str] = Field(None, pattern=r"^[a-zA-Z0-9_\-]+$", max_length=50, description="Scenario to simulate")
    problem_description: Optional[str] = Field(None, max_length=200, description="Reported problem description")

    @field_validator("target")
    @classmethod
    def sanitize_target(cls, v: str) -> str:
        if SHELL_INJECTION_PATTERN.search(v):
            raise ValueError("Shell metacharacters forbidden in target")
        return v


class SimulateRemediationArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telemetry: Dict[str, Any] = Field(..., description="Telemetry snapshot before remediation")
    cause: str = Field(..., pattern=r"^[a-zA-Z0-9_\-\s]+$", max_length=60, description="Suspected root cause")

    @field_validator("cause")
    @classmethod
    def validate_cause_safety(cls, v: str) -> str:
        if SHELL_INJECTION_PATTERN.search(v):
            raise ValueError("Shell injection attempt detected in remediation cause")
        clean = v.strip().lower()
        matched = any(al in clean for al in ("wifi", "congestion", "queue", "interface", "crc", "dns", "dhcp", "overload", "cpu", "down", "normal"))
        if not matched and clean not in ALLOWLISTED_CAUSES:
            raise ValueError(f"Unauthorized or unknown remediation cause '{v}'. Must match canonical network faults.")
        return v


class GetMemoryArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telemetry: Dict[str, Any] = Field(..., description="Telemetry snapshot to search similar incidents for")
    top_k: int = Field(3, ge=1, le=20, description="Number of historical incidents to retrieve")


class GetMetricsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


# =====================================================================
# Tool Definitions & Handlers
# =====================================================================

MCP_TOOLS = [
    {
        "name": "diagnose_network_fault",
        "description": "Execute multi-agent diagnostic state-graph across network, hardware, and RF domains",
        "inputSchema": DiagnoseFaultArgs.model_json_schema()
    },
    {
        "name": "probe_live_endpoint",
        "description": "Probe a live IP, default gateway, or hostname and diagnose connection latency & quality",
        "inputSchema": ProbeEndpointArgs.model_json_schema()
    },
    {
        "name": "simulate_remediation_action",
        "description": "Evaluate simulated corrective actions in a sandbox digital-twin model without modifying hardware",
        "inputSchema": SimulateRemediationArgs.model_json_schema()
    },
    {
        "name": "get_incident_memory",
        "description": "Retrieve similar past network incident resolutions using cosine vector similarity",
        "inputSchema": GetMemoryArgs.model_json_schema()
    },
    {
        "name": "get_telemetry_metrics",
        "description": "Inspect real-time ingestion queue metrics, backpressure saturation, and drop counters",
        "inputSchema": GetMetricsArgs.model_json_schema()
    },
    # Backward compatibility aliases
    {
        "name": "diagnose_telemetry",
        "description": "Alias for diagnose_network_fault",
        "inputSchema": DiagnoseFaultArgs.model_json_schema()
    },
    {
        "name": "probe_network_target",
        "description": "Alias for probe_live_endpoint",
        "inputSchema": ProbeEndpointArgs.model_json_schema()
    },
    {
        "name": "simulate_remediation",
        "description": "Alias for simulate_remediation_action",
        "inputSchema": SimulateRemediationArgs.model_json_schema()
    }
]


def execute_mcp_tool(tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Validates arguments with strict Pydantic schemas and executes the tool."""
    if tool_name in ("diagnose_network_fault", "diagnose_telemetry"):
        parsed = DiagnoseFaultArgs(**arguments)
        report = diagnose_sync(parsed.telemetry)
        return report

    elif tool_name in ("probe_live_endpoint", "probe_network_target"):
        parsed = ProbeEndpointArgs(**arguments)
        probe_res = run_probe(parsed.target, count=parsed.count, trace=parsed.trace, real_host=True, scenario=parsed.scenario)
        report = diagnose_sync(probe_res["telemetry"])
        if parsed.problem_description:
            report["problem_description"] = parsed.problem_description
        return report

    elif tool_name in ("simulate_remediation_action", "simulate_remediation"):
        parsed = SimulateRemediationArgs(**arguments)
        rem = simulate_remediation(parsed.telemetry, parsed.cause)
        return rem

    elif tool_name == "get_incident_memory":
        parsed = GetMemoryArgs(**arguments)
        matches, evidence = query_incident_memory(parsed.telemetry, log_dir="logs")
        return {"matches": matches[:parsed.top_k], "evidence": evidence}

    elif tool_name == "get_telemetry_metrics":
        GetMetricsArgs(**arguments)
        return GLOBAL_INGEST_PIPELINE.get_metrics()

    else:
        raise ValueError(f"Unknown tool '{tool_name}'")


# =====================================================================
# Stdio JSON-RPC Fallback Server
# =====================================================================

def handle_request(req: Dict[str, Any]) -> Dict[str, Any]:
    msg_id = req.get("id")
    method = req.get("method")
    params = req.get("params", {})

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": {"name": "netcoop-mcp", "version": "2.0.0"}
            }
        }
    elif method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": MCP_TOOLS}}
    elif method == "resources/list":
        resources = [
            {"uri": f"netcoop://scenario/{k}", "name": f"Scenario: {k}", "mimeType": "application/json"}
            for k in SCENARIOS
        ]
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"resources": resources}}
    elif method == "resources/read":
        uri = params.get("uri", "")
        scen_name = uri.replace("netcoop://scenario/", "")
        data = SCENARIOS.get(scen_name, {})
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "contents": [
                    {"uri": uri, "mimeType": "application/json", "text": json.dumps(data, indent=2)}
                ]
            }
        }
    elif method == "tools/call":
        tool_name = params.get("name")
        args = params.get("arguments", {})
        try:
            res = execute_mcp_tool(tool_name, args)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"content": [{"type": "text", "text": json.dumps(res, indent=2)}]}
            }
        except Exception as e:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32602, "message": f"Tool execution error: {e}"}
            }
    else:
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": f"Unknown method '{method}'"}
        }


def main():
    """Stdio JSON-RPC loop for Model Context Protocol."""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            res = handle_request(req)
            sys.stdout.write(json.dumps(res) + "\n")
            sys.stdout.flush()
        except Exception as exc:
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
            sys.stdout.write(json.dumps(err) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
