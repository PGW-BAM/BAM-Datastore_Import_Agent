"""The person sees what a task cost (and that the figure is incomplete when a price was unknown)."""

import kit

from bam_app.providers.base import RunResult


class Priced:
    """Plays the finished results like the replay provider, but under the name of a real provider and with costs."""

    def __init__(self, inner, costs):
        self.inner, self.costs, self.id = inner, list(costs), "api_openai"

    def probe(self):
        return self.inner.probe()

    def run(self, task, on_event=None):
        done = self.inner.run(task, on_event)
        cost = self.costs[min(len(self.costs) - 1, self.calls())]
        self.n += 1
        return RunResult(ok=done.ok, error=done.error, message=done.message, cost=cost, log=done.log)

    n = 0

    def calls(self):
        return self.n


def notes_of(root, monkeypatch, costs):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root)
    if costs is not False:
        flow.ctx.provider = Priced(flow.ctx.provider, costs)
    kit.drive(flow, stop_at="freigabe")
    return [n for n in flow.notes if n.startswith("Kosten dieser Aufgabe")]


def test_a_priced_run_shows_its_cost(root, monkeypatch):
    notes = notes_of(root, monkeypatch, [0.25])
    assert notes and all(n.endswith("USD") for n in notes) and all("unvollständig" not in n for n in notes)
    assert any(n.startswith("Kosten dieser Aufgabe (interview_runde): 0.25 USD") for n in notes)


def test_a_run_without_a_price_makes_the_figure_incomplete(root, monkeypatch):
    notes = notes_of(root, monkeypatch, [None])
    assert notes and all("0.00 USD (unvollständig: für mindestens einen Lauf ist der Preis unbekannt)" in n for n in notes)


def test_one_priced_and_one_unpriced_run_of_a_task(root, monkeypatch):
    from bam_app import steps, tasks

    flow = kit.make_flow(root)
    flow.ctx.provider = Priced(flow.ctx.provider, [0.25, None])
    monkeypatch.setattr(tasks, "run_task", lambda ctx, spec, **kw: tasks.TaskResult(ok=True, runs=2, cost=0.25, cost_unknown=True))
    assert steps._task(flow, "prd") is None
    assert flow.notes[-1] == ("Kosten dieser Aufgabe (prd): 0.25 USD (unvollständig: für mindestens einen Lauf ist der "
                              "Preis unbekannt)")
    monkeypatch.setattr(tasks, "run_task", lambda ctx, spec, **kw: tasks.TaskResult(ok=True, runs=0))
    flow.notes.clear()
    steps._task(flow, "prd")
    assert flow.notes == []                          # nothing ran: nothing to show


def test_the_replay_provider_shows_no_cost(root, monkeypatch):
    assert notes_of(root, monkeypatch, False) == []
