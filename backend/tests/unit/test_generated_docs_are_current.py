"""The generated docs must match the code.

docs/ROLE_PERMISSION_MATRIX.md and docs/ENVIRONMENT_VARIABLES.md are produced from
app/services/permissions.py and app/core/config.py. Generated rather than hand-written
because a hand-written matrix goes stale the first time someone adds a permission and
forgets the document -- and a stale permission matrix is worse than none, since people
trust it.

This fails when the code changed and the docs were not regenerated. Fix:

    python backend/scripts/generate_docs.py
"""

import importlib.util
import pathlib

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "backend" / "scripts" / "generate_docs.py"
DOCS = REPO_ROOT / "docs"


def _generator():
    spec = importlib.util.spec_from_file_location("generate_docs", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(("filename", "builder"), [
    ("ROLE_PERMISSION_MATRIX.md", "role_permission_matrix"),
    ("ENVIRONMENT_VARIABLES.md", "environment_variables"),
])
def test_generated_doc_matches_the_code(filename, builder):
    module = _generator()
    expected = getattr(module, builder)()
    path = DOCS / filename
    assert path.is_file(), f"{filename} is missing; run backend/scripts/generate_docs.py"
    actual = path.read_text(encoding="utf-8")
    assert actual == expected, (
        f"{filename} is out of date with the code. "
        "Run: python backend/scripts/generate_docs.py"
    )


def test_no_secret_value_appears_in_the_environment_doc():
    """The doc lists every setting, so it must never print a secret's value."""
    module = _generator()
    content = module.environment_variables()
    from app.core.config import Settings

    # SECRET_SETTINGS is a denylist that may name settings this version does not have
    # (smtp_password, for one), so only assert on the ones that actually exist.
    real_secrets = module.SECRET_SETTINGS & set(Settings.model_fields)
    assert real_secrets, "the denylist matches no actual setting -- it has gone stale"
    for name in real_secrets:
        assert f"`{name.upper()}`" in content, f"{name} should still be listed by name"
    # The test secret in this process's environment must not have leaked into the output.
    from app.core.config import settings

    assert settings.secret_key not in content
    assert "not shown" in content
