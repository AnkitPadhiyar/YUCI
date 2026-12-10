import json
from app.core.config import PROJECT_FILE,SEASON_FILE,EPISODE_MANIFEST_DIR
from app.core.database import initialize_database,db_session
def seed():
    initialize_database()
    project=json.loads(PROJECT_FILE.read_text(encoding="utf-8"))
    season=json.loads(SEASON_FILE.read_text(encoding="utf-8"))
    with db_session() as c:
        c.execute("INSERT OR REPLACE INTO project VALUES(?,?,?,?)",(project["project_id"],project["title"],project["season"],project["description"]))
        for ep in season["episodes"]:
            c.execute("INSERT OR IGNORE INTO episodes VALUES(?,?,?)",(ep["episode_id"],ep["title"],season["season_id"]))
            data=json.loads((EPISODE_MANIFEST_DIR/ep["manifest"]).read_text(encoding="utf-8"))
            for s in data["shots"]:
                c.execute("INSERT OR IGNORE INTO shots(shot_id,episode_id,scene,title,duration_seconds,status) VALUES(?,?,?,?,?,?)",(s["shot_id"],data["episode_id"],s["scene"],s["title"],s["duration_seconds"],s.get("status","planned")))
if __name__=="__main__":
    seed()
    print("Database initialized and manifests seeded.")
