"""Callia remembers earlier calls and introduces Roshod only on the first real conversation."""

from __future__ import annotations

from datetime import timedelta

from app.models import Call, Callback
from app.services import call_memory
from app.timeutil import now_utc


def _call(employee="E1", **kw):
    base = dict(employee_id=employee, employee_name="x", branch_id="HAMIM", source="auto", priority=0)
    base.update(kw)
    return Call(**base)


async def test_first_call_has_no_memory_and_needs_the_intro(sm):
    async with sm() as s:
        m = await call_memory.memory(s, "E1", None, now_utc())
    assert m == {"roshod_explained_before": False, "earlier_calls": []}


async def test_unanswered_calls_do_not_count_as_explained(sm):
    now = now_utc()
    async with sm() as s:
        s.add(_call(status="no_answer", queued_at=now - timedelta(days=2)))
        s.add(_call(status="declined", queued_at=now - timedelta(days=1)))
        await s.commit()
        m = await call_memory.memory(s, "E1", None, now)
    assert m["roshod_explained_before"] is False
    assert [c["what_happened"] for c in m["earlier_calls"]] == ["declined", "no_answer"]


async def test_dropped_call_and_callback_are_remembered(sm):
    now = now_utc()
    async with sm() as s:
        talked = _call(status="completed", identity_ok=True, outcome="callback_requested",
                       summary_bn="ব্যস্ত ছিলেন, পরে ফোন দিতে বললেন।", queued_at=now - timedelta(days=3))
        dropped = _call(status="completed", identity_ok=True, outcome="dropped", queued_at=now - timedelta(hours=2))
        other = _call(employee="E2", status="completed", identity_ok=True, outcome="interested", queued_at=now)
        s.add_all([talked, dropped, other])
        await s.flush()
        cb = Callback(employee_id="E1", branch_id="HAMIM", due_at=now, requested_text="দুই ঘণ্টা পরে",
                      source_call_id=talked.id, status="done")
        s.add(cb)
        await s.flush()
        this = _call(status="in_progress", source="callback", callback_id=cb.id, queued_at=now)
        s.add(this)
        await s.commit()
        m = await call_memory.memory(s, "E1", this.id, now, "callback", cb.id)
    assert m["roshod_explained_before"] is True
    newest, older = m["earlier_calls"]
    assert newest == {"when": "today", "what_happened": "dropped"}
    assert older["what_happened"] == "callback_requested" and older["when"] == "3 days ago"
    assert older["they_asked_to_call_back"] == "দুই ঘণ্টা পরে" and "ব্যস্ত" in older["summary_bn"]
    assert m["this_is_a_callback"] == {"they_asked": "দুই ঘণ্টা পরে"}
