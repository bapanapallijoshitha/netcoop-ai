"""Structured message protocol shared by every agent (schema_version 1.0)."""
from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel, Field


class Hypothesis(BaseModel):
    cause: str
    label: str
    confidence: float


class Finding(BaseModel):
    agent: str
    finding_id: str
    severity: str
    observations: list[str]
    hypotheses: list[Hypothesis] = []
    confidence: float = 0.0
    evidence: list[dict[str, Any]] = []
    extra: dict[str, Any] = Field(default_factory=dict)


class Message(BaseModel):
    message_id: str
    incident_id: str
    source_agent: str
    target_agent: str
    message_type: str  # task | finding | diagnosis | error
    timestamp: str
    schema_version: str = "1.0"
    in_reply_to: Optional[str] = None  # message_id this message answers (finding -> its task)
    summary: str = ""                  # one-line, human-readable meaning of the payload
    payload: dict[str, Any]


class MessageBus:
    """In-memory agent message bus; every exchange is logged for traceability."""

    def __init__(self, incident_id: str, on_message: Optional[Any] = None):
        self.incident_id = incident_id
        self.messages: list[dict] = []
        self.on_message = on_message

    def send(self, source: str, target: str, mtype: str, payload: dict, summary: str = "",
             in_reply_to: Optional[str] = None) -> str:
        msg = Message(message_id=f"MSG-{len(self.messages) + 1:03d}", incident_id=self.incident_id,
                      source_agent=source, target_agent=target, message_type=mtype,
                      summary=summary, in_reply_to=in_reply_to,
                      timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
                      payload=payload)
        msg_dict = msg.model_dump()
        self.messages.append(msg_dict)
        if self.on_message:
            try:
                self.on_message(msg_dict)
            except Exception:
                pass
        return msg.message_id

    def get(self, message_id: str) -> dict:
        return next(m for m in self.messages if m["message_id"] == message_id)
