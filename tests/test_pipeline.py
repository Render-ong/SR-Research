#!/usr/bin/env python3
"""Smoke tests for the four-script SSR research pipeline.

The pipeline is deliberately small:
    run_survey.py -> tasks/<pid>.md (one isolated task per persona)
    collect_interviews.py -> responses.json + audit.json
    score_ssr.py -> scores.json
    run_store.py init|analyze|verify -> archive + summary.json

Everything else (personas, questions, research briefs, report writing) is the
agent's job, so there is nothing else to test here.
"""

from __future__ import annotations

import csv
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "ssr-market-research" / "scripts"
TEMPLATES = ROOT / "skills" / "ssr-market-research" / "templates"
SCORE_SCRIPT = SCRIPTS / "score_ssr.py"
SURVEY_SCRIPT = SCRIPTS / "run_survey.py"
COLLECT_SCRIPT = SCRIPTS / "collect_interviews.py"
STORE_SCRIPT = SCRIPTS / "run_store.py"
VALIDATE_SCRIPT = SCRIPTS / "validate.py"
SAMPLE = ROOT / "tests" / "sample_responses.json"
PERSONAS = TEMPLATES / "personas.csv"
CONCEPT = TEMPLATES / "concept_card.md"
RESEARCH_PACK = TEMPLATES / "research_pack.example.json"


def run(script: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, encoding="utf-8",
    )


def write_questions(path: Path, questions: list[str] | None = None) -> Path:
    path.write_text(json.dumps(
        {"questions": questions or [
            "你的第一反应是什么？先说直觉。",
            "它对你有多大吸引力？为什么？",
            "什么情况下你会放弃？",
        ]},
        ensure_ascii=False,
    ), encoding="utf-8")
    return path


def fill_results(results_dir: Path, skeleton: list[dict], text_fn) -> None:
    payload: dict = {}
    for item in skeleton:
        pid = item["persona"]["id"]
        payload.setdefault(pid, {"persona_id": pid, "answers": []})["answers"].append({
            "replicate": item["replicate"],
            "response": text_fn(item),
        })
    for pid, obj in payload.items():
        (results_dir / f"{pid}.json").write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def write_questions_v2(path: Path, items: list | None = None) -> Path:
    path.write_text(json.dumps(
        {"questions": items or [
            {"qid": "q1", "text": "你的第一反应是什么？先说直觉。", "criterion": "c1"},
            {"text": "它对你有多大吸引力？为什么？"},
            "什么情况下你会放弃？",
        ]},
        ensure_ascii=False,
    ), encoding="utf-8")
    return path


def fill_results_qa(results_dir: Path, skeleton: list[dict], text_fn) -> None:
    """Write results with per-question answers only (no `response` field)."""
    payload: dict = {}
    for item in skeleton:
        pid = item["persona"]["id"]
        qa = [{"qid": q["qid"], "answer": text_fn(item, q)}
              for q in item["questions"]]
        payload.setdefault(pid, {"persona_id": pid, "answers": []})["answers"].append({
            "replicate": item["replicate"],
            "qa": qa,
        })
    for pid, obj in payload.items():
        (results_dir / f"{pid}.json").write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def qa_text(item: dict, question: dict) -> str:
    """Distinct, long-enough per-question answer (unique per persona and round)."""
    pid, rep = item["persona"]["id"], item["replicate"]
    return (
        f"{pid} 第{rep}轮就「{question['text']}」这条：我住在{item['persona']['location']}，"
        f"预算是{item['persona']['budget']}，去年邻居家换窗被拖了半个月，家里全是灰，"
        f"所以我先问施工要几天、谁来收尾；第{rep}轮我算的是总账，不是单价。"
    )


def long_answer(tag: str) -> str:
    """One per-question answer comfortably above the 350-char floor."""
    return f"{tag}：" + "我先把总价、拆旧、五金和收边都问清楚再谈价，" * 18


def interview_text(item: dict) -> str:
    persona = item["persona"]
    return (
        f"{persona['id']} 第{item['replicate']}轮：我是{persona['occupation']}，"
        f"预算{persona['budget']}，住在{persona['location']}。"
        "我最在意的是施工别把家里搞乱，价格按平米算可以谈，"
        f"但必须看到同小区真实案例和检测报告，否则不敢下单；第{item['replicate']}轮我先算的是总账。"
    )


class ScoreTests(unittest.TestCase):
    def test_fallback_marks_itself_and_scale_direction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            scores_path = tmp_path / "scores.json"
            proc = run(SCORE_SCRIPT, "--responses", str(SAMPLE),
                       "--out", str(scores_path), "--backend", "fallback")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            scores = json.loads(scores_path.read_text(encoding="utf-8"))
            self.assertEqual(scores["n_responses"], 8)
            self.assertFalse(scores["is_true_ssr"])
            self.assertEqual(scores["ssr_engine"], "none")
            self.assertIn("不是 SSR", scores["warning"])
            self.assertAlmostEqual(sum(scores["survey_pmf"]), 1.0, places=5)
            for row in scores["responses"]:
                self.assertAlmostEqual(sum(row["pmf"]), 1.0, places=5)

            negative, positive = tmp_path / "neg.json", tmp_path / "pos.json"
            run(SCORE_SCRIPT, "--text", "贵得无法接受，完全超出预算", "--scale", "pricing",
                "--backend", "fallback", "--out", str(negative))
            run(SCORE_SCRIPT, "--text", "非常划算，物超所值，价格合理", "--scale", "pricing",
                "--backend", "fallback", "--out", str(positive))
            neg = json.loads(negative.read_text(encoding="utf-8"))
            pos = json.loads(positive.read_text(encoding="utf-8"))
            self.assertGreater(pos["mean_score"], neg["mean_score"])

    def test_empty_response_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "empty.json"
            empty.write_text(json.dumps([{"response": ""}], ensure_ascii=False), encoding="utf-8")
            proc = run(SCORE_SCRIPT, "--responses", str(empty), "--backend", "fallback",
                       "--out", str(Path(tmp) / "scores.json"))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("empty response", proc.stderr)

    def test_strict_refuses_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = run(SCORE_SCRIPT, "--responses", str(SAMPLE), "--backend", "fallback",
                       "--strict", "--out", str(Path(tmp) / "scores.json"))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("STRICT", proc.stderr)

    def test_true_ssr_semantic_direction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "scores.json"
            proc = run(SCORE_SCRIPT,
                       "--text", "我肯定会买这个产品，非常有吸引力，马上就想下单",
                       "--text", "太贵了，我肯定不会买这个产品，完全没有购买兴趣",
                       "--backend", "local", "--out", str(out))
            if proc.returncode != 0:
                self.skipTest(f"no local embedding model available: {proc.stderr[-200:]}")
            scores = json.loads(out.read_text(encoding="utf-8"))
            self.assertTrue(scores["is_true_ssr"])
            self.assertEqual(scores["ssr_engine"], "ssr_embedding_mode")
            positive, negative = scores["responses"][0]["pmf"], scores["responses"][1]["pmf"]
            self.assertGreater(positive[4], positive[0])
            self.assertGreater(negative[0], negative[4])


class SurveyTests(unittest.TestCase):
    def _survey(self, tmp_path: Path, *extra: str) -> tuple[Path, Path, Path, Path]:
        questions = write_questions(tmp_path / "questions.json")
        tasks = tmp_path / "interviews"
        responses = tmp_path / "responses.json"
        prompts = tmp_path / "prompts.jsonl"
        proc = run(SURVEY_SCRIPT, "--brief", str(CONCEPT), "--personas", str(PERSONAS),
                   "--questions", str(questions), "--replicates", "2",
                   "--tasks-dir", str(tasks), "--out", str(responses),
                   "--prompts-out", str(prompts), *extra)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return tasks, responses, prompts, questions

    def test_one_task_per_persona_and_rounds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            tasks, responses, prompts, _ = self._survey(tmp_path)

            task_files = sorted((tasks / "tasks").glob("*.md"))
            self.assertEqual(len(task_files), 8, "one task file per persona")
            self.assertTrue((tasks / "results").is_dir())

            manifest = json.loads((tasks / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["n_personas"], 8)
            self.assertEqual(len(manifest["tasks"]), 8)
            self.assertEqual(len(manifest["questions"]), 3)
            self.assertGreater(manifest["token_estimate"]["total"], 0)
            self.assertEqual(manifest["tasks"][0]["task_file"], "tasks/p001.md")

            p001 = (tasks / "tasks" / "p001.md").read_text(encoding="utf-8")
            self.assertIn("你只模拟下面这一个人", p001)
            self.assertIn("results/p001.json", p001)
            self.assertIn("## 多轮怎么答", p001)
            self.assertIn("第 1 轮", p001)
            self.assertIn("第 2 轮", p001)
            self.assertNotIn("p002", p001, "task file must not leak other personas")

            skeleton = json.loads(responses.read_text(encoding="utf-8"))
            self.assertEqual(len(skeleton), 16)
            self.assertTrue(all(item["response"] == "" for item in skeleton))
            self.assertTrue(all(item["qa"] == [] for item in skeleton))
            self.assertEqual([q["qid"] for q in skeleton[0]["questions"]], ["q1", "q2", "q3"])

            lines = [json.loads(line) for line in prompts.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(lines), 16)
            self.assertEqual(len({line["prompt"] for line in lines}), 16)
            self.assertTrue(all(line["stateless_request"] for line in lines))

    def test_without_questions_uses_example_set(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            tasks = tmp_path / "interviews"
            proc = run(SURVEY_SCRIPT, "--brief", str(CONCEPT), "--personas", str(PERSONAS),
                       "--replicates", "1", "--tasks-dir", str(tasks),
                       "--out", str(tmp_path / "responses.json"))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = json.loads(proc.stdout)
            self.assertEqual(summary["questions_source"], "fallback_example")
            manifest = json.loads((tasks / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["questions"]), 6)

    def test_research_is_injected_per_persona_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            tasks, responses, _, _ = self._survey(tmp_path, "--research", str(RESEARCH_PACK),
                                                  "--research-strict")
            p001 = (tasks / "tasks" / "p001.md").read_text(encoding="utf-8")
            self.assertIn("example.invalid/p001", p001)
            self.assertNotIn("example.invalid/p002", p001, "no cross-persona research leakage")

            skeleton = json.loads(responses.read_text(encoding="utf-8"))
            self.assertTrue(all(item["research_urls"] for item in skeleton))
            self.assertEqual(len({tuple(item["research_urls"]) for item in skeleton}), 8)

            manifest = json.loads((tasks / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["research"]["brief_coverage"], 1.0)
            self.assertEqual(manifest["research"]["unique_query_ratio"], 1.0)
            self.assertTrue(manifest["research"]["all_material_distinct"])

    def test_research_strict_rejects_empty_pack(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            empty_pack = tmp_path / "empty.json"
            empty_pack.write_text(json.dumps({"p001": {}}), encoding="utf-8")
            proc = run(SURVEY_SCRIPT, "--brief", str(CONCEPT), "--personas", str(PERSONAS),
                       "--questions", str(write_questions(tmp_path / "q.json")),
                       "--research", str(empty_pack), "--research-strict",
                       "--tasks-dir", str(tmp_path / "iv"),
                       "--out", str(tmp_path / "responses.json"))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("without research material", proc.stderr)

    def test_duplicate_persona_ids_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            duplicate = tmp_path / "duplicate.csv"
            duplicate.write_text(
                "id,age,income,location,occupation,role,budget,scenario,pain_point,info_source\n"
                "p001,30,80000,昆明,教师,自住业主,中档,新房,漏水,朋友\n"
                "p001,40,90000,昆明,医生,自住业主,中档,旧房,噪音,同事\n",
                encoding="utf-8",
            )
            proc = run(SURVEY_SCRIPT, "--brief", str(CONCEPT), "--personas", str(duplicate),
                       "--questions", str(write_questions(tmp_path / "q.json")),
                       "--tasks-dir", str(tmp_path / "iv"),
                       "--out", str(tmp_path / "responses.json"))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("duplicate ids", proc.stderr)


class CollectTests(unittest.TestCase):
    def _skeleton(self, tmp_path: Path) -> Path:
        questions = write_questions(tmp_path / "q.json")
        responses = tmp_path / "responses.json"
        proc = run(SURVEY_SCRIPT, "--brief", str(CONCEPT), "--personas", str(PERSONAS),
                   "--questions", str(questions), "--replicates", "2",
                   "--tasks-dir", str(tmp_path / "interviews"), "--out", str(responses))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return responses

    def test_merge_and_strict_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            responses = self._skeleton(tmp_path)
            results = tmp_path / "interviews" / "results"
            fill_results(results, json.loads(responses.read_text(encoding="utf-8")), interview_text)

            audit_path = tmp_path / "audit.json"
            proc = run(COLLECT_SCRIPT, "--responses", str(responses), "--results-dir", str(results),
                       "--audit-out", str(audit_path), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            self.assertEqual(audit["status"], "ok")
            self.assertEqual(audit["n_filled"], 16)
            self.assertEqual(audit["duplicated_across_personas"], [])
            merged = json.loads(responses.read_text(encoding="utf-8"))
            self.assertTrue(all(item["response"] for item in merged))
            self.assertTrue(all(item["interview_source"].startswith("subagent:") for item in merged))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            responses = self._skeleton(tmp_path)
            results = tmp_path / "interviews" / "results"
            (results / "p001.json").write_text(json.dumps({
                "persona_id": "p001",
                "answers": [{"replicate": 1, "response": "4"}, {"replicate": 2, "response": "TODO"}],
            }, ensure_ascii=False), encoding="utf-8")
            audit_path = tmp_path / "audit.json"
            proc = run(COLLECT_SCRIPT, "--responses", str(responses), "--results-dir", str(results),
                       "--audit-out", str(audit_path), "--strict")
            self.assertEqual(proc.returncode, 2, proc.stderr)
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            self.assertEqual(audit["status"], "incomplete")
            self.assertEqual(audit["numeric_only"], ["p001#1"])
            self.assertEqual(audit["placeholders"], ["p001#2"])
            self.assertEqual(len(audit["missing"]), 14)

    def test_near_duplicate_rounds_block_with_strict_diversity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            responses = self._skeleton(tmp_path)
            results = tmp_path / "interviews" / "results"
            base = (
                "我是做工程的，先按平米把总价算了一遍，再问拆旧和收边算不算增项。"
                "去年同事家装完第三天下雨就渗水，师傅来了两趟才补好，所以我最在意售后上门的速度。"
                "隔音这块我不看宣传页，只要同楼层同朝向的实测分贝，拿得出来我就认。"
            )
            skeleton = json.loads(responses.read_text(encoding="utf-8"))
            fill_results(results, skeleton, lambda item: base.replace("同事", "同事的邻居")
                         if item["replicate"] == 2 else base)

            audit_path = tmp_path / "audit.json"
            proc = run(COLLECT_SCRIPT, "--responses", str(responses), "--results-dir", str(results),
                       "--audit-out", str(audit_path), "--max-chars", "10000")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            self.assertGreaterEqual(len(audit["near_duplicate_replicates"]), 8)
            self.assertGreaterEqual(audit["diversity"]["mean_replicate_overlap"], 0.75)

            strict = run(COLLECT_SCRIPT, "--responses", str(responses), "--results-dir", str(results),
                         "--max-chars", "10000", "--strict-diversity", "--strict")
            self.assertEqual(strict.returncode, 2)


class StoreTests(unittest.TestCase):
    def test_archive_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            run_dir = tmp_path / "runs" / "demo"
            proc = run(STORE_SCRIPT, "init", "--run-dir", str(run_dir), "--name", "归档测试",
                       "--research-type", "concept", "--scale", "purchase_intent",
                       "--brief", str(CONCEPT), "--personas", str(PERSONAS))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            for folder in ("00_meta", "01_brief", "02_personas", "03_research",
                           "04_interviews", "05_scores", "06_analysis", "07_report", "99_logs"):
                self.assertTrue((run_dir / folder).is_dir(), folder)

            responses = run_dir / "04_interviews" / "responses.json"
            proc = run(SURVEY_SCRIPT, "--brief", str(run_dir / "01_brief" / "brief.md"),
                       "--personas", str(run_dir / "02_personas" / "personas.csv"),
                       "--questions", str(write_questions(tmp_path / "q.json")),
                       "--replicates", "2", "--tasks-dir", str(run_dir / "04_interviews"),
                       "--out", str(responses),
                       "--prompts-out", str(run_dir / "04_interviews" / "prompts.jsonl"))
            self.assertEqual(proc.returncode, 0, proc.stderr)

            results = run_dir / "04_interviews" / "results"
            fill_results(results, json.loads(responses.read_text(encoding="utf-8")), interview_text)
            audit = run_dir / "04_interviews" / "audit.json"
            proc = run(COLLECT_SCRIPT, "--responses", str(responses), "--results-dir", str(results),
                       "--audit-out", str(audit), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stderr)

            scores = run_dir / "05_scores" / "scores.json"
            proc = run(SCORE_SCRIPT, "--responses", str(responses), "--backend", "fallback",
                       "--out", str(scores))
            self.assertEqual(proc.returncode, 0, proc.stderr)

            proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir), "--dims", "archetype,income,role")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = json.loads((run_dir / "05_scores" / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["overall"]["n_responses"], 16)
            self.assertAlmostEqual(sum(summary["overall"]["survey_pmf"]), 1.0, places=5)
            self.assertTrue(summary["segments"])
            self.assertTrue((run_dir / "06_analysis" / "segments.json").exists())

            # The report and the whole plan contract are written by the agent.
            (run_dir / "07_report" / "report.md").write_text(
                "# 演示报告\n\n## 人设库回流\n\n已回流 6 个验证过的人设到 personas_lib.jsonl。\n",
                encoding="utf-8")
            (run_dir / "06_analysis" / "quality_review.md").write_text(
                "# 质量抽检\n\n抽样 3 条（≥ max(3, 10%)），全部 ≥3 分，无排除。\n\n"
                "| 条目 | 像不像这个人 | 有没有算账 | 是否触及判据 | 核实标记可信 | 分 |\n"
                "|---|---|---|---|---|---|\n"
                "| p001#1 | 4 | 4 | 4 | 4 | 4 |\n"
                "| p002#1 | 4 | 3 | 4 | 3 | 4 |\n"
                "| p003#1 | 3 | 4 | 3 | 3 | 4 |\n",
                encoding="utf-8")
            brief_dir = run_dir / "01_brief"
            (brief_dir / "plan.json").write_text(
                json.dumps({"decision": {"question": "要不要买？", "criteria": []}}, ensure_ascii=False),
                encoding="utf-8")
            (brief_dir / "plan_check.json").write_text(
                json.dumps({"gate": "plan", "status": "ok", "n_errors": 0}, ensure_ascii=False),
                encoding="utf-8")
            (brief_dir / "questions.json").write_text(
                json.dumps({"core": [{"text": "你的第一反应是什么？"}]}, ensure_ascii=False),
                encoding="utf-8")

            zip_path = tmp_path / "demo.zip"
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict",
                       "--allow-fallback", "--zip", str(zip_path))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue((run_dir / "00_meta" / "INDEX.md").exists())
            manifest = json.loads((run_dir / "00_meta" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["missing_required"], [])
            self.assertTrue(any(f["path"] == "07_report/report.md" for f in manifest["files"]))
            self.assertTrue(zip_path.exists())

            strict_no_fallback = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(strict_no_fallback.returncode, 2)
            self.assertIn("not true SSR", strict_no_fallback.stderr)

    def test_verify_fails_on_empty_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "empty-run"
            proc = run(STORE_SCRIPT, "init", "--run-dir", str(run_dir), "--name", "空档案")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("ARCHIVE INCOMPLETE", proc.stderr)


VALIDATE_SCRIPT = SCRIPTS / "validate.py"


class StudyPlanTests(unittest.TestCase):
    """The plan layer is a contract: it must block, not merely document."""

    def _plan(self, tmp: Path, *, site: str = "大理",
              criteria: list[dict] | None = None,
              modes: dict | None = None) -> dict:
        base_criteria = [
            {"id": "c1", "label": "现状成本", "question": "你现在每月花多少？",
             "terms": ["房租", "每月", "合租"], "test": "说出现有月支出", "why": ""},
            {"id": "c2", "label": "参照价", "question": "同样的钱还能租什么？",
             "terms": ["参照", "比", "同样"], "test": "给出对比对象", "why": ""},
            {"id": "c3", "label": "支付上限", "question": "最多每月付多少？",
             "terms": ["上限", "最多", "月"], "test": "说出上限", "why": ""},
            {"id": "c4", "label": "放弃条件", "question": "贵到什么程度就不做了？",
             "terms": ["放弃", "不做", "拒绝"], "test": "说出放弃条件", "why": ""},
        ]
        obj = {
            "decision": {
                "question": "要不要换成大理整租一居、3800 元/月？",
                "type": "price", "unit": "individual",
                "who_decides": "本人", "who_pays": "本人", "trigger": "租约到期",
                "alternatives": ["继续合租", "换更远的单间"],
                "criteria": criteria if criteria is not None else base_criteria,
                "not_to_conclude": ["不能预测成交率"],
            },
            "place": {"mode": "bounded", "site": site, "aliases": [],
                      "dependency": ["房租", "气候"]},
            "people": {
                "population": "在大理旅居、自己付房租的外地人", "mobility": "temporary",
                "n_target": 4, "must_include": ["旅居"], "must_exclude": ["本地常住"],
                "segments": [
                    {"id": "s1", "label": "远程工作者", "share": 1.0, "min_n": 5,
                     "match_terms": ["远程", "在家办公"], "why": "", "recruit": "", "screen": []},
                ],
            },
            "answers": {
                "modes": modes or {"deliberate": 0.6, "affective": 0.12, "herd": 0.1,
                                   "habit": 0.08, "constrained": 0.05, "perfunctory": 0.05},
                "web_check": True, "allow_non_rational": True,
            },
            "self_check": {"likely_failures": ["旅居人群未必透露预算"]},
        }
        (tmp / "plan.json").write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        return obj

    def _personas(self, tmp: Path, location: str = "大理") -> Path:
        rows = [
            {"id": "p001", "archetype": "远程工作者", "income": "每月25000元",
             "location": location, "occupation": "程序员", "scenario": "在家办公",
             "site_relation": "在此旅居", "residence_tenure": "6个月", "origin_place": "深圳"},
            {"id": "p002", "archetype": "远程工作者", "income": "每月18000元",
             "location": location, "occupation": "设计师", "scenario": "在家办公",
             "site_relation": "在此旅居", "residence_tenure": "3个月", "origin_place": "上海"},
            {"id": "p003", "archetype": "远程工作者", "income": "每月30000元",
             "location": location, "occupation": "产品", "scenario": "在家办公",
             "site_relation": "在此旅居", "residence_tenure": "8个月", "origin_place": "北京"},
            {"id": "p004", "archetype": "远程工作者", "income": "每年20万",
             "location": location, "occupation": "自由", "scenario": "在家办公",
             "site_relation": "暂住", "residence_tenure": "2个月", "origin_place": "成都"},
        ]
        path = tmp / "personas.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        return path

    def _questions(self, tmp: Path, names: list[str] | None = None) -> Path:
        texts = names or [
            "你的第一反应是什么？",
            "你现在每月房租多少，和合租比怎样？",
            "同样价格还能租到什么？拿什么当参照？",
            "最多每月付到多少？超过上限会放弃吗？",
            "什么情况下你会拒绝这套房？",
            "你会怎么跟朋友描述它？",
        ]
        path = tmp / "questions.json"
        path.write_text(json.dumps({"core": [{"text": t} for t in texts]}, ensure_ascii=False),
                        encoding="utf-8")
        return path

    def test_plan_gate_blocks_kpi_leading_and_unasked_criteria(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            # KPI question + leading wording -> hard errors
            bad = self._plan(t, criteria=[
                {"id": "c1", "label": "复购", "question": "复购率会是多少？",
                 "terms": ["房租"], "test": "", "why": ""},
                {"id": "c2", "label": "诱导", "question": "这么好的房子难道你不觉得值吗？",
                 "terms": ["比"], "test": "", "why": ""},
                {"id": "c3", "label": "上限", "question": "最多付多少？",
                 "terms": ["上限"], "test": "", "why": ""},
            ])
            q = self._questions(t)
            proc = run(VALIDATE_SCRIPT, "plan", "--plan", str(t / "plan.json"),
                       "--questions", str(q), "--strict")
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            report = json.loads(proc.stdout)
            self.assertIn("kpi_question", report["by_code"])
            self.assertIn("leading_criterion", report["by_code"])
            self.assertIn("criterion_unasked", report["by_code"])

    def test_plan_gate_blocks_wrong_site_and_uncovered_segment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            self._plan(t)
            personas = self._personas(t, location="昆明")
            proc = run(VALIDATE_SCRIPT, "plan", "--plan", str(t / "plan.json"),
                       "--personas", str(personas), "--strict")
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            report = json.loads(proc.stdout)
            self.assertIn("site_mismatch", report["by_code"])
            self.assertIn("population_missing", report["by_code"])

    def test_plan_gate_passes_with_full_contract(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            self._plan(t)
            personas = self._personas(t)
            q = self._questions(t)
            proc = run(VALIDATE_SCRIPT, "plan", "--plan", str(t / "plan.json"),
                       "--personas", str(personas), "--questions", str(q), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report["n_errors"], 0)
            self.assertEqual(report["coverage"]["criteria_covered"], 4)

    def test_questions_gate_blocks_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            q = self._questions(t, ["你的第一反应是什么？", "你的第一反应是什么？",
                                    "什么情况下你会放弃？", "你会怎么描述它？"])
            proc = run(VALIDATE_SCRIPT, "questions", "--questions", str(q), "--strict")
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("duplicate_question", json.loads(proc.stdout)["by_code"])

    def test_compare_gate_blocks_incomparable_scores(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            a, b = t / "a.json", t / "b.json"
            common = {"is_true_ssr": True, "embedding_model": "BAAI/bge-small-zh-v1.5"}
            a.write_text(json.dumps({**common, "scale": "purchase_intent"}), encoding="utf-8")
            b.write_text(json.dumps({**common, "scale": "pricing"}), encoding="utf-8")
            proc = run(VALIDATE_SCRIPT, "compare", "--scores", str(a), str(b), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("scale_mismatch", json.loads(proc.stdout)["by_code"])

    def test_survey_injects_plan_criteria_modes_and_web_rule(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            self._plan(t, modes={"deliberate": 0.2, "affective": 0.1, "herd": 0.1,
                                 "habit": 0.1, "constrained": 0.1, "perfunctory": 0.4})
            personas = self._personas(t)
            q = self._questions(t)
            out = t / "responses.json"
            proc = run(SURVEY_SCRIPT,
                       "--brief", str(t / "plan.json"), "--personas", str(personas),
                       "--plan", str(t / "plan.json"), "--questions", str(q),
                       "--replicates", "1", "--tasks-dir", str(t / "tasks"),
                       "--out", str(out))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            summary = json.loads(proc.stdout)
            self.assertEqual(summary["plan_criteria"], 4)
            self.assertTrue(summary["web_check"])
            self.assertIn("perfunctory", summary["answer_modes"])
            task = (t / "tasks" / "tasks" / "p001.md").read_text(encoding="utf-8")
            self.assertIn("这次判断要看的几件事", task)
            self.assertIn("核实过", task)
            rows = json.loads(out.read_text(encoding="utf-8"))
            perf = [r for r in rows if r["answer_mode"] == "perfunctory"]
            self.assertTrue(perf)
            self.assertTrue(all(r["min_answer_chars"] == 120 for r in perf))

    def test_collect_reports_criteria_modes_and_web_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            self._plan(t, modes={"deliberate": 0.2, "affective": 0.1, "herd": 0.1,
                                 "habit": 0.1, "constrained": 0.1, "perfunctory": 0.4})
            personas = self._personas(t)
            q = self._questions(t)
            out = t / "responses.json"
            run(SURVEY_SCRIPT,
                "--brief", str(t / "plan.json"), "--personas", str(personas),
                "--plan", str(t / "plan.json"), "--questions", str(q),
                "--replicates", "1", "--tasks-dir", str(t / "tasks"), "--out", str(out))
            rows = json.loads(out.read_text(encoding="utf-8"))
            body = ("房租每月三千，和合租比差不多。参照过别的房子，上限最多四千，超过就放弃。"
                    "我按自己的预算算过一遍，情况就是这样，没什么好多说的。" * 4)
            payloads: dict = {}
            for idx, item in enumerate(rows):
                pid = item["persona"]["id"]
                text = body
                if idx == 0:
                    text += "\n【核实过】大理整租月租 3200-4000 元｜来源 m.ctrip.com"
                elif idx == 1:
                    text += "\n【核实过】房东说大概 4000 左右"
                elif idx == 2:
                    text += "\n未查到"
                payloads.setdefault(pid, {"persona_id": pid, "answers": []})["answers"].append(
                    {"replicate": 1, "response": text})
            results = t / "tasks" / "results"
            for pid, obj in payloads.items():
                (results / f"{pid}.json").write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
            audit_path = t / "audit.json"
            proc = run(COLLECT_SCRIPT, "--responses", str(out), "--results-dir", str(results),
                       "--plan", str(t / "plan.json"), "--audit-out", str(audit_path),
                       "--min-chars", "350")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            self.assertEqual(audit["criteria"]["n_covered"], 4)
            self.assertTrue(audit["response_modes"]["enabled"])
            web = audit["web_check"]
            self.assertEqual(web["n_checked"], 2)
            self.assertEqual(web["n_not_found"], 1)
            self.assertEqual(web["n_claimed_unverified"], 1,
                             "声称核实却给不出来源必须单列")


    def test_questions_gate_checks_criteria_against_its_own_file(self) -> None:
        """Regression: questions --plan used to call gate_plan(..., questions=None),
        so its criterion coverage was always empty and never blocked anything."""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            self._plan(t)
            q = self._questions(t, ["请说说你今天早饭吃了什么？", "最近天气你还习惯吗？",
                                    "你平时喜欢什么消遣活动呢？", "讲讲最近一次出门的经历吧？"])
            proc = run(VALIDATE_SCRIPT, "questions", "--questions", str(q),
                       "--plan", str(t / "plan.json"), "--strict")
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            report = json.loads(proc.stdout)
            self.assertIn("criterion_unasked", report["by_code"])
            self.assertEqual(report["coverage"]["criteria_covered"], 0)
            good = self._questions(t)
            ok = run(VALIDATE_SCRIPT, "questions", "--questions", str(good),
                     "--plan", str(t / "plan.json"), "--strict")
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            self.assertEqual(json.loads(ok.stdout)["coverage"]["criteria_covered"], 4)

    def test_plan_gate_blocks_empty_location(self) -> None:
        """An empty string is a substring of every site; must not slip through."""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            self._plan(t)
            personas = self._personas(t, location="")
            proc = run(VALIDATE_SCRIPT, "plan", "--plan", str(t / "plan.json"),
                       "--personas", str(personas), "--strict")
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("site_mismatch", json.loads(proc.stdout)["by_code"])

    def test_plan_gate_blocks_invalid_enums_and_unknown_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            plan = self._plan(t)
            plan["decision"]["type"] = "prcie"
            plan["place"]["mode"] = "bnoundd"
            plan["answers"]["modes"]["bored"] = 0.1
            (t / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            proc = run(VALIDATE_SCRIPT, "plan", "--plan", str(t / "plan.json"), "--strict")
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            codes = json.loads(proc.stdout)["by_code"]
            self.assertEqual(codes.get("invalid_enum"), 2)
            self.assertEqual(codes.get("unknown_answer_mode"), 1)

    def test_verify_requires_the_plan_contract_and_a_passed_self_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = t / "run"
            run(STORE_SCRIPT, "init", "--run-dir", str(run_dir), "--name", "计划契约测试")
            brief = run_dir / "01_brief"

            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir))
            result = json.loads(proc.stdout)
            for rel in ("01_brief/plan.json", "01_brief/plan_check.json",
                        "01_brief/questions.json"):
                self.assertIn(rel, result["missing_required"])

            (brief / "plan.json").write_text("{}", encoding="utf-8")
            (brief / "questions.json").write_text(
                json.dumps({"core": [{"text": "你的第一反应是什么？"}]}, ensure_ascii=False),
                encoding="utf-8")
            (brief / "plan_check.json").write_text(
                json.dumps({"gate": "plan", "status": "blocked", "n_errors": 1}, ensure_ascii=False),
                encoding="utf-8")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(proc.returncode, 2)
            result = json.loads(proc.stdout)
            self.assertNotIn("01_brief/plan.json", result["missing_required"])
            self.assertTrue(any("self-check is blocked" in p for p in result["problems"]))


class RestorationTests(unittest.TestCase):
    """回归：补回的联合访谈 / 断点续跑 / 置信区间 / 质量抽检门。"""

    def _plan(self, tmp_path: Path) -> Path:
        plan = tmp_path / "plan.json"
        plan.write_text(json.dumps({
            "decision": {"question": "要不要买？", "type": "price", "unit": "individual",
                         "criteria": [{"id": "c1", "label": "参照价", "question": "拿什么比？",
                                       "terms": ["参照", "比"], "test": "有对比", "why": "x"}]},
            "place": {"mode": "independent"},
            "people": {"population": "业主", "segments": []},
            "answers": {"modes": {"deliberate": 0.8, "perfunctory": 0.2}, "web_check": True},
        }, ensure_ascii=False), encoding="utf-8")
        return plan

    def test_joint_groups_generate_and_fill(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            groups = tmp_path / "joint_groups.json"
            groups.write_text(json.dumps({"groups": [
                {"id": "J001", "members": ["p001", "p002"], "note": "夫妻商量"},
            ]}, ensure_ascii=False), encoding="utf-8")
            tasks = tmp_path / "interviews"
            proc = run(SURVEY_SCRIPT, "--brief", str(CONCEPT), "--personas", str(PERSONAS),
                       "--plan", str(self._plan(tmp_path)),
                       "--questions", str(write_questions(tmp_path / "q.json")),
                       "--joint-groups", str(groups), "--replicates", "1",
                       "--tasks-dir", str(tasks), "--out", str(tmp_path / "responses.json"))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["n_joint_groups"], 1)

            joint_task = (tasks / "tasks" / "J001.md").read_text(encoding="utf-8")
            self.assertIn("受控联合访谈", joint_task)
            self.assertIn("真实分歧", joint_task)
            self.assertIn("p001", joint_task)
            self.assertIn("p002", joint_task)

            skeleton = json.loads((tmp_path / "responses.json").read_text(encoding="utf-8"))
            joint = [x for x in skeleton if x["persona"].get("joint")]
            self.assertEqual(len(joint), 1)
            self.assertEqual(joint[0]["persona"]["members"], ["p001", "p002"])
            self.assertEqual(joint[0]["answer_mode"], "deliberate")
            self.assertEqual(joint[0]["min_answer_chars"], 500,
                             "group negotiation floor is higher than the solo floor")

            results = tasks / "results"
            skeleton = json.loads((tmp_path / "responses.json").read_text(encoding="utf-8"))

            long_copy = interview_text(
                next(x for x in skeleton
                     if x["persona"]["id"] == "p001" and x["replicate"] == 1)
            ) + (
                "我会先去同小区看两家正在施工的工地，量完尺寸再让师傅报总价，"
                "如果超出预算就只换主卧和书房，客厅的窗户放到明年再说；"
                "付款我想按进度走，验收合格再付尾款，检测报告和保修条款都要落到合同里。"
            )

            def text_fn(item: dict) -> str:
                persona = item["persona"]
                if persona.get("joint") or (persona["id"] == "p001"
                                            and item["replicate"] == 1):
                    # 故意逐字复制：联合条目豁免跨人设复制检查，
                    # 但必须被 joint_member_overlap 单独检出（协商文本不能抄成员原话）。
                    return long_copy
                return interview_text(item)

            fill_results(results, skeleton, text_fn)
            proc = run(COLLECT_SCRIPT, "--responses", str(tmp_path / "responses.json"),
                       "--results-dir", str(results), "--plan", str(self._plan(tmp_path)),
                       "--audit-out", str(tmp_path / "audit.json"), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            audit = json.loads((tmp_path / "audit.json").read_text(encoding="utf-8"))
            self.assertEqual(audit["status"], "ok")
            self.assertEqual(audit["unknown_personas"], [],
                             "the joint group id must be a known skeleton entry")
            self.assertEqual(audit["duplicated_across_personas"], [],
                             "joint entries are exempt from the cross-persona copy check")
            self.assertEqual(len(audit["joint_member_overlap"]), 1,
                             "a joint answer copied verbatim from a member is still flagged")
            self.assertIn("J001", audit["joint_member_overlap"][0])
            self.assertIn("p001", audit["joint_member_overlap"][0])

    def test_joint_groups_are_validated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            groups = tmp_path / "joint_groups.json"
            groups.write_text(json.dumps({"groups": [
                {"id": "J001", "members": ["p001", "p002"]},
            ]}, ensure_ascii=False), encoding="utf-8")
            # 无 --plan：联合访谈必须围绕同一套判据
            proc = run(SURVEY_SCRIPT, "--brief", str(CONCEPT), "--personas", str(PERSONAS),
                       "--joint-groups", str(groups),
                       "--out", str(tmp_path / "responses.json"))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("requires --plan", proc.stderr)
            # 未知成员
            bad = tmp_path / "bad1.json"
            bad.write_text(json.dumps({"groups": [{"id": "J009", "members": ["p001", "p999"]}]}),
                           encoding="utf-8")
            proc = run(SURVEY_SCRIPT, "--brief", str(CONCEPT), "--personas", str(PERSONAS),
                       "--plan", str(self._plan(tmp_path)), "--joint-groups", str(bad),
                       "--out", str(tmp_path / "responses.json"))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("unknown persona ids", proc.stderr)
            # 一位成员跨两组
            bad2 = tmp_path / "bad2.json"
            bad2.write_text(json.dumps({"groups": [
                {"id": "J009", "members": ["p001", "p002"]},
                {"id": "J008", "members": ["p002", "p003"]},
            ]}), encoding="utf-8")
            proc = run(SURVEY_SCRIPT, "--brief", str(CONCEPT), "--personas", str(PERSONAS),
                       "--plan", str(self._plan(tmp_path)), "--joint-groups", str(bad2),
                       "--out", str(tmp_path / "responses.json"))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("one group per member", proc.stderr)

    def test_resume_skips_finished_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            tasks = tmp_path / "interviews"
            args = ["--brief", str(CONCEPT), "--personas", str(PERSONAS),
                    "--questions", str(write_questions(tmp_path / "q.json")),
                    "--replicates", "1", "--tasks-dir", str(tasks),
                    "--out", str(tmp_path / "responses.json")]
            proc = run(SURVEY_SCRIPT, *args)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            first = (tasks / "tasks" / "p001.md").read_bytes()

            (tasks / "results" / "p001.json").write_text(
                json.dumps({"persona_id": "p001", "answers": [{"replicate": 1, "response": "已答"}]},
                           ensure_ascii=False), encoding="utf-8")
            proc = run(SURVEY_SCRIPT, *args, "--resume")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = json.loads(proc.stdout)
            self.assertGreaterEqual(summary["n_resumed"], 1)
            manifest = json.loads((tasks / "manifest.json").read_text(encoding="utf-8"))
            resumed = [t["persona_id"] for t in manifest["tasks"] if t.get("resumed")]
            self.assertIn("p001", resumed)
            self.assertEqual((tasks / "tasks" / "p001.md").read_bytes(), first,
                             "resumed task file must not be rewritten")
            # 骨架仍含全部人：collect 能看到整场研究
            skeleton = json.loads((tmp_path / "responses.json").read_text(encoding="utf-8"))
            self.assertEqual(len({x["persona"]["id"] for x in skeleton}), 8)

    def test_bootstrap_ci(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            run_dir = tmp_path / "run"
            proc = run(STORE_SCRIPT, "init", "--run-dir", str(run_dir), "--name", "区间测试",
                       "--research-type", "concept", "--scale", "purchase_intent",
                       "--brief", str(CONCEPT), "--personas", str(PERSONAS))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            responses = run_dir / "04_interviews" / "responses.json"
            proc = run(SURVEY_SCRIPT, "--brief", str(run_dir / "01_brief" / "brief.md"),
                       "--personas", str(run_dir / "02_personas" / "personas.csv"),
                       "--questions", str(write_questions(tmp_path / "q.json")),
                       "--replicates", "2", "--tasks-dir", str(run_dir / "04_interviews"),
                       "--out", str(responses))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            skeleton = json.loads(responses.read_text(encoding="utf-8"))
            fill_results(run_dir / "04_interviews" / "results", skeleton, interview_text)
            proc = run(COLLECT_SCRIPT, "--responses", str(responses),
                       "--results-dir", str(run_dir / "04_interviews" / "results"),
                       "--audit-out", str(run_dir / "04_interviews" / "audit.json"), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            proc = run(SCORE_SCRIPT, "--responses", str(responses), "--backend", "fallback",
                       "--out", str(run_dir / "05_scores" / "scores.json"))
            self.assertEqual(proc.returncode, 0, proc.stderr)

            proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir), "--bootstrap", "400")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = json.loads((run_dir / "05_scores" / "summary.json").read_text(encoding="utf-8"))
            overall = summary["bootstrap"]
            lo, hi = overall["ci95"]
            self.assertLessEqual(lo, overall["mean"], "CI must contain the point estimate")
            self.assertLessEqual(overall["mean"], hi)
            # fallback 评分可能给全部回答同一分，此时区间退化为单点，属正常。
            first_dim = next(iter(summary["segments"]))
            group = summary["segments"][first_dim][0]
            self.assertIn("ci95", group, "per-group CI is reported alongside the mean")

    def test_verify_requires_quality_review(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            run_dir = tmp_path / "run"
            proc = run(STORE_SCRIPT, "init", "--run-dir", str(run_dir), "--name", "抽检门测试",
                       "--research-type", "concept", "--scale", "purchase_intent",
                       "--brief", str(CONCEPT), "--personas", str(PERSONAS))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            responses = run_dir / "04_interviews" / "responses.json"
            proc = run(SURVEY_SCRIPT, "--brief", str(run_dir / "01_brief" / "brief.md"),
                       "--personas", str(run_dir / "02_personas" / "personas.csv"),
                       "--questions", str(write_questions(tmp_path / "q.json")),
                       "--replicates", "1", "--tasks-dir", str(run_dir / "04_interviews"),
                       "--out", str(responses))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            skeleton = json.loads(responses.read_text(encoding="utf-8"))
            fill_results(run_dir / "04_interviews" / "results", skeleton, interview_text)
            proc = run(COLLECT_SCRIPT, "--responses", str(responses),
                       "--results-dir", str(run_dir / "04_interviews" / "results"),
                       "--audit-out", str(run_dir / "04_interviews" / "audit.json"), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            proc = run(SCORE_SCRIPT, "--responses", str(responses), "--backend", "fallback",
                       "--out", str(run_dir / "05_scores" / "scores.json"))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            (run_dir / "07_report" / "report.md").write_text("# 报告\n", encoding="utf-8")
            brief = run_dir / "01_brief"
            (brief / "plan.json").write_text('{"decision":{"question":"q","criteria":[]}}', encoding="utf-8")
            (brief / "plan_check.json").write_text('{"status":"ok","n_errors":0}', encoding="utf-8")
            (brief / "questions.json").write_text('{"core":[{"text":"q"}]}', encoding="utf-8")

            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict",
                       "--allow-fallback")
            self.assertEqual(proc.returncode, 2)
            result = json.loads(proc.stdout)
            self.assertIn("06_analysis/quality_review.md", result["missing_required"],
                          "the quality-review sheet is a required archive item")

            # 空壳抽检表（一句话、没有条目行）不能过审
            (run_dir / "06_analysis" / "quality_review.md").write_text(
                "# 质量抽检\n\n抽样 1 条，≥3 分。\n", encoding="utf-8")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict",
                       "--allow-fallback")
            self.assertEqual(proc.returncode, 2)
            result = json.loads(proc.stdout)
            self.assertTrue(any("sampled entries" in p for p in result["problems"]),
                            "an empty shell quality-review sheet must be blocked")

            # 抽检条数够了，但报告缺回流声明也要拦
            (run_dir / "06_analysis" / "quality_review.md").write_text(
                "# 质量抽检\n\n抽样 3 条，全部 ≥3 分。\n\n"
                "| 条目 | 像不像这个人 | 有没有算账 | 是否触及判据 | 核实标记可信 | 分 |\n"
                "|---|---|---|---|---|---|\n"
                "| p001#1 | 4 | 4 | 4 | 4 | 4 |\n"
                "| p002#1 | 4 | 3 | 4 | 3 | 4 |\n"
                "| p003#1 | 3 | 4 | 3 | 3 | 4 |\n", encoding="utf-8")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict",
                       "--allow-fallback")
            self.assertEqual(proc.returncode, 2)
            result = json.loads(proc.stdout)
            self.assertTrue(any("personas_lib" in p and "回流" in p for p in result["problems"]),
                            "a report without the reflow declaration must be blocked")

            # 补上回流声明后通过
            (run_dir / "07_report" / "report.md").write_text(
                "# 报告\n\n## 人设库回流\n\n未回流：本次为快速模式，人设无复用价值。\n",
                encoding="utf-8")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict",
                       "--allow-fallback")
            self.assertEqual(proc.returncode, 0, proc.stderr)


    def test_analyze_reports_joint_groups_and_longitudinal_shift(self) -> None:
        """J* 组分数必须单列（不能静默丢出分群）；--against 输出波次位移表。"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            run_dir = tmp_path / "run"
            proc = run(STORE_SCRIPT, "init", "--run-dir", str(run_dir), "--name", "位移测试",
                       "--research-type", "concept", "--scale", "purchase_intent")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            shutil.copy2(PERSONAS, run_dir / "02_personas" / "personas.csv")

            def write_scores(path: Path, mean: float) -> None:
                # analyze 只读 scores.json：手工构造两波结果，不必跑完整访谈管线
                rows = [{"score": mean, "meta": {"persona": {"id": f"p{i:03d}"}}}
                        for i in range(1, 5)]
                rows.append({"score": mean, "meta": {"persona": {
                    "id": "J001", "joint": True, "members": ["p001", "p002"]}}})
                path.write_text(json.dumps({
                    "backend": "fallback", "is_true_ssr": False, "ssr_engine": "none",
                    "scale": "purchase_intent", "likert": [1, 2, 3, 4, 5],
                    "n_responses": len(rows), "mean_score": mean,
                    "survey_pmf": [0.2, 0.2, 0.2, 0.2, 0.2],
                    "responses": rows,
                }, ensure_ascii=False), encoding="utf-8")

            # T1
            write_scores(run_dir / "05_scores" / "scores.json", 2.0)
            proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir), "--dims", "archetype")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            t1 = json.loads((run_dir / "05_scores" / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual([g["id"] for g in t1["joint_groups"]], ["J001"],
                             "the joint group must be reported, not silently dropped")
            self.assertEqual(t1["joint_groups"][0]["members"], ["p001", "p002"])
            self.assertAlmostEqual(t1["joint_groups"][0]["mean"], 2.0, places=3)
            self.assertTrue(any("joint_groups" in w for w in t1["warnings"]))
            self.assertNotIn("J001", {g["group"] for table in t1["segments"].values()
                                      for g in table})

            # T2：同设置，分数整体上移 → --against 出位移表
            t1_summary = tmp_path / "t1_summary.json"
            shutil.copy2(run_dir / "05_scores" / "summary.json", t1_summary)
            write_scores(run_dir / "05_scores" / "scores.json", 4.0)
            proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir),
                       "--dims", "archetype", "--against", str(t1_summary))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            t2 = json.loads((run_dir / "05_scores" / "summary.json").read_text(encoding="utf-8"))
            lon = t2["longitudinal"]
            self.assertEqual(lon["against"], str(t1_summary))
            self.assertAlmostEqual(lon["overall"]["delta"], 2.0, places=3)
            self.assertTrue(lon["segments"], "per-group shifts must be tabulated")
            for table in lon["segments"].values():
                for row in table:
                    self.assertAlmostEqual(row["delta"], 2.0, places=3)
            # 位移不改变联合组单列
            self.assertEqual([g["id"] for g in t2["joint_groups"]], ["J001"])

    def test_analyze_against_rejects_invalid_previous_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            run_dir = tmp_path / "run"
            run(STORE_SCRIPT, "init", "--run-dir", str(run_dir), "--name", "坏对照")
            bad = tmp_path / "bad.json"
            bad.write_text('{"no_overall": true}', encoding="utf-8")
            (run_dir / "05_scores" / "scores.json").write_text(json.dumps({
                "scale": "purchase_intent", "likert": [1, 2, 3, 4, 5],
                "mean_score": 3.0, "survey_pmf": [0.2] * 5,
                "responses": [{"score": 3.0, "meta": {"persona": {"id": "p001"}}}],
            }, ensure_ascii=False), encoding="utf-8")
            proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir),
                       "--against", str(bad))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("invalid previous summary", proc.stderr)


class HardeningTests(unittest.TestCase):
    """Regressions for the v1.1.0 audit: the gates must reject bad input, not pass it."""

    @staticmethod
    def _archive(tmp_path: Path) -> Path:
        """A minimal archive that passes `verify --allow-fallback`."""
        run_dir = tmp_path / "run"
        proc = run(STORE_SCRIPT, "init", "--run-dir", str(run_dir), "--name", "硬化测试",
                   "--research-type", "concept", "--scale", "purchase_intent")
        if proc.returncode != 0:
            raise AssertionError(proc.stderr)
        shutil.copy2(PERSONAS, run_dir / "02_personas" / "personas.csv")
        brief = run_dir / "01_brief"
        (brief / "brief.md").write_text("# 简报\n", encoding="utf-8")
        (brief / "plan.json").write_text(
            json.dumps({"decision": {"question": "要不要买？", "criteria": []}}, ensure_ascii=False),
            encoding="utf-8")
        (brief / "plan_check.json").write_text(
            json.dumps({"gate": "plan", "status": "ok", "n_errors": 0}), encoding="utf-8")
        (brief / "questions.json").write_text(
            json.dumps({"core": [{"text": "你的第一反应是什么？"}]}, ensure_ascii=False),
            encoding="utf-8")

        responses = [
            {"persona": {"id": f"p{i:03d}"}, "replicate": 1, "response": "第一反应是贵，得先算总账。"}
            for i in range(1, 5)
        ]
        (run_dir / "04_interviews" / "responses.json").write_text(
            json.dumps(responses, ensure_ascii=False), encoding="utf-8")
        (run_dir / "04_interviews" / "audit.json").write_text(
            json.dumps({"status": "ok", "n_filled": 4}), encoding="utf-8")
        (run_dir / "05_scores" / "scores.json").write_text(json.dumps({
            "backend": "fallback", "is_true_ssr": False, "ssr_engine": "none",
            "scale": "purchase_intent", "likert": [1, 2, 3, 4, 5],
            "n_responses": 4, "mean_score": 3.0,
            "survey_pmf": [0.1, 0.2, 0.4, 0.2, 0.1],
            "responses": [
                {"score": score, "meta": {"persona": {"id": f"p{i:03d}"}}}
                for i, score in enumerate([2.0, 3.0, 3.0, 4.0], start=1)
            ],
        }, ensure_ascii=False), encoding="utf-8")
        (run_dir / "06_analysis" / "quality_review.md").write_text(
            "# 质量抽检\n\n| 条目 | 像不像这个人 | 有没有算账 | 是否触及判据 | 核实标记可信 | 分 |\n"
            "|---|---|---|---|---|---|\n"
            "| p001#1 | 4 | 4 | 4 | 4 | 4 |\n"
            "| p002#1 | 4 | 3 | 4 | 3 | 4 |\n"
            "| p003#1 | 3 | 4 | 3 | 3 | 4 |\n", encoding="utf-8")
        (run_dir / "07_report" / "report.md").write_text(
            "# 报告\n\n## 人设库回流\n\n未回流：本次为测试档案。\n", encoding="utf-8")
        return run_dir

    def test_bootstrap_is_clamped_and_validated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            run_dir = self._archive(tmp_path)
            proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir), "--bootstrap", "100")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = json.loads((run_dir / "05_scores" / "summary.json").read_text(encoding="utf-8"))
            boot = summary["bootstrap"]
            self.assertEqual(boot["n_boot"], 200, "small n_boot must be raised to 200")
            lo, hi = boot["ci95"]
            self.assertLessEqual(lo, boot["mean"])
            self.assertGreaterEqual(hi, boot["mean"])
            self.assertLess(lo, hi, "a 4-answer sample must produce a non-degenerate interval")

            proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir), "--bootstrap", "-5")
            self.assertNotEqual(proc.returncode, 0, "negative bootstrap must be rejected")

    def test_verify_rejects_empty_or_malformed_json(self) -> None:
        bad_payloads = ["{}", "[]", '[{"score": 3}]']
        for payload in bad_payloads:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                run_dir = self._archive(tmp_path)
                (run_dir / "05_scores" / "scores.json").write_text(payload, encoding="utf-8")
                proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict",
                           "--allow-fallback")
                self.assertEqual(proc.returncode, 2, f"{payload} slipped through")
                self.assertNotIn("Traceback", proc.stderr)
                self.assertIn("scores.json", proc.stdout)

    def test_verify_rejects_empty_plan_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            run_dir = self._archive(tmp_path)
            (run_dir / "01_brief" / "plan_check.json").write_text("{}", encoding="utf-8")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict",
                       "--allow-fallback")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("plan_check.json is empty", proc.stdout)

    def test_quality_review_counts_first_table_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            run_dir = self._archive(tmp_path)
            # 空壳主表 + 一张只有 1 行的"排除表"：旧实现会算成 3 条并放过。
            (run_dir / "06_analysis" / "quality_review.md").write_text(
                "| 条目 | 像不像 | 算账 | 判据 | 核实 | 分 |\n|---|---|---|---|---|---|\n\n"
                "| 排除 | 原因 |\n|---|---|\n| p001#1 | 太短 |\n", encoding="utf-8")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict",
                       "--allow-fallback")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("sampled entries", proc.stdout)

    def test_analyze_rejects_bad_score_values(self) -> None:
        cases = [
            ("4分", "responses[0].score"),
            (None, "responses[0].score"),
        ]
        for value, marker in cases:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                run_dir = self._archive(tmp_path)
                scores_path = run_dir / "05_scores" / "scores.json"
                scores = json.loads(scores_path.read_text(encoding="utf-8"))
                scores["responses"][0]["score"] = value
                scores_path.write_text(json.dumps(scores, ensure_ascii=False), encoding="utf-8")
                proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir))
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn(marker, proc.stderr)

    def test_analyze_rejects_non_object_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            run_dir = self._archive(tmp_path)
            scores_path = run_dir / "05_scores" / "scores.json"
            scores = json.loads(scores_path.read_text(encoding="utf-8"))
            scores["responses"].append("oops")
            scores_path.write_text(json.dumps(scores, ensure_ascii=False), encoding="utf-8")
            proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("not an object", proc.stderr)

    def test_analyze_emits_heuristic_verdict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            run_dir = self._archive(tmp_path)
            scores_path = run_dir / "05_scores" / "scores.json"
            scores = json.loads(scores_path.read_text(encoding="utf-8"))
            scores["mean_score"] = 4.2
            scores_path.write_text(json.dumps(scores, ensure_ascii=False), encoding="utf-8")
            proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = json.loads((run_dir / "05_scores" / "summary.json").read_text(encoding="utf-8"))
            verdict = summary["overall"]["verdict"]
            self.assertEqual(verdict["band"], "强信号")
            self.assertIn("启发式", verdict["note"])

    def _quota_run(self, tmp_path: Path, rows: list[str]) -> tuple[Path, Path]:
        personas = tmp_path / "personas.csv"
        personas.write_text(
            "id,age,income,location,occupation,role,budget,scenario,pain_point,info_source,"
            "research_angle,archetype,grounding_sources\n" + "\n".join(rows) + "\n",
            encoding="utf-8")
        quota = tmp_path / "quota.json"
        quota.write_text(json.dumps({
            "tolerance": 0.1,
            "dimensions": {
                "age": {"field": "age",
                        "distribution": {"18-29": 0.34, "30-44": 0.33, "45+": 0.33}},
                "income": {"field": "income",
                           "distribution": {"≤10万": 0.5, "10万以上": 0.5}},
            },
        }, ensure_ascii=False), encoding="utf-8")
        return personas, quota

    def test_quota_parses_documented_bucket_labels(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            rows = [
                "p001,25,80000,昆明,设计师,自住,中档,x,y,z,价格行情,原型A,https://a.example.org",
                "p002,35,150000,昆明,教师,自住,中档,x,y,z,价格行情,原型A,https://b.example.org",
                "p003,50,200000,昆明,医生,自住,高档,x,y,z,价格行情,原型B,https://c.example.org",
            ]
            personas, quota = self._quota_run(tmp_path, rows)
            out = tmp_path / "quota_report.json"
            proc = run(VALIDATE_SCRIPT, "quota", "--personas", str(personas),
                       "--quota", str(quota), "--report", str(out), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            report = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(report["dimensions"]["age"]["unlisted_share"], 0.0,
                             "45+ must be parsed, not treated as unlisted")
            self.assertEqual(report["dimensions"]["income"]["unlisted_share"], 0.0,
                             "≤10万 / 10万以上 must be parsed")
            self.assertEqual(report["dimensions"]["age"]["counts"],
                             {"18-29": 1, "30-44": 1, "45+": 1})

    def test_quota_handles_empty_personas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            personas, quota = self._quota_run(tmp_path, [])
            proc = run(VALIDATE_SCRIPT, "quota", "--personas", str(personas),
                       "--quota", str(quota), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["status"], "empty")

    def test_quota_rejects_non_numeric_answer_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            plan = tmp_path / "plan.json"
            plan.write_text(json.dumps({
                "decision": {"question": "要不要换窗？", "type": "price", "unit": "individual",
                             "alternatives": ["继续用", "换便宜款"],
                             "criteria": [
                                 {"id": "c1", "label": "现状", "question": "现在花多少？",
                                  "terms": ["房租", "月"], "test": "说出金额", "why": "x"},
                                 {"id": "c2", "label": "参照", "question": "跟什么比？",
                                  "terms": ["参照", "比"], "test": "给出对比", "why": "x"},
                                 {"id": "c3", "label": "放弃", "question": "贵到什么程度不做？",
                                  "terms": ["放弃", "不做"], "test": "说出条件", "why": "x"},
                             ]},
                "people": {"population": "业主", "segments": [
                    {"id": "s1", "label": "自住", "share": 1.0, "min_n": 5,
                     "match_terms": ["自住"], "why": "x", "recruit": "业主群",
                     "screen": ["住多久", "谁出钱"]}]},
                "answers": {"modes": {"deliberate": "0.6", "perfunctory": 0.2}},
            }, ensure_ascii=False), encoding="utf-8")
            proc = run(VALIDATE_SCRIPT, "plan", "--plan", str(plan), "--strict")
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("invalid_answer_mode_share", proc.stdout)

    def test_collect_blocks_results_outside_the_skeleton(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            tasks = tmp_path / "interviews"
            responses = tmp_path / "responses.json"
            proc = run(SURVEY_SCRIPT, "--brief", str(CONCEPT), "--personas", str(PERSONAS),
                       "--questions", str(write_questions(tmp_path / "q.json")),
                       "--replicates", "1", "--tasks-dir", str(tasks), "--out", str(responses))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            fill_results(tasks / "results",
                         json.loads(responses.read_text(encoding="utf-8")), interview_text)
            # 典型事故：带 --joint-groups 跑过一次，重跑骨架时忘了带，J001 变成孤儿。
            (tasks / "results" / "J001.json").write_text(json.dumps({
                "persona_id": "J001",
                "answers": [{"replicate": 1, "response": "夫妻商量后决定再等等，预算先不动。"}],
            }, ensure_ascii=False), encoding="utf-8")
            audit = tmp_path / "audit.json"
            proc = run(COLLECT_SCRIPT, "--responses", str(responses),
                       "--results-dir", str(tasks / "results"),
                       "--audit-out", str(audit), "--strict")
            self.assertEqual(proc.returncode, 2, "an orphan J* result must block")
            data = json.loads(audit.read_text(encoding="utf-8"))
            self.assertTrue(data["unknown_personas"])
            self.assertNotEqual(data["status"], "ok")

    def test_csv_joint_column_cannot_bypass_duplicate_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            csv_path = tmp_path / "personas.csv"
            with PERSONAS.open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
            for row in rows:
                row["joint"] = "yes" if row["id"] in ("p001", "p002") else ""
            fields = list(rows[0].keys())
            with csv_path.open("w", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)

            tasks = tmp_path / "interviews"
            responses = tmp_path / "responses.json"
            proc = run(SURVEY_SCRIPT, "--brief", str(CONCEPT), "--personas", str(csv_path),
                       "--questions", str(write_questions(tmp_path / "q.json")),
                       "--replicates", "1", "--tasks-dir", str(tasks), "--out", str(responses))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            copied = "同一段回答，" * 60  # > 350 chars, identical across two personas
            skeleton = json.loads(responses.read_text(encoding="utf-8"))

            def text_fn(item: dict) -> str:
                if item["persona"]["id"] in ("p001", "p002"):
                    return copied
                return interview_text(item)

            fill_results(tasks / "results", skeleton, text_fn)
            audit = tmp_path / "audit.json"
            proc = run(COLLECT_SCRIPT, "--responses", str(responses),
                       "--results-dir", str(tasks / "results"),
                       "--audit-out", str(audit), "--strict")
            self.assertEqual(proc.returncode, 2, "verbatim copies across personas must block")
            data = json.loads(audit.read_text(encoding="utf-8"))
            self.assertTrue(data["duplicated_across_personas"])
            self.assertEqual(data["duplicate_keys"], [])


class StructuredAnswerTests(unittest.TestCase):
    """v1.2.0: per-question answers (`qa[]`) + the three appendix tables."""

    def _survey(self, tmp_path: Path, items: list | None = None,
                replicates: str = "1") -> tuple[Path, Path]:
        questions = write_questions_v2(tmp_path / "q.json", items)
        responses = tmp_path / "responses.json"
        tasks = tmp_path / "interviews"
        proc = run(SURVEY_SCRIPT, "--brief", str(CONCEPT), "--personas", str(PERSONAS),
                   "--questions", str(questions), "--replicates", replicates,
                   "--tasks-dir", str(tasks), "--out", str(responses))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return responses, tasks

    @staticmethod
    def _archive_with_qa(tmp_path: Path) -> Path:
        """A passing archive whose responses.json carries per-question answers."""
        run_dir = HardeningTests._archive(tmp_path)
        answer = "第一反应是贵，得先算总账，再问拆旧和收边算不算增项。"
        responses = []
        rows = []
        for i in range(1, 5):
            pid = f"p{i:03d}"
            responses.append({
                "persona": {"id": pid}, "replicate": 1,
                "response": answer,
                "questions": [{"qid": "q1", "text": "你的第一反应是什么？", "criterion": ""}],
                "qa": [{"qid": "q1", "question": "你的第一反应是什么？", "answer": answer}],
            })
            rows.append([pid, "1", "q1", "你的第一反应是什么？", "", answer,
                         str(len(answer)), "deliberate", ""])
        (run_dir / "04_interviews" / "responses.json").write_text(
            json.dumps(responses, ensure_ascii=False), encoding="utf-8")
        with (run_dir / "04_interviews" / "qa_matrix.csv").open(
                "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["persona_id", "replicate", "qid", "question", "criterion",
                             "answer", "answer_chars", "answer_mode", "joint_members"])
            writer.writerows(rows)
        return run_dir

    def test_question_objects_get_stable_qids(self) -> None:
        items = [
            {"text": "第一题：你第一反应是什么？", "criterion": "c1"},
            {"qid": "q9", "text": "第二题：跟什么方案比过？"},
            {"text": "第三题：什么时候放弃？"},
            {"qid": "q3", "text": "第四题：这笔钱谁出？"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            responses, _ = self._survey(tmp_path, items)
            first = json.loads(responses.read_text(encoding="utf-8"))
            self.assertEqual([q["qid"] for q in first[0]["questions"]],
                             ["q1", "q9", "q3-2", "q3"],
                             "explicit qids are kept; the collision gets a suffix")
            self.assertEqual(first[0]["questions"][0]["criterion"], "c1")

            again, _ = self._survey(tmp_path, items)
            second = json.loads(again.read_text(encoding="utf-8"))
            self.assertEqual(first[0]["questions"], second[0]["questions"],
                             "same file must produce byte-identical qids")

    def test_task_md_uses_per_question_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            _, tasks = self._survey(tmp_path)
            p001 = (tasks / "tasks" / "p001.md").read_text(encoding="utf-8")
            self.assertIn('"qa"', p001)
            self.assertIn('"qid": "q1"', p001)
            self.assertIn('"qid": "q3"', p001)
            self.assertIn("[q1]", p001, "the prompt must label every question with its qid")
            self.assertIn("说不清", p001)
            self.assertNotIn('{"replicate": 1, "response": "..."}', p001,
                             "the legacy single-blob schema must be gone")

    def test_fallback_questions_become_q1_to_q6(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            tasks = tmp_path / "interviews"
            responses = tmp_path / "responses.json"
            proc = run(SURVEY_SCRIPT, "--brief", str(CONCEPT), "--personas", str(PERSONAS),
                       "--replicates", "1", "--tasks-dir", str(tasks), "--out", str(responses))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            manifest = json.loads((tasks / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual([q["qid"] for q in manifest["questions"]],
                             [f"q{i}" for i in range(1, 7)])

    def test_qa_only_output_is_merged_and_csv_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            responses, tasks = self._survey(tmp_path, replicates="2")
            skeleton = json.loads(responses.read_text(encoding="utf-8"))
            fill_results_qa(tasks / "results", skeleton, qa_text)

            audit_path = tmp_path / "audit.json"
            proc = run(COLLECT_SCRIPT, "--responses", str(responses),
                       "--results-dir", str(tasks / "results"),
                       "--audit-out", str(audit_path), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            self.assertEqual(audit["qa"]["n_entries_with_qa"], 16)
            self.assertEqual(audit["qa"]["n_entries_missing_qa"], 0)
            self.assertEqual(audit["qa"]["n_questions"], 3)

            merged = json.loads(responses.read_text(encoding="utf-8"))
            self.assertTrue(all(item["response"].strip() for item in merged),
                            "qa-only answers must be stitched into response")
            first = merged[0]["qa"]
            self.assertEqual([q["qid"] for q in first], ["q1", "q2", "q3"])
            self.assertEqual(first[0]["question"], "你的第一反应是什么？先说直觉。",
                             "question wording must come from the skeleton, not the subagent")

            csv_path = responses.parent / "qa_matrix.csv"
            self.assertTrue(csv_path.is_file())
            self.assertEqual(csv_path.read_bytes()[:3], b"\xef\xbb\xbf",
                             "Excel needs the BOM")
            with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.reader(handle))
            self.assertEqual(rows[0][0], "persona_id")
            self.assertEqual(len(rows[0]), 9)
            self.assertEqual(len(rows) - 1, 16 * 3)
            self.assertEqual(audit["qa"]["rows"], 16 * 3)

    def test_legacy_response_only_still_works(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            responses, tasks = self._survey(tmp_path, replicates="2")
            skeleton = json.loads(responses.read_text(encoding="utf-8"))
            fill_results(tasks / "results", skeleton, interview_text)

            audit_path = tmp_path / "audit.json"
            proc = run(COLLECT_SCRIPT, "--responses", str(responses),
                       "--results-dir", str(tasks / "results"),
                       "--audit-out", str(audit_path), "--strict")
            self.assertEqual(proc.returncode, 0, "legacy results must not block")
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            self.assertFalse(audit["qa"]["enabled"])
            self.assertEqual(audit["qa"]["n_entries_missing_qa"], 16)
            self.assertTrue(any("没有按题拆分" in w for w in audit["warnings"]))

            merged = json.loads(responses.read_text(encoding="utf-8"))
            self.assertTrue(all(item["qa"] == [] for item in merged))
            with (responses.parent / "qa_matrix.csv").open(
                    "r", encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.reader(handle))
            self.assertEqual(len(rows) - 1, 16, "one legacy row per answered entry")
            self.assertEqual(rows[1][2], "legacy")

    def test_qa_partial_and_unknown_qid_are_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            responses, tasks = self._survey(tmp_path)
            skeleton = json.loads(responses.read_text(encoding="utf-8"))
            fill_results_qa(tasks / "results", skeleton, qa_text)
            (tasks / "results" / "p001.json").write_text(json.dumps({
                "persona_id": "p001",
                "answers": [{"replicate": 1, "qa": [
                    {"qid": "q1", "answer": "第一反应是贵，先算总账再说。"},
                    {"qid": "q99", "answer": "这条题号不在清单里，应当被丢弃。"},
                ]}],
            }, ensure_ascii=False), encoding="utf-8")

            audit_path = tmp_path / "audit.json"
            proc = run(COLLECT_SCRIPT, "--responses", str(responses),
                       "--results-dir", str(tasks / "results"),
                       "--audit-out", str(audit_path), "--strict")
            self.assertEqual(proc.returncode, 0, "schema noise is a warning, not blocking")
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            self.assertIn("p001#1: q99", audit["qa"]["qa_unknown_qid"])
            self.assertIn("p001#1: q2", audit["qa"]["qa_incomplete"])

            merged = json.loads(responses.read_text(encoding="utf-8"))
            p001 = next(item for item in merged if item["persona"]["id"] == "p001")
            self.assertEqual([q["qid"] for q in p001["qa"]], ["q1", "q2", "q3"])
            self.assertEqual(p001["qa"][1]["answer"], "", "a missing question keeps an empty slot")

    def test_qa_as_dict_is_normalised(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            responses, tasks = self._survey(tmp_path)
            skeleton = json.loads(responses.read_text(encoding="utf-8"))
            fill_results_qa(tasks / "results", skeleton, qa_text)
            (tasks / "results" / "p002.json").write_text(json.dumps({
                "persona_id": "p002",
                "answers": [{"replicate": 1, "qa": {
                    "q1": "第一反应是先看总价，再看能不能分期。",
                    "q2": "跟去年同事家换窗的事有关，他被拖了半个月。",
                    "q3": "物业不让动外墙我就放弃。",
                }}],
            }, ensure_ascii=False), encoding="utf-8")

            proc = run(COLLECT_SCRIPT, "--responses", str(responses),
                       "--results-dir", str(tasks / "results"), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            merged = json.loads(responses.read_text(encoding="utf-8"))
            p002 = next(item for item in merged if item["persona"]["id"] == "p002")
            self.assertEqual([q["answer"] for q in p002["qa"]][0],
                             "第一反应是先看总价，再看能不能分期。")

    def test_verify_checks_qa_matrix_and_report_marker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            run_dir = self._archive_with_qa(tmp_path)
            analyzed = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir))
            self.assertEqual(analyzed.returncode, 0, analyzed.stderr)
            csv_path = run_dir / "04_interviews" / "qa_matrix.csv"
            good_csv = csv_path.read_text(encoding="utf-8-sig")
            report = run_dir / "07_report" / "report.md"

            csv_path.unlink()
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir),
                       "--strict", "--allow-fallback")
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("qa_matrix.csv", proc.stderr)

            csv_path.write_text(
                "persona_id,replicate,qid,question,criterion,answer,answer_chars,"
                "answer_mode,joint_members\np001,1,q1,x,,y,1,deliberate,\n",
                encoding="utf-8-sig")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir),
                       "--strict", "--allow-fallback")
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("data rows", proc.stderr)

            csv_path.write_text(good_csv, encoding="utf-8-sig")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir),
                       "--strict", "--allow-fallback")
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("问答对照", proc.stderr)

            report.write_text(report.read_text(encoding="utf-8")
                              + "\n## 附录：问答对照\n", encoding="utf-8")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir),
                       "--strict", "--allow-fallback")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            result = json.loads(proc.stdout)
            self.assertTrue(result["qa_checks"]["enabled"])
            self.assertGreaterEqual(result["qa_checks"]["rows"], 4)

    def test_verify_skips_qa_checks_for_legacy_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            run_dir = HardeningTests._archive(tmp_path)
            analyzed = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir))
            self.assertEqual(analyzed.returncode, 0, analyzed.stderr)
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir),
                       "--strict", "--allow-fallback")
            self.assertEqual(proc.returncode, 0, "legacy archives must not be retro-failed")
            result = json.loads(proc.stdout)
            self.assertFalse(result["qa_checks"]["enabled"])

    def test_qa_csv_quoted_newline_does_not_inflate_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            run_dir = self._archive_with_qa(tmp_path)
            analyzed = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir))
            self.assertEqual(analyzed.returncode, 0, analyzed.stderr)
            csv_path = run_dir / "04_interviews" / "qa_matrix.csv"
            # 2 data rows, one of them containing a quoted newline: 3 physical lines.
            with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["persona_id", "replicate", "qid", "question", "criterion",
                                 "answer", "answer_chars", "answer_mode", "joint_members"])
                writer.writerow(["p001", "1", "q1", "q", "", "第一行\n第二行", "7",
                                 "deliberate", ""])
                writer.writerow(["p002", "1", "q1", "q", "", "正常一行", "5",
                                 "deliberate", ""])
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir),
                       "--strict", "--allow-fallback")
            self.assertNotEqual(proc.returncode, 0,
                                "a truncated matrix must not pass because of wrapped lines")
            self.assertIn("data rows", proc.stderr)


class StructuredAnswerHardeningTests(unittest.TestCase):
    """v1.2.1: the qa link must survive sloppy subagent output.

    Every case here failed silently before: the run "passed", but the appendix
    was blank, the scored text came from the wrong order, or a whole segment
    dropped out. Warnings are fine; losing data is not.
    """

    _survey = StructuredAnswerTests._survey

    def _collect(self, responses: Path, tasks: Path, *extra: str):
        audit_path = responses.parent / "audit.json"
        proc = run(COLLECT_SCRIPT, "--responses", str(responses),
                   "--results-dir", str(tasks / "results"),
                   "--audit-out", str(audit_path), *extra)
        return proc, audit_path

    @staticmethod
    def _write(results_dir: Path, pid: str, answers: list) -> None:
        (results_dir / f"{pid}.json").write_text(json.dumps(
            {"persona_id": pid, "answers": answers}, ensure_ascii=False), encoding="utf-8")

    @staticmethod
    def _get(merged: list, pid: str) -> dict:
        return next(item for item in merged if item["persona"]["id"] == pid)

    def test_qid_case_and_fullwidth_still_match(self) -> None:
        answers = [long_answer("第一题答案"), long_answer("第二题答案"), long_answer("第三题答案")]
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            responses, tasks = self._survey(tmp_path)
            skeleton = json.loads(responses.read_text(encoding="utf-8"))
            fill_results_qa(tasks / "results", skeleton, qa_text)
            self._write(tasks / "results", "p001", [{
                "replicate": 1,
                "qa": [
                    {"qid": "Q1", "answer": answers[0]},
                    {"qid": " q 2 ", "answer": answers[1]},
                    {"qid": "ｑ３", "answer": answers[2]},
                ],
            }])

            proc, audit_path = self._collect(responses, tasks, "--strict")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            self.assertEqual(audit["qa"]["qa_unknown_qid"], [],
                             "Q1 / ' q 2 ' / full-width q3 are the same slots, not unknown ids")
            self.assertEqual(audit["qa"]["qa_incomplete"], [])

            p001 = self._get(json.loads(responses.read_text(encoding="utf-8")), "p001")
            self.assertEqual([q["qid"] for q in p001["qa"]], ["q1", "q2", "q3"],
                             "the skeleton's qid is written back, not the subagent's spelling")
            self.assertEqual([q["answer"] for q in p001["qa"]], answers)
            self.assertEqual(p001["response"], "\n\n".join(answers))

    def test_qa_only_is_stitched_in_skeleton_order(self) -> None:
        first, second, third = (long_answer("甲"), long_answer("乙"), long_answer("丙"))
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            responses, tasks = self._survey(tmp_path)
            skeleton = json.loads(responses.read_text(encoding="utf-8"))
            fill_results_qa(tasks / "results", skeleton, qa_text)
            self._write(tasks / "results", "p002", [{
                "replicate": 1,
                "qa": [
                    {"qid": "q3", "answer": third},
                    {"qid": "q1", "answer": first},
                    {"qid": "q9", "answer": "不该进评分的多余答案"},
                    {"qid": "q2", "answer": second},
                ],
            }])

            proc, _ = self._collect(responses, tasks)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            p002 = self._get(json.loads(responses.read_text(encoding="utf-8")), "p002")
            self.assertEqual(p002["response"], "\n\n".join([first, second, third]),
                             "response follows the skeleton order, not the subagent's")
            self.assertNotIn("不该进评分的多余答案", p002["response"],
                             "an unknown qid must not leak into the scored text")

    def test_rerun_clears_stale_qa(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            responses, tasks = self._survey(tmp_path)
            skeleton = json.loads(responses.read_text(encoding="utf-8"))
            fill_results_qa(tasks / "results", skeleton, qa_text)
            proc, _ = self._collect(responses, tasks)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(all(item["qa"] for item in json.loads(responses.read_text(encoding="utf-8"))))

            fill_results(tasks / "results", skeleton, interview_text)  # now legacy-only
            proc, _ = self._collect(responses, tasks)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            merged = json.loads(responses.read_text(encoding="utf-8"))
            self.assertTrue(all(item["qa"] == [] for item in merged),
                            "a re-run that drops qa must not keep the previous run's answers")

    def test_answers_as_dict_of_rounds_uses_response(self) -> None:
        whole = long_answer("整段回答")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            responses, tasks = self._survey(tmp_path)
            skeleton = json.loads(responses.read_text(encoding="utf-8"))
            fill_results_qa(tasks / "results", skeleton, qa_text)
            (tasks / "results" / "p003.json").write_text(json.dumps({
                "persona_id": "p003",
                "answers": {"1": {"qa": [{"qid": "q1", "answer": long_answer("逐题")}],
                                  "response": whole}},
            }, ensure_ascii=False), encoding="utf-8")

            proc, _ = self._collect(responses, tasks)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            p003 = self._get(json.loads(responses.read_text(encoding="utf-8")), "p003")
            self.assertEqual(p003["response"], whole)
            self.assertNotIn("'qa'", p003["response"], "no Python dict repr in the scored text")

    def test_none_answer_is_treated_as_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            responses, tasks = self._survey(tmp_path)
            skeleton = json.loads(responses.read_text(encoding="utf-8"))
            fill_results_qa(tasks / "results", skeleton, qa_text)
            self._write(tasks / "results", "p001", [{
                "replicate": 1,
                "qa": [
                    {"qid": "q1", "answer": None},
                    {"qid": "q2", "answer": long_answer("乙")},
                    {"qid": "q3", "answer": long_answer("丙")},
                ],
            }])

            proc, audit_path = self._collect(responses, tasks)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            self.assertIn("p001#1: q1", audit["qa"]["qa_incomplete"],
                          "a null answer is unanswered, not the string 'None'")
            p001 = self._get(json.loads(responses.read_text(encoding="utf-8")), "p001")
            self.assertEqual(p001["qa"][0]["answer"], "")
            self.assertNotIn("None", p001["response"])

    def test_qa_csv_roundtrips_comma_quote_and_newline(self) -> None:
        tricky = long_answer('第一行有,半角逗号，还有"引号"和\n换行')
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            responses, tasks = self._survey(tmp_path)
            skeleton = json.loads(responses.read_text(encoding="utf-8"))
            fill_results_qa(tasks / "results", skeleton, qa_text)
            self._write(tasks / "results", "p004", [{
                "replicate": 1,
                "qa": [{"qid": "q1", "answer": tricky},
                       {"qid": "q2", "answer": long_answer("乙")},
                       {"qid": "q3", "answer": long_answer("丙")}],
            }])

            proc, _ = self._collect(responses, tasks)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            with (responses.parent / "qa_matrix.csv").open(
                    "r", encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.reader(handle))
            self.assertEqual(len(rows) - 1, 8 * 3, "one row per persona x question")
            row = next(r for r in rows[1:] if r[0] == "p004" and r[2] == "q1")
            self.assertIn("半角逗号", row[5])
            self.assertIn('"引号"', row[5])
            self.assertNotIn("\n", row[5], "newlines are flattened so Excel keeps one row")
            self.assertEqual(row[6], str(len(row[5])), "answer_chars matches the cell text")

    def _qa_archive(self, tmp_path: Path) -> Path:
        run_dir = StructuredAnswerTests._archive_with_qa(tmp_path)
        analyzed = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir))
        self.assertEqual(analyzed.returncode, 0, analyzed.stderr)
        report = run_dir / "07_report" / "report.md"
        report.write_text(report.read_text(encoding="utf-8") + "\n## 附录：问答对照\n",
                          encoding="utf-8")
        return run_dir

    def test_verify_needs_one_row_per_question(self) -> None:
        header = ["persona_id", "replicate", "qid", "question", "criterion",
                  "answer", "answer_chars", "answer_mode", "joint_members"]
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._qa_archive(Path(tmp))
            responses_path = run_dir / "04_interviews" / "responses.json"
            responses = json.loads(responses_path.read_text(encoding="utf-8"))
            for item in responses:
                answer = item["qa"][0]["answer"]
                item["qa"] = [{"qid": f"q{i}", "question": f"第{i}题", "answer": answer}
                              for i in (1, 2, 3)]
            responses_path.write_text(json.dumps(responses, ensure_ascii=False), encoding="utf-8")

            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir),
                       "--strict", "--allow-fallback")
            self.assertNotEqual(proc.returncode, 0,
                                "4 rows for 4 personas x 3 questions must not pass")
            self.assertIn("needs 12", proc.stderr)

            csv_path = run_dir / "04_interviews" / "qa_matrix.csv"
            with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(header)
                for item in responses:
                    for q in item["qa"]:
                        writer.writerow([item["persona"]["id"], "1", q["qid"], q["question"],
                                         "", q["answer"], str(len(q["answer"])),
                                         "deliberate", ""])
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir),
                       "--strict", "--allow-fallback")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            result = json.loads(proc.stdout)
            self.assertEqual(result["qa_checks"]["expected_rows"], 12)
            self.assertEqual(result["qa_checks"]["rows"], 12)

    def test_verify_blocks_legacy_rows_mixed_with_qa(self) -> None:
        header = ["persona_id", "replicate", "qid", "question", "criterion",
                  "answer", "answer_chars", "answer_mode", "joint_members"]
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._qa_archive(Path(tmp))
            responses_path = run_dir / "04_interviews" / "responses.json"
            responses = json.loads(responses_path.read_text(encoding="utf-8"))
            responses[2]["qa"] = []
            responses[3]["qa"] = []
            responses_path.write_text(json.dumps(responses, ensure_ascii=False), encoding="utf-8")

            csv_path = run_dir / "04_interviews" / "qa_matrix.csv"
            with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(header)
                for item in responses:
                    pid = item["persona"]["id"]
                    if item["qa"]:
                        for q in item["qa"]:
                            writer.writerow([pid, "1", q["qid"], q["question"], "",
                                             q["answer"], str(len(q["answer"])), "deliberate", ""])
                    else:
                        writer.writerow([pid, "1", "legacy", "（未按题拆分，整段回答）", "",
                                         item["response"], str(len(item["response"])),
                                         "deliberate", ""])
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir),
                       "--strict", "--allow-fallback")
            self.assertNotEqual(proc.returncode, 0,
                                "half-structured archives must not pass the qa gate")
            self.assertIn("legacy", proc.stderr)

    def test_empty_question_is_reported_and_aliases_are_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            questions = tmp_path / "q.json"
            questions.write_text(json.dumps({"questions": [
                {"qid": "q1", "text": "第一题：你的第一反应是什么？"},
                {"qid": "q2", "text": "   "},
                {"qid": "q3", "question": "第二题：用 question 字段写的题面能读吗？"},
                {"qid": "q4", "text": "第三题：什么情况下你会放弃？"},
            ]}, ensure_ascii=False), encoding="utf-8")
            tasks = tmp_path / "interviews"
            proc = run(SURVEY_SCRIPT, "--brief", str(CONCEPT), "--personas", str(PERSONAS),
                       "--questions", str(questions), "--replicates", "1",
                       "--tasks-dir", str(tasks), "--out", str(tmp_path / "responses.json"))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("没有题干", proc.stderr,
                          "a dropped question shifts every later qid, so it must be announced")
            manifest = json.loads((tasks / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["questions_dropped"]), 1)
            self.assertEqual([q["qid"] for q in manifest["questions"]], ["q1", "q3", "q4"])
            self.assertIn("用 question 字段写的题面", manifest["questions"][1]["text"])

    def test_segment_buckets_parse_labelled_values(self) -> None:
        sys.path.insert(0, str(SCRIPTS))
        try:
            import run_store  # noqa: PLC0415 - needs the scripts dir on sys.path
        finally:
            sys.path.pop(0)
        self.assertEqual(run_store.age_group("35岁"), "30-44")
        self.assertEqual(run_store.age_group("62"), "60+")
        self.assertEqual(run_store.age_group(""), "")
        self.assertEqual(run_store.income_group("8000-12000元/月"), "中",
                         "a monthly range is 9.6万-14.4万 a year, not 8000万")
        self.assertEqual(run_store.income_group("8-15万"), "中")
        self.assertEqual(run_store.income_group("家庭年收入 25 万元"), "高")
        self.assertEqual(run_store.income_group(""), "")


class QuestionGateAliasTests(unittest.TestCase):
    """v1.2.1: the questions gate reads the same keys and the same qid rules."""

    _plan = StudyPlanTests._plan

    def test_duplicate_qid_and_unknown_criterion_are_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            self._plan(t)
            questions = t / "questions.json"
            questions.write_text(json.dumps({"questions": [
                {"qid": "q1", "text": "你的第一反应是什么？"},
                {"qid": "Q1", "text": "你现在每月房租多少，和合租比怎样？", "criterion": "c9"},
                {"text": "同样价格还能租到什么？拿什么当参照？"},
                {"text": "最多每月付到多少？超过上限会放弃吗？"},
                {"text": "什么情况下你会拒绝这套房？"},
            ]}, ensure_ascii=False), encoding="utf-8")
            proc = run(VALIDATE_SCRIPT, "questions", "--questions", str(questions),
                       "--plan", str(t / "plan.json"))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            brief = json.loads(proc.stdout)
            self.assertEqual(brief["by_code"].get("duplicate_qid"), 1,
                             "q1 and Q1 are the same slot for collect_interviews")
            self.assertEqual(brief["by_code"].get("unknown_criterion"), 1)
            self.assertEqual(brief["n_errors"], 0, "both are warnings, not blockers")


if __name__ == "__main__":
    unittest.main()
