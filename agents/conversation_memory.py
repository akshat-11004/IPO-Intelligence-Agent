from collections import OrderedDict, deque
from dataclasses import dataclass, field
from threading import Lock

from agents.chat_schemas import AgentResponse, Classification, Parameters
from config.strategy import StrategyConfig


@dataclass
class Conversation:
    turns: deque[tuple[str, AgentResponse]] = field(default_factory=lambda: deque(maxlen=12))
    discussed: deque[str] = field(default_factory=lambda: deque(maxlen=20))
    focus: list[str] = field(default_factory=list)
    selected: str | None = None
    comparison: list[str] = field(default_factory=list)
    pending: Classification | None = None
    parameters: Parameters = field(default_factory=Parameters)
    strategy: StrategyConfig | None = None
    lock: Lock = field(default_factory=Lock, repr=False)


class ConversationMemory:
    def __init__(self):
        self.sessions: OrderedDict[str, Conversation] = OrderedDict()
        self.lock = Lock()

    def session(self, session_id: str) -> Conversation:
        if not session_id or len(session_id) > 128:
            raise ValueError("Use a valid session identifier.")
        with self.lock:
            conversation = self.sessions.setdefault(session_id, Conversation())
            self.sessions.move_to_end(session_id)
            if len(self.sessions) > 32:
                self.sessions.popitem(last=False)
            return conversation

    def clear(self, session_id: str):
        with self.lock:
            self.sessions.pop(session_id, None)
