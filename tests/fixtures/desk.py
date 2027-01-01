"""Reusable research desk with a temporary database and an offline launcher."""

from polya.api.application import Application
from polya.research import workflow
from polya.research.store import Store

from tests.fixtures.http import HTTPClient
from tests.fixtures.research import RULES, OfflineCase


class ResearchDeskCase(HTTPClient, OfflineCase):
    root = "/api/research"

    def setUp(self):
        super().setUp()
        self.mock("polya.research.settings.writing_rules", return_value=RULES)
        self.app = Application(self.base / "data")
        # Never create a model-capable child from a test. Run the same workflow
        # with our synthetic HTTP transport and a new, approval-bound Store.
        self.start = self.mock("polya.research.operations.background", side_effect=self.offline_child)
        self.session = self.call("GET", self.root + "/session", auth=False)
        self.assertEqual(self.session, dict(token=self.app.token))
        self.select(self.home)

    def tearDown(self):
        self.codex.assert_not_called()
        self.network.assert_not_called()

    def select(self, path):
        self.id = self.call("POST", self.root + "/open", dict(path=str(path)))["id"]
        self.route = self.root + "/" + self.id

    def offline_child(self, args):
        with Store(args.workspace, expected=args.expected) as store:
            workflow.run(store, args.max_steps, resume=args.action == "resume")
        return {"pid": 12345}

    def get(self, part="", **kwargs):
        return self.call("GET", self.route + ("/" + part if part else ""), **kwargs)

    def post_action(self, part, status=200, **body):
        if "stamp" not in body and part not in {"report", "pause"}:
            body.update(stamp=self.get()["stamp"])
        return self.call("POST", self.route + "/" + part, body, status=status)

    def prepare(self, action="run", **options):
        stamp = self.get()["stamp"]
        data = self.post_action("prepare", stamp=stamp, action=action, **options)
        return dict(ticket=data["ticket"], stamp=stamp, confirmed=True)

    def run_offline(self, *args, **kwargs):
        body = self.prepare(*args, **kwargs)
        self.post_action("launch", **body)
        return self.get()
