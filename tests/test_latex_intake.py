"""LaTeX 工程入口宿主层（api/host/latex_intake.py）+ /api/agent 分流。

锁定：
- 多候选 file → status → question + done[awaiting]，不提前生成预览。
- 场景 A 选定主文件后发解析/生成进度，再交付 .docx 指针；终态恰好一次。
- 多候选：question 结构同 dsh（id/header/question/options/multi_select），首项「（推荐）」。
- 回传：answers 选中项（含「（推荐）」后缀 / 自定义）→ 直接出报告，不再问。
- 单 .tex 在 uploads 根：挪进独立目录，不把其它上传件扫成同一工程。
- 文件夹：必须绝对路径 + 存在 + 条目上限。
- server：LaTeX 源不启 Auth 任务（识别不占额度），不进 agent_loop。
"""
from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import earlyz.latex.project as lp  # noqa: E402
from host import latex_intake as li  # noqa: E402

DOC = "\\documentclass{%s}\n\\begin{document}\n%s\n\\end{document}\n"


@pytest.fixture(autouse=True)
def _no_tex(monkeypatch):
    monkeypatch.setattr(lp, "find_tex_tool", lambda name="kpsewhich": None)


def _w(p: Path, text: str) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _zip(path: Path, entries: dict) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return path


def _two_docs_zip(uploads: Path) -> Path:
    return _zip(uploads / "ab12cd34_proj.zip", {
        "proj/main.tex": DOC % ("article", "\\input{sec}"),
        "proj/sec.tex": "\\section{A}",
        "proj/poster.tex": DOC % ("beamer", "x"),
    })


def _types(evs):
    return [e["type"] for e in evs]


def _assert_converted(evs):
    # 保留进度和终态顺序的严格检查，同时验证真实生成的 Word 文件。
    assert _types(evs) == ["file", "status", "status", "status", "file", "delta", "done"]
    done = evs[-1]
    assert done["success"] is True and not done.get("awaiting_answer")
    result = Path(done["file_path"])
    assert result.suffix == ".docx" and result.is_file()
    assert evs[-3]["file_path"] == str(result)
    with zipfile.ZipFile(result) as z:
        assert "[Content_Types].xml" in z.namelist()
        assert "word/document.xml" in z.namelist()
    return done


def test_multi_candidate_asks_dsh_shaped_question(tmp_path):
    uploads = tmp_path / "uploads"
    zp = _two_docs_zip(uploads.mkdir() or uploads)
    evs = list(li.intake_events(zp, uploads=uploads))
    assert _types(evs) == ["file", "status", "question", "done"]
    q = evs[2]
    assert q["key"].startswith("latex_main:")
    (item,) = q["questions"]
    assert item["id"] == "latex_main" and item["multi_select"] is False
    labels = [o["label"] for o in item["options"]]
    assert labels[0] == "main.tex（推荐）"          # R 规则：main.tex 优先 + 推荐后缀
    assert "poster.tex" in labels
    done = evs[-1]
    assert done["awaiting_answer"] is True and "file_path" not in done


def test_answer_with_recommended_suffix_yields_report(tmp_path):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    zp = _two_docs_zip(uploads)
    ans = json.dumps({"key": "latex_main:x", "answers": [{"id": "latex_main", "selected": ["main.tex（推荐）"]}]})
    evs = list(li.intake_events(zp, uploads=uploads, answers_raw=ans))
    done = _assert_converted(evs)
    assert "主文件：`main.tex`" in evs[-2]["text"]
    assert done["latex"]["main"] == "main.tex"


def test_custom_answer_and_unknown_pick(tmp_path):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    zp = _two_docs_zip(uploads)
    ok = json.dumps({"answers": [{"id": "latex_main", "selected": [], "custom": "poster.tex"}]})
    evs = list(li.intake_events(zp, uploads=uploads, answers_raw=ok))
    assert evs[-1]["latex"]["main"] == "poster.tex"
    # 候选外的路径（含穿越企图）→ 用户可读 error，不读任意文件
    bad = json.dumps({"answers": [{"id": "latex_main", "selected": ["../../etc/passwd"]}]})
    evs = list(li.intake_events(zp, uploads=uploads, answers_raw=bad))
    assert _types(evs)[-2:] == ["error", "done"] and evs[-1]["success"] is False


def test_zip_rezipped_same_workdir(tmp_path):
    """续答轮同一上传包复用同一解包目录（不堆新目录）。"""
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    zp = _two_docs_zip(uploads)
    list(li.intake_events(zp, uploads=uploads))
    list(li.intake_events(zp, uploads=uploads, answers_raw=json.dumps(
        {"answers": [{"id": "latex_main", "selected": ["main.tex"]}]})))
    work = uploads / "latex_projects"
    assert [p.name for p in work.iterdir()] == ["ab12cd34"]


def test_single_tex_in_uploads_root_is_isolated(tmp_path):
    uploads = tmp_path / "uploads"
    _w(uploads / "11112222_paper.tex", DOC % ("article", "x"))
    _w(uploads / "33334444_other.tex", DOC % ("report", "y"))   # 别人的上传件，不能被扫进来
    evs = list(li.intake_events(uploads / "11112222_paper.tex", uploads=uploads))
    _assert_converted(evs)
    moved = Path(evs[0]["file_path"])
    assert moved.name == "paper.tex" and moved.parent != uploads
    assert evs[-1]["latex"]["main"] == "paper.tex"


def test_garbage_answers_are_ignored(tmp_path):
    assert li.parse_answers("not json") == {}
    assert li.parse_answers(json.dumps({"answers": [1, {"id": 3}, {"id": "a", "selected": [1, "x"]}]})) == {
        "a": {"selected": ["x"], "custom": ""}}


def test_validate_folder(tmp_path, monkeypatch):
    with pytest.raises(lp.ProjectError):
        li.validate_folder("relative/dir")
    with pytest.raises(lp.ProjectError):
        li.validate_folder(str(tmp_path / "nope"))
    d = tmp_path / "proj"
    _w(d / "main.tex", DOC % ("article", "x"))
    assert li.validate_folder(str(d)) == d
    monkeypatch.setattr(lp, "MAX_FILES", 3)
    for i in range(5):
        _w(d / f"f{i}.tex", "x")
    with pytest.raises(lp.ProjectError, match="超过"):
        li.validate_folder(str(d))


def test_is_latex_source(tmp_path):
    assert li.is_latex_source(tmp_path)
    assert li.is_latex_source("a.ZIP") and li.is_latex_source("b.tex")
    assert not li.is_latex_source("c.docx") and not li.is_latex_source(None)


# ── server 分流 ─────────────────────────────────────────────────────


def _handler(monkeypatch, tmp_path):
    import server

    monkeypatch.setattr(server, "UPLOADS", tmp_path / "uploads")
    (tmp_path / "uploads").mkdir(exist_ok=True)
    h = object.__new__(server.Handler)
    h.headers = {"Authorization": "Bearer t"}
    events: list = []
    h._sse_start = lambda: None
    h._sse_send = lambda e: events.append(e)

    def _boom(*_a, **_k):
        raise AssertionError("LaTeX 工程识别不能启动 Auth 任务（不占额度）")

    h._start_llm_task = _boom
    h._finish_llm_task = _boom
    import agent_loop

    monkeypatch.setattr(agent_loop, "run_agent_stream", _boom)
    return h, events


def test_server_routes_folder_without_llm_task(monkeypatch, tmp_path):
    h, events = _handler(monkeypatch, tmp_path)
    d = tmp_path / "proj"
    _w(d / "main.tex", DOC % ("article", "x"))
    body = json.dumps({"message": "", "folder_path": str(d)}).encode()
    h._handle_agent_stream(body, "application/json")
    _assert_converted(events)
    assert events[0]["file_path"] == str(d)


def test_server_followup_answer_via_file_path_dir(monkeypatch, tmp_path):
    """续答轮：file_path 指回文件夹 + answers → 报告（同走 validate_folder）。"""
    h, events = _handler(monkeypatch, tmp_path)
    d = tmp_path / "proj"
    _w(d / "main.tex", DOC % ("article", "x"))
    _w(d / "poster.tex", DOC % ("beamer", "y"))
    body = json.dumps({"message": "主文件：poster.tex", "file_path": str(d),
                       "answers": {"key": "k", "answers": [{"id": "latex_main", "selected": ["poster.tex"]}]}}).encode()
    h._handle_agent_stream(body, "application/json")
    assert events[-1]["latex"]["main"] == "poster.tex"


def test_folder_with_only_zip_says_upload_zip(tmp_path):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    d = tmp_path / "Elsevier"
    _zip(d.mkdir() or d / "els-cas-templates.zip", {"a/main.tex": DOC % ("article", "x")})
    evs = list(li.intake_events(d, uploads=uploads))
    assert _types(evs)[-2:] == ["error", "done"]
    assert "els-cas-templates.zip" in evs[-2]["message"] and "直接上传压缩包" in evs[-2]["message"]


def test_server_bad_folder_is_readable_error(monkeypatch, tmp_path):
    h, events = _handler(monkeypatch, tmp_path)
    body = json.dumps({"message": "", "folder_path": "relative/x"}).encode()
    h._handle_agent_stream(body, "application/json")
    assert _types(events) == ["error", "done"] and events[-1]["success"] is False
