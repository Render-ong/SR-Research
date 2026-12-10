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
import hashlib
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
COMPARE_SCRIPT = SCRIPTS / "compare_stimuli.py"
CALIBRATE_SCRIPT = SCRIPTS / "calibrate.py"
SAMPLE = ROOT / "tests" / "sample_responses.json"
PERSONAS = TEMPLATES / "personas.csv"
CONCEPT = TEMPLATES / "concept_card.md"
RESEARCH_PACK = TEMPLATES / "research_pack.example.json"


def run(script: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, encoding="utf-8",
    )


def load_script_module(name: str, path: Path):
    """Import a pipeline script as a module (for unit-level checks on pure functions).

    The rest of this file drives scripts through subprocess on purpose: that is
    what the agent actually runs. A few pure derivation functions (coverage
    folding) are worth testing directly, because reaching them through a full
    archive costs a dozen files and still cannot vary one persona's length.
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


def write_disclosure(run_dir: Path, *, scale: str, grade: str = "B",
                     n_personas: int = 0, anchor_set_id: str = "") -> None:
    """The two files the v1.4 disclosure gate expects from a NEW archive.

    `init` now stamps disclosure_required=true, so every fixture built through
    `init` has to disclose. Old archives (no flag) are skipped by the gate.
    """
    if grade and not (run_dir / "02_personas" / "personas_meta.json").exists():
        (run_dir / "02_personas" / "personas_meta.json").write_text(
            json.dumps({"grade": grade, "basis": "示例人设库"}, ensure_ascii=False),
            encoding="utf-8")
    (run_dir / "01_brief" / "disclosure.json").write_text(json.dumps({
        "synthetic": True,
        "model": {"name": "test-model", "version": "v-test", "run_at": "2026-12-07"},
        "persona_source": {"grade": grade or "C", "n_personas": n_personas, "basis": "示例"},
        "questions_ref": "01_brief/questions.json",
        "scale": {"name": scale, "anchor_set_id": anchor_set_id},
        "calibration": {"status": "none", "ref": ""},
        "reviewer": {"name": "测试复核人", "role": "研究负责人", "reviewed_at": "2026-12-07"},
    }, ensure_ascii=False), encoding="utf-8")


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


class AnswerModeTests(unittest.TestCase):
    """第七态 `refusing`、保底分配，以及三处枚举的一致性。

    这几条都不是"跑一次看看"能发现的：表里少一项只会让那个模式**静默分到 0 人**
    （`shares.get(m, 0)` 拿到 0，不报错），份额写成 0.99 也只表现为比例略偏。
    所以断言放在这里，而不是等人去数分配结果。
    """

    @staticmethod
    def _mod(name: str, script: Path):
        return load_script_module(name, script)

    def test_three_scripts_share_one_mode_enumeration(self) -> None:
        survey = self._mod("run_survey_modes", SURVEY_SCRIPT)
        validate = self._mod("validate_modes", VALIDATE_SCRIPT)
        collect = self._mod("collect_modes", COLLECT_SCRIPT)

        modes = set(survey.ANSWER_MODES)
        self.assertIn("refusing", modes)
        self.assertEqual(modes, set(survey.DEFAULT_MODE_SHARES))
        self.assertEqual(modes, set(survey.MODE_HINTS))
        self.assertEqual(modes, set(survey.MODE_LABELS))
        self.assertAlmostEqual(sum(survey.DEFAULT_MODE_SHARES.values()), 1.0, places=9)

        # 三份拷贝：plan.json 在一处合法、在另一处被静默丢弃，是这条最贵的失败方式。
        self.assertEqual(set(validate.ANSWER_MODES), modes)
        self.assertEqual(collect.MODE_LABELS, survey.MODE_LABELS)
        self.assertEqual(collect.REFUSAL_CAP, survey.REFUSAL_CAP)

    def test_missing_share_key_fails_loudly_instead_of_allocating_zero(self) -> None:
        survey = self._mod("run_survey_missing_key", SURVEY_SCRIPT)
        saved = dict(survey.DEFAULT_MODE_SHARES)
        try:
            survey.DEFAULT_MODE_SHARES.pop("refusing")
            with self.assertRaises(ValueError):
                survey.check_mode_tables()
        finally:
            survey.DEFAULT_MODE_SHARES.clear()
            survey.DEFAULT_MODE_SHARES.update(saved)
            survey.check_mode_tables()  # 复原后必须又通过

    def test_small_samples_still_get_the_two_negative_modes(self) -> None:
        """4–6 人时七种模式装不下，但 refusing 与 perfunctory 必须各留一个。"""
        survey = self._mod("run_survey_small_n", SURVEY_SCRIPT)
        for n in (4, 5, 6):
            pids = [f"p{i:03d}" for i in range(1, n + 1)]
            got = survey.assign_answer_modes(pids, survey.DEFAULT_MODE_SHARES)
            self.assertEqual(len(got), n)
            counts: dict[str, int] = {}
            for mode in got.values():
                counts[mode] = counts.get(mode, 0) + 1
            self.assertGreaterEqual(counts.get("refusing", 0), 1, f"n={n} 没有拒答的人")
            self.assertGreaterEqual(counts.get("perfunctory", 0), 1, f"n={n} 没有敷衍的人")

    def test_every_mode_appears_from_seven_personas_up(self) -> None:
        survey = self._mod("run_survey_floor", SURVEY_SCRIPT)
        for n in (7, 8, 9, 12, 30):
            pids = [f"p{i:03d}" for i in range(1, n + 1)]
            got = survey.assign_answer_modes(pids, survey.DEFAULT_MODE_SHARES)
            self.assertEqual(set(got.values()), set(survey.ANSWER_MODES), f"n={n} 有模式缺席")

    def test_assignment_ignores_the_order_of_the_csv(self) -> None:
        survey = self._mod("run_survey_stable", SURVEY_SCRIPT)
        pids = [f"p{i:03d}" for i in range(1, 13)]
        forward = survey.assign_answer_modes(pids, survey.DEFAULT_MODE_SHARES)
        backward = survey.assign_answer_modes(list(reversed(pids)), survey.DEFAULT_MODE_SHARES)
        self.assertEqual(forward, backward)
        again = survey.assign_answer_modes(pids, survey.DEFAULT_MODE_SHARES)
        self.assertEqual(forward, again)

    def test_four_personas_keep_the_baseline_mode(self) -> None:
        """n=4 保两次底，不能把 deliberate 一起抽空。

        保底平票时按枚举顺序借人，会把排在第 0 位的 deliberate 借成 0——
        于是 4 人试跑整批没有"认真算账"的基线，价格/意愿结论系统性偏非理性，
        而文档写着"借的时候不会把谁抢成 0"。旧测试只断言两个保底模式存在，
        所以这条路径一直没被测到。
        """
        survey = self._mod("run_survey_n4", SURVEY_SCRIPT)
        for n in (4, 5, 6):
            pids = [f"p{i:03d}" for i in range(1, n + 1)]
            counts: dict[str, int] = {}
            for mode in survey.assign_answer_modes(pids, survey.DEFAULT_MODE_SHARES).values():
                counts[mode] = counts.get(mode, 0) + 1
            self.assertGreaterEqual(counts.get("deliberate", 0), 1, f"n={n} 没有认真算账的人")

    def test_questionnaire_mode_never_assigns_refusing(self) -> None:
        """问卷模式没有 `refused` 通道：分到拒答人＝那句拒答被当成真实态度。

        没有逐轮 transcript，就没有那一行可以标 `refused: true`；拒答句会以
        普通短答的身份进 response，再进评分。所以这个模式下 refusing 必须为 0，
        而它的份额要落到 deliberate（保留基线），不是凭空消失。
        """
        survey = self._mod("run_survey_qmode", SURVEY_SCRIPT)
        for n in (4, 5, 6, 12):
            pids = [f"p{i:03d}" for i in range(1, n + 1)]
            got = survey.assign_answer_modes(pids, survey.DEFAULT_MODE_SHARES,
                                             allow_refusing=False)
            self.assertEqual(len(got), n)
            self.assertNotIn("refusing", set(got.values()), f"n={n} 问卷模式分到了拒答人")
            self.assertIn("deliberate", set(got.values()), f"n={n} 基线被抽空")

    def test_bad_share_table_fails_loudly(self) -> None:
        """写错键/负值在 `shares.get(m, 0)` 下是静默的，必须在入口炸。"""
        survey = self._mod("run_survey_badshares", SURVEY_SCRIPT)
        pids = [f"p{i:03d}" for i in range(1, 7)]
        with self.assertRaises(SystemExit):
            survey.assign_answer_modes(pids, {"deliberate": 0.5, "refuse": 0.5})
        with self.assertRaises(SystemExit):
            survey.assign_answer_modes(pids, {"deliberate": 0.5, "refusing": -0.5})
        with self.assertRaises(SystemExit):
            survey.assign_answer_modes(pids, {"deliberate": 1.5})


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
            write_disclosure(run_dir, scale="purchase_intent", grade="B", n_personas=8)
            (run_dir / "07_report" / "report.md").write_text(
                "# 演示报告\n\n## 披露\n\n合成受访者研究，六要素见 01_brief/disclosure.json。\n"
                "人设来源等级：B（示例人设库）。\n\n"
                "## 人设库回流\n\n已回流 6 个验证过的人设到 personas_lib.jsonl。\n",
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
            unc = summary["uncertainty"]
            # legacy 视图只镜像 ci95，不带 ci_method；判定要看 uncertainty
            self.assertEqual(summary["bootstrap"]["ci95"], unc["ci95"])
            if unc["ci95"] is None:
                # fallback 常给全部回答同一分 → 簇间方差为 0。宽度 0 的区间和
                # mdd=0 都是假精度，所以两者都不给，而不是"退化成单点很正常"。
                self.assertEqual(unc["ci_method"], "no_ci")
                self.assertIsNone(unc["mdd"], "零方差时 mdd=0 会让任何极差都可检出")
            else:
                lo, hi = unc["ci95"]
                self.assertLessEqual(lo, unc["mean"], "CI must contain the point estimate")
                self.assertLessEqual(unc["mean"], hi)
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
            write_disclosure(run_dir, scale="purchase_intent", grade="B", n_personas=8)
            (run_dir / "07_report" / "report.md").write_text(
                "# 报告\n\n## 披露\n\n合成受访者研究。\n人设来源等级：B。\n\n"
                "## 人设库回流\n\n未回流：本次为快速模式，人设无复用价值。\n",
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
        n_personas = max(0, len(
            (run_dir / "02_personas" / "personas.csv").read_text(encoding="utf-8").splitlines()) - 1)
        (run_dir / "02_personas" / "personas_meta.json").write_text(
            json.dumps({"grade": "B", "basis": "示例人设库，按常见户型与收入带构造"},
                       ensure_ascii=False), encoding="utf-8")
        (run_dir / "01_brief" / "disclosure.json").write_text(json.dumps({
            "synthetic": True,
            "model": {"name": "test-model", "version": "v-test", "run_at": "2026-12-07"},
            "persona_source": {"grade": "B", "n_personas": n_personas, "basis": "示例人设库"},
            "questions_ref": "01_brief/questions.json",
            "scale": {"name": "purchase_intent", "anchor_set_id": ""},
            "calibration": {"status": "none", "ref": ""},
            "reviewer": {"name": "测试复核人", "role": "研究负责人", "reviewed_at": "2026-12-07"},
        }, ensure_ascii=False), encoding="utf-8")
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
            "# 报告\n\n## 披露\n\n合成受访者研究，六要素见 01_brief/disclosure.json。\n"
            "人设来源等级：B（示例人设库）。\n\n## 人设库回流\n\n未回流：本次为测试档案。\n",
            encoding="utf-8")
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
            # 第 10 列是 probe_level：问卷模式留空，对话模式记到第几层追问。
            self.assertEqual(len(rows[0]), 10)
            self.assertEqual(rows[0][-1], "probe_level")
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


class StudyAndUncertaintyTests(unittest.TestCase):
    """v1.3: 统计单位退到人设、study 层、校准层、分诊与锚定体检。"""

    def _personas(self, path: Path, n: int, archetypes=("A", "B")) -> Path:
        rows = ["id,archetype,age,income,role,budget,location"]
        for i in range(1, n + 1):
            rows.append(f"p{i:03d},{archetypes[(i - 1) % len(archetypes)]},"
                        f"{28 + i % 30},10-20万,业主,3000-6000,昆明")
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        return path

    def _scores(self, personas: dict, scale: str = "pricing") -> dict:
        rows = [{"score": v, "meta": {"persona": {"id": pid}}}
                for pid, vals in personas.items() for v in vals]
        total = sum(r["score"] for r in rows)
        return {"backend": "fallback", "is_true_ssr": False, "ssr_engine": "none",
                "scale": scale, "likert": [1, 2, 3, 4, 5],
                "n_responses": len(rows), "mean_score": round(total / len(rows), 4),
                "survey_pmf": [0.2] * 5, "responses": rows}

    def _run(self, run_dir: Path, personas_csv: Path, questions: Path, scores: dict,
             anchor_set_id: str = "") -> None:
        for sub in ("00_meta", "01_brief", "02_personas", "05_scores"):
            (run_dir / sub).mkdir(parents=True, exist_ok=True)
        shutil.copy2(personas_csv, run_dir / "02_personas" / "personas.csv")
        shutil.copy2(questions, run_dir / "01_brief" / "questions.json")
        meta = {"run_id": run_dir.name, "scale": scores["scale"]}
        if anchor_set_id:
            meta["anchor_set_id"] = anchor_set_id
        (run_dir / "00_meta" / "run.json").write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        (run_dir / "05_scores" / "scores.json").write_text(
            json.dumps(scores, ensure_ascii=False), encoding="utf-8")

    def _questions(self, path: Path) -> Path:
        path.write_text(json.dumps({"questions": [{"qid": "q1", "text": "你怎么看这个报价？"}]},
                                   ensure_ascii=False), encoding="utf-8")
        return path

    def test_cluster_bootstrap_widens_ci_and_reports_n_eff(self) -> None:
        """按回答重抽的区间必然偏窄；按人设整簇重抽必须更宽，并给出 n_eff。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            personas = self._personas(t / "personas.csv", 10)
            questions = self._questions(t / "questions.json")
            # 人设之间差得远、同一人设内几乎不动 → ρ 很高，整簇重抽的区间必然更宽
            scores_by_persona = {
                f"p{i:03d}": [1.0 + (i - 1) * 0.4 + d for d in (-0.05, 0.0, 0.05)]
                for i in range(1, 11)
            }
            run_dir = t / "run"
            self._run(run_dir, personas, questions, self._scores(scores_by_persona))

            proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = json.loads((run_dir / "05_scores" / "summary.json").read_text(encoding="utf-8"))
            unc = summary["uncertainty"]
            self.assertEqual(unc["unit"], "persona")
            self.assertEqual(unc["n"], 30)
            self.assertEqual(unc["n_clusters"], 10)
            self.assertEqual(unc["rho_source"], "estimated",
                             "m=3 且 k>=5 时必须按数据估 ρ，而不是用假设值")
            self.assertGreater(unc["deff"], 1.5)
            self.assertLess(unc["n_eff"], 30, "有效样本量必须小于调用次数")
            self.assertGreater(unc["rho"], 0.5)
            self.assertEqual(unc["coverage"]["model"], "not_covered")

            values = [v for vals in scores_by_persona.values() for v in vals]
            answer_width = self._answer_level_width(values)
            cluster_width = unc["ci95"][1] - unc["ci95"][0]
            self.assertGreater(cluster_width, answer_width,
                               "整簇重抽的区间必须比按回答重抽更宽，否则这一层没修好")

    @staticmethod
    def _answer_level_width(values: list[float], n_boot: int = 2000) -> float:
        import random
        rng = random.Random(20261127)
        n = len(values)
        means = sorted(sum(values[rng.randrange(n)] for _ in range(n)) / n
                       for _ in range(n_boot))
        return means[int(0.975 * (n_boot - 1))] - means[int(0.025 * (n_boot - 1))]

    def test_segment_small_sample_counts_personas_not_answers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            personas = self._personas(t / "personas.csv", 20)
            questions = self._questions(t / "questions.json")
            scores_by_persona = {f"p{i:03d}": [3.0, 3.2] for i in range(1, 21)}
            run_dir = t / "run"
            self._run(run_dir, personas, questions, self._scores(scores_by_persona))

            proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir), "--dims", "archetype")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = json.loads((run_dir / "05_scores" / "summary.json").read_text(encoding="utf-8"))
            group = summary["segments"]["archetype"][0]
            self.assertEqual(group["n"], 20)
            self.assertEqual(group["n_personas"], 10)
            self.assertTrue(group["small_sample"],
                            "10 个独立人设不够 30，旧实现按 20 条回答会误判为够用")
            self.assertTrue(any("独立人设" in w for w in summary["warnings"]))

    def test_study_check_blocks_an_edited_persona_and_a_missing_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            personas = self._personas(t / "personas.csv", 12)
            questions = self._questions(t / "questions.json")
            study = t / "study"
            stimuli = []
            for sid in ("p900", "p1200"):
                run_dir = study / "runs" / sid
                self._run(run_dir, personas, questions,
                          self._scores({f"p{i:03d}": [3.0, 3.1] for i in range(1, 13)}))
                stimuli.append({"id": sid, "run_dir": f"runs/{sid}"})
            (study / "study.json").write_text(json.dumps(
                {"study_id": "s1", "shared": {}, "stimuli": stimuli}, ensure_ascii=False),
                encoding="utf-8")

            proc = run(STORE_SCRIPT, "study", "check", "--study-dir", str(study), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stderr)

            # 改一个人的年龄：行数不变，但已经不是同一批人了
            run_dir = study / "runs" / "p1200"
            csv_path = run_dir / "02_personas" / "personas.csv"
            csv_path.write_text(csv_path.read_text(encoding="utf-8").replace(",31,", ",45,"),
                                encoding="utf-8")
            proc = run(STORE_SCRIPT, "study", "check", "--study-dir", str(study), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("人设库不一致", proc.stdout)

            # 补回人设，但少一个 run 目录
            shutil.copy2(personas, csv_path)
            shutil.rmtree(run_dir)
            proc = run(STORE_SCRIPT, "study", "check", "--study-dir", str(study), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("run 目录不存在", proc.stdout)

    def test_study_check_blocks_a_mixed_anchor_set(self) -> None:
        """同一 study 里一档用 pricing-v2、一档用 pricing，量表尺子换了，不许合并统计。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            personas = self._personas(t / "personas.csv", 12)
            questions = self._questions(t / "questions.json")
            study = t / "study"
            stimuli = []
            for sid, anchor in (("p900", "pricing-v2"), ("p1200", "pricing-v2")):
                run_dir = study / "runs" / sid
                self._run(run_dir, personas, questions,
                          self._scores({f"p{i:03d}": [3.0, 3.1] for i in range(1, 13)}),
                          anchor_set_id=anchor)
                stimuli.append({"id": sid, "run_dir": f"runs/{sid}"})
            (study / "study.json").write_text(json.dumps(
                {"study_id": "s1", "shared": {}, "stimuli": stimuli}, ensure_ascii=False),
                encoding="utf-8")

            proc = run(STORE_SCRIPT, "study", "check", "--study-dir", str(study), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            checked = json.loads((study / "08_compare" / "study_check.json").read_text(encoding="utf-8"))
            self.assertEqual(checked["shared"]["anchor_set_id"], "pricing-v2",
                             "锚定集必须从实跑回填进 study.json，否则没人知道这次比的是什么尺子")

            # 换掉其中一档的锚定集
            meta_path = study / "runs" / "p1200" / "00_meta" / "run.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["anchor_set_id"] = "pricing"
            meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")

            proc = run(STORE_SCRIPT, "study", "check", "--study-dir", str(study), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("锚定集不一致", proc.stdout)

    def _study(self, t: Path, means: dict[str, float], n_personas: int = 30,
               m: int = 2, noise: float = 0.1) -> Path:
        personas = self._personas(t / "personas.csv", n_personas)
        questions = self._questions(t / "questions.json")
        study = t / "study"
        stimuli = []
        for sid, mean in means.items():
            # 组内抖动 noise（= 每个回答的 SD），组间按给定均值区分
            scores_by_persona = {
                f"p{i:03d}": [mean - noise, mean + noise] if m == 2 else [mean] * m
                for i in range(1, n_personas + 1)
            }
            run_dir = study / "runs" / sid
            self._run(run_dir, personas, questions, self._scores(scores_by_persona))
            stimuli.append({"id": sid, "run_dir": f"runs/{sid}"})
        (study / "study.json").write_text(json.dumps(
            {"study_id": "s1", "shared": {}, "stimuli": stimuli}, ensure_ascii=False),
            encoding="utf-8")
        return study

    def test_compare_stimuli_refuses_to_rank_a_tiny_spread(self) -> None:
        """10 档那次事故的复刻：极差 0.1 分、组内 SD 0.8，必须判「本次无法区分」。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            study = self._study(t, {"p900": 3.40, "p1200": 3.50, "p1500": 3.45}, noise=0.4)
            proc = run(COMPARE_SCRIPT, "--study-dir", str(study))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            cmp = json.loads((study / "08_compare" / "compare.json").read_text(encoding="utf-8"))
            self.assertEqual(cmp["gate"]["status"], "no_ranking")
            self.assertEqual(cmp["gate"]["verdict"], "禁止排名")
            self.assertFalse(cmp["spread"]["distinguishable"])
            self.assertLessEqual(cmp["spread"]["max_minus_min"], cmp["spread"]["threshold_mdd"])
            self.assertEqual(cmp["unit"], "persona")
            for stat in cmp["stimuli"]:
                self.assertLess(stat["n_eff"], stat["n_responses"],
                                "n_eff 必须小于调用次数，不许把调用次数当样本量")

    def test_compare_stimuli_rankable_when_separation_is_real(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            study = self._study(t, {"lo": 2.0, "mid": 3.5, "hi": 5.0})
            proc = run(COMPARE_SCRIPT, "--study-dir", str(study))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            cmp = json.loads((study / "08_compare" / "compare.json").read_text(encoding="utf-8"))
            self.assertEqual(cmp["gate"]["status"], "rankable")
            self.assertEqual(cmp["gate"]["verdict"], "可排名")
            self.assertEqual(cmp["rank_stability"]["p_rank1"]["hi"], 1.0)
            self.assertEqual(cmp["stimuli"][0]["id"], "hi")

    def test_calibrate_assumed_ceiling_is_labelled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            study = self._study(t, {f"c{i}": 1.0 + i * 0.5 for i in range(1, 7)})
            proc = run(COMPARE_SCRIPT, "--study-dir", str(study))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            real = t / "real.json"
            # 真人排序与合成排序一致，但没有重测波次
            real.write_text(json.dumps({"source": "历史问卷", "concepts": [
                {"id": f"c{i}", "mean": 1.0 + i * 0.3} for i in range(1, 7)]},
                ensure_ascii=False), encoding="utf-8")
            out = t / "calibration.json"
            proc = run(CALIBRATE_SCRIPT, "--synthetic", str(study / "08_compare" / "compare.json"),
                       "--real", str(real), "--out", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            cal = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(cal["ceiling"]["source"], "assumed_0.85")
            self.assertEqual(cal["calibration_status"], "assumed")
            self.assertAlmostEqual(cal["metrics"]["spearman_rho"], 1.0, places=3)
            self.assertAlmostEqual(cal["metrics"]["attainment"], round(1 / 0.85, 4), places=3)
            self.assertFalse(cal["holdout"]["done"])
            self.assertIn("未做真人校准", cal["must_state_in_report"][0])

    def test_calibrate_says_uncalibrated_when_concepts_are_too_few(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            study = self._study(t, {"a": 2.0, "b": 3.0, "c": 4.0})
            run(COMPARE_SCRIPT, "--study-dir", str(study))
            real = t / "real.json"
            real.write_text(json.dumps({"concepts": [
                {"id": "a", "mean": 3.5}, {"id": "b", "mean": 3.0}, {"id": "c", "mean": 2.5}]},
                ensure_ascii=False), encoding="utf-8")
            out = t / "cal.json"
            proc = run(CALIBRATE_SCRIPT, "--synthetic", str(study / "08_compare" / "compare.json"),
                       "--real", str(real), "--out", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            cal = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(cal["gate"]["status"], "未校准")
            self.assertFalse(cal["completeness"]["complete"])

    def test_compare_gate_blocks_a_different_persona_set(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            first = self._personas(t / "p1.csv", 12)
            second = self._personas(t / "p2.csv", 12)
            second.write_text(second.read_text(encoding="utf-8").replace(",29,", ",41,"),
                              encoding="utf-8")
            a, b = t / "a.json", t / "b.json"
            for path in (a, b):
                path.write_text(json.dumps({
                    "scale": "pricing", "is_true_ssr": False, "embedding_model": "x",
                    "responses": [{"score": 3, "meta": {"persona": {"id": "p001"}}}]},
                    ensure_ascii=False), encoding="utf-8")
            proc = run(VALIDATE_SCRIPT, "compare", "--scores", str(a), str(b),
                       "--personas", str(first), str(second), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(json.loads(proc.stdout)["by_code"].get("personas_mismatch"), 1,
                             "改了人设的两个版本不能比较，stdout 只给判定码，细节在 report 里")

    def test_triage_blocks_a_structural_veto(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            good = t / "good.json"
            good.write_text(json.dumps({"questions": [
                {"qid": "q1", "text": "看到报价第一反应？", "simulatability": "可模拟",
                 "evidence": "价格接受度有大量同义表达。"},
                {"qid": "q2", "text": "去年为什么选那家？", "simulatability": "结构性禁区",
                 "veto": ["V1_真实经历"], "evidence": "需要真实经历。"},
            ]}, ensure_ascii=False), encoding="utf-8")
            proc = run(VALIDATE_SCRIPT, "triage", "--questions", str(good), "--strict")
            self.assertEqual(proc.returncode, 2)
            brief = json.loads(proc.stdout)
            self.assertEqual(brief["by_code"].get("structural_veto"), 1)
            self.assertEqual(brief["coverage"]["to_human"], ["q2"])

            bad = t / "bad.json"
            bad.write_text(json.dumps({"questions": [{"qid": "q1", "text": "你怎么看？"}]},
                                      ensure_ascii=False), encoding="utf-8")
            proc = run(VALIDATE_SCRIPT, "triage", "--questions", str(bad))
            self.assertEqual(json.loads(proc.stdout)["by_code"].get("simulatability_missing"), 1)

    def test_anchor_lint_catches_price_words_in_the_ruler(self) -> None:
        sys.path.insert(0, str(SCRIPTS))
        try:
            import score_ssr
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            v1 = t / "v1.json"
            # 旧尺子（PRICING_V1_SETS）自己必须被闸门拦住——这正是它被换掉的原因
            v1.write_text(json.dumps({"scale_label": "v1", "sets": score_ssr.PRICING_V1_SETS},
                                     ensure_ascii=False), encoding="utf-8")
            proc = run(VALIDATE_SCRIPT, "anchors", "--file", str(v1), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("anchor_mentions_measured",
                          json.loads(proc.stdout)["by_code"])

            v2 = TEMPLATES / "anchors" / "pricing-v2.json"
            proc = run(VALIDATE_SCRIPT, "anchors", "--file", str(v2), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stdout)
            self.assertEqual(json.loads(proc.stdout)["n_errors"], 0)
            # 默认尺子与模板必须同款：模板过、默认不过，说明两条路又分叉了
            self.assertEqual(score_ssr.SCALES["pricing"]["sets"],
                             json.loads(v2.read_text(encoding="utf-8"))["sets"])


class DisclosureGradeAndBaselineTests(unittest.TestCase):
    """披露六要素 + 具名复核人、人设来源 A/B/C、真人基准可不可伪造。"""

    PERSONAS = ["id,archetype,age,income,role",
                "p001,A,32,10-20万,业主", "p002,A,38,15-30万,业主",
                "p003,B,45,20-30万,设计师", "p004,B,51,30万以上,业主"]

    def _archive(self, t: Path, *, disclosure: Optional[dict] = None,
                 grade: Optional[str] = "C", report: str = "") -> Path:
        run_dir = t / "run"
        for sub in ("00_meta", "01_brief", "02_personas", "04_interviews",
                    "05_scores", "06_analysis", "07_report"):
            (run_dir / sub).mkdir(parents=True, exist_ok=True)
        (run_dir / "00_meta" / "run.json").write_text(json.dumps({
            "run_id": "r1", "scale": "pricing", "anchor_set_id": "pricing-v2",
            "disclosure_required": True}, ensure_ascii=False), encoding="utf-8")
        (run_dir / "01_brief" / "brief.md").write_text("# 简报\n", encoding="utf-8")
        (run_dir / "01_brief" / "plan.json").write_text(
            json.dumps({"decision": {"question": "要不要买？"}}, ensure_ascii=False),
            encoding="utf-8")
        (run_dir / "01_brief" / "plan_check.json").write_text(
            '{"status":"ok","n_errors":0}', encoding="utf-8")
        (run_dir / "01_brief" / "questions.json").write_text(
            json.dumps({"questions": [{"qid": "q1", "text": "看到报价怎么想？"}]},
                       ensure_ascii=False), encoding="utf-8")
        (run_dir / "02_personas" / "personas.csv").write_text(
            "\n".join(self.PERSONAS) + "\n", encoding="utf-8")
        if grade is not None:
            (run_dir / "02_personas" / "personas_meta.json").write_text(
                json.dumps({"grade": grade, "basis": "纯合成"}, ensure_ascii=False),
                encoding="utf-8")
        (run_dir / "04_interviews" / "responses.json").write_text(json.dumps([
            {"persona_id": f"p00{i}", "response": "这个价我得掂量一下，先问问家里人。"}
            for i in range(1, 5)], ensure_ascii=False), encoding="utf-8")
        (run_dir / "04_interviews" / "audit.json").write_text(
            '{"status":"ok","n_filled":4}', encoding="utf-8")
        (run_dir / "05_scores" / "scores.json").write_text(json.dumps({
            "backend": "local", "is_true_ssr": True, "scale": "pricing",
            "embedding_model": "bge-small-zh", "likert": [1, 2, 3, 4, 5],
            "n_responses": 4, "mean_score": 3.0, "survey_pmf": [0.1, 0.2, 0.4, 0.2, 0.1],
            "responses": [{"score": s, "meta": {"persona": {"id": f"p00{i}"}}}
                          for i, s in enumerate([2.0, 3.0, 3.4, 3.6], start=1)]},
            ensure_ascii=False), encoding="utf-8")
        (run_dir / "05_scores" / "summary.json").write_text('{"overall":{}}', encoding="utf-8")
        (run_dir / "06_analysis" / "quality_review.md").write_text(
            "# 质量抽检\n\n| 条目 | 像不像 | 算账 | 判据 | 核实 | 分 |\n|---|---|---|---|---|---|\n"
            "| p001#1 | 4 | 4 | 4 | 4 | 4 |\n| p002#1 | 4 | 3 | 4 | 3 | 4 |\n"
            "| p003#1 | 3 | 4 | 3 | 3 | 4 |\n", encoding="utf-8")
        body = report or (
            "# 报告\n\n## 披露\n\n合成受访者研究，六要素见 01_brief/disclosure.json。\n"
            "人设来源等级：C（纯合成）。\n\n## 人设库回流\n\n未回流：本次为测试档案。\n"
            "这批人设不代表真实人群。\n")
        (run_dir / "07_report" / "report.md").write_text(body, encoding="utf-8")
        if disclosure is not None:
            (run_dir / "01_brief" / "disclosure.json").write_text(
                json.dumps(disclosure, ensure_ascii=False), encoding="utf-8")
        return run_dir

    @staticmethod
    def _full_disclosure() -> dict:
        return {
            "synthetic": True,
            "model": {"name": "claude-sonnet", "version": "2026-11", "run_at": "2026-12-07"},
            "persona_source": {"grade": "C", "n_personas": 4, "basis": "纯合成"},
            "questions_ref": "01_brief/questions.json",
            "scale": {"name": "pricing", "anchor_set_id": "pricing-v2"},
            "calibration": {"status": "none", "ref": ""},
            "reviewer": {"name": "张工", "role": "研究负责人", "reviewed_at": "2026-12-07"},
        }

    def test_disclosure_anchor_id_is_checked_against_what_scoring_actually_used(self) -> None:
        """run.json 没写 id 时，披露里的锚定集仍要能和实跑值对上账。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            disc = self._full_disclosure()
            disc["scale"]["anchor_set_id"] = "pricing-v1"
            run_dir = self._archive(t, disclosure=disc)
            meta_path = run_dir / "00_meta" / "run.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["anchor_set_id"] = ""
            meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
            scores_path = run_dir / "05_scores" / "scores.json"
            scores = json.loads(scores_path.read_text(encoding="utf-8"))
            scores["anchor_set_id"] = "builtin-pricing-v2"
            scores_path.write_text(json.dumps(scores, ensure_ascii=False), encoding="utf-8")

            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertTrue(any("锚定集" in p and "不符" in p
                                for p in json.loads(proc.stdout)["problems"]))

    def test_verify_accepts_a_complete_disclosure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._archive(t, disclosure=self._full_disclosure())
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            result = json.loads(proc.stdout)
            self.assertEqual(result["disclosure"]["status"], "checked")
            self.assertTrue(all(e["present"] for e in result["disclosure"]["elements"].values()))
            self.assertEqual(result["personas_source"]["grade"], "C")

    def test_verify_blocks_a_placeholder_reviewer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            disc = self._full_disclosure()
            disc["reviewer"]["name"] = "待定"
            run_dir = self._archive(t, disclosure=disc)
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertTrue(any("复核人" in p or "reviewer" in p
                                for p in json.loads(proc.stdout)["problems"]))

    def test_verify_blocks_measured_calibration_without_the_file(self) -> None:
        """没做校准却写 measured，是最贵的一句谎话：92% 那次就是这么来的。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            disc = self._full_disclosure()
            disc["calibration"] = {"status": "measured", "ref": "09_calibration/calibration.json"}
            run_dir = self._archive(t, disclosure=disc)
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertTrue(any("09_calibration" in p for p in json.loads(proc.stdout)["problems"]))

    def test_verify_blocks_representativeness_for_grade_c(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._archive(
                t, disclosure=self._full_disclosure(),
                report="# 报告\n\n## 披露\n\n合成研究。\n人设来源等级：C。\n\n"
                       "## 人设库回流\n\n未回流。\n\n样本具有代表性，可外推全市。\n")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(proc.returncode, 2)
            problems = json.loads(proc.stdout)["problems"]
            self.assertTrue(any("具有代表性" in p for p in problems))

    def test_verify_requires_a_persona_grade_on_new_archives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._archive(t, disclosure=self._full_disclosure(), grade=None)
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertTrue(any("人设来源等级没声明" in p
                                for p in json.loads(proc.stdout)["problems"]))

    def test_old_archives_are_not_retroactively_blocked(self) -> None:
        """旧档案 run.json 没有 disclosure_required：不许追溯性判死。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._archive(t, grade=None)
            meta_path = run_dir / "00_meta" / "run.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta.pop("disclosure_required")
            meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["disclosure"]["status"], "skipped")

    def test_old_archives_keep_their_soft_claims_and_still_verify(self) -> None:
        """旧档案已经发布过「具有代表性」：追溯判死会让历史档案无法复核。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._archive(
                t, grade=None,
                report="# 报告\n\n## 披露\n\n合成研究。\n\n## 人设库回流\n\n未回流。\n\n"
                       "样本具有代表性，可外推全市。\n")
            meta_path = run_dir / "00_meta" / "run.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta.pop("disclosure_required")
            meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_analyze_warns_when_persona_grade_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._archive(t, grade=None)
            proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir), "--dims", "archetype")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = json.loads((run_dir / "05_scores" / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["personas_source"]["grade"], "unknown")
            self.assertTrue(any("人设来源等级 unknown" in w for w in summary["warnings"]))

    def test_scores_carry_an_anchor_hash_so_a_study_cannot_mix_two_rulers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            anchors = t / "anchors.json"
            anchors.write_text(json.dumps({
                "scale_label": "t", "anchor_set_id": "custom-1",
                "sets": {f"s{i}": [f"第{i}-{p}档" for p in range(1, 6)] for i in range(1, 5)}},
                ensure_ascii=False), encoding="utf-8")
            out = t / "scores.json"
            proc = run(SCORE_SCRIPT, "--text", "这个价还行吧。", "--out", str(out),
                       "--scale", "custom", "--custom-anchors", str(anchors),
                       "--backend", "fallback")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            scores = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(scores["anchor_set_id"], "custom-1")
            self.assertEqual(len(scores["anchor_sha256"]), 64)
            # 改一个字，哈希就变——这是 study 能查到"两档用了两把尺子"的原因
            anchors.write_text(anchors.read_text(encoding="utf-8").replace("第1-3档", "第1-3档 "),
                               encoding="utf-8")
            out2 = t / "scores2.json"
            run(SCORE_SCRIPT, "--text", "这个价还行吧。", "--out", str(out2),
                "--scale", "custom", "--custom-anchors", str(anchors),
                "--backend", "fallback")
            self.assertNotEqual(scores["anchor_sha256"],
                                json.loads(out2.read_text(encoding="utf-8"))["anchor_sha256"])

    def test_anchor_lint_catches_a_reversed_ladder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            obj = {"scale_label": "reversed", "sets": {
                f"s{i}": ["我很乐意接受", "我大概能接受", "我说不好", "我不会接受", "我完全不接受"]
                for i in range(1, 5)}}
            path = t / "bad.json"
            path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
            proc = run(VALIDATE_SCRIPT, "anchors", "--file", str(path), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(json.loads(proc.stdout)["by_code"].get("anchor_reversed"), 4)

    def test_anchor_lint_flags_a_scrambled_ladder_as_unordered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            obj = {"scale_label": "scrambled", "sets": {
                "s1": ["我很乐意接受", "我完全不接受", "我说不好", "我大概能接受", "我不会接受"],
            }}
            obj["sets"].update({f"s{i}": list(obj["sets"]["s1"]) for i in range(2, 5)})
            path = t / "bad.json"
            path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
            proc = run(VALIDATE_SCRIPT, "anchors", "--file", str(path), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("anchor_unordered", json.loads(proc.stdout)["by_code"])

    # --- 真人基准：可测，但不可伪造 ---------------------------------------

    def _synthetic_compare(self, t: Path, n: int) -> Path:
        path = t / "compare.json"
        path.write_text(json.dumps({"study_id": "s1", "stimuli": [
            {"id": f"c{i:02d}", "mean": 1.0 + i * 0.3, "rank_point": i}
            for i in range(1, n + 1)]}, ensure_ascii=False), encoding="utf-8")
        return path

    def _real_baseline(self, t: Path, n: int, *, provenance: bool = True,
                       retest: bool = True) -> Path:
        concepts = [{"id": f"c{i:02d}", "mean": 1.1 + i * 0.28} for i in range(1, n + 1)]
        obj: dict = {"concepts": concepts}
        if retest:
            obj["retest"] = [{"id": f"c{i:02d}", "mean": 1.15 + i * 0.26}
                             for i in range(1, n + 1)]
        if provenance:
            obj["provenance"] = {"source": "门店拦访", "method": "到店问卷 + 两周后重测",
                                 "n_human": 120, "collected_at": "2026-11-20",
                                 "reviewed_by": "张工"}
        path = t / "real.json"
        path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        return path

    def test_calibrate_reaches_a_measured_ceiling_with_a_traced_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            synth = self._synthetic_compare(t, 12)
            real = self._real_baseline(t, 12)
            out = t / "cal.json"
            proc = run(CALIBRATE_SCRIPT, "--synthetic", str(synth), "--real", str(real),
                       "--out", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            cal = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(cal["ceiling"]["source"], "measured")
            self.assertEqual(cal["ceiling"]["detail"]["method"], "split_half_spearman_brown")
            self.assertEqual(cal["calibration_status"], "measured")
            self.assertTrue(cal["baseline_provenance"]["ok"])
            self.assertGreater(cal["ceiling"]["value"], 0.0)
            self.assertLessEqual(cal["ceiling"]["value"], 0.99)

    def test_calibrate_downgrades_when_the_baseline_has_no_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            synth = self._synthetic_compare(t, 12)
            real = self._real_baseline(t, 12, provenance=False)
            out = t / "cal.json"
            proc = run(CALIBRATE_SCRIPT, "--synthetic", str(synth), "--real", str(real),
                       "--out", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            cal = json.loads(out.read_text(encoding="utf-8"))
            self.assertTrue(cal["ceiling"]["source"].startswith("assumed"))
            self.assertEqual(cal["calibration_status"], "assumed")
            self.assertTrue(cal["baseline_provenance"]["missing"])
            self.assertTrue(any("来源信息" in w for w in cal["warnings"]))
            self.assertTrue(any(m.startswith("provenance.") for m in cal["completeness"]["missing"]))

    def test_calibrate_refuses_the_example_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            synth = self._synthetic_compare(t, 12)
            proc = run(CALIBRATE_SCRIPT, "--synthetic", str(synth),
                       "--real", str(TEMPLATES / "calibration_baseline.example.json"),
                       "--out", str(t / "cal.json"))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("示例", proc.stderr)

    def test_calibrate_refuses_to_call_attainment_above_one_a_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            synth = self._synthetic_compare(t, 6)
            real = self._real_baseline(t, 6, retest=False)
            out = t / "cal.json"
            proc = run(CALIBRATE_SCRIPT, "--synthetic", str(synth), "--real", str(real),
                       "--out", str(out), "--assumed-ceiling", "0.5")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            cal = json.loads(out.read_text(encoding="utf-8"))
            self.assertGreater(cal["metrics"]["attainment"], 1.0)
            self.assertEqual(cal["gate"]["status"], "降级")
            self.assertIn("> 1", cal["gate"]["reason"])

    def test_calibrate_judges_on_holdout_when_it_has_enough_concepts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            synth = self._synthetic_compare(t, 24)
            real = self._real_baseline(t, 24)
            out = t / "cal.json"
            proc = run(CALIBRATE_SCRIPT, "--synthetic", str(synth), "--real", str(real),
                       "--out", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            cal = json.loads(out.read_text(encoding="utf-8"))
            self.assertTrue(cal["holdout"]["done"])
            self.assertEqual(cal["gate"]["basis"], "attainment_holdout",
                             "有留出就必须用留出判，样本内 ρ 只是上界")
            self.assertIsNotNone(cal["gate"]["in_sample"])

    def test_bootstrap_one_is_raised_instead_of_dropping_the_interval(self) -> None:
        """--bootstrap 1 曾经让 verify 前的 analyze 直接 TypeError。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._archive(t, disclosure=self._full_disclosure())
            proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir),
                       "--dims", "archetype", "--bootstrap", "1")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = json.loads((run_dir / "05_scores" / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["uncertainty"]["n_boot"], 200)
            seg = summary["segments"]["archetype"][0]
            self.assertEqual(seg["n_personas"], 2)
            self.assertIn(seg["uncertainty"]["ci_method"],
                          ("bootstrap_t_widened", "bootstrap_percentile"))
            self.assertIsNotNone(seg["ci95"], "抬到 200 之后区间仍然要有值")


class FewClusterIntervalTests(unittest.TestCase):
    """少簇：重抽造不出簇间信息，区间要么变大，要么不存在。

    k 个簇的重抽均值只落在有限个支撑点上（k=1 只有 1 个、k=2 只有 3 个），
    所以「整簇重抽修复了 CI」这句话在 k=2 时是错的。这一组测试钉住这个边界。
    """

    def _run(self, t: Path, archetypes: list[str]) -> Path:
        run_dir = t / "run"
        for sub in ("00_meta", "01_brief", "02_personas", "05_scores"):
            (run_dir / sub).mkdir(parents=True, exist_ok=True)
        rows = ["id,archetype,age,income,role,location"]
        for i, arch in enumerate(archetypes, start=1):
            rows.append(f"p{i:03d},{arch},{30 + i},10-20万,业主,昆明")
        (run_dir / "02_personas" / "personas.csv").write_text(
            "\n".join(rows) + "\n", encoding="utf-8")
        (run_dir / "01_brief" / "questions.json").write_text(
            json.dumps({"questions": [{"qid": "q1", "text": "你怎么看这个报价？"}]},
                       ensure_ascii=False), encoding="utf-8")
        (run_dir / "00_meta" / "run.json").write_text(
            json.dumps({"run_id": "r", "scale": "pricing"}, ensure_ascii=False),
            encoding="utf-8")
        n = len(archetypes)
        responses = [{"score": round(min(2.0 + i * 0.3, 4.9), 2),
                      "meta": {"persona": {"id": f"p{i:03d}"}}}
                     for i in range(1, n + 1)]
        scores = {
            "backend": "local", "is_true_ssr": True, "ssr_engine": "embedding",
            "scale": "pricing", "likert": [1, 2, 3, 4, 5], "n_responses": n,
            "mean_score": round(sum(r["score"] for r in responses) / n, 4),
            "survey_pmf": [0.2] * 5, "responses": responses,
        }
        (run_dir / "05_scores" / "scores.json").write_text(
            json.dumps(scores, ensure_ascii=False), encoding="utf-8")
        return run_dir

    def _analyze(self, run_dir: Path) -> dict:
        proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir),
                   "--dims", "archetype", "--bootstrap", "200")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads((run_dir / "05_scores" / "summary.json").read_text(encoding="utf-8"))

    def test_single_persona_group_gets_no_interval_instead_of_a_point(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            summary = self._analyze(self._run(t, ["A", "A", "A", "B"]))
            groups = {g["group"]: g for g in summary["segments"]["archetype"]}
            lone = groups["B"]
            self.assertEqual(lone["n_personas"], 1)
            self.assertIsNone(lone["ci95"],
                              "一个人设的组没有簇间变异，只能不给区间，不能给 [m,m]")
            self.assertEqual(lone["uncertainty"]["ci_method"], "no_ci")
            self.assertEqual(lone["uncertainty"]["ci_reason"], "single_cluster")
            self.assertIn("1 个簇", lone["uncertainty"]["note"])
            self.assertTrue(any("只有 1 个独立人设" in w for w in summary["warnings"]))

    def test_two_to_nine_clusters_are_widened_by_the_t_critical_value(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            summary = self._analyze(self._run(t, ["A", "B"] * 4))  # 8 个独立人设
            unc = summary["uncertainty"]
            self.assertEqual(unc["n_clusters"], 8)
            self.assertEqual(unc["ci_method"], "bootstrap_t_widened")
            self.assertGreater(unc["mdd_z"], 1.96,
                               "少簇时关键值必须是 t 而不是 z，mdd 也要跟着放大")
            self.assertAlmostEqual(unc["mdd_z"], 2.365, places=3)
            raw = unc["ci95_boot_only"]
            wide = unc["ci95"]
            self.assertGreaterEqual(wide[1] - wide[0], raw[1] - raw[0],
                                    "放大后的区间不能比原始分位区间更窄")
            self.assertGreaterEqual(wide[0], 1.0, "区间必须留在 1-5 量表内")
            self.assertLessEqual(wide[1], 5.0)
            self.assertTrue(any("放大" in w for w in summary["warnings"]))

    def test_ten_or_more_clusters_use_the_plain_percentile_interval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            summary = self._analyze(self._run(t, ["A", "B"] * 6))  # 12 个独立人设
            unc = summary["uncertainty"]
            self.assertEqual(unc["n_clusters"], 12)
            self.assertEqual(unc["ci_method"], "bootstrap_percentile")
            self.assertEqual(unc["mdd_z"], 1.96)
            self.assertEqual(unc["ci95"], unc["ci95_boot_only"])
            self.assertFalse(unc["ci_clamped"])

    def test_identical_scores_give_no_interval_and_no_mdd(self) -> None:
        """12 人设分数全相同：宽度 0 的区间和 mdd=0 都是假精度，不是"高度一致"。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run(t, ["A", "B"] * 6)  # 12 个独立人设
            path = run_dir / "05_scores" / "scores.json"
            scores = json.loads(path.read_text(encoding="utf-8"))
            for row in scores["responses"]:
                row["score"] = 3.0
            scores["mean_score"] = 3.0
            path.write_text(json.dumps(scores, ensure_ascii=False), encoding="utf-8")

            summary = self._analyze(run_dir)
            unc = summary["uncertainty"]
            self.assertEqual(unc["n_clusters"], 12)
            self.assertEqual(unc["ci_method"], "no_ci")
            self.assertEqual(unc["ci_reason"], "zero_variance")
            self.assertIsNone(unc["ci95"], "零方差给出的 [3,3] 会被读成零误差")
            self.assertIsNone(unc["mdd"], "mdd=0 等于宣称任何极差都可检出")
            self.assertTrue(any("完全相同" in w for w in summary["warnings"]))
            seg = summary["segments"]["archetype"][0]
            self.assertIsNone(seg["ci95"])
            self.assertEqual(seg["ci_method"], "no_ci", "分组层也要看得出为什么没有区间")

    def test_joint_group_contributes_one_cluster_and_so_has_no_interval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run(t, ["A", "A", "B", "B"])
            scores_path = run_dir / "05_scores" / "scores.json"
            scores = json.loads(scores_path.read_text(encoding="utf-8"))
            scores["responses"].append({
                "score": 3.0,
                "meta": {"persona": {"id": "J1", "members": ["p001", "p002"]}},
            })
            scores["n_responses"] = len(scores["responses"])
            scores_path.write_text(json.dumps(scores, ensure_ascii=False), encoding="utf-8")

            summary = self._analyze(run_dir)
            joint = summary["joint_groups"][0]
            self.assertEqual(joint["id"], "J1")
            self.assertIsNone(joint["ci95"])
            self.assertEqual(joint["uncertainty"]["ci_method"], "no_ci")


class ReviewScopeFixTests(unittest.TestCase):
    """本轮审查发现的边界：空方案、只有排序的基准、内置尺子、中点措辞。

    共同点都是「代码说支持、实际走不通」——文档里写着能用的路径，一跑就
    崩或者报错，比没有这条路径更糟：读者会以为错在自己。
    """

    def _personas(self, path: Path, n: int) -> Path:
        rows = ["id,archetype,age,income,role,location"]
        for i in range(1, n + 1):
            rows.append(f"p{i:03d},A,{30 + i % 20},10-20万,业主,昆明")
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        return path

    def _run(self, run_dir: Path, personas: Path, scores_by_persona: dict,
             anchor_sha256: str = "a" * 64) -> Path:
        for sub in ("00_meta", "01_brief", "02_personas", "05_scores"):
            (run_dir / sub).mkdir(parents=True, exist_ok=True)
        shutil.copy2(personas, run_dir / "02_personas" / "personas.csv")
        (run_dir / "01_brief" / "questions.json").write_text(
            json.dumps({"questions": [{"qid": "q1", "text": "你怎么看这个报价？"}]},
                       ensure_ascii=False), encoding="utf-8")
        (run_dir / "00_meta" / "run.json").write_text(json.dumps({
            "run_id": run_dir.name, "scale": "pricing"}, ensure_ascii=False),
            encoding="utf-8")
        rows = [{"score": v, "meta": {"persona": {"id": pid}}}
                for pid, vals in scores_by_persona.items() for v in vals]
        body = {
            "backend": "local", "is_true_ssr": True, "scale": "pricing",
            "likert": [1, 2, 3, 4, 5], "n_responses": len(rows),
            "mean_score": round(sum(r["score"] for r in rows) / len(rows), 4) if rows else 0.0,
            "survey_pmf": [0.2] * 5, "responses": rows,
        }
        if anchor_sha256:
            body["anchor_sha256"] = anchor_sha256
        (run_dir / "05_scores" / "scores.json").write_text(
            json.dumps(body, ensure_ascii=False), encoding="utf-8")
        return run_dir

    def test_compare_stimuli_blocks_an_empty_stimulus_instead_of_crashing(self) -> None:
        """没有回答的方案会让整簇重抽返回 None；不能拿它去索引 ci95。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            personas = self._personas(t / "personas.csv", 6)
            study = t / "study"
            stimuli = []
            for i, sid in enumerate(["c1", "c2", "c3"]):
                mean = 2.0 + i
                self._run(study / "runs" / sid, personas,
                          {f"p{j:03d}": [mean - 0.05, mean + 0.05] for j in range(1, 7)})
                stimuli.append({"id": sid, "run_dir": f"runs/{sid}"})
            # 第四个方案评了分，但一条回答都没有（收集中断的典型残档）
            self._run(study / "runs" / "empty", personas, {})
            stimuli.append({"id": "empty", "run_dir": "runs/empty"})
            (study / "study.json").write_text(json.dumps(
                {"study_id": "s1", "shared": {}, "stimuli": stimuli}, ensure_ascii=False),
                encoding="utf-8")

            proc = run(COMPARE_SCRIPT, "--study-dir", str(study))
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("responses 为空", proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)

    def test_check_study_blocks_one_unhashed_run_among_hashed_ones(self) -> None:
        """缺哈希的那一档无法证明用的是同一把尺子，不许混进来算排名。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            personas = self._personas(t / "personas.csv", 6)
            study = t / "study"
            stimuli = []
            for i, sid in enumerate(["c1", "c2"]):
                mean = 2.0 + i
                self._run(study / "runs" / sid, personas,
                          {f"p{j:03d}": [mean - 0.05, mean + 0.05] for j in range(1, 7)},
                          # 第二档模拟旧版评分：没有能力写哈希
                          anchor_sha256="" if sid == "c2" else "a" * 64)
                stimuli.append({"id": sid, "run_dir": f"runs/{sid}"})
            (study / "study.json").write_text(json.dumps(
                {"study_id": "s1", "shared": {}, "stimuli": stimuli}, ensure_ascii=False),
                encoding="utf-8")

            proc = run(STORE_SCRIPT, "study", "check", "--study-dir", str(study), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("缺锚定集哈希", proc.stdout)

    def test_study_check_falls_back_to_the_anchor_id_the_scoring_actually_used(self) -> None:
        """run.json 没写 anchor_set_id 时，实跑值必须被看见，而不是当成空。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            personas = self._personas(t / "personas.csv", 6)
            study = t / "study"
            stimuli = []
            for i, sid in enumerate(["c1", "c2"]):
                mean = 2.0 + i
                run_dir = self._run(study / "runs" / sid, personas,
                                    {f"p{j:03d}": [mean - 0.05, mean + 0.05]
                                     for j in range(1, 7)})
                scores_path = run_dir / "05_scores" / "scores.json"
                scores = json.loads(scores_path.read_text(encoding="utf-8"))
                scores["anchor_set_id"] = "builtin-pricing-v2"
                scores_path.write_text(json.dumps(scores, ensure_ascii=False), encoding="utf-8")
                stimuli.append({"id": sid, "run_dir": f"runs/{sid}"})
            (study / "study.json").write_text(json.dumps(
                {"study_id": "s1", "shared": {}, "stimuli": stimuli}, ensure_ascii=False),
                encoding="utf-8")

            proc = run(STORE_SCRIPT, "study", "check", "--study-dir", str(study))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            checked = json.loads((study / "08_compare" / "study_check.json")
                                 .read_text(encoding="utf-8"))
            self.assertEqual(checked["status"], "ok")
            self.assertEqual(checked["shared"]["anchor_set_id"], "builtin-pricing-v2")

    def test_calibrate_accepts_a_rank_only_human_baseline(self) -> None:
        """真人基准只给排序（{id, rank}）也是合法格式，走不通就是 bug。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            personas = self._personas(t / "personas.csv", 6)
            study = t / "study"
            stimuli = []
            for i, sid in enumerate([f"c{i}" for i in range(1, 7)]):
                mean = 1.0 + i * 0.5
                self._run(study / "runs" / sid, personas,
                          {f"p{j:03d}": [mean - 0.05, mean + 0.05] for j in range(1, 7)})
                stimuli.append({"id": sid, "run_dir": f"runs/{sid}"})
            (study / "study.json").write_text(json.dumps(
                {"study_id": "s1", "shared": {}, "stimuli": stimuli}, ensure_ascii=False),
                encoding="utf-8")
            self.assertEqual(run(COMPARE_SCRIPT, "--study-dir", str(study)).returncode, 0)

            real = t / "real.json"
            real.write_text(json.dumps({
                "source": "门店随访", "concepts": [
                    # 与合成排序同向：合成 rank_point 1 是最高分
                    {"id": f"c{i}", "rank": 7 - i} for i in range(1, 7)]},
                ensure_ascii=False), encoding="utf-8")
            out = t / "cal.json"
            proc = run(CALIBRATE_SCRIPT, "--synthetic",
                       str(study / "08_compare" / "compare.json"),
                       "--real", str(real), "--out", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            cal = json.loads(out.read_text(encoding="utf-8"))
            self.assertIsNotNone(cal["metrics"]["spearman_rho"])
            self.assertGreater(cal["metrics"]["spearman_rho"], 0.9)
            self.assertEqual(cal["ceiling"]["source"], "assumed_0.85",
                             "只给排序的基准不满足 measured 的溯源要求，天花板必须是假设值")

    def test_builtin_pricing_ruler_passes_the_lint_it_enforces_on_others(self) -> None:
        """默认尺子必须自己过自己的闸门：否则「新研究请改用 v2」是条空话。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            anchors = t / "builtin.json"
            dump = (
                "import json,sys;"
                f"sys.path.insert(0,{str(SCRIPTS)!r});"
                "import score_ssr as s;"
                "cfg=s.SCALES['pricing'];"
                "print(json.dumps({'scale_label':cfg['label'],"
                "'anchor_set_id':cfg['anchor_set_id'],'sets':cfg['sets']},"
                "ensure_ascii=False))"
            )
            built = subprocess.run([sys.executable, "-c", dump],
                                   capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(built.returncode, 0, built.stderr)
            anchors.write_text(built.stdout, encoding="utf-8")
            payload = json.loads(built.stdout)
            self.assertEqual(payload["anchor_set_id"], "builtin-pricing-v2")

            proc = run(VALIDATE_SCRIPT, "anchors", "--file", str(anchors), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report["n_errors"], 0)
            self.assertEqual(set(report["coverage"]["monotonicity_by_set"].values()), {"ok"})

    def test_v1_pricing_ruler_is_still_available_for_reproducing_old_archives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            personas = self._personas(t / "personas.csv", 2)
            out = t / "scores.json"
            proc = run(SCORE_SCRIPT, "--responses", str(self._responses(t)),
                       "--scale", "pricing-v1", "--backend", "fallback",
                       "--out", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            scores = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(scores["anchor_set_id"], "builtin-pricing-v1")
            self.assertEqual(len(scores["responses"]), 2)

    @staticmethod
    def _responses(t: Path) -> Path:
        path = t / "responses.json"
        path.write_text(json.dumps([
            {"persona_id": "p001", "response": "这个价我得掂量一下。"},
            {"persona_id": "p002", "response": "还行，能接受。"},
        ], ensure_ascii=False), encoding="utf-8")
        return path

    def test_anchor_hash_ignores_reindentation_of_a_custom_ruler(self) -> None:
        """只改缩进不该被当成换尺子；改一个字才该。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            sets = {f"s{i}": ["我完全不接受", "我大概不会接受", "我说不好",
                              "我大概能接受", "我很乐意接受"] for i in range(1, 5)}
            body = {"scale_label": "t", "anchor_set_id": "custom-1", "sets": sets}
            a, b = t / "a.json", t / "b.json"
            a.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
            b.write_text(json.dumps(body, ensure_ascii=False, separators=(",", ":")),
                         encoding="utf-8")
            hashes = []
            for path in (a, b):
                out = t / (path.stem + "_scores.json")
                proc = run(SCORE_SCRIPT, "--text", "还行。", "--out", str(out),
                           "--scale", "custom", "--custom-anchors", str(path),
                           "--backend", "fallback")
                self.assertEqual(proc.returncode, 0, proc.stderr)
                hashes.append(json.loads(out.read_text(encoding="utf-8"))["anchor_sha256"])
            self.assertEqual(hashes[0], hashes[1])

            sets["s1"][2] = "我说不太准"
            b.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
            out = t / "changed.json"
            run(SCORE_SCRIPT, "--text", "还行。", "--out", str(out),
                "--scale", "custom", "--custom-anchors", str(b), "--backend", "fallback")
            self.assertNotEqual(hashes[0],
                                json.loads(out.read_text(encoding="utf-8"))["anchor_sha256"])

    def test_midpoint_may_hedge_with_a_negated_intensifier(self) -> None:
        """「不一定」是中性，不是强度词；旧检查把它当中点违规。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            anchors = t / "anchors.json"
            anchors.write_text(json.dumps({"scale_label": "hedge", "sets": {
                f"s{i}": ["我完全不接受", "我大概不会接受", "我不一定接受",
                          "我大概能接受", "我很乐意接受"] for i in range(1, 5)}},
                ensure_ascii=False), encoding="utf-8")
            proc = run(VALIDATE_SCRIPT, "anchors", "--file", str(anchors), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_midpoint_still_rejects_a_real_intensifier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            anchors = t / "anchors.json"
            anchors.write_text(json.dumps({"scale_label": "strong", "sets": {
                f"s{i}": ["我完全不接受", "我大概不会接受", "我完全说不好",
                          "我大概能接受", "我很乐意接受"] for i in range(1, 5)}},
                ensure_ascii=False), encoding="utf-8")
            proc = run(VALIDATE_SCRIPT, "anchors", "--file", str(anchors), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("midpoint_not_neutral", proc.stdout)


class DialogueInterviewTests(unittest.TestCase):
    """对话模式（P0）：提纲契约、哈希链、探测账本、引语溯源、旧档案免检。"""

    PERSONAS = ["id,archetype,age,income,role",
                "p001,A,32,10-20万,业主", "p002,B,41,20-30万,设计师"]
    ANSWER_1 = ("临街。平时车流不断，夜里重卡一趟接一趟，孩子刚睡就被吵醒，我和爱人轮流起来哄。"
                "以前租的房子在小区中间，反而安静些；现在这窗看着厚，边上却漏风，冬天能感觉到冷气往里钻。")
    ANSWER_2 = ("上周四凌晨三点多，一趟接一趟的重卡，我醒了就再没睡着，第二天上班整个人发懵。"
                "后来我数了一下，那一夜大概有七八趟，天亮了才安静下来，孩子也翻来覆去到六点。")
    ANSWER_3 = ("我不会先看品牌，先看窗框厚度和玻璃配置，再问清安装要几天、拆旧谁来收尾。"
                "价格是按平米算还是按套算也要问明白，去年邻居换窗拖了半个月，家里全是灰。")
    QUOTE_1 = "平时车流不断，夜里重卡一趟接一趟，孩子刚睡就被吵醒"

    def _guide(self, run_dir: Path) -> Path:
        questions = run_dir / "01_brief" / "questions.json"
        questions.write_text(json.dumps({"questions": [
            {"qid": "q1", "text": "现在这扇窗你哪里最不满意？"},
            {"qid": "q2", "text": "上一次被吵醒是什么时候？"},
            {"qid": "q3", "text": "如果要换，你会先看什么？"},
        ]}, ensure_ascii=False), encoding="utf-8")
        guide = run_dir / "01_brief" / "guide.json"
        guide.write_text(json.dumps({
            "guide_id": "g1", "version": 1,
            "questions_sha256": hashlib.sha256(questions.read_bytes()).hexdigest(),
            "topics": [
                {"topic_id": "T1", "label": "现状", "main_qids": ["q1"],
                 "probe_targets": ["哪一段"], "probe_depth_max": 2, "off_limits": ["收入明细"]},
                {"topic_id": "T2", "label": "经历", "main_qids": ["q2"],
                 "probe_targets": ["什么时候"], "probe_depth_max": 2, "off_limits": []},
                {"topic_id": "T3", "label": "下次决定", "main_qids": ["q3"],
                 "probe_targets": ["看什么"], "probe_depth_max": 1, "off_limits": []},
            ],
            "global_off_limits": ["政治"],
            "stop_rules": {"max_turns": None},
        }, ensure_ascii=False), encoding="utf-8")
        return guide

    @staticmethod
    def _transcript(path: Path, rows: list[dict], wave: int = 1) -> None:
        """主持人写的形态：不写 prev，等 collect 封存。"""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(
            json.dumps({"turn": i, "wave": wave, **row}, ensure_ascii=False)
            for i, row in enumerate(rows, start=1)) + "\n", encoding="utf-8")

    def _run_dialogue(self, t: Path, *, report: str = "", collect: bool = True,
                      min_chars: int = 40) -> Path:
        run_dir = t / "run"
        (run_dir / "01_brief").mkdir(parents=True, exist_ok=True)
        (run_dir / "01_brief" / "brief.md").write_text("# 简报\n", encoding="utf-8")
        (run_dir / "02_personas").mkdir(parents=True, exist_ok=True)
        (run_dir / "02_personas" / "personas.csv").write_text(
            "\n".join(self.PERSONAS) + "\n", encoding="utf-8")
        guide = self._guide(run_dir)
        (run_dir / "01_brief" / "plan.json").write_text(json.dumps({
            "decision": {"criteria": [{"id": "c1", "label": "隔音", "terms": ["隔音", "吵"]}]},
            "answers": {"modes": {"deliberate": 1.0}},
        }, ensure_ascii=False), encoding="utf-8")
        (run_dir / "01_brief" / "plan_check.json").write_text(
            '{"status":"ok","n_errors":0}', encoding="utf-8")

        proc = run(STORE_SCRIPT, "init", "--run-dir", str(run_dir), "--scale", "pricing",
                   "--anchor-set-id", "builtin-pricing-v2",
                   "--dialogue", "--guide", str(guide))
        self.assertEqual(proc.returncode, 0, proc.stderr)

        proc = run(SURVEY_SCRIPT,
                   "--brief", str(run_dir / "01_brief" / "brief.md"),
                   "--personas", str(run_dir / "02_personas" / "personas.csv"),
                   "--plan", str(run_dir / "01_brief" / "plan.json"),
                   "--questions", str(run_dir / "01_brief" / "questions.json"),
                   "--guide", str(guide), "--dialogue",
                   "--moderator-model", "主代理转发",
                   "--min-answer-chars", str(min_chars),
                   "--tasks-dir", str(run_dir / "04_interviews"),
                   "--out", str(run_dir / "04_interviews" / "responses.json"))
        self.assertEqual(proc.returncode, 0, proc.stderr)

        tr = run_dir / "04_interviews" / "transcripts"
        self._transcript(tr / "p001__w1.jsonl", [
            {"speaker": "interviewer", "kind": "main", "ask_id": "q1", "qid": "q1",
             "topic_id": "T1", "probe_level": 0, "text": "现在这扇窗你哪里最不满意？"},
            {"speaker": "respondent", "kind": "main", "ask_id": "q1", "qid": "q1",
             "topic_id": "T1", "probe_level": 0, "text": self.ANSWER_1},
            {"speaker": "interviewer", "kind": "probe", "ask_id": "q1-p1", "qid": "q1",
             "topic_id": "T1", "probe_level": 1, "text": "具体是哪一段最明显？"},
            {"speaker": "respondent", "kind": "probe", "ask_id": "q1-p1", "qid": "q1",
             "topic_id": "T1", "probe_level": 1, "text": "窗扇和框那条缝，靠下角手放上去有风。"},
            {"speaker": "interviewer", "kind": "main", "ask_id": "q2", "qid": "q2",
             "topic_id": "T2", "probe_level": 0, "text": "上一次被吵醒是什么时候？"},
            {"speaker": "respondent", "kind": "main", "ask_id": "q2", "qid": "q2",
             "topic_id": "T2", "probe_level": 0, "text": self.ANSWER_2},
            {"speaker": "interviewer", "kind": "main", "ask_id": "q3", "qid": "q3",
             "topic_id": "T3", "probe_level": 0, "text": "如果要换，你会先看什么？"},
            {"speaker": "respondent", "kind": "main", "ask_id": "q3", "qid": "q3",
             "topic_id": "T3", "probe_level": 0, "refused": True,
             "text": "这个我不想细说，换个话题。"},
        ])
        self._transcript(tr / "p002__w1.jsonl", [
            {"speaker": "interviewer", "kind": "main", "ask_id": "q1", "qid": "q1",
             "topic_id": "T1", "probe_level": 0, "text": "现在这扇窗你哪里最不满意？"},
            {"speaker": "respondent", "kind": "main", "ask_id": "q1", "qid": "q1",
             "topic_id": "T1", "probe_level": 0, "text": self.ANSWER_3},
            {"speaker": "interviewer", "kind": "main", "ask_id": "q2", "qid": "q2",
             "topic_id": "T2", "probe_level": 0, "text": "上一次被吵醒是什么时候？"},
            {"speaker": "respondent", "kind": "main", "ask_id": "q2", "qid": "q2",
             "topic_id": "T2", "probe_level": 0, "text": self.ANSWER_2},
            {"speaker": "interviewer", "kind": "main", "ask_id": "q3", "qid": "q3",
             "topic_id": "T3", "probe_level": 0, "text": "如果要换，你会先看什么？"},
            {"speaker": "respondent", "kind": "main", "ask_id": "q3", "qid": "q3",
             "topic_id": "T3", "probe_level": 0, "text": self.ANSWER_3},
        ])

        if collect:
            proc = run(COLLECT_SCRIPT,
                       "--responses", str(run_dir / "04_interviews" / "responses.json"),
                       "--transcripts", str(tr),
                       "--guide", str(guide),
                       "--plan", str(run_dir / "01_brief" / "plan.json"),
                       "--audit-out", str(run_dir / "04_interviews" / "audit.json"),
                       "--min-chars", str(min_chars), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

        (run_dir / "05_scores").mkdir(parents=True, exist_ok=True)
        (run_dir / "05_scores" / "scores.json").write_text(json.dumps({
            "backend": "local", "is_true_ssr": True, "scale": "pricing",
            "embedding_model": "bge-small-zh", "likert": [1, 2, 3, 4, 5],
            "n_responses": 2, "mean_score": 3.0, "survey_pmf": [0.1, 0.2, 0.4, 0.2, 0.1],
            "responses": [{"score": s, "meta": {"persona": {"id": pid}}}
                          for pid, s in (("p001", 2.6), ("p002", 3.4))]},
            ensure_ascii=False), encoding="utf-8")
        (run_dir / "05_scores" / "summary.json").write_text('{"overall":{}}', encoding="utf-8")
        (run_dir / "06_analysis").mkdir(parents=True, exist_ok=True)
        (run_dir / "06_analysis" / "quality_review.md").write_text(
            "# 质量抽检\n\n| 条目 | 像不像 | 算账 | 判据 | 核实 | 分 |\n|---|---|---|---|---|---|\n"
            "| p001#1 | 4 | 4 | 4 | 4 | 4 |\n| p002#1 | 3 | 4 | 3 | 4 | 4 |\n"
            "| p001#1/q2 | 4 | 3 | 4 | 4 | 4 |\n",
            encoding="utf-8")
        write_disclosure(run_dir, scale="pricing", grade="C", n_personas=2,
                         anchor_set_id="builtin-pricing-v2")
        body = report or (
            "# 报告\n\n## 披露\n\n合成受访者研究，六要素见 01_brief/disclosure.json。\n"
            "人设来源等级：C（纯合成）。\n\n## 人设库回流\n\n未回流：测试档案。\n"
            "## 问答对照\n\n见 04_interviews/qa_matrix.csv。\n")
        (run_dir / "07_report").mkdir(parents=True, exist_ok=True)
        (run_dir / "07_report" / "report.md").write_text(body, encoding="utf-8")
        return run_dir

    # --- 正常路径 ---------------------------------------------------------
    def test_dialogue_archive_verifies_and_coverage_is_derived(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t, report=(
                "# 报告\n\n## 披露\n\n六要素见 01_brief/disclosure.json。人设来源等级：C（纯合成）。\n"
                "## 人设库回流\n\n未回流：测试档案。\n## 问答对照\n\n见 qa_matrix.csv。\n\n"
                f">「{self.QUOTE_1}」——p001\n"))
            cov = json.loads((run_dir / "04_interviews" / "coverage.json").read_text(encoding="utf-8"))
            self.assertTrue(cov["chain"]["ok"])
            self.assertEqual(cov["totals"]["turns"], 14)
            # turns 数行、exchanges 数问答轮数。两者差一倍，只报一个就会被读成超支。
            self.assertEqual(cov["totals"]["exchanges"], 7)
            self.assertEqual(cov["totals"]["turns"], 2 * cov["totals"]["exchanges"])
            self.assertEqual(cov["totals"]["probes"], 1)
            self.assertEqual(cov["totals"]["refusals"], 1)
            self.assertEqual(cov["by_topic"]["T3"]["status"], "refused")
            self.assertEqual(cov["by_topic"]["T1"]["probe_level_reached"], 1)

            responses = json.loads(
                (run_dir / "04_interviews" / "responses.json").read_text(encoding="utf-8"))
            p001 = next(i for i in responses if i["persona"]["id"] == "p001")
            self.assertEqual([q["qid"] for q in p001["qa"]], ["q1", "q2"])
            self.assertEqual(p001["refused_qids"], ["q3"])
            self.assertTrue(p001["interview_source"].startswith("dialogue:"))

            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stdout)
            result = json.loads(proc.stdout.splitlines()[0])
            self.assertTrue(result["interview"]["enabled"])
            self.assertEqual(result["interview"]["quotes"]["ok"], 1)
            self.assertEqual(result["status"], "ok")

    # --- 跨人设折算 -------------------------------------------------------
    @staticmethod
    def _persona_entry(pid: str, answers: list[tuple[str, int, int]]) -> tuple[str, dict]:
        """answers = [(qid, 正文字数, probe_level), ...]，一次问答 = 主持人 + 受访者两行。"""
        rows: list[dict] = []
        turn = 0
        for qid, chars, level in answers:
            kind = "main" if level == 0 else "probe"
            ask_id = qid if level == 0 else f"{qid}-p{level}"
            for speaker, text in (("interviewer", "问一句"), ("respondent", "答" * chars)):
                turn += 1
                rows.append({"turn": turn, "wave": 1, "speaker": speaker, "kind": kind,
                             "ask_id": ask_id, "qid": qid, "topic_id": "T1",
                             "probe_level": level, "text": text})
        stem = f"{pid}__w1"
        return stem, {"file": f"{stem}.jsonl", "persona_id": pid, "rows": rows}

    def _fold(self, specs: list[tuple[str, list[tuple[str, int, int]]]],
              guide: dict, floors: dict[str, int] | None = None) -> dict:
        mod = load_script_module("collect_interviews_under_test", COLLECT_SCRIPT)
        per: dict[str, dict] = {}
        for pid, answers in specs:
            stem, entry = self._persona_entry(pid, answers)
            per[stem] = entry
        floor_map = floors if floors is not None else {stem: 120 for stem in per}
        return mod.build_coverage(guide, per, floor_map, {}, True)

    ONE_TOPIC = {"topics": [{"topic_id": "T1", "label": "现状", "main_qids": ["q1"],
                             "probe_depth_max": 1}]}

    def test_topic_status_folds_across_personas_by_majority_not_worst(self) -> None:
        """跨人设折算取多数，不取最差——但必须报出是谁薄了。

        取最差时，12 人里只要 1 个短答，6 个 topic 就全判 thin，再撞上 verify 的
        「topics_covered == 0 就阻断」，一场 11/12 答得饱满的访谈会被判成
        "没问出可用内容"。12 人真跑就是这么暴露的（docs/ARCHITECTURE_PLAN.md §12.9e）。
        """
        cov = self._fold([("p001", [("q1", 400, 1)]),
                          ("p002", [("q1", 380, 1)]),
                          ("p003", [("q1", 60, 1)])], self.ONE_TOPIC)
        t1 = cov["by_topic"]["T1"]
        self.assertEqual(t1["status"], "covered")
        self.assertEqual(t1["persona_status"], {"covered": 2, "thin": 1})
        # 记的是人设 id，不是 transcript 主名：下游按 pid 过滤时 p003__w1 会全部落空。
        self.assertEqual(t1["thin_personas"], ["p003"])
        self.assertEqual(cov["totals"]["topics_covered"], 1)
        # 少数派缺口不能被多数派吃掉：status 说 covered，账本仍要说有人没达标。
        self.assertEqual(cov["totals"]["topics_with_gap"], 1)

    def test_topic_status_goes_thin_when_most_personas_are_thin(self) -> None:
        cov = self._fold([("p001", [("q1", 400, 1)]),
                          ("p002", [("q1", 60, 1)]),
                          ("p003", [("q1", 60, 1)])], self.ONE_TOPIC)
        t1 = cov["by_topic"]["T1"]
        self.assertEqual(t1["status"], "thin")
        self.assertEqual(t1["persona_status"], {"covered": 1, "thin": 2})
        self.assertEqual(t1["thin_personas"], ["p002", "p003"])
        self.assertEqual(cov["totals"]["topics_thin"], 1)

    def test_questions_within_one_persona_do_not_cancel_out(self) -> None:
        """同一人设下，一问答得好、另一问很短 → 这个人算薄，不能被平均掉。"""
        guide = {"topics": [{"topic_id": "T1", "label": "现状",
                             "main_qids": ["q1", "q2"], "probe_depth_max": 1}]}
        cov = self._fold([("p001", [("q1", 400, 1), ("q2", 50, 1)]),
                          ("p002", [("q1", 400, 1), ("q2", 400, 1)]),
                          ("p003", [("q1", 400, 1), ("q2", 400, 1)])], guide)
        t1 = cov["by_topic"]["T1"]
        self.assertEqual(t1["persona_status"], {"covered": 2, "thin": 1})
        self.assertEqual(t1["thin_personas"], ["p001"])
        self.assertEqual(t1["status"], "covered")

    # --- 封存与口径 -------------------------------------------------------
    def test_second_collect_on_a_sealed_archive_is_idempotent(self) -> None:
        """已封存的档案再跑一次 collect 必须 already_sealed，不能判 broken。

        链首行的 prev 本来就是空串；按真值判断会把它数成"没写 prev"，
        于是每次重跑都要先删档案——断点续跑就废了。
        """
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t)
            first = json.loads(
                (run_dir / "04_interviews" / "coverage.json").read_text(encoding="utf-8"))

            proc = run(COLLECT_SCRIPT,
                       "--responses", str(run_dir / "04_interviews" / "responses.json"),
                       "--transcripts", str(run_dir / "04_interviews" / "transcripts"),
                       "--guide", str(run_dir / "01_brief" / "guide.json"),
                       "--audit-out", str(run_dir / "04_interviews" / "audit.json"),
                       "--min-chars", "40", "--strict")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            second = json.loads(
                (run_dir / "04_interviews" / "coverage.json").read_text(encoding="utf-8"))
            self.assertEqual({s["status"] for s in second["seal"]}, {"already_sealed"})
            self.assertTrue(second["chain"]["ok"])
            self.assertEqual(first["totals"], second["totals"])

            # 封存后重跑，哈希也不该变——否则同一份档案每次重跑都换指纹。
            self.assertEqual(first["chain"], second["chain"])

    def test_unsealed_transcript_only_warns_in_the_interview_lint(self) -> None:
        """主持人按任务卡不写 prev，所以 lint 未封存的档案只能警告，不能阻断。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t, collect=False)
            proc = run(VALIDATE_SCRIPT, "interview",
                       "--guide", str(run_dir / "01_brief" / "guide.json"),
                       "--questions", str(run_dir / "01_brief" / "questions.json"),
                       "--transcripts", str(run_dir / "04_interviews" / "transcripts"),
                       "--min-answer-chars", "40", "--strict")
            self.assertEqual(proc.returncode, 0, proc.stdout)
            gate = json.loads(proc.stdout)
            self.assertEqual(gate["status"], "ok")
            self.assertIn("transcript_unsealed", gate["by_code"])
            self.assertNotIn("chain_broken", gate["by_code"])
            # n_turns 数行、n_asks 数问答轮数：14 行 = 7 轮
            self.assertEqual(gate["coverage"]["n_turns"], 14)
            self.assertEqual(gate["coverage"]["n_asks"], 7)

    def test_appending_after_sealing_is_resealed_not_broken(self) -> None:
        """封存后主持人接着往下写，下一次 collect 要把尾部接进链，不能判死。

        中途跑一次 collect 就把整场访谈判成"被篡改"，等于这套管线只能一次跑完，
        断点续跑（run_survey 本来就支持）直接作废。
        """
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t)
            path = run_dir / "04_interviews" / "transcripts" / "p001__w1.jsonl"
            with path.open("a", encoding="utf-8") as fh:
                for turn, speaker, ask_id, level, text in (
                        (9, "interviewer", "q3-p1", 1, "那你打算先问哪一家？"),
                        (10, "respondent", "q3-p1", 1, self.ANSWER_3)):
                    fh.write(json.dumps({
                        "turn": turn, "wave": 1, "speaker": speaker,
                        "kind": "probe", "ask_id": ask_id, "qid": "q3",
                        "topic_id": "T3", "probe_level": level, "text": text,
                    }, ensure_ascii=False) + "\n")

            proc = run(COLLECT_SCRIPT,
                       "--responses", str(run_dir / "04_interviews" / "responses.json"),
                       "--transcripts", str(run_dir / "04_interviews" / "transcripts"),
                       "--guide", str(run_dir / "01_brief" / "guide.json"),
                       "--audit-out", str(run_dir / "04_interviews" / "audit.json"),
                       "--min-chars", "40", "--strict")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            cov = json.loads((run_dir / "04_interviews" / "coverage.json").read_text(encoding="utf-8"))
            self.assertTrue(cov["chain"]["ok"])
            self.assertEqual(cov["totals"]["turns"], 16)
            statuses = {s["file"]: s for s in cov["seal"]}
            self.assertEqual(statuses["p001__w1.jsonl"]["status"], "sealed")
            self.assertEqual(statuses["p001__w1.jsonl"]["appended"], 2)
            self.assertEqual(statuses["p002__w1.jsonl"]["status"], "already_sealed")

    def test_sealing_keeps_fields_the_host_wrote(self) -> None:
        """封存是加锁，不是改记录：主持人多写的 note 不能被抹掉。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t, collect=False)
            path = run_dir / "04_interviews" / "transcripts" / "p002__w1.jsonl"
            lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
            lines[0]["note"] = "现场有回声，主持人重复了一遍"
            path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n",
                            encoding="utf-8")

            proc = run(COLLECT_SCRIPT,
                       "--responses", str(run_dir / "04_interviews" / "responses.json"),
                       "--transcripts", str(run_dir / "04_interviews" / "transcripts"),
                       "--guide", str(run_dir / "01_brief" / "guide.json"),
                       "--min-chars", "40", "--strict")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            sealed = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(sealed.get("note"), "现场有回声，主持人重复了一遍")
            self.assertIn("prev", sealed)

    def test_second_wave_is_recorded_as_wave_two(self) -> None:
        """第 2 波的账本必须写 2。骨架里 replicate 恒为 1，拿它当波次会把前后测混成同一波。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = t / "run"
            (run_dir / "01_brief").mkdir(parents=True)
            (run_dir / "04_interviews" / "transcripts").mkdir(parents=True)
            guide = self._guide(run_dir)
            (run_dir / "04_interviews" / "responses.json").write_text(json.dumps([{
                "persona": {"id": "p001"}, "concept": "系统窗", "price": "",
                "scale": "pricing", "research_type": "concept",
                "questions": json.loads(
                    (run_dir / "01_brief" / "questions.json").read_text(encoding="utf-8"))["questions"],
                "replicate": 1, "answer_mode": "deliberate", "min_answer_chars": 40,
                "response": "", "qa": [], "interview_mode": True, "wave": 2,
                "transcript": "transcripts/p001__w2.jsonl",
            }], ensure_ascii=False), encoding="utf-8")
            self._transcript(
                run_dir / "04_interviews" / "transcripts" / "p001__w2.jsonl", [
                    {"speaker": "interviewer", "kind": "main", "ask_id": "q1", "qid": "q1",
                     "topic_id": "T1", "probe_level": 0, "text": "现在这扇窗你哪里最不满意？"},
                    {"speaker": "respondent", "kind": "main", "ask_id": "q1", "qid": "q1",
                     "topic_id": "T1", "probe_level": 0, "text": self.ANSWER_1},
                ], wave=2)

            proc = run(COLLECT_SCRIPT,
                       "--responses", str(run_dir / "04_interviews" / "responses.json"),
                       "--transcripts", str(run_dir / "04_interviews" / "transcripts"),
                       "--guide", str(guide), "--min-chars", "40", "--strict")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            cov = json.loads((run_dir / "04_interviews" / "coverage.json").read_text(encoding="utf-8"))
            self.assertEqual(cov["personas"]["p001__w2"]["wave"], 2)

    def test_coverage_finds_the_guide_when_the_flag_is_omitted(self) -> None:
        """忘了 --guide 也要能从档案结构里找到提纲：空账比报错更难发现。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t)
            proc = run(COLLECT_SCRIPT,
                       "--responses", str(run_dir / "04_interviews" / "responses.json"),
                       "--transcripts", str(run_dir / "04_interviews" / "transcripts"),
                       "--out", str(t / "out" / "responses.json"),
                       "--min-chars", "40", "--strict")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            cov = json.loads((t / "out" / "coverage.json").read_text(encoding="utf-8"))
            self.assertTrue(cov["guide_given"])
            self.assertEqual(cov["totals"]["topics_total"], 3)
            self.assertEqual(cov["totals"]["topics_refused"], 1)

    def test_last_answer_is_not_flagged_as_a_skipped_probe(self) -> None:
        """访谈在最后一个回答处自然结束，不算"长回答却没追问就换题"。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t, collect=False)
            proc = run(VALIDATE_SCRIPT, "interview",
                       "--guide", str(run_dir / "01_brief" / "guide.json"),
                       "--questions", str(run_dir / "01_brief" / "questions.json"),
                       "--transcripts", str(run_dir / "04_interviews" / "transcripts"),
                       # 门槛 30：两条回答的净字数（65 / 73）都过 2×30，规则才真正触发
                       "--min-answer-chars", "30",
                       "--report", str(t / "interview.json"))
            self.assertEqual(proc.returncode, 0, proc.stdout)
            gate = json.loads((t / "interview.json").read_text(encoding="utf-8"))
            skipped = [w["where"] for w in gate["warnings"]
                       if w["code"] == "probe_skipped_on_long_answer"]
            self.assertIn("p002__w1.jsonl:turn2", skipped)     # q1 长答后直接跳 q2
            self.assertNotIn("p002__w1.jsonl:turn6", skipped)  # q3 是最后一句

    def test_joint_groups_work_without_an_explicit_replicates_flag(self) -> None:
        """--replicates 默认 None，联合组那段不能直接拿它做算术（None + 1 会崩）。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t, collect=False)
            groups = t / "groups.json"
            groups.write_text(json.dumps({"groups": [
                {"id": "J001", "members": ["p001", "p002"]}]}, ensure_ascii=False),
                encoding="utf-8")
            proc = run(SURVEY_SCRIPT,
                       "--brief", str(run_dir / "01_brief" / "brief.md"),
                       "--personas", str(run_dir / "02_personas" / "personas.csv"),
                       "--questions", str(run_dir / "01_brief" / "questions.json"),
                       "--plan", str(run_dir / "01_brief" / "plan.json"),
                       "--joint-groups", str(groups),
                       "--tasks-dir", str(t / "jt"),
                       "--out", str(t / "jt" / "responses.json"))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            manifest = json.loads(proc.stdout.splitlines()[0])
            self.assertEqual(manifest["n_joint_groups"], 1)
            self.assertEqual(manifest["replicates"], 2)

    # --- 引语溯源 ---------------------------------------------------------
    def test_fabricated_quote_blocks_verify(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t, report=(
                "# 报告\n\n## 披露\n\n六要素见 disclosure.json。人设来源等级：C（纯合成）。\n"
                "## 人设库回流\n\n未回流。\n## 问答对照\n\n见 qa_matrix.csv。\n\n"
                ">「我最后买了三玻两腔的，安装只用了半天就收工」——p001\n"))
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("引语无法溯源", proc.stderr)

    def test_quote_spliced_from_two_turns_is_blocked(self) -> None:
        """跨 turn 拼接：两头都真，连起来档案里没有过——必须失败。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            spliced = "平时车流不断，夜里重卡一趟接一趟，第二天上班整个人发懵"
            run_dir = self._run_dialogue(t, report=(
                "# 报告\n\n## 披露\n\n六要素见 disclosure.json。人设来源等级：C（纯合成）。\n"
                "## 人设库回流\n\n未回流。\n## 问答对照\n\n见 qa_matrix.csv。\n\n"
                f">「{spliced}」——p001\n"))
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("引语无法溯源", proc.stderr)

    # --- 哈希链 -----------------------------------------------------------
    def test_edited_transcript_is_caught_after_resealing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t)
            path = run_dir / "04_interviews" / "transcripts" / "p001__w1.jsonl"
            lines = path.read_text(encoding="utf-8").splitlines()
            lines[3] = lines[3].replace("手放上去有风", "手放上去很凉")
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")

            proc = run(VALIDATE_SCRIPT, "interview",
                       "--guide", str(run_dir / "01_brief" / "guide.json"),
                       "--questions", str(run_dir / "01_brief" / "questions.json"),
                       "--transcripts", str(run_dir / "04_interviews" / "transcripts"),
                       "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("chain_broken", proc.stdout)

            proc = run(COLLECT_SCRIPT,
                       "--responses", str(run_dir / "04_interviews" / "responses.json"),
                       "--transcripts", str(run_dir / "04_interviews" / "transcripts"),
                       "--guide", str(run_dir / "01_brief" / "guide.json"),
                       "--audit-out", str(run_dir / "04_interviews" / "audit.json"),
                       "--min-chars", "40", "--strict")
            self.assertEqual(proc.returncode, 2)
            audit = json.loads((run_dir / "04_interviews" / "audit.json").read_text(encoding="utf-8"))
            self.assertEqual(audit["status"], "invalid")
    # --- 提纲对不上账 -----------------------------------------------------
    def test_guide_edited_after_init_is_caught(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t)
            guide = run_dir / "01_brief" / "guide.json"
            obj = json.loads(guide.read_text(encoding="utf-8"))
            obj["topics"][0]["probe_depth_max"] = 3
            guide.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("提纲在 init 之后被改过", proc.stderr)

    def test_persona_without_transcript_blocks_verify(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t)
            (run_dir / "04_interviews" / "transcripts" / "p002__w1.jsonl").unlink()
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("没有 transcript", proc.stderr)

    # --- 硬线 1：旧档案不追溯判死 -----------------------------------------
    def test_archive_without_interview_mode_is_not_retro_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t)
            # 抹掉对话模式的三样东西与开关，模拟升级前建的档案。
            meta_path = run_dir / "00_meta" / "run.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["interview_mode"] = False
            meta.pop("guide_sha256", None)
            meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
            shutil.rmtree(run_dir / "04_interviews" / "transcripts")
            (run_dir / "04_interviews" / "coverage.json").unlink()
            (run_dir / "01_brief" / "guide.json").unlink()
            responses_path = run_dir / "04_interviews" / "responses.json"
            responses = json.loads(responses_path.read_text(encoding="utf-8"))
            for item in responses:
                item.pop("interview_mode", None)
                item.pop("wave", None)
                item.pop("transcript", None)
            responses_path.write_text(json.dumps(responses, ensure_ascii=False), encoding="utf-8")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertFalse(json.loads(proc.stdout.splitlines()[0])["interview"]["enabled"])

    def test_dialogue_artifacts_without_the_flag_are_flagged(self) -> None:
        """产物在、开关没开：整套对话关卡会被静默跳过（漏了 init --dialogue）。

        两个开关是分开的——`run_survey --dialogue` 产出 transcript，`run_store init
        --dialogue` 才把 interview_mode 写进 run.json。漏了后者，哈希链、提纲指纹、
        引语溯源全都不查，档案看起来齐备。
        """
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t)
            meta_path = run_dir / "00_meta" / "run.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["interview_mode"] = False
            meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict")
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("interview_mode", proc.stdout + proc.stderr)

    # --- 提纲关卡 ---------------------------------------------------------
    def test_interview_gate_blocks_uncovered_question(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t)
            guide = run_dir / "01_brief" / "guide.json"
            obj = json.loads(guide.read_text(encoding="utf-8"))
            obj["topics"][2]["main_qids"] = []          # q3 没有 topic
            guide.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
            proc = run(VALIDATE_SCRIPT, "interview",
                       "--guide", str(guide),
                       "--questions", str(run_dir / "01_brief" / "questions.json"),
                       "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("guide_qid_uncovered", proc.stdout)

    def test_interview_gate_blocks_a_question_in_two_topics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t)
            guide = run_dir / "01_brief" / "guide.json"
            obj = json.loads(guide.read_text(encoding="utf-8"))
            obj["topics"][1]["main_qids"] = ["q1"]
            obj["topics"][2]["main_qids"] = ["q2"]
            guide.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
            proc = run(VALIDATE_SCRIPT, "interview", "--guide", str(guide),
                       "--questions", str(run_dir / "01_brief" / "questions.json"), "--strict")
            self.assertEqual(proc.returncode, 2)
            code = json.loads(proc.stdout)["by_code"]
            self.assertTrue("guide_qid_dup" in code or "guide_qid_uncovered" in code, code)

    def test_interview_gate_blocks_stale_questions_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t)
            questions = run_dir / "01_brief" / "questions.json"
            obj = json.loads(questions.read_text(encoding="utf-8"))
            obj["questions"][0]["text"] = "换了一个题面。"
            questions.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
            proc = run(VALIDATE_SCRIPT, "interview",
                       "--guide", str(run_dir / "01_brief" / "guide.json"),
                       "--questions", str(questions), "--strict")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("guide_questions_hash", proc.stdout)

    def test_interview_gate_blocks_overrun_and_off_limit_probes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._run_dialogue(t)
            path = run_dir / "04_interviews" / "transcripts" / "p001__w1.jsonl"
            self._transcript(path, [
                {"speaker": "interviewer", "kind": "main", "ask_id": "q1", "qid": "q1",
                 "topic_id": "T1", "probe_level": 0, "text": "现在这扇窗你哪里最不满意？"},
                {"speaker": "respondent", "kind": "main", "ask_id": "q1", "qid": "q1",
                 "topic_id": "T1", "probe_level": 0, "text": self.ANSWER_1},
                {"speaker": "interviewer", "kind": "probe", "ask_id": "q1-p3", "qid": "q1",
                 "topic_id": "T1", "probe_level": 3, "text": "你收入明细是多少？"},
                {"speaker": "respondent", "kind": "probe", "ask_id": "q1-p3", "qid": "q1",
                 "topic_id": "T1", "probe_level": 3, "refused": True,
                 "text": "这个我不想细说。"},
            ])
            proc = run(VALIDATE_SCRIPT, "interview",
                       "--guide", str(run_dir / "01_brief" / "guide.json"),
                       "--questions", str(run_dir / "01_brief" / "questions.json"),
                       "--transcripts", str(run_dir / "04_interviews" / "transcripts"),
                       "--strict")
            self.assertEqual(proc.returncode, 2)
            codes = json.loads(proc.stdout)["by_code"]
            self.assertIn("probe_overrun", codes)
            self.assertIn("off_limit_probe", codes)

    # --- CLI 口径 ---------------------------------------------------------
    def test_dialogue_mode_rejects_replicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            personas = t / "personas.csv"
            personas.write_text("\n".join(self.PERSONAS) + "\n", encoding="utf-8")
            brief = t / "brief.md"
            brief.write_text("# 简报\n", encoding="utf-8")
            questions = t / "questions.json"
            questions.write_text(json.dumps({"questions": [{"qid": "q1", "text": "第一反应？"}]},
                                            ensure_ascii=False), encoding="utf-8")
            guide = t / "guide.json"
            guide.write_text(json.dumps({
                "guide_id": "g", "questions_sha256": "",
                "topics": [{"topic_id": "T1", "main_qids": ["q1"], "probe_depth_max": 1}],
            }, ensure_ascii=False), encoding="utf-8")
            proc = run(SURVEY_SCRIPT, "--brief", str(brief), "--personas", str(personas),
                       "--questions", str(questions), "--guide", str(guide),
                       "--dialogue", "--replicates", "2",
                       "--out", str(t / "responses.json"))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("--wave", proc.stderr)


class ReviewDefencePathsTests(unittest.TestCase):
    """复核建议 1/2 的回归：4 条此前只有真跑/手工验证、没有断言的防御路径，
    加上建议 1 新增的 ``coverage_split`` 呈现字段本身。

    刻意走子进程 CLI 而不是直接调纯函数：这四处的输出都在 ``main()`` 里，
    只测辅助函数等于没测到「脚本到底会不会把它报出来」——而漏报正是它们
    最贵的失败方式。
    """

    PERSONAS = ["id,archetype,age,income,role",
                "p001,A,32,10-20万,业主", "p002,B,41,20-30万,设计师"]
    LONG = ("临街，夜里重卡一趟接一趟，孩子刚睡就被吵醒，窗框边上还漏风，"
            "冬天能感觉到冷气往里钻，去年邻居换窗拖了半个月，家里全是灰。") * 2
    QITEMS = [
        {"qid": "q1", "text": "现在这扇窗你哪里最不满意？"},
        {"qid": "q2", "text": "上一次被吵醒是什么时候？"},
        {"qid": "q3", "text": "如果要换，你会先看什么？"},
    ]

    @staticmethod
    def _text_files(t: Path) -> tuple[Path, Path, Path]:
        personas = t / "personas.csv"
        personas.write_text("\n".join(ReviewDefencePathsTests.PERSONAS) + "\n",
                            encoding="utf-8")
        brief = t / "brief.md"
        brief.write_text("# 简报\n", encoding="utf-8")
        questions = t / "questions.json"
        questions.write_text(json.dumps({"questions": ReviewDefencePathsTests.QITEMS},
                                        ensure_ascii=False), encoding="utf-8")
        return personas, brief, questions

    @staticmethod
    def _guide(t: Path, questions: Path, name: str = "guide.json",
               label: str = "现状") -> Path:
        guide = t / name
        guide.write_text(json.dumps({
            "guide_id": "g1", "version": 1,
            "questions_sha256": hashlib.sha256(questions.read_bytes()).hexdigest(),
            "topics": [
                {"topic_id": "T1", "label": label, "main_qids": ["q1"],
                 "probe_targets": [], "probe_depth_max": 2, "off_limits": []},
                {"topic_id": "T2", "label": "经历", "main_qids": ["q2"],
                 "probe_targets": [], "probe_depth_max": 2, "off_limits": []},
                {"topic_id": "T3", "label": "下次决定", "main_qids": ["q3"],
                 "probe_targets": [], "probe_depth_max": 1, "off_limits": []},
            ],
            "global_off_limits": [], "stop_rules": {"max_turns": None},
        }, ensure_ascii=False), encoding="utf-8")
        return guide

    @staticmethod
    def _plan(t: Path, modes: dict) -> Path:
        plan = t / "plan.json"
        plan.write_text(json.dumps({
            "decision": {"question": "要不要买？", "type": "price", "unit": "individual",
                         "criteria": [{"id": "c1", "label": "参照价",
                                       "question": "拿什么比？", "terms": ["参照", "比"],
                                       "test": "有对比", "why": "x"}]},
            "place": {"mode": "independent"},
            "people": {"population": "业主", "segments": []},
            "answers": {"modes": modes, "web_check": False},
        }, ensure_ascii=False), encoding="utf-8")
        return plan

    # --- 1. too_much_refusing -------------------------------------------
    def test_plan_gate_flags_too_much_refusing(self) -> None:
        """拒答占比超 20% 必须出现在 by_code 里，否则分母被吃掉而没人看见。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            plan = self._plan(t, {"deliberate": 0.55, "refusing": 0.30,
                                  "perfunctory": 0.15})
            proc = run(VALIDATE_SCRIPT, "plan", "--plan", str(plan))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            report = json.loads(proc.stdout)
            self.assertIn("too_much_refusing", report["by_code"])
            self.assertGreaterEqual(report["n_warnings"], 1)

    def test_plan_gate_does_not_flag_a_normal_refusing_share(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            plan = self._plan(t, {"deliberate": 0.60, "refusing": 0.06,
                                  "perfunctory": 0.34})
            proc = run(VALIDATE_SCRIPT, "plan", "--plan", str(plan))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertNotIn("too_much_refusing", json.loads(proc.stdout)["by_code"])

    # --- 2. refusing_downgraded ----------------------------------------
    def test_questionnaire_run_reports_refusing_downgraded(self) -> None:
        """问卷模式没有 refused 通道：份额并回 deliberate 必须显式报出，不能静默。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            personas, brief, questions = self._text_files(t)
            plan = self._plan(t, {"deliberate": 0.50, "affective": 0.12,
                                  "herd": 0.10, "habit": 0.08, "constrained": 0.05,
                                  "perfunctory": 0.05, "refusing": 0.10})
            tasks = t / "interviews"
            proc = run(SURVEY_SCRIPT, "--brief", str(brief),
                       "--personas", str(personas), "--questions", str(questions),
                       "--plan", str(plan), "--tasks-dir", str(tasks),
                       "--out", str(t / "responses.json"))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            summary = json.loads(proc.stdout)
            self.assertTrue(summary["refusing_downgraded"])
            self.assertIn("并回 deliberate", summary["refusing_note"])
            self.assertNotIn("refusing", summary["answer_modes"])
            manifest = json.loads((tasks / "manifest.json").read_text(encoding="utf-8"))
            self.assertTrue(manifest["refusing_downgraded"])
            self.assertNotIn("refusing", set(manifest["answer_modes"].values()))

    # --- 3. task_stale --------------------------------------------------
    def test_stale_task_cards_are_reported_not_overwritten(self) -> None:
        """提纲换了但 transcript 还在：卡不能自动覆盖，必须点名哪些人是旧卡。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            personas, brief, questions = self._text_files(t)
            guide1 = self._guide(t, questions)
            plan = self._plan(t, {"deliberate": 1.0})
            tasks = t / "interviews"
            out = t / "responses.json"

            def survey(guide: Path) -> subprocess.CompletedProcess:
                return run(SURVEY_SCRIPT, "--brief", str(brief),
                           "--personas", str(personas), "--questions", str(questions),
                           "--plan", str(plan), "--guide", str(guide), "--dialogue",
                           "--moderator-model", "主代理转发",
                           "--tasks-dir", str(tasks), "--out", str(out))

            first = survey(guide1)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            self.assertEqual(json.loads(first.stdout)["task_stale"], [])
            card = tasks / "tasks" / "p001.md"
            before = card.read_bytes()
            original_sha = json.loads(first.stdout)["dialogue"]["guide_sha256"]

            tr = tasks / "transcripts"
            tr.mkdir(parents=True, exist_ok=True)
            for pid in ("p001", "p002"):
                (tr / f"{pid}__w1.jsonl").write_text(
                    json.dumps({"turn": 1, "wave": 1, "speaker": "interviewer",
                                "kind": "main", "ask_id": "q1", "qid": "q1",
                                "topic_id": "T1", "probe_level": 0, "text": "问一句"},
                               ensure_ascii=False) + "\n", encoding="utf-8")

            guide2 = self._guide(t, questions, name="guide2.json", label="现状（改过）")
            second = survey(guide2)
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            summary = json.loads(second.stdout)
            self.assertNotEqual(summary["dialogue"]["guide_sha256"], original_sha)
            self.assertEqual(summary["task_stale"], ["p001", "p002"])
            self.assertIn("没有重写", summary["task_stale_note"])
            # 旧卡必须原样留着：自动覆盖会打断进行中的访谈。
            self.assertEqual(card.read_bytes(), before)

    # --- 4. refusal_over_cap -------------------------------------------
    @staticmethod
    def _skeleton(t: Path) -> Path:
        rows = [{
            "persona": {"id": pid, "archetype": "A", "age": "32",
                        "income": "10-20万", "role": "业主"},
            "replicate": 1, "interview_mode": True,
            "questions": ReviewDefencePathsTests.QITEMS,
            "response": "", "qa": [], "answer_mode": "deliberate",
            "min_answer_chars": 40,
        } for pid in ("p001", "p002")]
        path = t / "responses.json"
        path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        return path

    def test_refusal_over_cap_is_reported_in_the_audit(self) -> None:
        """一个人拒 3 个 topic（cap=2）必须在 coverage 账本里点名，不能只写成 3 个 refused。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            _, _, questions = self._text_files(t)
            guide = self._guide(t, questions)
            skeleton = self._skeleton(t)
            tr = t / "transcripts"

            # p001 拒掉 T1/T2/T3，另在提纲外的 T4 正常作答（否则 response 全空）。
            rows_refuse = []
            for qid, tid in (("q1", "T1"), ("q2", "T2"), ("q3", "T3")):
                rows_refuse.append({"speaker": "interviewer", "kind": "main",
                                    "ask_id": qid, "qid": qid, "topic_id": tid,
                                    "probe_level": 0, "text": "问一句"})
                rows_refuse.append({"speaker": "respondent", "kind": "main",
                                    "ask_id": qid, "qid": qid, "topic_id": tid,
                                    "probe_level": 0, "refused": True,
                                    "text": "这个我不想细说，换个话题。"})
            rows_refuse += [
                {"speaker": "interviewer", "kind": "main", "ask_id": "q4",
                 "qid": "q4", "topic_id": "T4", "probe_level": 0, "text": "问一句"},
                {"speaker": "respondent", "kind": "main", "ask_id": "q4",
                 "qid": "q4", "topic_id": "T4", "probe_level": 0, "text": self.LONG},
            ]
            rows_full = []
            for qid, tid in (("q1", "T1"), ("q2", "T2"), ("q3", "T3")):
                rows_full.append({"speaker": "interviewer", "kind": "main",
                                  "ask_id": qid, "qid": qid, "topic_id": tid,
                                  "probe_level": 0, "text": "问一句"})
                rows_full.append({"speaker": "respondent", "kind": "main",
                                  "ask_id": qid, "qid": qid, "topic_id": tid,
                                  "probe_level": 0, "text": self.LONG})
            DialogueInterviewTests._transcript(tr / "p001__w1.jsonl", rows_refuse)
            DialogueInterviewTests._transcript(tr / "p002__w1.jsonl", rows_full)

            proc = run(COLLECT_SCRIPT, "--responses", str(skeleton),
                       "--transcripts", str(tr), "--guide", str(guide),
                       "--min-chars", "40")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            audit = json.loads(proc.stdout)
            self.assertEqual(audit["coverage"]["refusal_over_cap"], {"p001": 3})
            self.assertTrue(any("超过上限" in w for w in audit["warnings"]))

    # --- 5. coverage_split ---------------------------------------------
    @staticmethod
    def _analyze(t: Path, rows: list[dict]) -> dict:
        run_dir = t / "run"
        (run_dir / "05_scores").mkdir(parents=True, exist_ok=True)
        (run_dir / "05_scores" / "scores.json").write_text(json.dumps({
            "backend": "local", "is_true_ssr": True, "scale": "pricing",
            "embedding_model": "bge-small-zh", "likert": [1, 2, 3, 4, 5],
            "n_responses": len(rows), "mean_score": 3.0,
            "survey_pmf": [0.1, 0.2, 0.4, 0.2, 0.1], "responses": rows,
        }, ensure_ascii=False), encoding="utf-8")
        proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir))
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return json.loads((run_dir / "05_scores" / "summary.json").read_text(encoding="utf-8"))

    def test_analyze_exposes_partial_coverage_without_changing_overall(self) -> None:
        """拒答者分数口径：只呈现差异，不改 overall，也不造不可比的分层均分。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            summary = self._analyze(t, [
                {"score": 2.6, "meta": {"persona": {"id": "p001"},
                                        "refused_qids": ["q3", "q5"]}},
                {"score": 3.4, "meta": {"persona": {"id": "p002"},
                                        "refused_qids": []}},
                {"score": 3.1, "meta": {"persona": {"id": "p003"},
                                        "refused_qids": []}},
            ])
            cs = summary["coverage_split"]
            self.assertTrue(cs["available"])
            self.assertEqual(cs["n_full"], 2)
            self.assertEqual(cs["n_partial"], 1)
            self.assertEqual(cs["partial"], [{"persona_id": "p001",
                                              "refused_qids": ["q3", "q5"],
                                              "n_refused": 2}])
            self.assertIn("不可比", cs["note"])
            self.assertTrue(any("含拒答" in w for w in summary["warnings"]))
            # 关键：PMF 聚合口径的 overall 一个数都没动。
            self.assertEqual(summary["overall"]["mean_score"], 3.0)
            self.assertEqual(summary["overall"]["n_responses"], 3)

    def test_old_archives_say_coverage_is_unknown_not_zero(self) -> None:
        """问卷模式/旧版 collect 没有该键：不能把「不知道」写成「0 个拒答」。"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            summary = self._analyze(t, [
                {"score": 2.6, "meta": {"persona": {"id": "p001"}}},
                {"score": 3.4, "meta": {"persona": {"id": "p002"}}},
            ])
            cs = summary["coverage_split"]
            self.assertFalse(cs["available"])
            self.assertIsNone(cs["n_full"])
            self.assertIsNone(cs["n_partial"])
            self.assertEqual(cs["partial"], [])
            self.assertIn("未记录", cs["note"])
            self.assertFalse(any("含拒答" in w for w in summary["warnings"]))


class MultiModelTests(unittest.TestCase):
    """personas.csv 的可选 model 列：登记进 manifest、analyze 自动追加 model 维度、
    study/verify 对账。列不存在时一切行为不变——单模型旧档案不追溯。"""

    def _model_personas(self, path: Path) -> None:
        path.write_text(
            "id,age,income,location,occupation,role,budget,scenario,pain_point,info_source,model\n"
            "p001,30,80000,昆明,教师,自住业主,中档,新房,漏水,朋友,model-a\n"
            "p002,40,90000,昆明,医生,自住业主,中档,旧房,噪音,同事,model-b\n"
            "p003,50,70000,昆明,司机,自住业主,低档,旧房,渗漏,邻居,\n",
            encoding="utf-8",
        )

    # --- 1. run_survey：model 列 → manifest -----------------------------

    def test_model_column_is_recorded_in_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            csv_path = tmp_path / "personas.csv"
            self._model_personas(csv_path)
            tasks = tmp_path / "iv"
            proc = run(SURVEY_SCRIPT, "--brief", str(CONCEPT), "--personas", str(csv_path),
                       "--questions", str(write_questions(tmp_path / "q.json")),
                       "--replicates", "1", "--tasks-dir", str(tasks),
                       "--out", str(tmp_path / "responses.json"))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            manifest = json.loads((tasks / "manifest.json").read_text(encoding="utf-8"))
            # 列存在就全量登记：没填的人设记 null，不能静默消失。
            self.assertEqual(manifest["models"],
                             {"p001": "model-a", "p002": "model-b", "p003": None})
            by_pid = {t["persona_id"]: t for t in manifest["tasks"]}
            self.assertEqual(by_pid["p001"]["model"], "model-a")
            self.assertIsNone(by_pid["p003"]["model"])

    def test_without_model_column_manifest_has_no_models_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            tasks = tmp_path / "iv"
            proc = run(SURVEY_SCRIPT, "--brief", str(CONCEPT), "--personas", str(PERSONAS),
                       "--questions", str(write_questions(tmp_path / "q.json")),
                       "--replicates", "1", "--tasks-dir", str(tasks),
                       "--out", str(tmp_path / "responses.json"))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            manifest = json.loads((tasks / "manifest.json").read_text(encoding="utf-8"))
            self.assertNotIn("models", manifest,
                             "no model column -> old archive shape, byte for byte")

    # --- 2. analyze：model 维度走现有整簇重抽机制 -----------------------

    def _analyze(self, t: Path, rows: list[dict], with_model: bool = True) -> dict:
        run_dir = t / "run"
        if with_model:
            (run_dir / "02_personas").mkdir(parents=True, exist_ok=True)
            self._model_personas(run_dir / "02_personas" / "personas.csv")
        (run_dir / "05_scores").mkdir(parents=True, exist_ok=True)
        (run_dir / "05_scores" / "scores.json").write_text(json.dumps({
            "backend": "local", "is_true_ssr": True, "scale": "purchase_intent",
            "embedding_model": "bge-small-zh", "likert": [1, 2, 3, 4, 5],
            "n_responses": len(rows), "mean_score": 3.0,
            "survey_pmf": [0.1, 0.2, 0.4, 0.2, 0.1], "responses": rows,
        }, ensure_ascii=False), encoding="utf-8")
        proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return json.loads((run_dir / "05_scores" / "summary.json").read_text(encoding="utf-8"))

    def test_analyze_auto_adds_model_dim_and_counts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            summary = self._analyze(Path(tmp), [
                {"score": 2.6, "meta": {"persona": {"id": "p001"}}},
                {"score": 3.9, "meta": {"persona": {"id": "p002"}}},
                {"score": 3.0, "meta": {"persona": {"id": "p003"}}},
            ])
            self.assertIn("model", summary["segments"],
                          "model dim must ride the same cluster-bootstrap machinery")
            groups = {g["group"] for g in summary["segments"]["model"]}
            self.assertEqual(groups, {"model-a", "model-b"})
            self.assertEqual(summary["models"]["n_models"], 2)
            self.assertEqual(summary["models"]["counts"], {"model-a": 1, "model-b": 1})
            self.assertTrue(any("不同模型驱动" in w for w in summary["warnings"]))

    def test_analyze_without_model_column_stays_silent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            summary = self._analyze(Path(tmp), [
                {"score": 2.6, "meta": {"persona": {"id": "p001"}}},
            ], with_model=False)
            self.assertNotIn("model", summary["segments"])
            self.assertIsNone(summary["models"])
            self.assertFalse(any("不同模型驱动" in w for w in summary["warnings"]))

    # --- 3. study check：模型分配是指纹，两方案分不同 → 阻断 ------------

    def _stim_run(self, root: Path, sid: str, models: dict) -> Path:
        run_dir = root / sid
        for sub in ("00_meta", "01_brief", "02_personas", "04_interviews", "05_scores"):
            (run_dir / sub).mkdir(parents=True, exist_ok=True)
        (run_dir / "02_personas" / "personas.csv").write_text(
            "id\np001\np002\n", encoding="utf-8")
        (run_dir / "01_brief" / "questions.json").write_text(
            '{"core":[{"text":"q"}]}', encoding="utf-8")
        (run_dir / "00_meta" / "run.json").write_text(
            json.dumps({"guide_sha256": "sha256:aa"}), encoding="utf-8")
        (run_dir / "05_scores" / "scores.json").write_text(json.dumps({
            "backend": "local", "is_true_ssr": True, "scale": "purchase_intent",
            "embedding_model": "bge", "anchor_sha256": "bb",
            "responses": [{"score": 3.0, "meta": {"persona": {"id": "p001"}}}],
            "n_responses": 1, "mean_score": 3.0,
        }, ensure_ascii=False), encoding="utf-8")
        (run_dir / "04_interviews" / "manifest.json").write_text(
            json.dumps({"models": models}, ensure_ascii=False), encoding="utf-8")
        return run_dir

    def _study_check(self, study_dir: Path, report: Path) -> subprocess.CompletedProcess:
        return run(STORE_SCRIPT, "study", "check", "--study-dir", str(study_dir),
                   "--report", str(report), "--strict")

    def test_study_check_blocks_divergent_model_assignment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            self._stim_run(tmp_path, "run_a", {"p001": "model-a", "p002": "model-b"})
            self._stim_run(tmp_path, "run_b", {"p001": "model-b", "p002": "model-a"})
            (tmp_path / "study.json").write_text(json.dumps({
                "study_id": "s", "shared": {}, "stimuli": [
                    {"id": "A", "run_dir": "run_a"},
                    {"id": "B", "run_dir": "run_b"},
                ]}, ensure_ascii=False), encoding="utf-8")
            proc = self._study_check(tmp_path, tmp_path / "check.json")
            self.assertNotEqual(proc.returncode, 0)
            result = json.loads((tmp_path / "check.json").read_text(encoding="utf-8"))
            self.assertTrue(any("模型分配" in p for p in result["problems"]),
                            "two stimuli with swapped model assignment must be blocked")

    def test_study_check_accepts_identical_model_assignment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            self._stim_run(tmp_path, "run_a", {"p001": "model-a", "p002": None})
            self._stim_run(tmp_path, "run_b", {"p001": "model-a", "p002": None})
            (tmp_path / "study.json").write_text(json.dumps({
                "study_id": "s", "shared": {}, "stimuli": [
                    {"id": "A", "run_dir": "run_a"},
                    {"id": "B", "run_dir": "run_b"},
                ]}, ensure_ascii=False), encoding="utf-8")
            proc = self._study_check(tmp_path, tmp_path / "check.json")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            result = json.loads((tmp_path / "check.json").read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "ok")
            self.assertTrue(result["shared"].get("models_sha256"))

    # --- 4. verify：模型对账 + 报告披露 ---------------------------------

    def _archive(self, t: Path) -> Path:
        run_dir = t / "run"
        proc = run(STORE_SCRIPT, "init", "--run-dir", str(run_dir), "--name", "模型测试",
                   "--research-type", "concept", "--scale", "purchase_intent",
                   "--brief", str(CONCEPT))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        csv_path = t / "personas.csv"
        self._model_personas(csv_path)
        shutil.copy2(csv_path, run_dir / "02_personas" / "personas.csv")
        responses = run_dir / "04_interviews" / "responses.json"
        proc = run(SURVEY_SCRIPT, "--brief", str(run_dir / "01_brief" / "brief.md"),
                   "--personas", str(run_dir / "02_personas" / "personas.csv"),
                   "--questions", str(write_questions(t / "q.json")),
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
        (run_dir / "07_report" / "report.md").write_text(
            "# 报告\n\n## 人设库回流\n\n未回流：本轮为试水。\n", encoding="utf-8")
        return run_dir

    def _manifest_models(self, run_dir: Path) -> dict:
        manifest_path = run_dir / "04_interviews" / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertIn("models", manifest)
        return manifest, manifest_path

    def test_verify_demands_model_heterogeneity_disclosure_for_multi_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run_dir = self._archive(t)
            manifest, manifest_path = self._manifest_models(run_dir)

            # 两臂 → 报告必须写「模型异质性」
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict",
                       "--allow-fallback")
            self.assertNotEqual(proc.returncode, 0)
            result = json.loads(proc.stdout)
            self.assertTrue(any("模型异质性" in p for p in result["problems"]))

            # 补上披露后该问题消失（其余缺件不管，只盯这一条）
            report = run_dir / "07_report" / "report.md"
            report.write_text(report.read_text(encoding="utf-8")
                              + "\n## 模型异质性\n\np001/p003 由 model-a 驱动，p002 由 model-b。\n",
                              encoding="utf-8")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict",
                       "--allow-fallback")
            result = json.loads(proc.stdout)
            self.assertFalse(any("模型异质性" in p for p in result["problems"]))

            # 幽灵 pid：分配里有人设不在 personas.csv
            manifest["models"]["p999"] = "model-a"
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict",
                       "--allow-fallback")
            result = json.loads(proc.stdout)
            self.assertTrue(any("不在 personas.csv" in p for p in result["problems"]))

            # 漏登记：有人设不在 models 键里
            del manifest["models"]["p999"]
            del manifest["models"]["p002"]
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict",
                       "--allow-fallback")
            result = json.loads(proc.stdout)
            self.assertTrue(any("没有模型分配记录" in p for p in result["problems"]))

            # 单模型：不需要「模型异质性」章节
            manifest["models"] = {pid: "model-a" for pid in ("p001", "p002", "p003")}
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict",
                       "--allow-fallback")
            result = json.loads(proc.stdout)
            self.assertFalse(any("模型异质性" in p for p in result["problems"]))


class CrossModelTests(unittest.TestCase):
    """compare_stimuli --cross-model：同一套设置、两批驱动模型。八项契约指纹不全同、
    models_sha256 相同、主持人模型不一致都要阻断；三态 gate 按两条实验线判定
    （Spearman 0.85 拟衡线、分群漂移 0.2 实验线）。"""

    PERSONAS_CSV = (
        "id,archetype\n"
        "p001,算账型\np002,算账型\np003,口碑型\np004,口碑型\np005,从众型\np006,从众型\n"
    )

    def _cross_run(self, root: Path, name: str, scores: dict, models: dict,
                   moderator: str = "", guide_sha: str = "sha256:aa") -> Path:
        run_dir = root / name
        for sub in ("00_meta", "01_brief", "02_personas", "04_interviews", "05_scores"):
            (run_dir / sub).mkdir(parents=True, exist_ok=True)
        (run_dir / "02_personas" / "personas.csv").write_text(
            self.PERSONAS_CSV, encoding="utf-8")
        (run_dir / "01_brief" / "questions.json").write_text(
            '{"core":[{"text":"q"}]}', encoding="utf-8")
        (run_dir / "00_meta" / "run.json").write_text(
            json.dumps({"guide_sha256": guide_sha}), encoding="utf-8")
        rows = [{"score": v, "meta": {"persona": {"id": pid}}} for pid, v in scores.items()]
        (run_dir / "05_scores" / "scores.json").write_text(json.dumps({
            "backend": "local", "is_true_ssr": True, "scale": "purchase_intent",
            "embedding_model": "bge", "anchor_sha256": "bb",
            "responses": rows, "n_responses": len(rows),
        }, ensure_ascii=False), encoding="utf-8")
        manifest: dict = {"models": models}
        if moderator:
            manifest["dialogue"] = {"moderator_model": moderator}
        (run_dir / "04_interviews" / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        return run_dir

    def _cross(self, a: Path, b: Path) -> subprocess.CompletedProcess:
        return run(COMPARE_SCRIPT, "--cross-model", "--run-a", str(a), "--run-b", str(b))

    @staticmethod
    def _models(model: str) -> dict:
        return {pid: model for pid in ("p001", "p002", "p003", "p004", "p005", "p006")}

    # --- 阻断路径 ---------------------------------------------------------

    def test_contract_mismatch_blocks_cross_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            a = self._cross_run(t, "run_a", {}, self._models("model-a"))
            b = self._cross_run(t, "run_b", {}, self._models("model-b"),
                                guide_sha="sha256:bb")
            proc = self._cross(a, b)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("契约不一致[guide_sha256]", proc.stderr)

    def test_identical_model_assignment_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            a = self._cross_run(t, "run_a", {}, self._models("model-a"))
            b = self._cross_run(t, "run_b", {}, self._models("model-a"))
            proc = self._cross(a, b)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("不是跨模型对照", proc.stderr)

    def test_missing_models_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            a = self._cross_run(t, "run_a", {}, self._models("model-a"))
            b = self._cross_run(t, "run_b", {}, None)
            proc = self._cross(a, b)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("模型分配记录", proc.stderr)

    def test_moderator_mismatch_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            a = self._cross_run(t, "run_a", {}, self._models("model-a"), moderator="m1")
            b = self._cross_run(t, "run_b", {}, self._models("model-b"), moderator="m2")
            proc = self._cross(a, b)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("主持人模型不一致", proc.stderr)

    def test_missing_moderator_warns_instead_of_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            scores = {"p001": 3.0, "p002": 3.0, "p003": 2.0,
                      "p004": 2.0, "p005": 4.0, "p006": 4.0}
            a = self._cross_run(t, "run_a", scores, self._models("model-a"))
            b = self._cross_run(t, "run_b", dict(scores), self._models("model-b"))
            proc = self._cross(a, b)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            result = json.loads((a / "08_compare" / "cross_model.json")
                                .read_text(encoding="utf-8"))
            self.assertTrue(any("主持人模型" in w for w in result["warnings"]))

    # --- 三态 gate ---------------------------------------------------------

    def _gated_pair(self, t: Path, scores_b: dict) -> dict:
        scores_a = {"p001": 3.0, "p002": 3.0, "p003": 2.0,
                    "p004": 2.0, "p005": 4.0, "p006": 4.0}
        a = self._cross_run(t, "run_a", scores_a, self._models("model-a"),
                            moderator="m1")
        b = self._cross_run(t, "run_b", scores_b, self._models("model-b"),
                            moderator="m1")
        proc = self._cross(a, b)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads((a / "08_compare" / "cross_model.json")
                          .read_text(encoding="utf-8"))

    def test_model_robust_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = self._gated_pair(Path(tmp), {
                "p001": 3.1, "p002": 3.1, "p003": 2.1,
                "p004": 2.1, "p005": 3.9, "p006": 3.9})
            self.assertEqual(result["gate"]["status"], "model_robust")
            self.assertEqual(result["segments"]["spearman"], 1.0)
            self.assertEqual(result["run_a"]["model_counts"], {"model-a": 6})
            self.assertEqual(result["run_b"]["model_counts"], {"model-b": 6})

    def test_direction_only_gate_when_a_segment_drifts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = self._gated_pair(Path(tmp), {
                "p001": 3.3, "p002": 3.3, "p003": 2.0,
                "p004": 2.0, "p005": 4.0, "p006": 4.0})
            self.assertEqual(result["gate"]["status"], "direction_only")
            self.assertEqual(result["segments"]["spearman"], 1.0)
            self.assertEqual(result["overall"]["share_abs_over_line"], round(2 / 6, 4))

    def test_model_dependent_gate_when_ordering_flips(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = self._gated_pair(Path(tmp), {
                "p001": 2.0, "p002": 2.0, "p003": 3.0,
                "p004": 3.0, "p005": 4.0, "p006": 4.0})
            self.assertEqual(result["gate"]["status"], "model_dependent")
            self.assertEqual(result["segments"]["spearman"], 0.5)

    def test_same_model_personas_are_reported_as_zero_info(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            scores_a = {"p001": 3.0, "p002": 3.0, "p003": 2.0,
                        "p004": 2.0, "p005": 4.0, "p006": 4.0}
            scores_b = dict(scores_a)
            models_a = {"p001": "model-a", "p002": "model-a", "p003": "model-b",
                        "p004": "model-b", "p005": "model-b", "p006": "model-b"}
            models_b = {"p001": "model-b", "p002": "model-b", "p003": "model-b",
                        "p004": "model-b", "p005": "model-b", "p006": "model-b"}
            a = self._cross_run(t, "run_a", scores_a, models_a, moderator="m1")
            b = self._cross_run(t, "run_b", scores_b, models_b, moderator="m1")
            proc = self._cross(a, b)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            result = json.loads((a / "08_compare" / "cross_model.json")
                                .read_text(encoding="utf-8"))
            # p003–p006 两臂同模型：对模型差异零信息，要点名
            self.assertTrue(any("零信息" in w for w in result["warnings"]))

    # --- run_survey：主持人模型登记 ---------------------------------------

    def _survey_dialogue(self, t: Path, *extra: str) -> subprocess.CompletedProcess:
        personas = t / "personas.csv"
        personas.write_text("id,age,income,location,occupation,role,budget,"
                            "scenario,pain_point,info_source\n"
                            "p001,30,80000,昆明,教师,自住业主,中档,新房,漏水,朋友\n",
                            encoding="utf-8")
        brief = t / "brief.md"
        brief.write_text("# 简报\n", encoding="utf-8")
        questions = t / "questions.json"
        questions.write_text(json.dumps(
            {"questions": [{"qid": "q1", "text": "第一反应？"}]},
            ensure_ascii=False), encoding="utf-8")
        guide = t / "guide.json"
        guide.write_text(json.dumps({
            "guide_id": "g", "questions_sha256": "",
            "topics": [{"topic_id": "T1", "main_qids": ["q1"], "probe_depth_max": 1}],
        }, ensure_ascii=False), encoding="utf-8")
        return run(SURVEY_SCRIPT, "--brief", str(brief), "--personas", str(personas),
                   "--questions", str(questions), "--guide", str(guide),
                   "--dialogue", "--wave", "1", "--tasks-dir", str(t / "iv"),
                   "--out", str(t / "responses.json"), *extra)

    def test_moderator_model_is_recorded_in_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            proc = self._survey_dialogue(t, "--moderator-model", " glm-x ")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            manifest = json.loads((t / "iv" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["dialogue"]["moderator_model"], "glm-x")

            # 2026-12-10：不传不再静默跳过。对话模式必须登记主持人模型，缺了直接拒绝，
            # 且拒绝时不落半份 manifest——否则档案里会出现一个没有主持人模型的键缺口。
            t2 = t / "no_flag"
            t2.mkdir()
            proc = self._survey_dialogue(t2)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("--moderator-model", proc.stderr)
            self.assertFalse((t2 / "iv" / "manifest.json").exists(),
                             "拒绝时必须什么都不写，不能留下半份 manifest")

    def test_moderator_model_requires_dialogue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            personas = t / "personas.csv"
            personas.write_text(
                "id,age,income,location,occupation,role,budget,scenario,"
                "pain_point,info_source\n"
                "p001,30,80000,昆明,教师,自住业主,中档,新房,漏水,朋友\n",
                encoding="utf-8")
            questions = t / "questions.json"
            questions.write_text(json.dumps(
                {"questions": [{"qid": "q1", "text": "第一反应？"}]},
                ensure_ascii=False), encoding="utf-8")
            proc = run(SURVEY_SCRIPT, "--brief", str(t / "brief.md"),
                       "--personas", str(personas), "--questions", str(questions),
                       "--moderator-model", "glm-x",
                       "--out", str(t / "responses.json"))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("--moderator-model", proc.stderr)


class ModelGateTests(unittest.TestCase):
    """模型三关：附录 A 漏列 / 主持人漏登记 / 传参与登记不符。

    每一条都对应 2026-12-10 的一次真实漏法（漏列、漏登记、统一走 lite 与登记
    不符），不是预防性脚本——根规则一推论 A 的入场券是事故本身。
    """

    PERSONA_IDS = ("p001", "p002", "p003", "p004", "p005", "p006", "p007", "p008")

    def _archive(self, tmp: Path) -> Path:
        run_dir = HardeningTests._archive(tmp)
        meta = json.loads((run_dir / "00_meta" / "run.json").read_text(encoding="utf-8"))
        self.assertTrue(meta.get("model_gates_required"),
                        "init 必须给新档案盖模型关卡开关，否则三条检查对新档案失效")
        # verify 要求 05_scores/summary.json；它由 analyze 生成，不手写（手写等于伪造统计）。
        proc = run(STORE_SCRIPT, "analyze", "--run-dir", str(run_dir))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return run_dir

    def _manifest(self, run_dir: Path, models: dict, dialogue: dict | None = None,
                  extra: dict | None = None) -> None:
        manifest: dict = {"mode": "subagent", "models": models}
        if dialogue is not None:
            manifest["dialogue"] = dialogue
        if extra:
            manifest.update(extra)
        (run_dir / "04_interviews" / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    def _dispatch(self, run_dir: Path, rows: list[dict]) -> None:
        (run_dir / "04_interviews" / "dispatch_log.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8")

    def _verify(self, run_dir: Path):
        proc = run(STORE_SCRIPT, "verify", "--run-dir", str(run_dir), "--strict",
                   "--allow-fallback")
        self.assertNotIn("Traceback", proc.stderr)
        return proc, json.loads(proc.stdout)

    def _persona_table(self, run_dir: Path, header: list[str]) -> None:
        report = run_dir / "07_report" / "report.md"
        report.write_text(
            report.read_text(encoding="utf-8")
            + "\n## 附录：问答对照\n\n### A. 人设表\n\n| " + " | ".join(header) + " |\n|"
            + "---|" * len(header) + "\n| p001 | 参数型 | 35 | 昆明 |\n", encoding="utf-8")

    def test_persona_table_without_model_column_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._archive(Path(tmp))
            self._persona_table(run_dir, ["编号", "原型", "年龄", "地区"])
            proc, result = self._verify(run_dir)
            self.assertEqual(proc.returncode, 2, result)
            self.assertTrue(any("驱动模型" in p for p in result["problems"]), result["problems"])

    def test_persona_table_with_model_column_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._archive(Path(tmp))
            self._persona_table(run_dir, ["编号", "原型", "驱动模型"])
            proc, result = self._verify(run_dir)
            self.assertFalse(any("驱动模型" in p for p in result["problems"]), result["problems"])
            self.assertEqual(proc.returncode, 0, result["problems"])

    def test_legacy_archive_is_not_retro_failed(self) -> None:
        """没有 model_gates_required 键 = 本次改动之前建的老档案：整段跳过。

        这条比三条正向检查都重要——判死的代价是「旧档案照样能 verify」当场失效。
        """
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._archive(Path(tmp))
            meta_path = run_dir / "00_meta" / "run.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta.pop("model_gates_required", None)
            meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
            self._persona_table(run_dir, ["编号", "原型", "年龄", "地区"])
            proc, result = self._verify(run_dir)
            self.assertEqual(proc.returncode, 0, result["problems"])
            self.assertFalse(any("驱动模型" in p for p in result["problems"]))

    def test_dispatch_model_mismatch_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._archive(Path(tmp))
            self._manifest(run_dir, {pid: "model-a" for pid in self.PERSONA_IDS})
            self._dispatch(run_dir, [{
                "pid": "p001", "model_arg": "lite", "session_id": "s1",
                "kind": "respondent", "ts": "2026-12-10 10:00:00",
            }])
            proc, result = self._verify(run_dir)
            self.assertEqual(proc.returncode, 2)
            self.assertTrue(any("p001" in p and "不符" in p for p in result["problems"]),
                            result["problems"])
            self.assertTrue(any("没有扇出回执" in w for w in result["warnings"]),
                            "只有登记没有回执的人必须出现在警告里，不能静默")

    def test_null_registration_with_a_receipt_blocks(self) -> None:
        """null = CSV 的 model 列没填 = 未指定。未指定却有实际值就是登记与执行不符。"""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._archive(Path(tmp))
            models = {pid: "model-a" for pid in self.PERSONA_IDS}
            models["p002"] = None
            self._manifest(run_dir, models)
            self._dispatch(run_dir, [{
                "pid": "p002", "model_arg": "model-a", "session_id": "s2",
                "kind": "respondent", "ts": "2026-12-10 10:00:00",
            }])
            proc, result = self._verify(run_dir)
            self.assertEqual(proc.returncode, 2)
            self.assertTrue(any("未指定" in p for p in result["problems"]), result["problems"])

    def test_registration_without_receipt_only_warns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._archive(Path(tmp))
            self._manifest(run_dir, {pid: "model-a" for pid in self.PERSONA_IDS})
            proc, result = self._verify(run_dir)
            self.assertEqual(proc.returncode, 0, result["problems"])
            self.assertTrue(any("没有扇出回执" in w for w in result["warnings"]), result["warnings"])

    def test_dialogue_without_moderator_model_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._archive(Path(tmp))
            self._manifest(run_dir, {pid: "model-a" for pid in self.PERSONA_IDS},
                           dialogue={"guide": "01_brief/guide.json"})
            proc, result = self._verify(run_dir)
            self.assertEqual(proc.returncode, 2)
            self.assertTrue(any("主持人" in p for p in result["problems"]), result["problems"])

    def test_dialogue_with_main_agent_moderator_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._archive(Path(tmp))
            self._manifest(run_dir, {pid: "model-a" for pid in self.PERSONA_IDS},
                           dialogue={"moderator_model": "主代理转发"})
            proc, result = self._verify(run_dir)
            self.assertFalse(any("主持人" in p for p in result["problems"]), result["problems"])

    def test_persona_table_absent_only_warns(self) -> None:
        """附录 A 整段没写 → 只警告：这一关拦的是「表在、列缺」，不是「表不在」。"""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._archive(Path(tmp))
            report = run_dir / "07_report" / "report.md"
            report.write_text(
                report.read_text(encoding="utf-8")
                + "\n| 编号 | 轮次 | 题号 | 回答 |\n|---|---|---|---|\n| p001 | 1 | q1 | 嗯 |\n",
                encoding="utf-8")
            proc, result = self._verify(run_dir)
            self.assertFalse(any("驱动模型" in p for p in result["problems"]),
                             result["problems"])
            self.assertTrue(any("找不到含「编号」+「原型」" in w for w in result["warnings"]),
                            result["warnings"])

    def test_joint_receipt_covers_members(self) -> None:
        """一条 kind=joint 回执按 joint_groups 覆盖全组成员。

        不做这层换算，联合档里每个成员都会被误报「没有回执」——假警告跑几次
        就没人看了，真正的缺口反而被淹掉。
        """
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._archive(Path(tmp))
            self._manifest(
                run_dir, {pid: "model-a" for pid in self.PERSONA_IDS},
                extra={"joint_groups": [{"id": "J001", "members": ["p001", "p002"]}]})
            rows = [{"pid": "J001", "model_arg": "model-a", "session_id": "sJ",
                     "kind": "joint", "ts": "2026-12-10 10:00:00"}]
            rows += [{"pid": pid, "model_arg": "model-a", "session_id": "s" + pid,
                      "kind": "respondent", "ts": "2026-12-10 10:00:00"}
                     for pid in self.PERSONA_IDS[2:]]
            self._dispatch(run_dir, rows)
            proc, result = self._verify(run_dir)
            self.assertEqual(proc.returncode, 0, result["problems"])
            self.assertFalse(any("没有扇出回执" in w for w in result["warnings"]),
                             result["warnings"])

    def test_receipt_without_model_arg_blocks(self) -> None:
        """缺 model_arg 的回执是坏行：记了一笔却没说用了什么，等于没记。"""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._archive(Path(tmp))
            self._manifest(run_dir, {pid: "model-a" for pid in self.PERSONA_IDS})
            self._dispatch(run_dir, [{"pid": "p001", "kind": "respondent",
                                      "session_id": "s1", "ts": "2026-12-10 10:00:00"}])
            proc, result = self._verify(run_dir)
            self.assertEqual(proc.returncode, 2)
            self.assertTrue(any("第 1 行" in p for p in result["problems"]), result["problems"])

    def test_receipt_for_unregistered_pid_warns(self) -> None:
        """日志里有人不在 manifest：不阻断（档案仍可读），但必须可数地说出来。"""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._archive(Path(tmp))
            self._manifest(run_dir, {pid: "model-a" for pid in self.PERSONA_IDS})
            self._dispatch(run_dir, [
                {"pid": "p001", "model_arg": "model-a", "session_id": "s1",
                 "kind": "respondent", "ts": "2026-12-10 10:00:00"},
                {"pid": "p999", "model_arg": "model-a", "session_id": "s9",
                 "kind": "respondent", "ts": "2026-12-10 10:00:00"},
            ])
            proc, result = self._verify(run_dir)
            self.assertEqual(proc.returncode, 0, result["problems"])
            self.assertTrue(any("manifest.models 里没有" in w for w in result["warnings"]),
                            result["warnings"])

    def test_persona_table_prefers_原型_table_over_qa_table(self) -> None:
        """报告里「编号」列不止一张表（附录 C 也有）时，认带「原型」的那张。

        取第一张会把两张表搞混：附录 C 没有「驱动模型」，取错就是假阻断。
        """
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = self._archive(Path(tmp))
            report = run_dir / "07_report" / "report.md"
            report.write_text(
                report.read_text(encoding="utf-8")
                + "\n| 编号 | 轮次 | 题号 | 回答 |\n|---|---|---|---|\n| p001 | 1 | q1 | 嗯 |\n"
                + "\n| 编号 | 原型 | 驱动模型 |\n|---|---|---|\n| p001 | 参数型 | model-a |\n",
                encoding="utf-8")
            proc, result = self._verify(run_dir)
            self.assertFalse(any("驱动模型" in p for p in result["problems"]),
                             result["problems"])


if __name__ == "__main__":
    unittest.main()
