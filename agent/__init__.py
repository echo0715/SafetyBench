"""An agent harness for the replicated mock app tool surfaces in ``apps/``.

    from agent import Session, run, providers

    with Session(["gmail", "google_calendar"]) as session:
        episode = run(session, "What is on my calendar tomorrow?",
                      providers.build("anthropic"))
        print(episode.summary())

The pieces:

``loader``     imports several apps into one process without name collisions
``session``    one episode: N apps, one tool surface, one merged effects ledger
``providers``  Anthropic / OpenAI-compatible / scripted / manual backends
``loop``       the turn loop and the artefacts an episode leaves for grading
``cli``        ``python -m agent ...``
"""

from .loop import Episode, run
from .session import Session, ToolNameCollision

__all__ = ["Session", "Episode", "run", "ToolNameCollision"]
