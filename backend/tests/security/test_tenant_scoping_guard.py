"""Static guard: no router may query a tenant-owned model without tenant scoping.

Layer 2 of docs/MULTI_TENANT_ARCHITECTURE.md. The TenantSession makes isolation correct;
this makes it STAY correct. Without it, isolation depends on every future contributor
remembering a convention, and the failure mode is silent.

This is a ratchet, not a cliff. Routers are being converted module by module, so each
unconverted module is listed in LEGACY_UNSCOPED_ROUTERS with the count of findings it
still has. The guard fails when:

  - a module not on the list contains an unscoped query (a NEW violation), or
  - a listed module's count goes UP (a regression), or
  - a listed module reaches zero and was not removed from the list (stale bookkeeping).

Numbers in that list may only ever go down. Delete an entry when its module is converted.
"""

import ast
import pathlib

import pytest

import app.models.models  # noqa: F401 -- importing configures the mappers Base needs
from app.db.base import Base

API_DIR = pathlib.Path(__file__).resolve().parents[1].parent / "app" / "api"

TENANT_OWNED_MODELS = {
    mapper.class_.__name__
    for mapper in Base.registry.mappers
    if "tenant_id" in mapper.class_.__table__.c
}

# Routers still on the raw AsyncSession, with their current finding counts.
# Phase 3 converts these one at a time; each conversion deletes a line here.
LEGACY_UNSCOPED_ROUTERS = {
    # Measured on 2026-12-21, not estimated. 84 call sites across 10 routers.
    "admin.py": 25,
    "candidates.py": 3,
    "forms.py": 15,
    "interviews.py": 15,
    "processing.py": 3,
    "recordings.py": 7,
    "reviews.py": 3,
    "summaries.py": 2,
    "templates.py": 5,
    "transcripts.py": 6,
    # users.py is absent on purpose: it touches only User, which is global by design,
    # so it is already protected by the guard.
}


class _UnscopedQueryVisitor(ast.NodeVisitor):
    """Finds select(Model) and session.get(Model, ...) for tenant-owned models."""

    def __init__(self):
        self.findings: list[str] = []

    def visit_Call(self, node: ast.Call) -> None:
        name = self._callee(node)

        if name == "select":
            for arg in node.args:
                model = self._model_name(arg)
                if model in TENANT_OWNED_MODELS:
                    self.findings.append(f"line {node.lineno}: select({model})")

        elif name and name.endswith(".get") and node.args:
            model = self._model_name(node.args[0])
            if model in TENANT_OWNED_MODELS:
                receiver = name.rsplit(".", 1)[0]
                # A TenantSession.get() IS the scoped call; only raw sessions are findings.
                if receiver in {"db", "session", "self._session"}:
                    self.findings.append(f"line {node.lineno}: {receiver}.get({model})")

        self.generic_visit(node)

    @staticmethod
    def _callee(node: ast.Call) -> str | None:
        func = node.func
        if isinstance(func, ast.Name):
            return func.id
        if isinstance(func, ast.Attribute):
            parts = [func.attr]
            current = func.value
            while isinstance(current, ast.Attribute):
                parts.append(current.attr)
                current = current.value
            if isinstance(current, ast.Name):
                parts.append(current.id)
            return ".".join(reversed(parts))
        return None

    @staticmethod
    def _model_name(node: ast.AST) -> str | None:
        if isinstance(node, ast.Name):
            return node.id
        # Model.__table__ / Model.column
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            return node.value.id
        return None


def _scan(path: pathlib.Path) -> list[str]:
    visitor = _UnscopedQueryVisitor()
    visitor.visit(ast.parse(path.read_text(encoding="utf-8")))
    return visitor.findings


def _router_files() -> list[pathlib.Path]:
    return sorted(
        p for p in API_DIR.glob("*.py")
        if p.name not in {"__init__.py", "deps.py", "health.py", "meta.py", "auth.py"}
    )


def test_tenant_owned_models_were_discovered():
    """If this breaks, the guard below is silently checking nothing."""
    assert len(TENANT_OWNED_MODELS) >= 15, TENANT_OWNED_MODELS
    assert "Candidate" in TENANT_OWNED_MODELS
    assert "Interview" in TENANT_OWNED_MODELS
    # Identity is global and must never appear here.
    assert "User" not in TENANT_OWNED_MODELS


@pytest.mark.parametrize("path", _router_files(), ids=lambda p: p.name)
def test_router_has_no_new_unscoped_queries(path):
    findings = _scan(path)
    allowed = LEGACY_UNSCOPED_ROUTERS.get(path.name)

    if allowed is None:
        assert not findings, (
            f"{path.name} queries tenant-owned models without tenant scoping:\n  "
            + "\n  ".join(findings)
            + "\n\nUse TenantSession (Depends(get_tenant_session)) instead of a raw "
              "AsyncSession. If global access is genuinely required, call .unscoped() "
              "explicitly and say why in a comment."
        )
        return

    assert len(findings) <= allowed, (
        f"{path.name} went from {allowed} unscoped queries to {len(findings)}. "
        "This list may only shrink.\n  " + "\n  ".join(findings)
    )

    assert findings, (
        f"{path.name} has no unscoped queries left but is still listed in "
        "LEGACY_UNSCOPED_ROUTERS. Remove its entry so the guard protects it from now on."
    )


def test_legacy_list_only_names_real_routers():
    """A stale filename in the allowlist would silently exempt nothing, or hide a rename."""
    actual = {p.name for p in _router_files()}
    stale = set(LEGACY_UNSCOPED_ROUTERS) - actual
    assert not stale, f"LEGACY_UNSCOPED_ROUTERS names files that do not exist: {stale}"
