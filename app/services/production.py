from app.core.database import db_session
ALLOWED = {"planned":{"queued"},"queued":{"generating","planned"},"generating":{"generated","queued"},"generated":{"in_review","queued"},"in_review":{"approved","rejected"},"approved":set(),"rejected":{"queued"}}
class NotFoundError(Exception): pass
class InvalidTransitionError(Exception): pass
def list_shots(status=None):
    with db_session() as c:
        rows = c.execute("SELECT * FROM shots" + (" WHERE status=?" if status else "") + " ORDER BY shot_id", ((status,) if status else ())).fetchall()
        return [dict(r) for r in rows]
def get_shot(sid):
    with db_session() as c:
        r = c.execute("SELECT * FROM shots WHERE shot_id=?", (sid,)).fetchone()
        return dict(r) if r else None
def update_status(sid, target):
    with db_session() as c:
        r = c.execute("SELECT status FROM shots WHERE shot_id=?", (sid,)).fetchone()
        if not r: raise NotFoundError(sid)
        if target not in ALLOWED.get(r["status"], set()):
            raise InvalidTransitionError(f"Cannot transition from {r['status']} to {target}.")
        c.execute("UPDATE shots SET status=?, updated_at=CURRENT_TIMESTAMP WHERE shot_id=?", (target,sid))
    return get_shot(sid)
def add_review(sid, decision, score, notes):
    with db_session() as c:
        r = c.execute("SELECT status FROM shots WHERE shot_id=?", (sid,)).fetchone()
        if not r: raise NotFoundError(sid)
        if r["status"] != "in_review": raise InvalidTransitionError("Shot must be in_review before review.")
        c.execute("INSERT INTO reviews(shot_id,decision,score,notes) VALUES(?,?,?,?)",(sid,decision,score,notes))
        c.execute("UPDATE shots SET status=?, updated_at=CURRENT_TIMESTAMP WHERE shot_id=?",(decision,sid))
    return get_shot(sid)
def summary_metrics():
    with db_session() as c:
        counts=c.execute("SELECT status,COUNT(*) n FROM shots GROUP BY status").fetchall()
        total=c.execute("SELECT COUNT(*) FROM shots").fetchone()[0]
        approved=c.execute("SELECT COUNT(*) FROM shots WHERE status='approved'").fetchone()[0]
        avg=c.execute("SELECT AVG(score) FROM reviews").fetchone()[0]
    return {"total_shots":total,"approved_shots":approved,"approval_rate":round(approved/total,4) if total else 0,"average_review_score":round(avg,2) if avg is not None else None,"status_counts":{r["status"]:r["n"] for r in counts}}
