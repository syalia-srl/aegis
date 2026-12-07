def test_queue_items():
    from aegis.notice_sources import Item
    from aegis.queues import queue_items

    assert queue_items([], 0) == []
    assert queue_items(["review-a", "review-b"], 1) == [
        Item(
            "out", "info", "queue tasks out: 2 running (review-a, review-b), 1 waiting"
        )
    ]
    assert queue_items([], 2) == [Item("out", "info", "queue tasks out: 2 waiting")]


def test_move_worker_moves_the_task_a_session_runs(tmp_path):
    """A cascade handoff (spec 2026-12-07): the task the old session ran is
    the new session's from now on."""
    from aegis.queues import Queues, Task

    class Registry:
        notices = None

    q = Queues(Registry(), None, tmp_path / "queue.jsonl", None)
    t = Task(
        "t-1",
        "general",
        "hello",
        False,
        None,
        str(tmp_path),
        status="running",
        worker="old",
    )
    q.tasks[t.id] = t
    assert q.move_worker("old", "new") is True
    assert t.worker == "new"
    assert q.move_worker("old", "other") is False
