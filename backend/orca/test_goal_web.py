import http.client
import json
import threading
import unittest
from unittest.mock import patch

import goal_web as web
import test_mobile_goal as mobile
import test_goal_planner as planner


class OwnerApi(unittest.TestCase):
    setUp = mobile.MobileTests.setUp

    def test_http_boundary_and_replay(self):
        server = web.ThreadingHTTPServer(("127.0.0.1",0),web.Handler)
        server.auth = b"Bearer fixture"
        server.config = self.file
        server.policy = server.repository = None
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def request(body, auth="Bearer fixture", origin=None):
            conn = http.client.HTTPConnection(*server.server_address, timeout=4)
            try:
                conn.request("POST","/api/goal-control",json.dumps(body),{
                    "Content-Type":"application/json","Authorization":auth,
                    "Origin":origin or "http://127.0.0.1:"+str(server.server_port)})
                response = conn.getresponse()
                return response.status,json.loads(response.read())
            finally:
                conn.close()
        query = {"id":self.id,"action":"detail"}
        self.assertEqual(request(query,auth="")[0],403)
        self.assertEqual(request(query,origin="https://elsewhere.invalid")[0],403)
        status,data = request(query)
        self.assertEqual(status,200)
        self.assertEqual(data["steps"][1]["deps"], [1])
        action = dict(query,action="command",command="pause "+str(data["status"]["revision"]))
        self.assertEqual(request(action)[1]["phase"],"paused")
        self.assertEqual(request(action)[0],409)
        self.assertEqual(request(dict(action,command="shell"))[0],409)
        self.assertEqual(request(dict(query,id="other"))[0],409)

    def test_resource_version(self):
        def run(action,**kw):
            return web.dispatch(self.file,None,dict(action=action,**kw))
        rev=run("resources")["revision"]
        run("capacity",limit=3,revision=rev)
        with self.assertRaises(ValueError):
            run("capacity",limit=4,revision=rev)
        self.assertEqual(run("resources")["agentPool"]["maxConcurrent"],3)


class Plans(unittest.TestCase):
    setUp=planner.GoalPlannerTests.setUp
    factory=planner.GoalPlannerTests.factory
    plan=planner.GoalPlannerTests.plan

    def test_memory_choices_are_scoped_and_pinned_through_activation(self):
        import hashlib
        import seat_files
        config=self.root/"goals.json"
        config.write_text(json.dumps(dict(version=1,db=str(self.db),dataDir=str(self.root),goals=[])))
        authorization=dict(self.envelope)
        original=authorization.pop("originalInput")
        configured=b"configured memory"
        selected=b"selected private memory"
        configured_sha=hashlib.sha256(configured).hexdigest()
        selected_sha=hashlib.sha256(selected).hexdigest()
        for data,digest in ((configured,configured_sha),(selected,selected_sha)):
            path=seat_files.memory_path(dict(db=str(self.db),dataDir=str(self.root)),"work","bing.1",digest)
            path.write_bytes(data)
            path.chmod(0o600)
        policy=config.with_name("intake.json")
        policy.write_text(json.dumps(dict(source="mobile",config=str(config),channel="work",
            authorization=authorization,memories={"bing.1":configured_sha})))

        listing=web.dispatch(config,policy,{"action":"list"})["intake"]
        self.assertEqual(listing["selectedMemories"],{"bing.1":configured_sha})
        self.assertEqual({m["sha256"] for m in listing["memoryChoices"]},{configured_sha,selected_sha})
        self.assertTrue(any(m["preview"]==selected.decode() for m in listing["memoryChoices"]))

        process=web.goal_intake.process
        def fake_process(path,command,text,**kwargs):
            return process(path,command,text,factory=self.factory,**kwargs)
        chosen={"bing.1":selected_sha}
        with patch.object(web.goal_intake,"process",side_effect=fake_process):
            proposal=web.dispatch(config,policy,{"action":"plan","text":original,"memories":chosen})
            self.assertEqual(proposal["state"],"proposal_ready")
            self.assertNotIn(selected.decode(),json.dumps(proposal))
            with self.assertRaises(ValueError):
                web.dispatch(config,policy,{"action":"activate","text":original,
                    "digest":proposal["digest"],"memories":{"bing.1":configured_sha}})
            enrolled=web.dispatch(config,policy,{"action":"activate","text":original,
                "digest":proposal["digest"],"memories":chosen})
        self.assertEqual(enrolled["state"],"enrolled")
        store=web.mobile.ChannelTasks(self.db)
        ids=store.get_task(enrolled["goalId"])["goalContract"]["stepIds"]
        context=json.loads(store.text_input(ids["a"]))["goal"]["contextFiles"]
        self.assertEqual(context["bing.1/MEMORY.md"],selected.decode())
        self.assertNotIn(configured.decode(),json.dumps(context))
        self.assertNotIn(selected.decode(),json.dumps(store.export_console()))

    def test_verified_pending_plan(self):
        config=self.root/"goals.json"
        config.write_text(json.dumps(dict(version=1,db=str(self.db),dataDir=str(self.root),goals=[])))
        self.plan()
        def run(action,**kw):
            return web.dispatch(config,None,dict(action=action,**kw))
        proposal,=run("proposals")["items"]
        with self.assertRaises(ValueError):
            run("enroll",request=proposal["request"],digest="wrong")
        result=run("enroll",request=proposal["request"],digest=proposal["digest"])
        self.assertEqual(result["state"],"enrolled")
        self.assertEqual(run("proposals")["items"],[])
        self.assertEqual(len(run("list")["goals"]),1)
