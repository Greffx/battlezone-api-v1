"""
@module e2e.catalog_support

Putting the rows of `card_catalog` (or of `card_search`, which a database that was used for real
fills with the terms of real players) aside for a test and giving them back, in a table of the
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


def restore(
    backup: str, where: str = None, table: str = "card_catalog", key: str = "game, lang"
) -> bool:
    """Give back the rows put aside in `backup`, if that table is still there.

    Args:
        backup (str): name of the table the rows were put in
        where (str): the condition the rows were put aside by: the rows of `table` it
            matches (what the test wrote meanwhile) go too. None, for a run that was cut short and
            whose condition is not known: only the rows with a key that is in `backup` are replaced
        table (str): the table the rows come from
        key (str): the columns that tell a row of `table` from another
    Returns:
        bool: True when there was something to give back (a run was cut short)
    """
    if not _run("SELECT to_regclass(%(name)s) AS found", {"name": backup}, fetch=True)[0]["found"]:
        return False

    if where:
        _run(f"DELETE FROM {table} WHERE {where}")

    _run(f"DELETE FROM {table} WHERE ({key}) IN (SELECT {key} FROM {backup})")
    _run(f"INSERT INTO {table} SELECT * FROM {backup}")
    _run(f"DROP TABLE {backup}")

    return True


def put_aside(
    backup: str, where: str = "TRUE", table: str = "card_catalog", key: str = "game, lang"
) -> list:
    """Move the rows of `table` that match `where` into the table `backup`.

    A table from an earlier run that did not finish is given back first. The caller gives the
    rows back with `restore` in its cleanup.

    Args:
        backup (str): name of the table to keep the rows in
        where (str): a literal condition on `table`, written by the test
        table (str): the table whose rows are put aside
        key (str): the columns that tell a row of `table` from another
    Returns:
        list: the (game, lang, cards) of the rows put aside of `card_catalog`; their count for
            another table
    """
    if restore(backup, None, table, key):
        print(f"e2e catalog: the rows of a run that was cut short were given back from {backup}")

    _run(f"CREATE TABLE {backup} AS SELECT * FROM {table} WHERE {where}")
    _run(f"DELETE FROM {table} WHERE {where}")

    if table != "card_catalog":
        return _run(f"SELECT count(*) AS total FROM {backup}", fetch=True)[0]["total"]

    rows = _run(f"SELECT game, lang, cards FROM {backup} ORDER BY 1, 2", fetch=True)

    return [tuple(row.values()) for row in rows]
