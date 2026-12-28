"""Immutable, locally scheduled Earn seasons. Scheduling does not pay prizes."""
import sqlite3

from services.earn_account import _LEADERBOARD_START, _LEADERBOARD_END, _LEADERBOARD_CAMPAIGN



def current_window(con: sqlite3.Connection, now: int):
    """Return the most recently started season, or the original fixed cycle."""
    exists = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='earn_leaderboard_seasons'"
    ).fetchone()
    if exists:
        row = con.execute(
            """SELECT campaign_id, starts_at, ends_at FROM earn_leaderboard_seasons
               WHERE starts_at <= ? ORDER BY starts_at DESC LIMIT 1""", (now,)
        ).fetchone()
        if row:
            from services.earn_funded_awards import is_settled
            if is_settled(con, now):
                return row["campaign_id"], row["starts_at"], row["ends_at"]
    return _LEADERBOARD_CAMPAIGN, _LEADERBOARD_START, _LEADERBOARD_END


def schedule(con, campaign_id: str, start: int, end: int, operator: str, now: int):
    """Called only by the local operator tool inside BEGIN IMMEDIATE."""
    if not con.in_transaction:
        raise ValueError("transaction_required")
    if (not campaign_id or len(campaign_id) > 80 or
            not all(c.isascii() and (c.isalnum() or c in "-_") for c in campaign_id)):
        raise ValueError("invalid_campaign_id")
    if (not operator or len(operator) > 80 or
            not all(c.isascii() and (c.isalnum() or c in "-_.") for c in operator)):
        raise ValueError("invalid_operator_label")
    # executescript would commit the caller's transaction; execute statements individually.
    con.execute("""CREATE TABLE IF NOT EXISTS earn_leaderboard_seasons (
        campaign_id TEXT PRIMARY KEY, starts_at INTEGER NOT NULL,
        ends_at INTEGER NOT NULL, operator_label TEXT NOT NULL, created_at INTEGER NOT NULL,
        CHECK(ends_at > starts_at))""")
    for action in ("UPDATE", "DELETE"):
        con.execute(f"""CREATE TRIGGER IF NOT EXISTS earn_seasons_no_{action.lower()}
            BEFORE {action} ON earn_leaderboard_seasons
            BEGIN SELECT RAISE(ABORT,'immutable_season'); END""")
    prior = con.execute(
        "SELECT starts_at,ends_at FROM earn_leaderboard_seasons WHERE campaign_id=?",
        (campaign_id,),
    ).fetchone()
    if prior:
        if prior["starts_at"] != start or prior["ends_at"] != end:
            raise ValueError("campaign_id_conflict")
        return {"campaign_id": campaign_id, "existing": True}
    from services.earn_funded_awards import is_settled
    if not is_settled(con, now):
        raise ValueError("original_awards_not_settled")
    if start <= now or start < _LEADERBOARD_END or end - start != 30 * 86400:
        raise ValueError("invalid_season_window")
    if campaign_id == _LEADERBOARD_CAMPAIGN:
        raise ValueError("campaign_id_conflict")
    if con.execute("""SELECT 1 FROM earn_leaderboard_seasons
                       WHERE starts_at < ? AND ends_at > ?""", (end, start)).fetchone():
        raise ValueError("season_overlap")
    con.execute("INSERT INTO earn_leaderboard_seasons VALUES (?,?,?,?,?)",
                (campaign_id, start, end, operator, now))
    return {"campaign_id": campaign_id, "starts_at": start, "ends_at": end, "existing": False}
