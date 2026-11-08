"""
@module e2e.catalog_support

Putting the rows of `card_catalog` aside for a test and giving them back, in a table of the
database and not in the memory of the test: a run that is killed in the middle (the limit of use
did it once) leaves the rows in the table and the next run gives them back before it begins.
"""

from utils.sql_db_utils import DbUtils


def _run(sql: str, params: dict = None, *, fetch: bool = False):
    """One statement on a connection of its own, committed."""
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(sql, params or {})
            rows = cur.fetchall() if fetch else None
        connection.commit()

        return rows
    finally:
        connection.close()


def restore(backup: str, where: str = None) -> bool:
    """Give back the rows put aside in `backup`, if that table is still there.

    Args:
        backup (str): name of the table the rows were put in
        where (str): the condition the rows were put aside by: the rows of `card_catalog` it
            matches (what the test wrote meanwhile) go too. None, for a run that was cut short and
            whose condition is not known: only the rows with a key that is in `backup` are replaced
    Returns:
        bool: True when there was something to give back (a run was cut short)
    """
    if not _run("SELECT to_regclass(%(name)s) AS found", {"name": backup}, fetch=True)[0]["found"]:
        return False

    if where:
        _run(f"DELETE FROM card_catalog WHERE {where}")

    _run(f"DELETE FROM card_catalog WHERE (game, lang) IN (SELECT game, lang FROM {backup})")
    _run(f"INSERT INTO card_catalog SELECT * FROM {backup}")
    _run(f"DROP TABLE {backup}")

    return True


def put_aside(backup: str, where: str = "TRUE") -> list:
    """Move the rows of `card_catalog` that match `where` into the table `backup`.

    A table from an earlier run that did not finish is given back first. The caller gives the
    rows back with `restore` in its cleanup.

    Args:
        backup (str): name of the table to keep the rows in
        where (str): a literal condition on `card_catalog`, written by the test
    Returns:
        list: the (game, lang, cards) of the rows put aside
    """
    if restore(backup):
        print(f"e2e catalog: the rows of a run that was cut short were given back from {backup}")

    _run(f"CREATE TABLE {backup} AS SELECT * FROM card_catalog WHERE {where}")
    _run(f"DELETE FROM card_catalog WHERE {where}")
    rows = _run(f"SELECT game, lang, cards FROM {backup} ORDER BY 1, 2", fetch=True)

    return [tuple(row.values()) for row in rows]
