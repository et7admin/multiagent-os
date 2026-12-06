"""The stage graph: stages, routes, gates, reachability and route validation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

END = "end"
StageKind = Literal["worker", "implement", "pr"]
STAGE_KINDS: tuple[str, ...] = ("worker", "implement", "pr")


@dataclass(frozen=True)
class Route:
    """One allowed transition: go to ``to`` when ``when`` is true."""

    to: str
    when: str


@dataclass(frozen=True)
class Gate:
    """A human gate. ``final`` gates end the run as ``handed_off`` instead of pausing it."""

    name: str
    prompt: str
    final: bool = False


@dataclass(frozen=True)
class Stage:
    """One node of the blueprint."""

    name: str
    kind: StageKind = "worker"
    worker: str | None = None
    prompt: str = ""
    routes: tuple[Route, ...] = ()
    gate: Gate | None = None


class RouteError(ValueError):
    """A worker chose a route the stage does not allow."""


@dataclass(frozen=True)
class Blueprint:
    """The validated stage graph. Pure data plus graph queries; no I/O."""

    start: str
    stages: Mapping[str, Stage] = field(default_factory=dict)

    def targets(self, stage: str) -> list[str]:
        """Return the distinct ``to`` values of a stage, in declaration order."""
        seen: list[str] = []
        for route in self.stages[stage].routes:
            if route.to not in seen:
                seen.append(route.to)
        return seen

    def reachable(self) -> set[str]:
        """Stages reachable from ``start`` (``end`` is not a stage and is excluded)."""
        if self.start not in self.stages:
            return set()
        seen: set[str] = set()
        todo = [self.start]
        while todo:
            name = todo.pop()
            if name in seen or name not in self.stages:
                continue
            seen.add(name)
            todo.extend(t for t in self.targets(name) if t != END)
        return seen

    def unknown_targets(self) -> list[tuple[str, str]]:
        """Return ``(stage, target)`` pairs where the target is neither a stage nor ``end``."""
        return [
            (name, route.to)
            for name, stage in self.stages.items()
            for route in stage.routes
            if route.to != END and route.to not in self.stages
        ]

    def validate_route(self, stage: str, route: str) -> Route:
        """Return the matching :class:`Route` or raise :class:`RouteError`."""
        for candidate in self.stages[stage].routes:
            if candidate.to == route:
                return candidate
        allowed = ", ".join(repr(t) for t in self.targets(stage)) or "(none)"
        raise RouteError(f"stage {stage!r} cannot route to {route!r}; allowed: {allowed}")

    def describe(self) -> str:
        """Human-readable blueprint listing, used by ``--dry-run``."""
        lines = [f"start: {self.start}"]
        for name, stage in self.stages.items():
            reach = "" if name in self.reachable() else "  (unreachable)"
            worker = f" worker={stage.worker}" if stage.worker else ""
            lines.append(f"stage {name} [{stage.kind}]{worker}{reach}")
            if stage.gate:
                final = " (final: ends the run as handed_off)" if stage.gate.final else ""
                lines.append(f"  gate {stage.gate.name}{final}")
            lines.extend(f"  -> {route.to}: {route.when}" for route in stage.routes)
        return "\n".join(lines)
