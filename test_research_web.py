"""Exercise the desktop research UI against the real local server contract over in-memory HTTP."""
import base64
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
import zipfile

import api_contract
from polya import Application
from research import cli, graph, manage, report, settings, workflow
from research.store import DATABASE, Store, digest
import test_application
from test_api_contract import check_shape
from test_research import OfflineCase, BRIEF, RULES, TEXT, POLISHED, FACT, review
from test_research_local_bib import reading
from test_research_sources import BALANCE_FINDINGS, BALANCE_TEX, NOTE, RANGE
from workspace import Problem, store_json


def upload(name, value):
    raw = value.encode() if isinstance(value, str) else value
    return dict(name=name, data=base64.b64encode(raw).decode())


def document(**overrides):
    data = dict(id="Note", title="Synthetic Note", authors="A. Example", year="2020", version="v1",
                required=True, allow_api=False)
    data.update(overrides)
    return data


class ResearchHTTP(OfflineCase):
    call = test_application.EditorIntegration.call
    root = "/api/research"

    def setUp(self):
        super().setUp()
        self.mock("research.settings.writing_rules", return_value=RULES)
        self.app = Application(self.base / "data")
        # Never create a model-capable child from a test. Run the same workflow
        # with our synthetic HTTP transport and a new, approval-bound Store.
        self.start = self.mock("research.cli.background", side_effect=self.offline_child)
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

    def test_separate_entry_cookie_and_no_implicit_selection(self):
        self.call("GET", self.root, auth=False, status=403)
        self.call("GET", "/%61pi/research", auth=False, status=403)
        self.get(auth=False, status=403)
        self.call("GET", self.root, headers=["Origin: https://foreign.invalid"], status=403)
        self.call("POST", self.root + "/open", {"path": str(self.home)}, auth=False, status=403)
        self.call("POST", self.root + "/create", {"path": str(self.home)}, auth=False,
                  headers=["Cookie: polya=" + self.app.token], status=403)
        self.assertIn(b"/research.html#new", self.call("GET", "/"))
        self.assertIn(b"/research.js", self.call("GET", "/research.html"))
        for name in ("portal.css", "waves.svg", "research.css", "research-ui.js", "research-views.js",
                     "research.js", "research-setup.js", "research-models.js", "research-records.js"):
            self.assertTrue(self.call("GET", "/" + name, auth=False))
        self.assertEqual(self.app.catalog, {})
        check_shape(api_contract.ResearchCatalog, self.call("GET", self.root))
        check_shape(api_contract.ResearchOverview, self.get())
        check_shape(api_contract.ResearchActivity, self.get("activity"))
        self.assertEqual(len(self.call("GET", self.root)["recent"]), 1)
        self.assertEqual(self.call("DELETE", self.route, {}), dict(forgotten=True))
        self.assertEqual(self.call("GET", self.root)["recent"], [])
        self.assertTrue((self.home / "research.sqlite3").is_file())
        self.get(status=404)
        self.start.assert_not_called()
        self.assertFalse(self.requests)

    def test_provider_switch_invalidates_launch_and_reconfirms_scope_without_rewinding(self):
        from test_research_demand import focus
        from test_research_subscription import PICKER, TOKENS
        self.mock("research.subscription.check_login")
        self.mock("research.codex_catalog.subscription_catalog", return_value=(PICKER, []))
        self.mock("openai_api.list_models", side_effect=AssertionError("unexpected API discovery"))
        self.mock("shutil.which", return_value="/synthetic/codex")
        turn = self.mock("research.subscription.call", return_value=(focus(), TOKENS))
        self.add()
        old = self.prepare()
        before = self.get()
        cfg = dict(self.config, provider="codex", literature_mode="on_demand",
                   budget=dict(self.config["budget"], max_usd="0"))
        self.post_action("config", config=cfg)
        # A round trip to the original configuration cannot revive the old consent.
        self.post_action("config", config=self.config)
        self.post_action("launch", **old, status=409)
        self.post_action("config", config=cfg)
        self.post_action("prepare", action="probe", max_tokens=500, max_usd="1", status=403)
        self.post_action("config", config={k: v for k, v in cfg.items() if k != "provider"}, status=400)
        self.call("POST", self.root + "/models", dict(provider="other"), status=400)
        picker = self.call("POST", self.root + "/models", dict(provider="codex"))
        self.assertEqual([m["id"] for m in picker["models"]], ["test-writer", "test-reader"])
        self.assertEqual(before["state"], self.get()["state"])
        terms = self.post_action("prepare", action="run", max_steps=2)["terms"]
        self.assertEqual(terms["shared"], ["Note"])
        self.assertEqual(terms["config"], cfg)
        self.assertEqual(terms["models"]["write"]["price_source"], "subscription")
        turn.assert_not_called()
        self.start.assert_not_called()
        info = self.run_offline("run", max_steps=2)
        self.assertEqual(info["state"]["stage"], "plan")
        self.assertEqual(info["calls"][0]["provider"], "codex")
        self.assertEqual(info["status"]["usage"]["codex_calls"], 1)
        self.post.assert_not_called()
        stale = self.prepare("resume", max_steps=1)
        self.post_action("config", config=dict(self.config, literature_mode="on_demand"))
        self.post_action("launch", **stale, status=409)
        self.assertEqual(info["state"], self.get()["state"])
        info = self.run_offline("resume", max_steps=1)
        self.assertEqual([r["provider"] for r in info["calls"]], ["codex", "openai"])
        self.assertEqual(info["status"]["usage"]["calls"], 2)
        turn.assert_called_once()
        self.post.assert_called_once()

    def test_model_picker_is_authenticated_read_only_and_explicitly_refreshable(self):
        local = self.mock("research.codex_catalog.list_models", return_value=[
            dict(model="shared", supportedReasoningEfforts=[dict(reasoningEffort="new_level")])])
        api = self.mock("openai_api.list_models", return_value=[dict(id="shared")])
        stamp = self.get()["stamp"]
        route = self.root + "/models"
        self.call("POST", route, {}, auth=False, status=403)
        self.call("POST", route, dict(refresh=1), status=400)
        self.call("POST", route, dict(path=str(self.home)), status=400)
        local.assert_not_called()
        api.assert_not_called()
        result = self.call("POST", route, {})
        check_shape(api_contract.ResearchModelCatalog, result)
        self.assertEqual(result["models"][0]["efforts"], ["new_level"])
        self.assertTrue(result["models"][0]["api"])
        self.assertNotIn(os.environ["OPENAI_API_KEY"], json.dumps(result))
        self.assertEqual(result, self.call("POST", route, {}))
        local.assert_called_once_with()
        api.assert_called_once_with()
        api.return_value = [dict(id="different")]
        changed = self.call("POST", route, dict(refresh=True))
        self.assertFalse(changed["models"][0]["api"])
        self.assertEqual(changed["models"][1]["id"], "different")
        self.assertEqual(local.call_count, 2)
        self.assertEqual(self.get()["stamp"], stamp)
        self.start.assert_not_called()
        self.post.assert_not_called()

    def test_new_or_empty_user_directory_and_explicit_problem(self):
        new = self.root + "/create"
        parent = self.base / "作者选择的位置"
        parent.mkdir()
        data = dict(path=str(parent), child="task one", brief=BRIEF)
        for invalid in ("", "../escape", ".", "/tmp/test", "a/b", "  ", "a\\b"):
            self.call("POST", new, dict(data, child=invalid), status=400)
        self.call("POST", new, dict(data, path=".research/auto"), status=400)
        self.call("POST", new, dict(data, brief={"topic": "T", "goal": " "}), status=400)
        self.assertEqual(list(parent.iterdir()), [])
        result = self.call("POST", new, data)
        self.assertEqual(Path(result["path"]), (parent / "task one").resolve())
        self.call("POST", new, data, status=409)
        self.call("POST", new, dict(path=result["path"], brief=BRIEF), status=400)
        self.call("POST", new, dict(path=result["path"] + "/inner", brief=BRIEF), status=400)
        info = self.call("GET", self.root + "/" + result["id"])
        self.assertEqual(info["brief"], BRIEF)
        self.assertEqual(info["config"], settings.default_settings())
        self.assertEqual(info["status"]["usage"]["calls"], 0)
        self.assertNotIn("secret-synthetic-token", json.dumps(info))
        for name in ("chosen", "create/leaf"):
            direct = parent / name
            if name == "chosen":
                direct.mkdir()
            self.call("POST", new, dict(path=str(direct), brief=BRIEF))
            self.assertTrue((direct / "brief.json").exists())
        existing = parent / "files"
        existing.mkdir()
        paper = existing / "general.tex"
        paper.write_text("must not change")
        self.call("POST", new, dict(path=str(existing), brief=BRIEF), status=400)
        self.assertEqual(paper.read_text(), "must not change")
        self.assertEqual(len(list(existing.iterdir())), 1)
        self.start.assert_not_called()
        self.assertEqual(self.requests, [])

    def test_lookup_is_explicit_shallow_and_does_not_register_or_open_anything(self):
        path = self.root + "/directories"
        folder = self.base / "some other folder"
        folder.mkdir()
        self.call("POST", self.root + "/create", dict(path=str(folder / "nested"), brief=BRIEF))
        (self.base / "alias").symlink_to(self.home)
        untouched = self.home / "research.sqlite3"
        before = self.call("GET", self.root)["recent"]
        stamp = untouched.stat().st_mtime_ns
        self.call("POST", path, dict(path=str(self.base)), auth=False, status=403)
        with patch("research.web.Store", side_effect=AssertionError("must not open a workspace")):
            found = self.call("POST", path, dict(path=str(self.base)))
        self.assertEqual(found["entries"], [dict(name=self.home.name, path=str(self.home.resolve()))])
        self.assertEqual(self.call("GET", self.root)["recent"], before)
        self.assertEqual(untouched.stat().st_mtime_ns, stamp)
        self.start.assert_not_called()

    def test_author_file_is_explicit_local_preview_only(self):
        def parse(file, status=200):
            return self.call("POST", self.root + "/parse", {"file": file}, status=status)
        self.assertEqual(parse(upload("问题.md", "试证明或否定。\n")), {"title": "问题", "text": "试证明或否定。"})
        self.assertEqual(parse(upload("brief.json", json.dumps(BRIEF)))["brief"], BRIEF)
        with patch("pdf_reference.extract_pages", return_value={1:"part 1", 2:"part 2"}):
            self.assertEqual(parse(upload("question.pdf", b"fixture"))["text"], "part 1\n\npart 2")
        parse(upload("brief.json", '{"goal":"a","goal":"b"}'), 400)
        parse(upload("../escape.md", "no"), 400)
        parse(upload("private.py", "no"), 400)
        parse(upload("bad.txt", b"\x01\xff"), 422)
        parse(dict(name="bad.md", data="malformed"), 422)
        parse(upload("huge.tex", b"x" * (1024**2+1)), 413)
        self.assertEqual(self.get()["state"]["brief"], BRIEF)
        self.assertEqual(self.requests, [])

    def test_create_copies_refs_without_granting_access_or_trusting_them(self):
        parent = self.base / "选中的父目录"
        parent.mkdir()
        raw = [TEXT.encode(), b"\x00\xffLOCAL_ONLY", b"<script>alert(2)</script>"]
        files = [upload("底稿.md", raw[0]), upload("底稿.MD", raw[1]), upload("别的 文件.html", raw[2])]
        created = self.call("POST", self.root + "/create",
                            dict(path=str(parent), child="test", brief=BRIEF, refs=files))
        self.select(parent / "test")
        self.assertEqual(created["id"], self.id)
        info = self.get()
        refs = info["state"]["refs"]
        names = ["底稿.md", "底稿 (2).MD", "别的 文件.html"]
        for ref, name, data in zip(refs, names, raw):
            self.assertEqual((ref["name"], ref["size"], ref["sha256"]), (name, len(data), digest(data)))
        self.assertIn("UTF-8", refs[1]["error"])
        self.assertEqual(list(info["state"]["sources"]), ["Local1"])
        local = info["state"]["sources"]["Local1"]
        self.assertFalse(local["allow_api"])
        self.assertFalse(local["required"])
        self.assertEqual(local["filename"], names[0])
        self.assertFalse(any(local[k] for k in ("title", "authors", "year", "version", "doi")))
        self.assertIn("书目待核对", self.get("report")["text"])
        self.assertEqual(info["state"]["evidence"], {})
        self.assertEqual(info["calls"], [])
        self.assertNotIn("LOCAL_ONLY", json.dumps(info))
        for i, name in enumerate(names):
            copy = parent / "test" / "ref" / name
            self.assertEqual(copy.read_bytes(), raw[i])
            self.assertEqual(copy.stat().st_nlink, 1)
            self.assertEqual(self.get(f"artifact/1/ref/{i}"), raw[i])
        self.get("artifact/1/ref/0", auth=False, status=403)
        self.get("artifact/1/ref/..%2Fbrief.json", status=404)
        self.get("artifact/1/ref/3", status=404)
        self.post_action("sources", ref=0, file=files[0], source=document(), status=400)
        self.post_action("sources", ref=2, source=document(), status=400)
        for index in (-1, True, "0", "ref/底稿.md", 3):
            self.post_action("sources", ref=index, source=document(), status=404)
        self.assertEqual(self.get("artifact/1/source/Local1"), raw[0])
        self.post_action("sync", rescan=True)
        self.post_action("config", config=self.config)
        self.assertEqual(self.post_action("prepare", action="run")["terms"]["shared"], [])
        self.start.assert_not_called()
        self.assertFalse(self.requests)
        info = self.run_offline(max_steps=3)
        self.assertEqual(info["state"]["refs"], refs)
        self.assertIn("literature", self.roles())
        for _, _, body in self.requests:
            self.assertNotIn(TEXT.split("\f")[0].strip(), body["input"])
            self.assertNotIn("底稿", body["input"])
            self.assertNotIn("LOCAL_ONLY", body["input"])
        self.post_action("sources", replace=True, source=dict(id="Local1", allow_api=True))
        self.assertEqual(self.post_action("prepare", action="run")["terms"]["shared"], ["Local1"])
        self.assertEqual(self.get()["state"]["refs"], refs)

    def test_changed_or_replaced_local_ref_cannot_be_registered(self):
        dest = self.base / "project"
        self.call("POST", self.root + "/create",
                  dict(path=str(dest), brief=BRIEF, refs=[upload("note.txt", TEXT)]))
        self.select(dest)
        copy = dest / "ref" / "note.txt"
        copy.write_bytes(b"x" * len(TEXT.encode()))
        self.get("artifact/1/ref/0", status=409)
        self.post_action("sources", ref=0, source=document(allow_api=True), status=409)
        copy.unlink()
        copy.symlink_to(self.source_file)
        self.get("artifact/1/ref/0", status=400)
        self.post_action("sources", ref=0, source=document(), status=400)
        self.assertEqual(list(self.get()["state"]["sources"]), ["Local1"])
        self.assertFalse(self.get()["state"]["sources"]["Local1"]["allow_api"])
        self.assertEqual(self.get("artifact/1/source/Local1"), TEXT.encode())
        self.assertEqual(self.get()["status"]["revision"], 1)
        self.assertEqual(self.source_file.read_text(), TEXT)

    def test_local_file_alone_is_sufficient_and_links_still_need_a_catalogue_record(self):
        with patch("pdf_reference.extract_pages", return_value={1: TEXT}):
            result = self.post_action("sources", file=upload("内部报告 2.pdf", b"%PDF-1.4"))
        first = result["source_id"]
        self.assertEqual(self.get("pages/2/" + first)["pages"], {"pdf:1": TEXT})
        second = self.post_action("sources", file=upload("内部报告 2.tex", TEXT),
                                  source={"id": "", "authors": "", "version": ""})["source_id"]
        self.assertNotEqual(first, second)
        info = self.get()
        self.assertEqual(info["state"]["sources"][first]["filename"], "内部报告 2.pdf")
        self.assertEqual(info["state"]["sources"][second]["filename"], "内部报告 2.tex")
        self.assertFalse(any(doc["allow_api"] for doc in info["state"]["sources"].values()))
        self.assertEqual(self.post_action("prepare", action="run")["terms"]["shared"], [])
        self.post_action("sources", source=dict(id=first, allow_api=True), replace=True)
        self.assertEqual(self.post_action("prepare", action="run")["terms"]["shared"], [first])
        self.post_action("sources", file=upload("替换.md", "other"), source=dict(id=first), replace=True)
        self.assertFalse(self.get()["state"]["sources"][first]["allow_api"])
        self.assertEqual(self.get("artifact/2/source/" + first), b"%PDF-1.4")
        self.post_action("sources", source=dict(id="link", doi="10.1234/test"), status=400)
        self.post_action("sources", file=upload("bad.txt", TEXT), source={"year": "not a year"}, status=400)
        self.post_action("sources", file=upload("bad.txt", TEXT), source={"allow_api": "true"}, status=400)
        self.assertFalse(self.requests)
        self.start.assert_not_called()

    def test_extraction_failure_keeps_original_and_one_click_retry_needs_no_fields(self):
        dest = self.base / "scan"
        raw = b"%PDF-1.4"
        with patch("pdf_reference.extract_pages", side_effect=Problem(422, "缺少文本层")):
            self.call("POST", self.root + "/create",
                      dict(path=str(dest), brief=BRIEF, refs=[upload("原文.pdf", raw)]))
        self.select(dest)
        state = self.get()["state"]
        self.assertEqual(state["refs"][0]["error"], "缺少文本层")
        self.assertEqual(state["sources"], {})
        self.assertEqual(self.get("artifact/1/ref/0"), raw)
        with patch("pdf_reference.extract_pages", return_value={1: TEXT}):
            key = self.post_action("sources", ref=0)["source_id"]
        self.assertEqual(self.get("artifact/2/source/" + key), raw)
        self.assertNotIn("error", self.get()["state"]["refs"][0])
        self.assertFalse(self.get()["state"]["sources"][key]["allow_api"])
        self.assertFalse(self.requests)

    def test_invalid_uploads_do_not_leave_a_partial_project(self):
        dest = self.base / "project"
        url = self.root + "/create"
        original = upload("a.bib", "book")
        data = dict(path=str(dest), brief=BRIEF, refs=[original])
        before = self.call("GET", self.root)
        self.call("POST", url, data, auth=False, status=403)
        for name in ("", ".", "..", "folder/file", "../leak", "dir\\file", "\0", "\r\n", "x"*256):
            self.call("POST", url, dict(data, refs=[original, upload(name, "x")]), status=400)
        for refs, status in ((None, 400), ([str(self.source_file)], 400), ([original] * 65, 413),
                             ([dict(name="bad", data="**")], 422), ([upload("empty", "")], 413)):
            self.call("POST", url, dict(data, refs=refs), status=status)
        with patch("research.store.MAX_REFS_BYTES", 7):
            self.call("POST", url, dict(data, refs=[original, original]), status=413)
        self.assertFalse(dest.exists())
        self.assertFalse((self.base / "leak").exists())
        self.assertEqual(self.call("GET", self.root), before)
        self.call("POST", url, data)
        self.assertEqual((dest / "ref" / "a.bib").read_text(), "book")

    def test_publication_failure_rolls_back_only_our_files_and_allows_retry(self):
        dest = self.base / "选中的空目录"
        data = dict(path=str(dest), brief=BRIEF, refs=[upload("note.tex", TEXT)])
        link = os.link
        def fail_last(src, target):
            if target == dest.resolve() / DATABASE:
                raise OSError("simulated disk failure")
            return link(src, target)
        with patch("research.store.os.link", side_effect=fail_last):
            self.call("POST", self.root + "/create", data, status=409)
            self.assertFalse(dest.exists())
            dest.mkdir()
            self.call("POST", self.root + "/create", data, status=409)
            self.assertEqual(list(dest.iterdir()), [])
        self.call("POST", self.root + "/create", data)
        self.assertEqual((dest / "ref" / "note.tex").read_bytes(), TEXT.encode())

    def test_problem_template_and_goal_change_are_never_silent(self):
        with patch.object(settings, "ROOT", self.base):
            self.assertIsNone(self.call("GET", self.root)["template"])
        template = self.call("GET", self.root)["template"]
        self.assertIn("zero", template["cases"])
        self.assertTrue(template["missing"])
        self.post_action("brief", brief=template, status=400)
        self.assertEqual(self.store.brief(), BRIEF)
        self.post_action("brief", brief=template, accept_goal=True)
        info = self.get()
        self.assertEqual(info["status"]["status"], "needs_input")
        self.assertIsNone(info["start"])
        self.post_action("prepare", action="run", status=409)
        self.post_action("brief", brief=BRIEF, accept_goal=True)
        self.assertEqual(self.get()["status"]["stage"], "collect")
        self.assertEqual(len(self.get()["history"]), 3)
        self.assertEqual(self.requests, [])

    def test_question_first_and_model_only_lookup_from_desk(self):
        from test_research_demand import focus
        self.post_action("config", config=dict(self.config, literature_mode="on_demand"))
        raw = r"\section{Equation} A synthetic model." + " x" * 4000 + " HIDDEN_TAIL"
        doc = dict(id="Template", allow_api=True, purpose="model")
        self.post_action("sources", source=dict(doc, purpose="bad"), file=upload("sample.tex", raw), status=400)
        self.post_action("sources", source=doc, file=upload("sample.tex", raw))
        self.queue["explore"] = [focus("Template", "section 1", "context"), focus()]
        snapshot = self.run_offline(max_steps=2)
        self.assertEqual(snapshot["config"]["literature_mode"], "on_demand")
        self.assertEqual(snapshot["doctor"]["sources"]["Template"]["purpose"], "model")
        self.assertEqual(snapshot["state"]["stage"], "lookup")
        self.assertEqual(self.roles(), ["explore"])
        self.assertNotIn("synthetic model", str(self.requests[0][1]))
        resumed = self.run_offline("resume", max_steps=2)
        self.assertEqual(resumed["state"]["stage"], "plan")
        self.assertEqual(self.roles(), ["explore", "explore"])
        self.assertIn("synthetic model", str(self.requests[1][1]))
        self.assertNotIn("HIDDEN_TAIL", str(self.requests))
        self.assertEqual(resumed["state"]["evidence"], {})
        self.assertIn("按需查找记录", self.get("report")["text"])
        self.assertEqual(self.get("artifact/2/source/Template"), raw.encode())

    def test_unavailable_and_unapproved_sources_block_and_remain_traceable(self):
        doc = document(doi="10.1234/test")
        self.post_action("sources", source=doc)
        self.post_action("prepare", status=409, action="run")
        file = upload("note.txt", TEXT)
        self.post_action("sources", source=doc, file=file, replace=True)
        self.post_action("prepare", status=409, action="run")
        self.post_action("sources", source=doc, file=file, status=409)
        self.post_action("sources", source=dict(doc, allow_api="yes"), replace=True, status=400)
        self.post_action("sources", source=dict(doc, allow_api=True), replace=True)
        snapshot = self.get()
        self.assertEqual(snapshot["status"]["revision"], 4)
        self.assertEqual(snapshot["state"]["sources"]["Note"]["access"], "full_text")
        self.assertEqual(self.get("pages/4/Note")["pages"]["text:2"], TEXT.split("\f")[1].strip())
        self.assertEqual(self.get("pages/3/Note"), self.get("pages/4/Note"))
        self.assertEqual(self.get("artifact/4/source/Note"), TEXT.encode())
        self.assertEqual(self.post_action("prepare", action="run")["terms"]["shared"], ["Note"])
        self.post_action("sources", source=dict(doc, allow_api=False, required=False), replace=True)
        self.assertFalse(self.get()["state"]["sources"]["Note"]["required"])
        self.post_action("restore", revision=4, status=400)
        self.post_action("remove-source", id="Note")
        self.assertFalse(self.get()["state"]["sources"])
        self.assertEqual(self.get("artifact/4/source/Note"), TEXT.encode())
        self.assertEqual(self.requests, [])

    def test_automatic_standard_prices_with_zero_usage_and_unchanged_budget(self):
        catalog = self.call("GET", self.root)
        quotes = catalog["standard_prices"]
        model = "gpt-6.3-astra"
        self.assertEqual(quotes[model], dict(input="8", output="40", cached_input="0.40",
            long_threshold=272000, long_input="16", long_output="60", long_cached_input="0.80"))
        self.assertIn(model, catalog["pricing"]["write_models"])
        self.assertIn("https://developers.openai.com/", catalog["pricing"]["url"])
        budget = dict(max_usd="50", max_tokens=10000000, max_calls=500)
        for prices in ({}, {model: dict(input="8", output="40", cached_input="0.40")}):
            config = dict(self.config, model=model, review_model="gpt-6.2-sol", budget=budget, prices_per_million=prices)
            self.post_action("config", config=config)
            snapshot = self.get()
            check_shape(api_contract.ResearchOverview, snapshot)
            self.assertFalse(snapshot["doctor"]["model_blockers"])
            self.assertEqual(snapshot["status"]["budget"], budget)
            self.assertEqual(snapshot["config"], config)
            for action in ["run", "probe"]:
                options = dict(max_tokens=10000, max_usd="1") if action == "probe" else {}
                terms = self.post_action("prepare", action=action, **options)["terms"]
                self.assertEqual(terms["pricing"], catalog["pricing"])
                self.assertEqual(terms["config"]["budget"], budget)
                for role, key in (("write", model), ("referee", "gpt-6.2-sol")):
                    self.assertEqual(terms["models"][role]["price_source"], "standard")
                    self.assertEqual(terms["config"]["prices_per_million"][key], quotes[key])
                usage = terms["usage"]
                self.assertEqual((usage["calls"], usage["total_tokens"], usage["estimated_usd"],
                                  usage["reserved_usd"]), (0, 0, "0", "0"))
            self.assertEqual(self.store.config(), config)
        self.start.assert_not_called()
        self.post.assert_not_called()

    def test_rejected_tex_location_is_replayed_read_only_on_the_original_checkpoint(self):
        original = self.base / "range.tex"
        original.write_text(NOTE)
        self.add(filename=original)
        altered = dict(RANGE, quote=RANGE["quote"].replace("Take integers", "Take  integers"))
        self.queue["literature"] = [dict(summary="synthetic", evidence=[RANGE, altered])]
        # Reproduce the pre-fix checkpoint without altering any real ledger.
        with patch("research.sources.locate", side_effect=Problem(400, "legacy rejection")):
            self.run_job(steps=2)
        rev, state = self.store.load()
        self.assertEqual(state["evidence"]["E1"]["status"], "rejected")
        self.assertNotIn("original_sha256", state["evidence"]["E1"])
        read = f"pages/{rev}/Note"
        before = self.get()
        with patch("research.store.version", return_value="different engine"):
            view = self.get(read + "/E1")
            self.assertEqual(view["pages"], self.get(read)["pages"])
            self.assertTrue(view["diagnostic"]["matched"])
            self.assertIn("首尾标签定义", view["diagnostic"]["message"])
            self.assertEqual(view["diagnostic"]["original_sha256"], digest(NOTE.encode()))
            self.assertNotIn("status", view["diagnostic"])
            failed = self.get(read + "/E2")["diagnostic"]
            self.assertFalse(failed["matched"])
            self.assertIn("完全相同", failed["message"])
            self.get(read + "/missing", status=404)
        self.assertEqual(self.store.load(), (rev, state))
        after = self.get()
        for key in ("calls", "config", "events", "history", "stamp", "status"):
            self.assertEqual(after[key], before[key])
        self.assertEqual(self.roles(), ["literature"])
        self.start.assert_not_called()
        # A different file must not inherit a previous finding's location.
        newer = deepcopy(state)
        newer["evidence"]["E1"]["original_sha256"] = "wrong"
        changed = self.store.checkpoint(newer, "synthetic digest conflict")
        self.get(f"pages/{changed}/Note/E1", status=409)
        self.assertTrue(self.get(read + "/E1")["diagnostic"]["matched"])
        # Refuse a changed historical response, even if the page still matches.
        with self.store.db as db:
            db.execute("UPDATE calls SET result='{}' WHERE role='literature'")
        self.get(read + "/E1", status=409)

    def test_historical_item_and_proof_diagnostics_distinguish_locator_from_quote_mismatch(self):
        original = self.base / "bounds.tex"
        original.write_text(BALANCE_TEX)
        self.add(filename=original)
        proof = BALANCE_FINDINGS[-1]
        altered = dict(proof, quote=proof["quote"].replace("Write ", "Write  "))
        unsupported = dict(proof, locator="An informal note near the endpoint computation")
        bad_item = dict(BALANCE_FINDINGS[0], locator="prop:balance，part:high")
        findings = [*BALANCE_FINDINGS, altered, unsupported, bad_item]
        self.queue["literature"] = [dict(summary="synthetic", evidence=findings)]
        with patch("research.sources.locate", side_effect=Problem(400, "legacy rejection")):
            self.run_job(steps=2)
        rev, state = self.store.load()
        self.assertTrue(all(x["status"] == "rejected" for x in state["evidence"].values()))
        before = self.get()
        for n, detail in enumerate(("分项标签", "分项标签", "紧接的证明", "完全相同", "无法解析", "分项标签"), 1):
            with self.subTest(n=n):
                result = self.get(f"pages/{rev}/Note/E{n}")["diagnostic"]
                self.assertEqual(result["matched"], n <= 3)
                self.assertIn(detail, result["message"])
                self.assertEqual("逐字匹配" in result["message"], n != 4)
                self.assertEqual("original_sha256" in result, n <= 3)
                self.assertNotIn("status", result)
        self.assertEqual(self.store.load(), (rev, state))
        after = self.get()
        for key in ("calls", "config", "events", "history", "stamp", "status"):
            self.assertEqual(after[key], before[key])
        self.assertEqual(self.roles(), ["literature"])
        self.start.assert_not_called()

    def test_unknown_price_and_conflicting_flat_override_still_block(self):
        for model, prices in (("gpt-6.3-astra-preview", {}), ("gpt-6.3-astra", {
                "gpt-6.3-astra": dict(input="1", output="40")})):
            self.post_action("config", config=dict(self.config, model=model, review_model="gpt-6.2-sol",
                                                   prices_per_million=prices))
            self.assertIn("prices_per_million", " ".join(self.get()["doctor"]["model_blockers"]))
            self.post_action("prepare", action="run", status=409)
            self.post_action("prepare", action="probe", max_tokens=10000, max_usd="1", status=400)
        self.start.assert_not_called()
        self.post.assert_not_called()

    def test_price_update_invalidates_previous_consent_without_editing_workspace(self):
        model = "gpt-6.3-astra"
        config = dict(self.config, model=model, review_model=model, prices_per_million={})
        self.post_action("config", config=config)
        auth = self.prepare("probe", max_tokens=10000, max_usd="1")
        replacement = dict(settings.STANDARD_PRICES[model], long_output="61")
        with patch.dict(settings.STANDARD_PRICES, {model: replacement}):
            self.post_action("launch", status=409, **auth)
            self.assertEqual(self.get()["doctor"]["checks"]["write"]["rates"]["long_output"], "61")
        self.assertEqual(self.store.config(), config)
        self.post.assert_not_called()

    def test_saved_long_rate_change_invalidates_confirmation(self):
        model = "gpt-6.2-sol"
        self.config.update(model=model, review_model=model, prices_per_million=deepcopy(settings.STANDARD_PRICES))
        self.post_action("config", config=self.config)
        auth = self.prepare("probe", max_tokens=10000, max_usd="1")
        self.config["prices_per_million"][model]["long_cached_input"] = "0.12"
        self.post_action("config", config=self.config)
        self.post_action("launch", status=409, **auth)
        self.post.assert_not_called()

    def test_reservations_caps_and_confirmation_cannot_be_bypassed(self):
        self.post_action("launch", confirmed=True, status=409)
        self.post_action("prepare", action="run", max_steps=0, status=400)
        authorization = self.prepare(max_steps=1)
        self.post_action("launch", status=403, **dict(authorization, confirmed=False))
        self.start.assert_not_called()
        self.post_action("launch", **authorization)
        self.post_action("launch", status=409, **authorization)
        self.assertEqual(self.start.call_count, 1)
        paused = self.get()
        self.assertEqual(paused["status"]["status"], "paused")
        self.assertEqual(paused["start"], "resume")
        self.assertEqual(self.requests, [])
        self.config["budget"]["max_calls"] = 0
        self.post_action("config", config=self.config)
        self.post_action("prepare", action="resume", status=409)
        self.post_action("config", config=dict(self.config, api_key="secret"), status=400)
        self.post_action("config", config=dict(self.config, model="sk-should-never-pass"), status=400)
        self.assertNotIn("secret", (self.home / "config.json").read_text())
        self.assertEqual(self.requests, [])

    def test_changed_input_model_and_expired_ticket_invalidate_consent(self):
        initial = self.get()
        authorized = self.prepare()
        self.configure(max_revisions=7)
        self.post_action("launch", status=409, **authorized)
        self.post_action("config", config=settings.default_settings(), stamp=initial["stamp"], status=409)
        self.assertEqual(self.store.config()["max_revisions"], 7)
        new = self.prepare()
        with patch("research.web.time.monotonic", return_value=10**20):
            self.post_action("launch", status=409, **new)
        self.post_action("launch", status=409, **new)
        self.config.update(model="")
        self.configure()
        with patch.dict(os.environ, OPENAI_MODEL="test-writer"):
            authorized = self.prepare()
            with patch.dict(os.environ, OPENAI_MODEL="test-reader"):
                self.post_action("launch", status=409, **authorized)
        self.start.assert_not_called()
        self.assertEqual(self.requests, [])

    def test_runner_rechecks_stamp_after_startup_race_and_under_exclusive_lock(self):
        consent = self.prepare()
        def delayed(args):
            self.configure(max_output_tokens=4096)
            return self.offline_child(args)
        self.start.side_effect = delayed
        self.post_action("launch", status=409, **consent)
        self.assertEqual(self.get()["status"]["revision"], 1)
        self.assertFalse(self.requests)
        with self.store.exclusive():
            self.post_action("config", config=self.config, status=409)
            self.post_action("prepare", action="run", status=409)
            self.assertTrue(self.get("activity")["active"])

    def test_process_readiness_does_not_allow_a_last_moment_budget_change(self):
        consent = self.prepare()
        def edit_at_ready(args):
            with Store(args.workspace, expected=args.expected) as store:
                workflow.run(store, on_start=lambda: self.configure(max_output_tokens=512))
            return {"pid": 1}
        self.start.side_effect = edit_at_ready
        self.post_action("launch", **consent)
        self.assertIn("配置", self.get()["status"]["reason"])
        self.assertFalse(self.requests)

    def test_server_requires_restart_after_code_update(self):
        consent = self.prepare()
        with patch("research.web.version", return_value="updated during operation"):
            self.post_action("launch", status=409, **consent)
            self.post_action("prepare", action="run", status=409)
            self.assertTrue(self.get("report")["text"])
        self.start.assert_not_called()
        self.assertFalse(self.requests)

    def test_revoking_arxiv_reading_permission_survives_global_sharing(self):
        self.add()
        _, state = self.store.load()
        state["sources"]["Note"].update(origin="arxiv", fetched="https://arxiv.org/pdf/0000.00001v1")
        self.store.checkpoint(state, "simulated archive acquisition")
        self.config["tools"]["share_arxiv"] = True
        self.configure()
        self.post_action("sources", source=document(required=False, allow_api=False), replace=True)
        result = self.run_offline(max_steps=1)
        doc = result["state"]["sources"]["Note"]
        self.assertFalse(doc["allow_api"])
        self.assertEqual(doc["origin"], "arxiv")
        self.assertTrue(doc["private"])
        self.assertTrue(doc["fetched"].startswith("https://arxiv.org/"))
        self.assertEqual(self.requests, [])

    def test_only_confirmed_synthetic_probe_can_spend_and_is_counted(self):
        self.post_action("prepare", action="probe", max_usd="0", max_tokens=50, status=400)
        denied = self.prepare("probe", max_tokens=1, max_usd="0.1")
        self.post_action("launch", status=402, **denied)
        self.assertFalse(self.requests)
        ok = self.prepare("probe", max_tokens=10000, max_usd="0.05")
        self.assertFalse(self.requests)
        self.post_action("launch", **ok)
        info = self.get()
        self.assertEqual(self.roles(), ["probe"])
        self.assertEqual(info["calls"][0]["role"], "probe")
        self.assertNotIn("result", info["calls"][0])
        detail = self.get("calls/1")
        self.assertEqual(detail["result"], {"status": "ok"})
        self.assertEqual(detail["call"], info["calls"][0])
        self.assertEqual(detail["call"]["price_snapshot_version"], 2)
        self.assertEqual(detail["call"]["cost_breakdown"]["status"], "verified")
        self.assertEqual(info["status"]["usage"]["calls"], 1)
        self.assertNotIn(BRIEF["topic"], self.requests[0][2]["input"])
        self.start.assert_not_called()
        self.assertEqual(info["status"]["revision"], 1)

    def test_history_can_be_audited_and_exported_before_engine_upgrade(self):
        # Restore the old ledger shape without running a gateway or upgrading.
        rates = dict(input="8", cached_input="0.40", output="40", long_threshold=272000,
                     long_input="16", long_cached_input="0.80", long_output="60",
                     _quote=dict(price_source="standard", reserved_price_tier="short"))
        usage = dict(input_tokens=12118, cached_input_tokens=0, output_tokens=6340, reasoning_tokens=40,
                     total_tokens=18458, cache_write_tokens=12115, cache_write_30m_tokens=12115,
                     cache_write_12h_tokens=0)
        with self.store.db as db:
            db.execute("INSERT INTO calls (revision,role,model,status,max_output_tokens,reserved_tokens,"
                       "reserved_nano,rates,usage,cost_nano,result,result_digest) "
                       "VALUES(1,'probe','gpt-6.3-astra','ok',100000,141166,4411660000,?,?,374774000,'{}',?)",
                       (json.dumps(rates), json.dumps(usage), digest({})))
        with patch("research.store.version", return_value="newer engine"), \
                patch("research.web.version", return_value="newer engine"):
            info = self.get()
            self.assertEqual(info["status"]["status"], "conflict")
            entry, = info["calls"]
            self.assertEqual(self.get("calls/1"), dict(result={}, call=entry))
            with zipfile.ZipFile(io.BytesIO(self.get("report.zip"))) as bundle:
                self.assertEqual(json.loads(bundle.read("calls.json")), [entry])
        self.assertEqual(entry["rates"]["cache_write_30m"], "10")
        self.assertEqual(entry["rates"]["long_cache_write_12h"], "40")
        self.assertEqual(entry["cost_breakdown"]["basis"], "legacy")
        self.assertEqual(entry["cost_breakdown"]["calculated_usd"], "0.374774")
        self.assertEqual(info["status"]["usage"]["estimated_usd"], "0.374774")
        self.assertEqual(self.store.load()[0], 1)
        self.assertEqual(self.store.config(), self.config)
        self.assertEqual(json.loads(db.execute("SELECT rates FROM calls").fetchone()[0]), rates)
        self.start.assert_not_called()
        self.post.assert_not_called()

    def test_activity_pause_and_real_resume_over_same_database(self):
        seen = []
        def on_call(role, packet):
            if role == "literature":
                activity = self.get("activity")
                self.assertEqual(activity["inflight"], 1)
                info = self.get()
                self.assertEqual(info["calls"][-1]["status"], "inflight")
                self.assertTrue(info["activity"]["active"])
                self.post_action("pause")
                seen.append(self.get()["status"]["stop"])
        self.on_call = on_call
        paused = self.run_offline()
        self.assertEqual(seen, [1])
        self.assertEqual(paused["start"], "resume")
        self.assertEqual(paused["status"]["stage"], "explore")
        self.assertEqual(self.roles(), ["literature"])
        self.assertEqual(report.status(self.store), paused["status"])
        resumed = self.run_offline("resume", max_steps=1)
        self.assertEqual(resumed["state"]["stage"], "plan")
        self.assertEqual(self.roles(), ["literature", "explore"])
        self.assertEqual(self.get("activity"), resumed["activity"])

    def test_interruption_author_actions_and_stale_cli_inputs(self):
        self.queue["literature"] = [Problem(503, "合成断线")]
        paused = self.run_offline()
        self.assertEqual(paused["status"]["status"], "paused")
        self.assertEqual(paused["status"]["usage"]["unknown_calls"], 1)
        self.assertEqual(paused["calls"][0]["status"], "failed")
        store_json(self.home / "brief.json", dict(BRIEF, goal="edited externally"))
        self.assertEqual(self.get()["status"]["status"], "conflict")
        self.post_action("brief", brief=dict(BRIEF, goal="new"), stamp=paused["stamp"],
                         accept_goal=True, status=409)
        self.post_action("sync", status=400)
        self.post_action("sync", accept_goal=True)
        self.assertEqual(self.get()["state"]["brief"]["goal"], "edited externally")
        self.assertEqual(self.get()["status"]["usage"]["calls"], 1)
        self.post_action("accept", confirmed=True, revision=self.get()["status"]["revision"], status=409)
        self.assertFalse(self.get()["status"]["delivery"])

    def test_unchecked_claim_gap_amend_and_history(self):
        self.queue["referee"] = [lambda packet, _: review(packet, kind="gap")]
        i = self.run_offline(max_steps=6)
        self.assertEqual(i["state"]["claims"]["T"]["status"], "gap")
        self.assertEqual(i["state"]["stage"], "prove")
        self.assertIn("GAP_SENTINEL", json.dumps(i["state"]["reviews"]))
        self.post_action("accept", revision=i["status"]["revision"], confirmed=True, status=409)
        self.post_action("amend", revision=i["status"]["revision"], claim="T", statement="Changed lemma.")
        updated = self.get()
        revision = updated["status"]["revision"]
        self.assertEqual(updated["state"]["claims"]["T"]["status"], "pending")
        self.assertIn("Changed lemma.", self.get(f"diff/{revision-1}/{revision}")["text"])
        self.post_action("restore", revision=revision-1)
        self.assertEqual(self.get()["state"]["claims"]["T"]["status"], "gap")
        self.assertEqual(self.get()["status"]["usage"], i["status"]["usage"])
        self.assertNotIn("delivery", self.get("report")["text"])
        self.get(f"artifact/{revision}/paper/main.tex", status=404)

    def test_report_evidence_order_and_rejection_survive_preview_zip_and_cli_export(self):
        self.add()
        state = self.state()
        ids = [f"E{i}" for i in range(1, 15)]
        for key in ids:
            state["evidence"][key] = dict(FACT, id=key, source="Note", reading_call=1,
                                           status="rejected" if key == "E10" else "unverified",
                                           quote=f"Synthetic passage for {key}.", reason=f"Reason for {key}.")
        rev = self.store.checkpoint(state, "synthetic evidence")
        before = report.snapshot(self.store)
        self.assertEqual(list(before["state"]["evidence"]), sorted(ids))
        text = self.get("report")["text"]
        sections = [s for s in text.split("\n### ")[1:] if s.startswith("E")]
        self.assertEqual([s.split("　")[0] for s in sections], ids)
        for key, section in zip(ids, sections):
            self.assertIn(f"> Synthetic passage for {key}.\n\nReason for {key}.", section)
            self.assertEqual("direct / rejected" in section, key == "E10")
            self.assertEqual("以下候选引文未能定位，不可引用。" in section, key == "E10")
        with zipfile.ZipFile(io.BytesIO(self.get("report.zip"))) as bundle:
            self.assertEqual(bundle.read("report.md").decode(), text)
            for name in ("state", "literature"):
                data = json.loads(bundle.read(name + ".json"))
                self.assertEqual(data, before[name])
                self.assertEqual(list(data["evidence"]), sorted(ids))

        # A previous renderer exported this same checkpoint under the snapshot hash.
        old = f"reports/{rev:06d}-{digest(before)[:12]}/report.md"
        with patch("research.report._evidence_order", side_effect=str):
            legacy = report.markdown(before["state"], before["status"]).encode()
        self.store.artifact(old, legacy)
        folder = Path(self.post_action("report")["path"])
        args = cli.parser().parse_args(["report", "--workspace", str(self.home)])
        self.assertEqual(Path(cli.execute(args)), folder)
        self.assertEqual((folder / "report.md").read_text(), text)
        self.assertEqual((self.home / old).read_bytes(), legacy)
        (folder / "report.md").write_text("External edit")
        self.post_action("report", status=409)
        self.assertEqual((folder / "report.md").read_text(), "External edit")
        self.assertEqual(report.snapshot(self.store), before)
        with self.assertRaises(Problem):
            graph.usable(self.state(), "E10")
        self.post.assert_not_called()
        self.start.assert_not_called()

    def test_report_keeps_legacy_evidence_keys_and_numeric_ties_stable(self):
        data = report.snapshot(self.store)
        keys = ["Z-old", "E10", "E02", "E2a", "E2", "A-old", "E1"]
        state = data["state"]
        state["evidence"] = {k: dict(FACT, source="Note", reading_call=1, status="unverified") for k in keys}
        before = json.dumps(data)
        text = report.markdown(state, data["status"])
        headings = [line.split("　")[0] for line in text.splitlines() if line.startswith("### ")]
        self.assertEqual(headings, ["### " + k for k in ("E1", "E02", "E2", "E10", "Z-old", "E2a", "A-old")])
        self.assertEqual(json.dumps(data), before)

    def test_export_does_not_launch_and_no_arbitrary_path_reads(self):
        first = self.get()
        snapshot = report.snapshot(self.store)
        data = self.get("report.zip")
        with zipfile.ZipFile(io.BytesIO(data)) as bundle:
            self.assertIn("dependencies.dot", bundle.namelist())
            self.assertIn("proofs.json", bundle.namelist())
            self.assertEqual(json.loads(bundle.read("state.json")), first["state"])
        location = Path(self.post_action("report")["path"])
        self.assertTrue(location.is_relative_to(self.home.resolve() / "reports"))
        self.assertEqual(location.name, f"{first['status']['revision']:06d}-{digest(snapshot)[:12]}")
        self.assertEqual(self.get("report")["text"], (location / "report.md").read_text())
        self.get("artifact/1/source/%2E%2E%2F.env", status=404)
        self.get("artifact/1/engine/config.json", status=404)
        self.get("checkpoints/%2E%2E", status=400)
        self.assertEqual(self.get()["stamp"], first["stamp"])
        self.assertEqual(self.requests, [])

    def test_changed_database_or_invalid_settings_do_not_replace_the_work(self):
        (self.home / "config.json").write_text('{"api_key": "SENSITIVE-INPUT"}')
        snapshot = self.get()
        self.assertNotIn("SENSITIVE-INPUT", json.dumps(snapshot))
        self.assertIsNone(snapshot["stamp"])
        self.post_action("prepare", action="run", status=409)
        self.configure()
        held = self.home.with_name("held")
        self.home.rename(held)
        self.home.symlink_to(held)
        self.get(status=409)
        self.assertEqual(self.requests, [])

    def test_failing_sync_does_not_discard_external_brief_or_saved_original(self):
        self.add()
        previous = self.store.brief()
        source = self.state()["sources"]["Note"]
        path = self.home / source["original"]
        path.write_text("Changed by editor")
        self.post_action("brief", brief=dict(previous, preferences="input changed"), status=409)
        self.assertEqual(self.store.brief(), previous)
        self.assertEqual(self.store.load()[0], 2)
        self.assertEqual(path.read_text(), "Changed by editor")
        self.get("artifact/2/source/Note", status=409)
        self.assertEqual(self.get()["status"]["status"], "conflict")

    @unittest.skipUnless(all(shutil.which(t) for t in ("pdflatex", "latexmk", "bibtex", "pdftotext",
                                                       "pdftoppm")), "TeX and Poppler integration")
    def test_web_steps_to_real_pdf_revalidated_author_acceptance_and_report(self):
        key = self.post_action("sources", file=upload("private-name.txt", TEXT))["source_id"]
        self.assertEqual(self.get()["state"]["sources"][key]["title"], "")
        self.post_action("sources", source=dict(id=key, allow_api=True), replace=True)
        self.queue["literature"] = [reading()]
        self.config["tools"]["compile"] = True
        self.post_action("config", config=self.config)
        info = self.run_offline()
        check_shape(api_contract.ResearchOverview, info)
        self.assertEqual(info["status"]["status"], "awaiting_acceptance")
        self.assertEqual(info["status"]["usage"]["calls"], 11)
        self.assertEqual(info["state"]["evidence"]["E1"]["quote"], FACT["quote"])
        self.assertEqual(info["state"]["evidence"]["E1"]["status"], "verified")
        self.assertEqual(info["state"]["sources"][key]["title"], "Synthetic Note")
        self.assertIn("书目提取 #", self.get("report")["text"])
        self.assertEqual(info["state"]["claims"]["T"]["status"], "reviewed")
        for role, _, request in self.requests:
            self.assertNotIn("private-name.txt", request["input"])
            if role in ("referee", "paper_review", "source_review"):
                self.assertNotIn("SENTINEL", request["input"])
        rev = info["status"]["revision"]
        self.assertTrue(self.get(f"artifact/{rev}/page/1").startswith(b"\x89PNG"))
        self.assertIn(POLISHED.encode(), self.get(f"artifact/{rev}/paper/main.tex"))
        self.assertTrue(self.get(f"artifact/{rev}/delivery/main.pdf").startswith(b"%PDF-"))
        self.get(f"artifact/{rev}/delivery/..%2Fresearch.sqlite3", status=404)
        with zipfile.ZipFile(io.BytesIO(self.get(f"artifact/{rev}/delivery/paper.zip"))) as bundle:
            self.assertEqual(set(bundle.namelist()), {"main.tex", "references.bib", "main.pdf", "build.log"})
            bib = bundle.read("references.bib").decode()
            self.assertIn("Synthetic Note", bib)
            self.assertIn("@misc{" + key + ",", bib)
            self.assertNotIn("private-name.txt", bib)
        self.post_action("accept", revision=rev, confirmed=False, status=400)
        self.post_action("accept", revision=rev-1, confirmed=True, status=409)
        path = self.home / info["status"]["delivery"] / "main.pdf"
        original = path.read_bytes()
        path.write_bytes(b"changed")
        self.post_action("accept", revision=rev, confirmed=True, status=409)
        self.get(f"artifact/{rev}/delivery/paper.zip", status=409)
        self.assertIsNone(self.get()["status"]["delivery"])
        path.write_bytes(original)
        self.post_action("accept", revision=rev, confirmed=True)
        self.assertEqual(report.status(self.store)["status"], "accepted")
        self.assertIn("作者已验收", self.get("report")["text"])
        self.post_action("restore", revision=rev)
        self.assertEqual(self.get()["status"]["status"], "awaiting_acceptance")
        self.post_action("sync", rewrite=True)
        self.assertEqual(self.get()["state"]["stage"], "write")
        self.assertIsNone(self.get()["state"]["delivery"])
        self.assertEqual(len(self.requests), 11)


if __name__ == "__main__":
    unittest.main()

