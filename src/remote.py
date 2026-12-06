"""Same tool surface as Service, routed through a running local web server.

relate-db holds an exclusive lock on the .rl file while a writer has it open, so when the web
UI is running the MCP server and CLI cannot open the diary themselves. They fall back to this
client, which talks to the local API on 127.0.0.1 — still no external network.
"""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request

DEFAULT_URL = os.environ.get("MYSICK_URL", "http://127.0.0.1:8000")


class RemoteService:
    def __init__(self, base_url: str = DEFAULT_URL):
        self.base = base_url.rstrip("/")
        try:
            st = self.status()  # fail fast if nothing (or something else) is listening
            assert isinstance(st, dict) and "persons" in st
        except Exception as e:
            raise RuntimeError(
                f"The diary is locked by another process and no What Made Me Sick server answers at {self.base}. "
                "Set MYSICK_URL to the running UI (e.g. http://127.0.0.1:8001), stop it, "
                "or use a directory-layout diary (MYSICK_DB=mysick.d), which admits read-only readers.") from e

    def _get(self, path, raw=False, **params):
        q = urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
        with urllib.request.urlopen(f"{self.base}{path}{'?' + q if q else ''}", timeout=60) as r:
            body = r.read()
        return body if raw else json.loads(body)

    def _post(self, path, payload=None, data: bytes | None = None):
        if data is None:
            data = json.dumps(payload or {}).encode()
            ctype = "application/json"
        else:
            ctype = "application/octet-stream"
        req = urllib.request.Request(f"{self.base}{path}", data=data, method="POST", headers={"Content-Type": ctype})
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())

    def status(self):
        return self._get("/api/status")

    def timeline(self, person=None):
        return self._get("/api/timeline", person=person)

    def explain_episode(self, episode_id):
        return self._get(f"/api/episodes/{urllib.parse.quote(episode_id)}/trace")

    def check_meal(self, meal_id, symptom=None, person=None):
        return self._get(f"/api/meals/{urllib.parse.quote(meal_id)}/check", symptom=symptom, person=person)

    def top_suspects(self, person=None, symptom=None):
        return self._get("/api/ranking", person=person, symptom=symptom)

    def elimination_check(self, ingredient, since, person=None, symptom=None):
        return self._get("/api/elimination", ingredient=ingredient, since=since, person=person, symptom=symptom)

    def safe_history(self, item, person=None, symptom=None):
        return self._get("/api/safe-history", item=item, person=person, symptom=symptom)

    def household_compare(self, meal_id=None, ingredient=None, start=None, end=None):
        return self._get("/api/household", meal_id=meal_id, ingredient=ingredient, start=start, end=end)

    def interaction_check(self, person=None, episode_id=None, medication=None, meal_id=None, ingredient=None):
        return self._get("/api/interactions", person=person, episode_id=episode_id, medication=medication,
                         meal_id=meal_id, ingredient=ingredient)

    def forward_check(self, item, person=None):
        return self._get("/api/forward", item=item, person=person)

    def cross_symptom(self, person=None):
        return self._get("/api/cross-symptom", person=person)

    def plan_status(self, person=None, plan_id=None):
        r = self._get("/api/plans", person=person)
        if plan_id:
            r["plans"] = [p for p in r["plans"] if p["id"] == plan_id]
        return r

    def weekly_digest(self, person=None, week_start=None):
        return self._post("/api/digest", {"person": person, "week_start": week_start})

    def doctor_export(self, person=None, fmt="html", anonymous=False):
        body = self._get("/api/export", raw=True, person=person, fmt=fmt, anonymous="true" if anonymous else None)
        return body if fmt == "pdf" else body.decode("utf-8")

    def safe_substitutes(self, ingredient, person=None):
        return self._get("/api/substitutes", ingredient=ingredient, person=person)

    def tomorrow_risk(self, person=None, day=None):
        return self._get("/api/tomorrow", person=person, day=day)

    def trends(self, person=None, symptom=None):
        return self._get("/api/trends", person=person, symptom=symptom)

    def run_cypher(self, cypher, params=None):
        return self._post("/api/cypher", {"cypher": cypher, "params": params or {}})

    def cypher_examples(self):
        return self._get("/api/cypher/examples")

    def merge_diary(self, source_path):
        with open(source_path, "rb") as f:
            return self._post("/api/diary/merge", data=f.read())

    def close(self):
        pass


def is_locked(exc: Exception) -> bool:
    return "locked" in str(exc).lower()
