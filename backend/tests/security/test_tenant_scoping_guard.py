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
# Routers whose rows are addressed to a PERSON rather than to an organization.
#
# A notification belongs to one recipient. Every query in such a router filters on
# user_id == user.id, and because a user reaches an organization only through Membership,
# filtering by the authenticated user is STRICTLY NARROWER than filtering by tenant: it
# admits one inbox where tenant scoping would admit the whole school's. Waiving the tenant
# check here is therefore not a relaxation.
#
# The waiver is not taken on trust. test_principal_scoped_routers_filter_by_the_caller
# below proves the claim against the source, so a future query that drops the user_id
# predicate fails even though this file exempts the router from the tenant rule.
PRINCIPAL_SCOPED_ROUTERS = {"notifications.py"}

# The operator router reads ACROSS every tenant, deliberately. Tenant scoping would make
# it useless -- an operator cannot count the schools on the platform from inside one
# school. Its protection is a different mechanism: every endpoint requires a
# Permission.PLATFORM_*, which only OrgRole.SUPER_ADMIN holds.
#
# Proven, not assumed, in two places: test_platform_routers_require_platform_permission
# below checks the source, and tests/security/test_platform_access.py checks over HTTP
# that a school administrator gets 403.
PLATFORM_ROUTERS = {"platform.py"}

LEGACY_UNSCOPED_ROUTERS = {
    # Measured, never estimated. Re-measured after every conversion.
    #
    # History: the first pass reported 84. Teaching the guard to look inside aggregates
    # (select(func.count(Model.id))) and to read parameter ANNOTATIONS rather than
    # variable names found 20 more it had missed, for a true baseline of 104.
    #
    # ALL ELEVEN ROUTERS ARE NOW CONVERTED: every one takes a TenantSession.
    #
    # The 26 findings below are NOT unscoped. They are multi-entity or helper-routed
    # statements whose tenant predicate is applied by a chained .where(db.tenant_clause(...))
    # or inside _scoped(), which an AST scan cannot follow. They stay counted rather than
    # exempted by a name-matching rule that could later be wrong: a security guard should
    # prefer a false positive to a false negative, and an exemption written today is a
    # blind spot tomorrow.
    #
    # Converted with ZERO findings: summaries, candidates, users, processing, reviews,
    # templates, transcripts, recordings, forms.

    # Three multi-entity selects (lines 115, 305, 340), each carrying
    # .where(db.tenant_clause(Interview | Recording | StoredDocument)).
    "admin.py": 8,

    # Every statement flows through _scoped(), which applies db.tenant_clause(Interview)
    # unconditionally and BEFORE the role filter.
    "interviews.py": 18,
}


class _UnscopedQueryVisitor(ast.NodeVisitor):
    """Finds queries against tenant-owned models that are not tenant-scoped.

    Scoping is decided by the parameter's ANNOTATION, not its name. `db.get(Interview, id)`
    is a finding when db is an AsyncSession and correct when db is a TenantSession, and
    both are conventionally called `db`, so the annotation is the only reliable signal.
    """

    SCOPED_TYPES = {"TenantSession"}
    RAW_TYPES = {"AsyncSession", "Session"}

    def __init__(self):
        self.findings: list[str] = []
        self._raw_sessions: set[str] = set()
        self._scoped_sessions: set[str] = set()

    # -- track which names are raw sessions in the enclosing function ------------

    def _enter_function(self, node) -> tuple[set[str], set[str]]:
        saved = (set(self._raw_sessions), set(self._scoped_sessions))
        args = node.args
        for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs]:
            annotation = arg.annotation
            if annotation is None:
                continue
            text = ast.unparse(annotation)
            if any(t in text for t in self.SCOPED_TYPES):
                self._scoped_sessions.add(arg.arg)
                self._raw_sessions.discard(arg.arg)
            elif any(t in text for t in self.RAW_TYPES):
                self._raw_sessions.add(arg.arg)
                self._scoped_sessions.discard(arg.arg)
        return saved

    def visit_FunctionDef(self, node) -> None:
        saved = self._enter_function(node)
        self.generic_visit(node)
        self._raw_sessions, self._scoped_sessions = saved

    visit_AsyncFunctionDef = visit_FunctionDef

    # -- findings ------------------------------------------------------------------

    def visit_Call(self, node: ast.Call) -> None:
        name = self._callee(node)

        # A bare select() is unscoped wherever it appears. db.select() is the scoped form.
        if name == "select":
            # Walk INTO the arguments: select(func.count(Model.id)) names a tenant-owned
            # model just as much as select(Model) does, and the first version is the one
            # that slips through review.
            for arg in node.args:
                for model in self._models_in(arg):
                    self.findings.append(f"line {node.lineno}: select(... {model} ...)")

        elif name and name.endswith(".get") and node.args:
            receiver = name.rsplit(".", 1)[0]
            model = self._model_name(node.args[0])
            if model in TENANT_OWNED_MODELS and receiver in self._raw_sessions:
                self.findings.append(f"line {node.lineno}: {receiver}.get({model})")

        self.generic_visit(node)

    # -- helpers ---------------------------------------------------------------------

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

    @classmethod
    def _models_in(cls, node: ast.AST) -> set[str]:
        """Every tenant-owned model named anywhere inside an expression."""
        found = set()
        direct = cls._model_name(node)
        if direct in TENANT_OWNED_MODELS:
            found.add(direct)
        for child in ast.walk(node):
            name = cls._model_name(child)
            if name in TENANT_OWNED_MODELS:
                found.add(name)
        return found


def _callee_helpers_installed():  # pragma: no cover - documentation anchor
    """_callee, _model_name and _models_in are attached to the visitor below."""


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
    if path.name in PLATFORM_ROUTERS:
        pytest.skip(
            f"{path.name} reads across tenants by design; protected by platform "
            "permissions, proven by test_platform_routers_require_platform_permission"
        )
    if path.name in PRINCIPAL_SCOPED_ROUTERS:
        pytest.skip(
            f"{path.name} is scoped to the authenticated user, which is narrower than "
            "tenant scoping; proven by test_principal_scoped_routers_filter_by_the_caller"
        )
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


@pytest.mark.parametrize("name", sorted(PRINCIPAL_SCOPED_ROUTERS))
def test_principal_scoped_routers_filter_by_the_caller(name):
    """Every query in a principal-scoped router must be restricted to the caller.

    This is what earns the exemption above. Without it, "scoped to the user" would be a
    comment rather than a property, and a handler that forgot the predicate would expose
    one user's inbox -- or, for the mark-read endpoint, let a caller clear notifications
    belonging to somebody else.

    The check is per function: any function that mentions a tenant-owned model must also
    compare that model's user_id to the authenticated user.
    """
    path = API_DIR / name
    tree = ast.parse(path.read_text())
    offenders: list[str] = []

    for func in ast.walk(tree):
        if not isinstance(func, ast.AsyncFunctionDef | ast.FunctionDef):
            continue
        source = ast.dump(func)
        touches_owned_model = any(f"attr='{m}'" in source or f"id='{m}'" in source
                                  for m in TENANT_OWNED_MODELS)
        # A function that only SERIALISES a row it was handed (_out) reads nothing and so
        # cannot leak anything; the handler that fetched the row is where the predicate
        # belongs. Require an actual statement builder before demanding one.
        builds_a_query = any(
            isinstance(node, ast.Call)
            and (
                (isinstance(node.func, ast.Name) and node.func.id in {"select", "update", "delete"})
                or (isinstance(node.func, ast.Attribute)
                    and node.func.attr in {"select", "update", "delete", "execute", "scalar", "scalars"})
            )
            for node in ast.walk(func)
        )
        if not (touches_owned_model and builds_a_query):
            continue
        # The predicate we require: <Model>.user_id == user.id
        filters_by_caller = any(
            isinstance(node, ast.Compare)
            and isinstance(node.left, ast.Attribute)
            and node.left.attr == "user_id"
            and any(
                isinstance(c, ast.Attribute) and c.attr == "id"
                and isinstance(c.value, ast.Name) and c.value.id == "user"
                for c in node.comparators
            )
            for node in ast.walk(func)
        )
        if not filters_by_caller:
            offenders.append(f"{name}:{func.lineno} {func.name}()")

    assert not offenders, (
        "these handlers query notification rows without restricting them to the "
        "authenticated user:\n  " + "\n  ".join(offenders)
    )


@pytest.mark.parametrize("name", sorted(PLATFORM_ROUTERS))
def test_platform_routers_require_platform_permission(name):
    """Every endpoint in a cross-tenant router must demand a platform permission.

    This is what earns the exemption above. The danger is specific and quiet: someone adds
    a convenient endpoint to this router, forgets the dependency, and it inherits the
    file's cross-tenant reach with ordinary-user access. One missing line would expose
    every school on the platform.
    """
    path = API_DIR / name
    tree = ast.parse(path.read_text())
    unprotected: list[str] = []

    for func in ast.walk(tree):
        if not isinstance(func, ast.AsyncFunctionDef | ast.FunctionDef):
            continue
        is_endpoint = any(
            isinstance(d, ast.Call)
            and isinstance(d.func, ast.Attribute)
            and d.func.attr in {"get", "post", "put", "patch", "delete"}
            for d in func.decorator_list
        )
        if not is_endpoint:
            continue
        source = ast.dump(func)
        if "require_permission" not in source or "PLATFORM_" not in source:
            unprotected.append(f"{name}:{func.lineno} {func.name}()")

    assert not unprotected, (
        "cross-tenant endpoints without a platform permission dependency:\n  "
        + "\n  ".join(unprotected)
    )
