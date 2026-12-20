import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import model_resources as mr


def policy(source, adapter, pool, model, funding="free", order=None):
    return {"id":source,"adapter":adapter,"platform":mr.ADAPTERS[adapter],"quotaPool":pool,"funding":funding,
            "models":[{"id":model,"effortOrder":order or ["low","mid","high"],"capabilities":["text"]}]}


def binding(source, adapter, model, lo="low", hi="high"):
    return {"sourceId":source,"platform":mr.ADAPTERS[adapter],"model":model,"minEffort":lo,"maxEffort":hi}


def option(id, category, values, current):
    return {"id":id,"category":category,"type":"select","currentValue":current,
            "options":[{"value":v,"name":v} for v in values]}


class Fake:
    def __init__(self, source, behavior=None):
        self.source = source; self.behavior = behavior or {}; self.calls=[]; self.text_parts=[]; self.permission_requests=0
        self.config_violation=False; self.closed=False; self.config_guard=None
        self.model="default"; self.effort="low"
        self.models=["default", *source["models"]]
        self.levels=["low","mid","high"]

    def options(self):
        return [option("selected_model","model",self.models,self.model), option("reasoning_effort","thought_level",self.levels,self.effort)]

    def call(self, method, params, timeout):
        self.calls.append((method,params))
        if method == "initialize":
            if self.behavior.get("preflight"):
                return {"error":self.behavior["preflight"]}
            return {"result":{"protocolVersion":1}}
        if method == "session/new":
            return {"result":{"sessionId":"test-session","configOptions":self.options()}}
        if method == "session/set_config_option":
            if params["configId"] == "selected_model":
                if not self.behavior.get("lie_model"):
                    self.model=params["value"]
                if self.behavior.get("changed_levels"):
                    self.levels=self.behavior["changed_levels"]
            else:
                self.effort=params["value"]
                if self.behavior.get("model_changes_after_effort"):
                    self.model="default"
            return {"result":{} if self.behavior.get("missing_readback") else {"configOptions":self.options()}}
        if method == "session/prompt":
            if self.behavior.get("raise_after_prompt"):
                raise OSError("transport")
            if self.behavior.get("prompt_error"):
                return {"error":self.behavior["prompt_error"]}
            if self.behavior.get("outside_bounds"):
                self.effort="low"
                self.config_violation=not self.config_guard(self.options())
            if self.behavior.get("downgrade_inside_bounds"):
                self.effort="mid"
                self.config_violation=not self.config_guard(self.options())
            self.text_parts=["reply"]
            return {"result":{"stopReason":"end_turn"}}
        raise AssertionError(method)

    def close(self): self.closed=True


class ResourceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.sources=[policy("oc","opencode","shared","oc/model"),policy("cx","codex","codex-pool","codex-model")]
        self.index=mr.source_index({"version":1,"sources":self.sources})
        self.bindings=[binding("oc","opencode","oc/model"),binding("cx","codex","codex-model")]
        self.clients=[]; self.behaviors={};self.now=100

    def factory(self,s,cwd):
        self.assertTrue(Path(cwd).is_dir());self.assertEqual(list(Path(cwd).iterdir()),[])
        c=Fake(s,self.behaviors.get(s["id"]));self.clients.append(c);return c

    def run_job(self, invocation="job", **kw):
        return mr.run_bound(self.root,self.index,self.bindings,invocation,"original task",seat="bing.1",action="research",factory=self.factory,now=lambda:self.now,**kw)

    def prompts(self):
        return [(c.source["id"],p) for c in self.clients for m,p in c.calls if m=="session/prompt"]

    def test_registry_no_duplicate_real_routes_or_secrets(self):
        for s in [[*self.sources,{**self.sources[0],"id":"other"}], [{**self.sources[0],"apiKey":"secret"}], [{**self.sources[0],"adapter":"unknown","platform":None}]]:
            with self.assertRaises(ValueError):mr.source_index({"version":1,"sources":s})

    def test_actual_catalog_and_no_prompt(self):
        r=mr.discover(self.index,self.factory)
        self.assertFalse(r["promptVerified"]);self.assertFalse(r["billingVerified"]);self.assertEqual(self.prompts(),[])
        self.assertEqual(r["sources"][0]["status"],"configuration_read")
        self.assertEqual(r["sources"][0]["models"],[{"id":"default","authorized":False},{"id":"oc/model","authorized":True,"effortLevels":["low","mid","high"],"effortOrderVerified":True}])
        self.assertTrue(all(c.closed for c in self.clients))

    def test_grouped_options_and_no_ambiguous_values(self):
        o={"options":[{"group":"g","options":[{"value":"a"},{"value":"b"}]}]}
        self.assertEqual(mr.option_values(o),["a","b"])
        self.assertEqual(mr.option_values({"options":["a","a"]}),[])
        self.assertIsNone(mr.model_option([option("model","model",["a"],"a"),option("another","model",["b"],"b")]))

    def test_model_and_effort_confirmed_before_prompt(self):
        r=self.run_job(effort="max")
        self.assertEqual(r["state"],"completed");self.assertEqual(r["attempts"][0]["effort"],"high")
        self.assertEqual(self.clients[0].model,"oc/model");self.assertEqual(len(self.prompts()),1)
        self.assertEqual(self.run_job(effort="max"),r);self.assertEqual(len(self.clients),1)
        self.assertEqual((self.root/"resource-receipts/job.json").stat().st_mode&0o777,0o600)

    def test_unconfirmed_model_fallback_no_prompt_on_wrong_model(self):
        self.behaviors["oc"]={"lie_model":True};r=self.run_job()
        self.assertEqual(r["state"],"completed");self.assertEqual(r["attempts"][0]["reason"],"config_not_confirmed")
        self.assertEqual([s for s,_ in self.prompts()],["cx"])

    def test_missing_readback_fallback(self):
        self.behaviors["oc"]={"missing_readback":True};self.assertEqual(self.run_job()["state"],"completed")
        self.assertEqual([s for s,_ in self.prompts()],["cx"])

    def test_effort_change_requires_new_verified_order(self):
        self.behaviors["oc"]={"changed_levels":["low","ultra"]};r=self.run_job()
        self.assertEqual(r["attempts"][0]["reason"],"effort_order_unverified");self.assertEqual([s for s,_ in self.prompts()],["cx"])

    def test_effort_change_cannot_switch_model_silently(self):
        self.behaviors["oc"]={"model_changes_after_effort":True};r=self.run_job(effort="max")
        self.assertEqual(r["attempts"][0]["reason"],"model_changed_with_effort");self.assertEqual([s for s,_ in self.prompts()],["cx"])

    def test_quota_preflight_fallback_and_persistent_recovery(self):
        self.behaviors["oc"]={"preflight":{"code":429,"data":{"retryAfterSeconds":20}}}
        self.assertEqual(self.run_job()["state"],"completed");self.assertEqual([s for s,_ in self.prompts()],["cx"])
        self.clients.clear();self.behaviors.clear();self.now=119
        self.assertEqual(self.run_job("job2")["attempts"][0]["sourceId"],"cx")
        self.now=120;self.assertEqual(self.run_job("job3")["attempts"][0]["sourceId"],"oc")

    def test_shared_pool_does_not_try_alias(self):
        self.sources[1]["quotaPool"]="shared";self.index=mr.source_index({"version":1,"sources":self.sources})
        self.behaviors["oc"]={"preflight":{"code":429}}
        r=self.run_job();self.assertEqual(r["state"],"resource_waiting");self.assertEqual(len(self.clients),1);self.assertEqual(self.prompts(),[])

    def test_prompt_error_never_replays(self):
        self.behaviors["oc"]={"prompt_error":{"code":429}}
        r=self.run_job();self.assertEqual(r["state"],"needs_review");self.assertEqual(len(self.prompts()),1)
        self.assertEqual(self.run_job(),r);self.assertEqual(len(self.clients),1)

    def test_unknown_transport_never_replays(self):
        self.behaviors["oc"]={"raise_after_prompt":True};self.assertEqual(self.run_job()["state"],"needs_review")
        self.assertEqual(len(self.clients),1)

    def test_crash_fence_requires_reconciliation(self):
        r=self.run_job();r["state"]="in_flight";mr.atomic_json(self.root/"resource-receipts/job.json",r)
        self.assertEqual(self.run_job()["state"],"needs_review");self.assertEqual(len(self.clients),1)

    def test_unapproved_paid_or_subscription_not_used(self):
        self.sources[0]["funding"]="metered";self.sources[1]["funding"]="subscription";self.index=mr.source_index({"version":1,"sources":self.sources})
        self.assertEqual(self.run_job()["state"],"resource_waiting");self.assertEqual(self.clients,[])
        self.assertEqual(self.run_job("approved",allow_subscription=True)["state"],"completed")
        self.assertEqual([s for s,_ in self.prompts()],["cx"])

    def test_runtime_outside_bounds_needs_review(self):
        self.bindings[0]["minEffort"]="mid";self.behaviors["oc"]={"outside_bounds":True}
        r=self.run_job(effort="max");self.assertEqual(r["state"],"needs_review");self.assertEqual(len(self.clients),1)

    def test_runtime_downgrade_inside_bounds_needs_review(self):
        self.bindings[0]["minEffort"]="mid";self.behaviors["oc"]={"downgrade_inside_bounds":True}
        r=self.run_job(effort="max")
        self.assertEqual(r["state"],"needs_review");self.assertEqual(len(self.clients),1)
        self.assertEqual(r["attempts"][0]["requestedEffort"],"high")
        self.assertEqual(r["attempts"][0]["observedEffort"],"mid")

    def test_reused_invocation_cannot_change_input_or_effort(self):
        self.run_job()
        with self.assertRaises(ValueError):self.run_job(effort="max")
        self.assertEqual(len(self.clients),1)

    def test_role_and_text_only_gate(self):
        with self.assertRaises(ValueError):mr.run_bound(self.root,self.index,self.bindings,"bad","task",seat="menxia.1",action="implement",factory=self.factory)
        with self.assertRaises(ValueError):self.run_job(required=("tools",))
        self.assertEqual(self.clients,[])

    def test_quota_classification_only_structured(self):
        self.assertIsNone(mr.quota_delay({"message":"HTTP 429"}))
        self.assertIsNone(mr.quota_delay({"data":{"code":[]}}))
        self.assertEqual(mr.quota_delay({"code":429,"data":{"retryAfterSeconds":5}}),5)
        self.assertEqual(mr.quota_delay({"data":{"code":"insufficient_quota"}}),300)


if __name__=="__main__":unittest.main()
