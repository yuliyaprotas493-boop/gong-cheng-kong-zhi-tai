"""Isolated synthetic quota evidence and real local roster/receipt integration."""
import datetime
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import model_resources as mr
import quota_evidence as qe
import resource_config
from test_model_resources import Fake, policy, binding
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hud"))
import bot_quota
import collector


def stamp(offset=0):
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=offset)).isoformat()


def quota(*providers, offset=0):
    return {"fetched_at": stamp(offset), "providers": list(providers)}


def row(provider, lanes, **kw):
    return {"provider": provider, "ok": True, "lanes": lanes, **kw}


class QuotaEvidence(unittest.TestCase):
    def test_weekly_healthy_but_short_window_exhausted(self):
        q = quota(row("opencode-go", [{"window":"weekly","used_pct":1}, {"window":"rolling","used_pct":100}]))
        e = qe.route_evidence(q, "opencode-go", "m")
        self.assertEqual(e["status"], "low_quota")
        self.assertEqual(e["weekRemainPct"], 99)
        self.assertEqual(e["limitingRemainPct"], 0)

    def test_qoder_credits_not_weekly(self):
        q = quota(row("qoder-cn", [{"window":"credits","remaining":3,"total":10,"used":7}]))
        e = qe.route_evidence(q, "qoder-cn", "m")
        self.assertEqual(e["status"], "quota_ok")
        self.assertIsNone(e["weekRemainPct"])
        self.assertEqual(e["limitingRemainPct"], 30)

    def test_invalid_numbers_and_model_aliases_not_usable(self):
        for value in [True, -1, 101, float("nan"), float("inf"), "20", None]:
            q = quota(row("glm", [{"unit":6,"percentage":value}]))
            self.assertEqual(qe.route_evidence(q, "glm", "m")["status"], "quota_unknown")
        q = quota(row("minimax", [{"model":"other","remain_week_pct":100,"remain_5h_pct":100}]))
        self.assertEqual(qe.route_evidence(q, "minimax", "m")["status"], "quota_unknown")

    def test_antigravity_gemini_lanes_and_minimax_general_lane(self):
        q = quota(row("antigravity", [
            {"model":"Gemini Models","window":"Weekly Limit Remaining",
             "remain_pct":27,"resets_at":stamp(3600)},
            {"model":"Gemini Models","window":"Five Hour Limit Remaining",
             "remain_pct":97,"resets_at":stamp(3600)},
            {"model":"Claude and GPT models","window":"Weekly Limit Remaining",
             "remain_pct":50,"resets_at":stamp(3600)}]))
        e = qe.route_evidence(q, "antigravity", "gemini-4-neon")
        self.assertEqual(e["status"], "quota_ok")
        self.assertEqual(e["weekRemainPct"], 27)
        self.assertEqual(e["limitingRemainPct"], 27)
        # claude-* never maps onto agy quota (family guard)
        self.assertEqual(qe.route_evidence(q, "antigravity", "claude-opus-5-5")["status"],
                         "quota_unknown")
        q2 = quota(row("minimax", [{"model":"general","remain_week_pct":96,
                                     "remain_5h_pct":100}]))
        e2 = qe.route_evidence(q2, "minimax", "minimax/MiniMax-M4")
        self.assertEqual(e2["status"], "quota_ok")
        self.assertEqual(e2["weekRemainPct"], 96)
        self.assertEqual(qe.route_evidence(q2, "minimax", "other")["status"],
                         "quota_unknown")

    def test_stale_future_duplicate_and_failure(self):
        p = row("glm", [{"unit":6,"percentage":20}])
        for q in [quota(p, offset=-901), quota(p, offset=30), {**quota(p),"refreshFailed":True}]:
            self.assertEqual(qe.route_evidence(q,"glm","m")["status"],"stale")
        self.assertEqual(qe.route_evidence(quota(p,p),"glm","m")["status"],"provider_missing")

    def test_timezone_naive_fetch_time_fails_closed(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        local_naive = now.astimezone().replace(tzinfo=None).isoformat()
        evidence = quota(row("glm", [{"unit":6,"percentage":20}]))
        evidence["fetched_at"] = local_naive
        self.assertIsNone(qe.age_seconds(local_naive, now))
        self.assertIsNone(qe.age_seconds(now.isoformat(), now.replace(tzinfo=None)))
        self.assertEqual(qe.freshness(evidence, now), "quota_stale_or_invalid_time")
        self.assertEqual(qe.route_evidence(evidence, "glm", "m", now)["status"], "stale")

    def test_expired_credits_and_ambiguous_ratio(self):
        q = quota(row("qoder", [{"window":"credits","remaining":90,"total":100,"expires_at":stamp(-30)}]),
                  row("kimi", [{"window":"limit_7d","used_ratio":1.5}]))
        self.assertEqual(qe.route_evidence(q,"qoder","m")["status"],"quota_unknown")
        self.assertEqual(qe.route_evidence(q,"kimi","m")["status"],"quota_unknown")

    def test_reset_windows_expire_at_the_reset_boundary(self):
        now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
        future = now + datetime.timedelta(minutes=5)
        past = now - datetime.timedelta(seconds=1)
        q = {"fetched_at": now.isoformat(), "providers": [
            row("glm", [{"unit":6,"percentage":5,"next_reset_time":future.isoformat()}]),
            row("opencode-go", [{"window":"weekly","used_pct":5,
                                  "resets_at":future.isoformat()}]),
            row("kimi", [{"window":"limit_7d","used_ratio":0.05,
                          "resets_at":past.isoformat()}]),
        ]}
        glm = qe.route_evidence(q, "glm", "m", now)
        opencode = qe.route_evidence(q, "opencode-go", "m", now)
        kimi = qe.route_evidence(q, "kimi", "m", now)
        self.assertEqual(glm["status"], "quota_ok")
        self.assertEqual(glm["windows"][0]["resetAt"], future.isoformat())
        self.assertEqual(opencode["status"], "quota_ok")
        self.assertEqual(opencode["windows"][0]["resetAt"], future.isoformat())
        self.assertEqual(kimi["status"], "quota_unknown")

    def test_unparseable_reset_metadata_cannot_certify_quota(self):
        for value in ("tomorrow-ish", "2026-12-18T10:00:00", 10 ** 10000):
            q = quota(row("glm", [{"unit":6,"percentage":5,"next_reset_time":value}]))
            self.assertEqual(qe.route_evidence(q, "glm", "m")["status"], "quota_unknown")


class QuotaGate(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sources = [dict(policy("oc","opencode","oc-pool","oc/model"), quotaProvider="opencode-go"),
                        dict(policy("cx","codex","cx-pool","cx/model"), quotaProvider="glm")]
        self.bindings = [binding("oc","opencode","oc/model"), binding("cx","codex","cx/model")]
        self.raw = {"version":1,"sources":self.sources}
        self.index = mr.source_index(self.raw)
        self.clients = []

    def factory(self, source, cwd):
        c = Fake(source)
        self.clients.append(c)
        return c

    def write_quota(self, first=95, second=10):
        doc = quota(row("opencode-go",[{"window":"weekly","used_pct":first}]),
                    row("glm",[{"unit":6,"percentage":second}]))
        mr.atomic_json(self.root/"quota-live.json", doc)
        return doc

    def run_job(self, **kwargs):
        return mr.run_bound(self.root,self.index,self.bindings,"job","task",
                            seat="bing.1",action="research",factory=self.factory,**kwargs)

    def test_actual_fallback_one_prompt_original_roster_unchanged(self):
        q = self.write_quota()
        reg = mr.org.reconcile({"version":1,"seats":{"bing.1":{"bindings":self.bindings}}})
        mr.atomic_json(self.root/"organization.json",reg)
        mr.atomic_json(self.root/"model-sources.json",self.raw)
        projection = bot_quota.evaluate(q,reg,self.index)
        self.assertEqual(len(projection["seats"]),14)
        seat = next(s for s in projection["seats"] if s["seatId"]=="bing.1")
        self.assertEqual(seat["status"],"fallback_candidate")
        self.assertIsNone(seat["boundProvider"])
        self.assertEqual(seat["recommendedProvider"],"glm")
        rec = self.run_job()
        self.assertEqual(rec["state"],"completed")
        self.assertEqual([c.source["id"] for c in self.clients],["cx"])
        self.assertEqual(sum(m=="session/prompt" for c in self.clients for m,_ in c.calls),1)
        self.assertEqual(json.loads((self.root/"organization.json").read_text()),reg)

    def test_timezone_naive_quota_blocks_fallback_before_prompt(self):
        q = self.write_quota(first=95, second=10)
        q["fetched_at"] = datetime.datetime.now(datetime.timezone.utc).astimezone().replace(
            tzinfo=None).isoformat()
        mr.atomic_json(self.root/"quota-live.json", q)
        rec = self.run_job()
        self.assertEqual(rec["state"], "resource_waiting")
        self.assertEqual(self.clients, [])

    def test_unmapped_free_fallback_and_subscription_permission(self):
        self.write_quota()
        self.sources[1].pop("quotaProvider")
        self.index=mr.source_index(self.raw)
        result=self.run_job()
        self.assertEqual(result["state"],"completed")
        self.assertEqual([c.source["id"] for c in self.clients],["cx"])
        self.sources[1]["quotaProvider"]="glm"; self.sources[1]["funding"]="subscription"
        self.index=mr.source_index(self.raw)
        self.clients.clear()
        result=mr.run_bound(self.root,self.index,self.bindings,"job-2","task",seat="bing.1",
                            action="research",factory=self.factory)
        self.assertEqual(result["state"],"resource_waiting")
        self.assertEqual(self.clients,[])

    def test_quota_revoked_during_preflight_no_prompt(self):
        self.write_quota(first=0)
        def change():
            self.write_quota(first=100,second=100)
            return True
        self.assertEqual(self.run_job(before_prompt=change)["state"],"resource_waiting")
        self.assertFalse(any(m=="session/prompt" for c in self.clients for m,_ in c.calls))

    def test_elapsed_resets_block_every_candidate_before_prompt(self):
        q = quota(
            row("opencode-go", [{"window":"weekly","used_pct":5,"resets_at":stamp(-30)}]),
            row("glm", [{"unit":6,"percentage":5,"next_reset_time":stamp(-30)}]),
        )
        mr.atomic_json(self.root / "quota-live.json", q)
        rec = self.run_job()
        self.assertEqual(rec["state"], "resource_waiting")
        self.assertEqual(self.clients, [])

    def test_association_ambiguous_rejected(self):
        self.sources[1]["quotaProvider"]="opencode-go"
        with self.assertRaises(ValueError): mr.source_index(self.raw)

    def test_collector_drops_stale_and_old_schema_decisions(self):
        q = self.write_quota()
        reg = mr.org.reconcile({"version":1,"seats":{"bing.1":{"bindings":self.bindings}}})
        doc = bot_quota.evaluate(q,reg,self.index)
        mr.atomic_json(self.root/"bot-quota-live.json",doc)
        with patch.object(collector,"DATA",self.root):
            self.assertFalse(collector.quota_block({})["botQuota"]["stale"])
            mr.atomic_json(self.root/"quota-live.json",{"refreshFailed":True,"providers":[]})
            self.assertEqual(collector.quota_block({})["botQuota"]["seats"],[])
            mr.atomic_json(self.root/"quota-live.json",q)
            doc.pop("bindingVerified")
            mr.atomic_json(self.root/"bot-quota-live.json",doc)
            self.assertTrue(collector.quota_block({})["botQuota"]["stale"])

if __name__=="__main__": unittest.main()
