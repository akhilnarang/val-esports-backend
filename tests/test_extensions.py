import sys
import textwrap

import pytest


@pytest.mark.asyncio
async def test_extension_package_loads_and_migrates_into_its_own_version_table(monkeypatch, make_database, tmp_path):
    """A package in EXTENSIONS is imported, and its revisions run after ours under their own version table."""
    import asyncpg
    from sqlalchemy.engine import make_url

    from app import extensions
    from app.core.config import settings
    from app.db.migrations import upgrade_to_head

    package = tmp_path / "sample_extension"
    (package / "migrations").mkdir(parents=True)
    (package / "__init__.py").write_text(
        textwrap.dedent(
            """
            from pathlib import Path

            from app.extensions import Extension

            extension = Extension(name="sample", migrations=Path(__file__).parent / "migrations")
            """
        )
    )
    (package / "migrations" / "a1_things.py").write_text(
        textwrap.dedent(
            """
            import sqlalchemy as sa

            from alembic import op

            revision = "a1"
            down_revision = None
            branch_labels = None
            depends_on = None


            def upgrade():
                op.create_table("sample_things", sa.Column("id", sa.Integer(), primary_key=True))


            def downgrade():
                op.drop_table("sample_things")
            """
        )
    )
    monkeypatch.setattr(settings, "EXTENSIONS", tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))
    extensions.loaded.cache_clear()
    try:
        assert [extension.name for extension in extensions.loaded()] == ["sample"]

        database_url = make_database()
        await upgrade_to_head(database_url)
        url = make_url(database_url).set(drivername="postgresql")
        connection = await asyncpg.connect(url.render_as_string(hide_password=False))
        try:
            assert await connection.fetchval("SELECT to_regclass('sample_things') IS NOT NULL")
            assert await connection.fetchval("SELECT version_num FROM alembic_version_sample") == "a1"
            # Our own history is untouched: its table names only our head.
            assert await connection.fetchval("SELECT count(*) FROM alembic_version") == 1
        finally:
            await connection.close()
    finally:
        extensions.loaded.cache_clear()
        sys.modules.pop("sample_extension", None)
