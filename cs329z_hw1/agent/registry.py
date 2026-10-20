"""Problem 5: Tool registry for schema export, JSON Schema validation, and safe execution."""

from __future__ import annotations

import json
from typing import Iterable

import jsonschema

from cs329z_hw1.types import ToolResult, ToolSpec


class ToolRegistry:
    """Stores ToolSpecs in registration order and validates/executes tool calls safely."""

    def __init__(self, tools: Iterable[ToolSpec] = ()) -> None:
        self._specs: dict[str, ToolSpec] = {}
        for spec in tools:
            self._specs[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        """Return the ToolSpec for ``name``, or None if not registered."""
        if not isinstance(name, str):
            return None
        return self._specs.get(name)

    def schemas(self) -> list[dict]:
        """Return one schema dict per tool in registration order."""
        return [
            {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.parameters,
            }
            for spec in self._specs.values()
        ]

    def validate(self, name: str, args: dict) -> ToolResult | None:
        """Return an unknown_tool or invalid_args ToolResult, or None if valid."""
        if not isinstance(name, str) or name not in self._specs:
            available = ", ".join(self._specs.keys()) if self._specs else "(none)"
            return ToolResult(
                status="unknown_tool",
                content=f"Unknown tool {name!r}. Available tools: {available}.",
            )

        spec = self._specs[name]
        if not isinstance(args, dict):
            return ToolResult(
                status="invalid_args",
                content=(
                    f"Invalid arguments for tool {name!r}: expected a JSON object (dict), "
                    f"got {type(args).__name__}."
                ),
            )

        try:
            jsonschema.Draft202012Validator(spec.parameters).validate(args)
        except jsonschema.ValidationError as exc:
            return ToolResult(
                status="invalid_args",
                content=(
                    f"Invalid arguments for tool {name!r}: {exc.message}. "
                    f"Expected schema: {json.dumps(spec.parameters)}"
                ),
            )
        except Exception as exc:
            return ToolResult(
                status="invalid_args",
                content=f"Invalid arguments for tool {name!r}: {exc}",
            )

        return None

    def execute(self, name: str, args: dict) -> ToolResult:
        """Validate and execute ``name(**args)``, never raising an exception."""
        validation_error = self.validate(name, args)
        if validation_error is not None:
            return validation_error

        spec = self._specs[name]
        try:
            output = spec.fn(**args)
        except Exception as exc:
            return ToolResult(
                status="tool_error",
                content=f"Error executing tool {name!r} ({type(exc).__name__}): {exc}",
            )

        if isinstance(output, ToolResult):
            return output
        return ToolResult(status="ok", content=str(output))
