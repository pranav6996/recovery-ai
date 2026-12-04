from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock

import pytest
from django.db import close_old_connections, connections

from recovery import gateway, workflow


@pytest.mark.django_db(transaction=True)
def test_overlapping_approvals_dispatch_once(open_case, monkeypatch):
    case = open_case()
    decision = case.decisions.get()
    start = Barrier(2, timeout=5)
    sends = []
    lock = Lock()

    def deliver(case, decision):
        with lock:
            sends.append(decision.id)

    def approve(actor):
        close_old_connections()
        try:
            start.wait()
            return workflow.progress(workflow.review(decision.id, "approve", actor)).state
        finally:
            connections.close_all()

    monkeypatch.setattr(gateway, "deliver", deliver)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(approve, ["alice", "bob"])) == ["awaiting_event", "awaiting_event"]
    case.refresh_from_db()
    assert case.retry_count == 1 and sends == [decision.id]
    assert case.events.filter(kind="review.approve").count() == 1
