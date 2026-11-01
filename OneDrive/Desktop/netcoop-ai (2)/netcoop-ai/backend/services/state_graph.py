"""NetCoop AI: Lightweight State-Graph Orchestration Engine.

A deterministic, dependency-free async state graph engine supporting:
- Typed Pydantic state (DiagnosticGraphState)
- Async nodes returning partial state updates
- Deterministic and conditional edges
- State reducers (append, merge, max_confidence, set_once)
- Conversational context and state mutation event emission for UI streaming
"""
import asyncio
import copy
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Union
from pydantic import BaseModel, ConfigDict, Field


class DiagnosticGraphState(BaseModel):
    """Strongly typed state schema flowing through the NetCoop state graph."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    incident_id: str = "INC-AUTO"
    device_id: str = "UNKNOWN_DEVICE"
    telemetry: Dict[str, Any] = Field(default_factory=dict)
    normalized_telemetry: Dict[str, Any] = Field(default_factory=dict)
    messages: List[Dict[str, Any]] = Field(default_factory=list)
    findings: List[Dict[str, Any]] = Field(default_factory=list)
    similar_incidents: List[Dict[str, Any]] = Field(default_factory=list)
    hypotheses: List[Dict[str, Any]] = Field(default_factory=list)
    negotiation: Optional[Dict[str, Any]] = None
    blast_radius: Optional[Dict[str, Any]] = None
    critic_review: Optional[Dict[str, Any]] = None
    anomaly_detection: Optional[Dict[str, Any]] = None
    traffic_engineering: Optional[Dict[str, Any]] = None
    final_report: Optional[Dict[str, Any]] = None
    transition_history: List[Dict[str, Any]] = Field(default_factory=list)
    context: Dict[str, Any] = Field(default_factory=dict)



# =====================================================================
# Reducers
# =====================================================================

def append_reducer(existing: List[Any], incoming: Union[List[Any], Any]) -> List[Any]:
    """Appends incoming element(s) to existing list."""
    res = list(existing or [])
    if isinstance(incoming, list):
        res.extend(incoming)
    elif incoming is not None:
        res.append(incoming)
    return res


def merge_dict_reducer(existing: Dict[str, Any], incoming: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Shallow-merges incoming dictionary into existing dictionary."""
    res = dict(existing or {})
    if incoming and isinstance(incoming, dict):
        res.update(incoming)
    return res


def set_once_reducer(existing: Any, incoming: Any) -> Any:
    """Sets value only if existing is empty/None."""
    if existing is not None and existing != "" and existing != "INC-AUTO" and existing != "UNKNOWN_DEVICE":
        return existing
    return incoming if incoming is not None else existing


def max_confidence_reducer(existing: List[Dict[str, Any]], incoming: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Merges hypotheses by cause, retaining highest confidence."""
    by_cause: Dict[str, Dict[str, Any]] = {}
    for h in (existing or []):
        c = h.get("cause")
        if c:
            by_cause[c] = h
    for h in (incoming or []):
        c = h.get("cause")
        if not c:
            continue
        if c not in by_cause or h.get("confidence", 0) > by_cause[c].get("confidence", 0):
            by_cause[c] = h
    return list(by_cause.values())


# State field reducer mapping
REDUCERS: Dict[str, Callable[[Any, Any], Any]] = {
    "messages": append_reducer,
    "findings": append_reducer,
    "similar_incidents": append_reducer,
    "transition_history": append_reducer,
    "hypotheses": max_confidence_reducer,
    "context": merge_dict_reducer,
    "incident_id": set_once_reducer,
    "device_id": set_once_reducer,
}


def apply_state_updates(state: DiagnosticGraphState, updates: Dict[str, Any]) -> DiagnosticGraphState:
    """Applies a dictionary of partial updates to the state using configured reducers."""
    data = state.model_dump()
    for key, val in updates.items():
        if key in REDUCERS:
            data[key] = REDUCERS[key](data.get(key), val)
        else:
            data[key] = val
    return DiagnosticGraphState(**data)


# =====================================================================
# State Graph Engine
# =====================================================================

NodeHandler = Callable[[DiagnosticGraphState], Awaitable[Dict[str, Any]]]
RouterFn = Callable[[DiagnosticGraphState], Union[str, Awaitable[str]]]


class ExecutableGraph:
    """Compiled state graph ready for execution."""

    def __init__(
        self,
        nodes: Dict[str, NodeHandler],
        edges: Dict[str, str],
        conditional_edges: Dict[str, Dict[str, Any]],
        entry_point: str,
        finish_point: str,
    ):
        self.nodes = nodes
        self.edges = edges
        self.conditional_edges = conditional_edges
        self.entry_point = entry_point
        self.finish_point = finish_point

    async def invoke(
        self,
        initial_state: Union[DiagnosticGraphState, Dict[str, Any]],
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
        max_steps: int = 25,
    ) -> DiagnosticGraphState:
        """Executes the state graph starting from entry_point until finish_point or end."""
        if isinstance(initial_state, dict):
            current_state = DiagnosticGraphState(**initial_state)
        else:
            current_state = initial_state

        current_node = self.entry_point
        step = 0

        while current_node and step < max_steps:
            step += 1
            node_fn = self.nodes.get(current_node)
            if not node_fn:
                break

            # Execute node
            t0 = datetime.now(timezone.utc).isoformat()
            updates = await node_fn(current_state)
            if not isinstance(updates, dict):
                updates = {}

            # Apply state updates
            current_state = apply_state_updates(current_state, updates)

            # Record transition event
            transition_event = {
                "step": step,
                "node": current_node,
                "timestamp": t0,
                "keys_updated": list(updates.keys()),
            }
            current_state = apply_state_updates(current_state, {"transition_history": [transition_event]})

            if on_event:
                try:
                    res = on_event(transition_event)
                    if asyncio.iscoroutine(res):
                        await res
                except Exception:
                    pass

            if current_node == self.finish_point:
                break

            # Resolve next node
            next_node = None
            if current_node in self.conditional_edges:
                cond = self.conditional_edges[current_node]
                router = cond["router"]
                path_map = cond.get("path_map")
                res = router(current_state)
                if asyncio.iscoroutine(res):
                    route_key = await res
                else:
                    route_key = res

                if path_map and route_key in path_map:
                    next_node = path_map[route_key]
                else:
                    next_node = route_key
            elif current_node in self.edges:
                next_node = self.edges[current_node]

            current_node = next_node

        return current_state


class StateGraph:
    """Builder for constructing an executable state graph."""

    def __init__(self):
        self._nodes: Dict[str, NodeHandler] = {}
        self._edges: Dict[str, str] = {}
        self._conditional_edges: Dict[str, Dict[str, Any]] = {}
        self._entry_point: Optional[str] = None
        self._finish_point: Optional[str] = None

    def add_node(self, name: str, handler: NodeHandler) -> "StateGraph":
        """Registers a node with an async handler function."""
        self._nodes[name] = handler
        return self

    def add_edge(self, from_node: str, to_node: str) -> "StateGraph":
        """Registers a deterministic transition edge from one node to another."""
        self._edges[from_node] = to_node
        return self

    def add_conditional_edges(
        self,
        from_node: str,
        router: RouterFn,
        path_map: Optional[Dict[str, str]] = None,
    ) -> "StateGraph":
        """Registers a conditional branch based on router evaluation."""
        self._conditional_edges[from_node] = {
            "router": router,
            "path_map": path_map,
        }
        return self

    def set_entry_point(self, name: str) -> "StateGraph":
        """Sets the initial entry node."""
        self._entry_point = name
        return self

    def set_finish_point(self, name: str) -> "StateGraph":
        """Sets the terminal node."""
        self._finish_point = name
        return self

    def compile(self) -> ExecutableGraph:
        """Compiles graph configuration into an executable graph instance."""
        if not self._entry_point:
            raise ValueError("Entry point must be set before compiling StateGraph")
        return ExecutableGraph(
            nodes=self._nodes,
            edges=self._edges,
            conditional_edges=self._conditional_edges,
            entry_point=self._entry_point,
            finish_point=self._finish_point or "reporting_agent",
        )
