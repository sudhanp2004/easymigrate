"""What every Render→GCP rule shares: one difference per matching object, and strategies that
only write `target_hints` or exclude the object."""

from __future__ import annotations

from typing import Any, ClassVar

from easymigrate.differences.model import Difference, DifferenceRule, Strategy
from easymigrate.ir.base import IntentObject, IRDocument

MANUAL = Strategy(
    id="manual",
    title="Handle manually",
    effect="nothing is generated for it",
    risk="low",
    manual=True,
)


class RenderRule(DifferenceRule):
    """Abstract. Subclasses say which objects they are about and what each strategy records."""

    id = "RENDER-BASE"
    family = "apps"
    title = ""
    impact = ""
    strategies = (MANUAL,)
    default = "manual"
    source: ClassVar[str] = "render"

    def subjects(self, ir: IRDocument) -> list[IntentObject]:
        raise NotImplementedError

    def context(self, obj: Any) -> dict[str, Any]:
        return {}

    def hints(self, obj: Any, diff: Difference, strategy_id: str) -> dict[str, Any]:
        """The target hints this strategy sets; none for a strategy that is only a note."""
        return {}

    def excludes(self, strategy_id: str) -> bool:
        return self.strategy(strategy_id).manual

    def detect(self, ir: IRDocument) -> list[Difference]:
        return [
            self.difference([obj.id], **self.context(obj))
            for obj in sorted(self.subjects(ir), key=lambda o: o.id)
        ]

    def apply(
        self,
        ir: IRDocument,
        diff: Difference,
        strategy_id: str,
        params: dict[str, Any] | None = None,
    ) -> IRDocument:
        if strategy_id not in {s.id for s in self.allowed_strategies(diff)}:
            raise ValueError(f"unknown strategy {strategy_id!r}")
        doc = ir.model_copy(deep=True)
        objects = []
        for obj in doc.objects:
            if obj.id == diff.subjects[0]:
                if self.excludes(strategy_id):
                    title = self.strategy(strategy_id).title.lower()
                    obj = obj.model_copy(update={"excluded": f"{self.id}: {title}"})
                else:
                    added = self.hints(obj, diff, strategy_id)
                    obj = obj.model_copy(update={"target_hints": {**obj.target_hints, **added}})
            objects.append(obj)
        return doc.model_copy(update={"objects": objects})
