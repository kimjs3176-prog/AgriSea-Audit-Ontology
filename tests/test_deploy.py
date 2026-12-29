import importlib
import sys

from fastapi.testclient import TestClient

from agrisea.config import Settings
from agrisea.store import Store
from agrisea.web.app import create_app


def test_admin_endpoints_open_on_serverless(tmp_path):
    s = Settings(api_key="K", data_dir=tmp_path, serverless=True)
    c = TestClient(create_app(s, Store(":memory:")))
    r = c.post("/api/admin/sample")
    assert r.status_code == 200 and r.json()["utterances"] > 0
    # 배치 본문 처리: 대기 건이 없으면 0
    assert c.post("/api/admin/fetch-minutes?limit=2").json() == {"parsed": 0, "pending": 0, "log": []}
    assert c.get("/api/stats").json()["serverless"]


def test_vercel_entrypoint_uses_tmp_and_seed(tmp_path, monkeypatch):
    """VERCEL 환경변수가 있으면 /tmp 계열 경로를 쓰고, 초기 DB가 있으면 복사한다."""
    import agrisea.config as config
    from agrisea import pipeline

    import gzip
    raw = tmp_path / "seed.sqlite3"
    src = Store(raw)
    pipeline.load_sample(src)
    src.conn.close()
    seed = tmp_path / "seed.sqlite3.gz"
    seed.write_bytes(gzip.compress(raw.read_bytes()))

    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("AGRISEA_DATA_DIR", str(tmp_path / "run"))
    monkeypatch.setattr(config, "SEED_DB", seed)
    monkeypatch.setattr(config, "IS_SERVERLESS", True)
    monkeypatch.setattr(config.Settings, "serverless", True)
    sys.modules.pop("api.index", None)
    mod = importlib.import_module("api.index")
    c = TestClient(mod.app)
    st = c.get("/api/stats").json()
    assert st["storage"] == "seed" and st["meetings"] == 4
    assert (tmp_path / "run" / "agrisea.sqlite3").exists()


def test_health_endpoint(store, settings):
    c = TestClient(create_app(settings, store))
    h = c.get("/api/health").json()
    assert h["ok"] and h["static_index"] and "sqlite" in h and h["fts"] in (True, False)


def test_unwritable_data_dir_falls_back_to_memory(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")  # 디렉터리 자리에 파일 → mkdir 실패
    s = Settings(api_key="", data_dir=blocker / "sub", serverless=True)
    c = TestClient(create_app(s))
    h = c.get("/api/health").json()
    assert not h["ok"] and h["storage"] == "memory" and h["startup_error"]
    assert c.get("/").status_code == 200


def test_export_seed_roundtrip(tmp_path, monkeypatch):
    """초기 데이터 내보내기: 가상 예시 제외, 내용이 같으면 다시 쓰지 않음, 풀어서 열면 검색 동작."""
    import agrisea.config as config
    from agrisea import pipeline

    monkeypatch.setattr(config, "SEED_DB", tmp_path / "data" / "seed.sqlite3.gz")
    monkeypatch.setattr(config, "SEED_META", tmp_path / "data" / "seed.meta.json")
    import agrisea.ontology as ontology
    monkeypatch.setattr(ontology, "KG_PATH", tmp_path / "data" / "kg.nq.gz")
    legacy = tmp_path / "data" / "kg.nt.gz"  # 예전 형식 파일은 내보내기 때 지운다(실제 저장소 파일은 건드리지 않게 바꿔 둠)
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_bytes(b"")
    monkeypatch.setattr(ontology, "LEGACY_KG_PATH", legacy)
    s = Store(tmp_path / "work.sqlite3")
    pipeline.load_sample(s)
    with s.tx() as c:  # 예시 1건을 실제 수집 데이터처럼 표시
        c.execute("UPDATE meetings SET is_sample=0 WHERE id='SAMPLE-2025-1014'")

    meta = pipeline.export_seed(s)
    assert meta["changed"] and meta["meetings"] == 1
    assert pipeline.export_seed(s)["changed"] is False

    run = Settings(api_key="", data_dir=tmp_path / "run", serverless=True)
    assert pipeline.seed_store(run)
    restored = Store(run.db_path, fts=False)
    assert restored.stats()["meetings"] == 1 and restored.stats()["samples"] == 0
    # 사전 계산 결과(요약·집계·지식그래프)가 함께 실림
    assert restored.summary("SAMPLE-2025-1014", "rule")["key_issues"]
    assert {o["name"] for o in restored.kv_get("orgs") if o["mentions"]} >= {"농림축산식품부"}
    assert (tmp_path / "data" / "kg.nq.gz").exists() and meta["kg_triples"] > 0
    assert meta["kg_inferred"] > 0 and not legacy.exists()
    from agrisea.ontology import kg_from_file, run_sparql
    kg = kg_from_file(tmp_path / "data" / "kg.nq.gz")
    n = run_sparql(kg, "SELECT (COUNT(*) AS ?n) WHERE { ?s ?p ?o }")["rows"][0][0]
    assert int(n) == meta["kg_triples"]
    assert restored.kv_get("ontology")["inferred"] == meta["kg_inferred"]
    assert restored.search("시장격리")
    # 인덱스 없이 만든 DB를 FTS 모드로 열면 인덱스를 다시 채움
    restored.conn.close()
    assert Store(run.db_path, fts=True).search("시장격리")


def test_minutes_text_endpoint_validates_id(store, settings, monkeypatch):
    import agrisea.pipeline as pipeline
    seen = {}

    def fake_download(url, dest, name, http=None):
        seen["url"] = url
        return "◯위원장 홍길동 개의하겠습니다."

    monkeypatch.setattr(pipeline, "download_minutes_text", fake_download)
    c = TestClient(create_app(settings, store))
    r = c.get("/api/minutes-text", params={"id": "52457"})
    assert r.status_code == 200 and "홍길동" in r.text
    assert seen["url"].endswith("pdf.do?id=52457") and "record.assembly.go.kr" in seen["url"]
    assert c.get("/api/minutes-text", params={"id": "http://evil"}).status_code == 422


def test_fetch_minutes_uses_proxy(settings, monkeypatch):
    from agrisea import pipeline
    from agrisea.store import Store

    s = Store(":memory:")
    s.upsert_meeting({"meeting_id": "52457", "title": "제22대 제418회 제4차 농림축산식품해양수산위원회",
                      "date": "2024-10-07", "agendas": [],
                      "pdf_url": "https://record.assembly.go.kr/assembly/viewer/minutes/download/pdf.do?id=52457"})
    calls = []

    class Resp:
        text = "◯위원장 홍길동 개의하겠습니다.\n◯김가람 위원 쌀값 대책은 무엇입니까?"

        def raise_for_status(self):
            pass

    class Http:
        def get(self, url, params=None, timeout=None):
            calls.append((url, params))
            return Resp()

    monkeypatch.setenv("AGRISEA_MINUTES_PROXY", "https://proxy.example/api/minutes-text")
    monkeypatch.setattr(pipeline.requests, "Session", lambda: Http())
    assert pipeline.fetch_minutes(s, settings, progress=lambda m: None) == 1
    assert calls == [("https://proxy.example/api/minutes-text", {"id": "52457"})]
    assert len(s.utterances(meeting_id="52457")) == 2


def test_sample_data_never_mixes_into_real_minutes(tmp_path):
    s = Store(":memory:")
    c = TestClient(create_app(Settings(api_key="K", data_dir=tmp_path, serverless=True), s))
    assert c.post("/api/admin/sample").status_code == 200       # 빈 환경의 시연용은 허용
    s.conn.execute("UPDATE meetings SET is_sample=0 WHERE id=(SELECT MIN(id) FROM meetings)")
    before = c.get("/api/stats").json()
    r = c.post("/api/admin/sample")                              # 실제 회의록이 있으면 거부
    assert r.status_code == 409 and c.get("/api/stats").json() == before


def test_refresh_workflow_recomputes_even_if_collection_fails_on_push():
    """규칙 변경(push)으로 돈 자동 수집은 국회 API가 막혀도 사전 계산·커밋까지 이어 간다.

    예전에는 수집 단계가 실패하면 실행이 멈춰, 병합한 분석 규칙이 다음 수집 성공 때까지 반영되지 않았다.
    """
    import re
    from pathlib import Path
    wf = (Path(__file__).resolve().parent.parent / ".github/workflows/refresh-data.yml").read_text(encoding="utf-8")
    step = re.search(r"- name: 수집\n(.*?)\n      - name:", wf, re.S).group(1)
    assert "id: collect" in step
    assert "continue-on-error: ${{ github.event_name == 'push' }}" in step
    # 사전 계산·커밋 단계는 수집 결과로 막지 않는다(별도 if 조건 없음)
    for name in ("사전 계산(요약·집계·지식그래프) 및 초기 데이터 내보내기", "커밋"):
        block = re.search(rf"- name: {re.escape(name)}\n(.*?)\n      - name:", wf, re.S).group(1)
        assert "\n        if:" not in block, name


def test_test_workflow_runs_pytest_on_pull_requests():
    """PR마다 pytest 를 돌리는 검사가 있어야 자동 병합이 테스트 결과를 근거로 삼는다."""
    from pathlib import Path
    wf = (Path(__file__).resolve().parent.parent / ".github/workflows/test.yml").read_text(encoding="utf-8")
    assert "pull_request:" in wf and "python -m pytest -q" in wf
    assert "requirements-dev.txt" in wf
    assert 'python-version: "3.12"' in wf   # .python-version 과 같은 버전


def test_download_minutes_text_only_fetches_assembly_hosts(tmp_path):
    """회의록 주소(API 응답)와 뷰어 페이지 속 PDF 링크는 국회 사이트만 따라간다(SSRF·끝없는 되따라가기 방지)."""
    import pytest
    from agrisea import pipeline

    pages = {
        "https://record.assembly.go.kr/viewer?id=1": "<a href='http://169.254.169.254/latest/x.pdf'>pdf</a>",
        "https://record.assembly.go.kr/viewer?id=2": "<a href='https://record.assembly.go.kr/viewer/b.pdf'>pdf</a>",
        "https://record.assembly.go.kr/viewer/b.pdf": "<a href='https://record.assembly.go.kr/viewer/c.pdf'>본문</a>",
    }
    calls = []

    class Resp:
        def __init__(self, text):
            self.text, self.content = text, text.encode()

        def raise_for_status(self):
            pass

    class Http:
        def get(self, url, timeout=None):
            calls.append(url)
            return Resp(pages.get(url, "◯위원장 홍길동 개의하겠습니다."))

    for bad in ("http://169.254.169.254/latest/meta-data", "file:///etc/passwd", "https://evil.example/a.pdf",
                "https://record.assembly.go.kr.evil.example/a.pdf", "https://evil.example\\@record.assembly.go.kr/a.pdf",
                "https://u@record.assembly.go.kr/a.pdf"):
        with pytest.raises(ValueError):
            pipeline.download_minutes_text(bad, tmp_path, "x", Http())
    assert calls == []
    # 외부 호스트를 가리키는 링크는 따라가지 않고 페이지 글을 쓴다
    pipeline.download_minutes_text("https://record.assembly.go.kr/viewer?id=1", tmp_path, "x", Http())
    assert calls == ["https://record.assembly.go.kr/viewer?id=1"]
    # 국회 사이트 링크는 한 번만 따라간다
    calls.clear()
    pipeline.download_minutes_text("https://record.assembly.go.kr/viewer?id=2", tmp_path, "x", Http())
    assert calls == ["https://record.assembly.go.kr/viewer?id=2", "https://record.assembly.go.kr/viewer/b.pdf"]


def test_refresh_workflow_runs_monthly():
    """자동 수집은 매월 1일 한 번. 2~5일 예약은 그달 수집이 실패했을 때의 재시도이고, 화면 안내와 시각이 같아야 한다."""
    import re
    from pathlib import Path
    from agrisea.coverage import REFRESH_SCHEDULE
    wf = (Path(__file__).resolve().parent.parent / ".github/workflows/refresh-data.yml").read_text(encoding="utf-8")
    assert re.findall(r'- cron: "([^"]+)"', wf) == ["47 0 1-5 * *"]   # UTC 00:47 = 09:47 KST
    assert REFRESH_SCHEDULE == "매월 1일 09:47"
    assert "event=schedule&status=success" in wf and "actions: read" in wf
