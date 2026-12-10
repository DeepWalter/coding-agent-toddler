"""The answer channel a paused tool call waits on.

A pause is one question asked of the user and one answer coming back.
:class:`PendingApproval` is the channel between them: opened by the tool
manager when a call needs an answer, settled by whichever front-end
submits one, and awaited by the call that holds it.

It is one-shot by design: once settled, a later or duplicate answer
lands nowhere, so an answer cannot outlive the question it belongs to.
"""

from __future__ import annotations

import asyncio

from toddler.tools.prompts import (
    DEFAULT_SINGLE_CHOICES,
    AnswerVerdict,
    ChoiceType,
    PromptAnswer,
    PromptChoice,
    PromptChoices,
    Question,
)

__all__ = ["PendingApproval"]


class PendingApproval:
    """The answer channel for one paused call.

    Created when the pause is opened and consumed by the call it paused,
    so an answer cannot outlive the question: a call that finds no
    channel was never paused for, and says so rather than waiting on a
    channel that is not its own — or, worse, reading one left answered
    by the call before it.

    A ``SINGLE`` pause waits for one answer and a ``QUESTION`` pause for
    an answer per question.  The choices ride along so the manager can
    validate those answers against the pause without trusting the
    caller, and the verdict that accepted them is recorded with them, so
    the waiting call acts on the same meaning instead of computing it
    again.  One-shot: once settled, a later answer lands nowhere.
    """

    def __init__(
        self,
        tool_id: str = "",
        choices: PromptChoices = DEFAULT_SINGLE_CHOICES,
    ) -> None:
        self.tool_id = tool_id
        self.choices = choices
        self.event = asyncio.Event()
        self.answers: list[PromptAnswer] | None = None
        self.meaning: AnswerVerdict | None = None
        self.declined = False

    @property
    def questions(self) -> tuple[Question, ...] | None:
        """The questions, when this is a question pause; else ``None``."""
        if self.choices.type is ChoiceType.QUESTION:
            return self.choices.data  # type: ignore[return-value]
        return None

    @property
    def chosen_row(self) -> PromptChoice | None:
        """The row the answer selected, for a single-choice pause."""
        if self.choices.type is not ChoiceType.SINGLE or not self.answers:
            return None
        rows = self.choices.data
        index = self.answers[0].choice
        if 0 <= index < len(rows):
            return rows[index]  # type: ignore[return-value]
        return None

    @property
    def settled(self) -> bool:
        """Whether answers or a decline are recorded."""
        return self.declined or self.answers is not None

    def settle(
        self,
        *,
        declined: bool = False,
        answers: list[PromptAnswer] | None = None,
        meaning: AnswerVerdict | None = None,
    ) -> None:
        """Record the outcome — answers and their verdict, or a decline —
        and release the call it is holding."""
        self.declined = declined
        self.answers = list(answers) if answers is not None else None
        self.meaning = meaning
        self.event.set()
