"""Shared tiny LangGraph graphs/models used by pinned environment workers."""

from __future__ import annotations

from typing import Any, TypedDict

from pydantic import BaseModel


class Payload(BaseModel):
    value: int
    label: str


class Attachment(BaseModel):
    name: str
    size: int


class FrameworkInterrupt(BaseModel):
    some_value: str


class UserModel(BaseModel):
    value: int
    label: str


class DefaultState(TypedDict, total=False):
    payload: Payload
    note: str
    count: int


class DictState(TypedDict, total=False):
    payload: dict[str, Any]
    note: str
    count: int


class ExtraState(TypedDict, total=False):
    payload: Payload
    note: str
    count: int
    extra: str


class SummaryState(TypedDict, total=False):
    payload: Payload
    summary: str
    count: int


class DictAccessState(TypedDict, total=False):
    payload: Any
    note: str
    count: int


class ReproState(TypedDict, total=False):
    payload: UserModel | None


def prepare_default(state: dict) -> dict:
    note = str(state.get("note", "init")) + "-p"
    return {"payload": Payload(value=7, label="alpha"), "note": note, "count": 1}


def prepare_dict(state: dict) -> dict:
    note = str(state.get("note", "init")) + "-p"
    return {"payload": {"value": 7, "label": "alpha"}, "note": note, "count": 1}


def review_default(state: dict):
    from langgraph.types import interrupt

    ans = interrupt({"kind": "approval"})
    return {"note": state.get("note", "") + ":" + str(ans)}


def finish_default(state: dict) -> dict:
    payload = state["payload"]
    if not isinstance(payload, Payload):
        raise AttributeError(f"payload is {type(payload).__name__}, expected Payload")
    return {"note": f"done:{payload.label}:{payload.value}"}


def finish_dict_access(state: dict) -> dict:
    payload = state["payload"]
    if isinstance(payload, dict):
        label = payload["label"]
        value = payload["value"]
    else:
        label = payload.label
        value = payload.value
    return {"note": f"done:{label}:{value}"}


def review_summary(state: dict):
    from langgraph.types import interrupt

    ans = interrupt({"kind": "approval"})
    return {"summary": state["summary"] + ":" + str(ans)}


def finish_summary(state: dict) -> dict:
    payload = state["payload"]
    if not isinstance(payload, Payload):
        raise AttributeError(f"payload is {type(payload).__name__}, expected Payload")
    return {"note": f"done:{payload.label}:{payload.value}"}


def repro_populate(state: dict) -> dict:
    return {"payload": UserModel(value=100, label="test_label")}


def repro_suspend(state: dict):
    from langgraph.types import interrupt

    interrupt(FrameworkInterrupt(some_value="waiting for external event"))
    # This attr access fails when the Pydantic model returns as a dict (#7695).
    _label = state["payload"].label
    return state


def build_graph(variant: str):
    """Build one of the tiny graph variants."""
    from langgraph.graph import END, START, StateGraph

    if variant == "old_default":
        g = StateGraph(DefaultState)
        g.add_node("prepare", prepare_default)
        g.add_node("review", review_default)
        g.add_node("finish", finish_default)
        g.add_edge(START, "prepare")
        g.add_edge("prepare", "review")
        g.add_edge("review", "finish")
        g.add_edge("finish", END)
        return g
    if variant == "old_dict":
        g = StateGraph(DictState)
        g.add_node("prepare", prepare_dict)
        g.add_node("review", review_default)
        g.add_node("finish", finish_dict_access)
        g.add_edge(START, "prepare")
        g.add_edge("prepare", "review")
        g.add_edge("review", "finish")
        g.add_edge("finish", END)
        return g
    if variant == "default":
        return build_graph("old_default")
    if variant == "dict":
        g = StateGraph(DictState)
        g.add_node("prepare", prepare_dict)
        g.add_node("review", review_default)
        g.add_node("finish", finish_dict_access)
        g.add_edge(START, "prepare")
        g.add_edge("prepare", "review")
        g.add_edge("review", "finish")
        g.add_edge("finish", END)
        return g
    if variant == "extra":
        g = StateGraph(ExtraState)
        g.add_node("prepare", prepare_default)
        g.add_node("review", review_default)
        g.add_node("finish", finish_default)
        g.add_edge(START, "prepare")
        g.add_edge("prepare", "review")
        g.add_edge("review", "finish")
        g.add_edge("finish", END)
        return g
    if variant == "summary":
        g = StateGraph(SummaryState)
        g.add_node("prepare", prepare_default)
        g.add_node("review", review_summary)
        g.add_node("finish", finish_summary)
        g.add_edge(START, "prepare")
        g.add_edge("prepare", "review")
        g.add_edge("review", "finish")
        g.add_edge("finish", END)
        return g
    if variant == "removed":
        g = StateGraph(DefaultState)
        g.add_node("prepare", prepare_default)
        g.add_node("finish", finish_default)
        g.add_edge(START, "prepare")
        g.add_edge("prepare", "finish")
        g.add_edge("finish", END)
        return g
    if variant == "dict_access":
        g = StateGraph(DictAccessState)
        g.add_node("prepare", prepare_default)
        g.add_node("review", review_default)
        g.add_node("finish", finish_dict_access)
        g.add_edge(START, "prepare")
        g.add_edge("prepare", "review")
        g.add_edge("review", "finish")
        g.add_edge("finish", END)
        return g
    if variant == "repro":
        g = StateGraph(ReproState)
        g.add_node("populate", repro_populate)
        g.add_node("suspend", repro_suspend)
        g.add_edge(START, "populate")
        g.add_edge("populate", "suspend")
        g.add_edge("suspend", END)
        return g
    raise ValueError(f"unknown graph variant: {variant}")
