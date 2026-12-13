import json
import logging
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from threading import BoundedSemaphore
from time import monotonic
from typing import Any

from pydantic import ValidationError

from agents.chat_schemas import Step, Trace
from agents.tool_registry import ToolContext, ToolError, ToolSpec


LOGGER = logging.getLogger(__name__)
POOL_SIZE = 4
POOL = ThreadPoolExecutor(max_workers=POOL_SIZE, thread_name_prefix="ipo-agent")
SLOTS = BoundedSemaphore(POOL_SIZE)


@dataclass(frozen=True)
class ExecutionLimits:
    steps: int = 22
    workers: int = 3
    seconds: float = 18
    candidates: int = 8

    def __post_init__(self):
        if not (1 <= self.steps <= 32 and 1 <= self.workers <= POOL_SIZE and
                0 < self.seconds <= 45 and 1 <= self.candidates <= 20):
            raise ValueError("Execution limits are outside the supported ranges.")


def validate_plan(plan: list[Step], registry: dict[str, ToolSpec], limits: ExecutionLimits):
    if len(plan) > limits.steps:
        raise ValueError("Query exceeds the tool-step limit. Ask about fewer IPOs at a time.")
    ids = {step.id for step in plan}
    if len(ids) != len(plan) or any(step.tool not in registry for step in plan):
        raise ValueError("The tool plan contains an unknown tool or duplicate step.")
    if any(set(step.dependencies) - ids for step in plan):
        raise ValueError("The tool plan contains an unknown dependency.")
    processed = set()
    while len(processed) < len(ids):
        ready = {step.id for step in plan if set(step.dependencies) <= processed} - processed
        if not ready:
            raise ValueError("The tool plan contains a circular dependency.")
        processed.update(ready)


def execute(plan: list[Step], registry: dict[str, ToolSpec], context: ToolContext,
            limits: ExecutionLimits, query_id: str) -> tuple[dict[str, Any], list[Trace]]:
    validate_plan(plan, registry, limits)
    pending = {step.id: step for step in plan}
    results, trace, running, issued = {}, {}, {}, {}
    deadline = monotonic() + limits.seconds

    def record(step, status, started=None, error=None):
        item = Trace(step_id=step.id, tool=step.tool, status=status, error=error,
                     duration_ms=int((monotonic() - started) * 1000) if started is not None else 0)
        trace[step.id] = item
        LOGGER.info("ipo_tool", extra={"query_id": query_id, "tool": step.tool, "outcome": status,
                                       "duration_ms": item.duration_ms})

    while pending or running:
        now = monotonic()
        if now >= deadline:
            for step in pending.values():
                record(step, "skipped", error="Query time budget reached.")
            for future, (step, started) in running.items():
                future.cancel()
                record(step, "timed out", started, "Query time budget reached.")
            break
        for future, (step, started) in list(running.items()):
            if not future.done():
                if now - started >= registry[step.tool].timeout:
                    future.cancel()
                    record(step, "timed out", started, "Tool time budget reached.")
                    del running[future]
                continue
            del running[future]
            try:
                results[step.id] = future.result()
            except ToolError as error:
                record(step, "failed", started, str(error))
            except ValidationError:
                record(step, "failed", started, "The tool arguments or result failed validation.")
            except Exception as error:
                LOGGER.warning("ipo_tool_exception", extra={"query_id": query_id, "tool": step.tool,
                                                              "error_type": type(error).__name__})
                record(step, "failed", started, registry[step.tool].error)
            else:
                record(step, "ok", started)

        for step in list(pending.values()):
            if len(running) >= limits.workers or not all(key in trace for key in step.dependencies):
                continue
            tool = registry[step.tool]
            deps = tuple(results[key] for key in step.dependencies if key in results)
            if step.dependencies and len(deps) < len(step.dependencies) and (not tool.accepts_partial or not deps):
                record(step, "skipped", error="Required result unavailable.")
                del pending[step.id]
                continue
            key = (step.tool, json.dumps(step.arguments, sort_keys=True, default=str),
                   tuple(issued.get(("step", dep), dep) for dep in step.dependencies))
            canonical = issued.get(key)
            if canonical is not None:
                if canonical not in trace:
                    continue
                if canonical in results:
                    results[step.id] = results[canonical]
                    record(step, "cached")
                else:
                    record(step, "skipped", error="An identical tool request failed.")
            elif not SLOTS.acquire(blocking=False):
                continue
            else:
                try:
                    future = POOL.submit(tool.execute, context, step.arguments, deps)
                except Exception:
                    SLOTS.release()
                    raise
                future.add_done_callback(lambda _: SLOTS.release())
                running[future] = (step, monotonic())
                issued[key] = step.id
            issued[("step", step.id)] = canonical or step.id
            del pending[step.id]
        if running or pending:
            wait(tuple(running), timeout=.025, return_when=FIRST_COMPLETED) if running else _pause()
    return results, [trace[step.id] for step in plan]


def _pause():
    from time import sleep

    sleep(.025)
