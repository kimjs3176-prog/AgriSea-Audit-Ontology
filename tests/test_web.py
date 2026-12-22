from fastapi.testclient import TestClient

from agrisea.web.app import create_app


def test_web_endpoints(store, settings):
    c = TestClient(create_app(settings, store))
    assert c.get("/").status_code == 200
    assert c.get("/api/stats").json()["meetings"] == 4
    assert c.get("/api/search", params={"q": "오염수"}).json()["count"] >= 1
    s = c.get("/api/meetings/SAMPLE-2025-1014/summary").json()
    assert s["overview"] and s["llm"] is None
    assert c.get("/api/meetings/nope/summary").status_code == 404
    assert c.get("/api/briefing", params={"org": "해양수산부", "format": "md"}).text.startswith("# 국정감사")
    assert c.get("/api/graph").json()["nodes"]
    r = c.post("/api/sparql", json={"query": "SELECT (COUNT(*) AS ?n) WHERE { ?s ?p ?o }"})
    assert int(r.json()["rows"][0][0]) > 100
    bad = c.post("/api/sparql", json={"query": "SELECT * WHERE { SERVICE <http://x> { ?s ?p ?o } }"})
    assert bad.status_code == 400


def test_sessions_overview_and_issue_detail(store, settings):
    c = TestClient(create_app(settings, store))
    sessions = c.get("/api/sessions").json()
    assert sessions and sessions[0]["session_no"] == 430 and sessions[0]["kind"] == "임시회"
    assert c.get("/api/meetings", params={"session": 430}).json()
    assert c.get("/api/meetings", params={"session": 999}).json() == []
    assert c.get("/api/search", params={"q": "쌀값", "session": 430}).json()["count"] >= 1
    assert c.get("/api/search", params={"q": "쌀값", "session": 999}).json()["count"] == 0
    trend = c.get("/api/issue-trend").json()
    assert trend["sessions"] == [430] and trend["issues"]
    ov = c.get("/api/overview").json()
    assert ov["meetings"] and ov["commitments"]
    d = c.get("/api/issues/rice").json()
    assert d["label"] == "쌀·식량안보" and d["count"] > 0 and d["questions"]
    assert c.get("/api/issues/sea").json()["children"]
    assert c.get("/api/issues/nope").status_code == 404
    b = c.get("/api/briefing", params={"org": "해양수산부", "session": 430}).json()
    assert b["filters"]["session"] == 430 and b["counts"]["meetings"] == 1


def test_issue_dialogue_pairs_question_and_answer(store, settings):
    d = TestClient(create_app(settings, store)).get("/api/issues/rice").json()
    assert d["dialogue"]
    t = d["dialogue"][0]
    assert t["turns"][0]["side"] == "q" and t["turns"][0]["speaker"].endswith("위원")
    assert any(x["side"] == "a" for x in t["turns"])


def test_meeting_export_markdown(store, settings):
    c = TestClient(create_app(settings, store))
    r = c.get("/api/meetings/SAMPLE-2025-1014/export.md")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/markdown")
    assert "## 회의록 전문" in r.text and "**" in r.text
    d = c.get("/api/meetings/SAMPLE-2025-1014/export.md", params={"download": 1})
    assert "attachment" in d.headers["content-disposition"]
    assert c.get("/api/meetings/nope/export.md").status_code == 404


def test_meeting_question_targets_endpoint(store, settings, monkeypatch):
    """회의록 화면이 질의 옆에 붙이는 질의 대상: 지식그래프에서 질의마다 갈래와 대상 기관을 돌려준다."""
    monkeypatch.setattr("agrisea.web.app.kg_exists", lambda: False)   # 저장소의 그래프 파일 대신 예시 데이터로 만든다
    c = TestClient(create_app(settings, store))
    t = c.get("/api/meetings/SAMPLE-2025-1014/targets").json()["targets"]
    qs = [u["idx"] for u in c.get("/api/meetings/SAMPLE-2025-1014").json()["utterances"] if u["is_question"]]
    assert qs and sorted(int(k) for k in t) == sorted(qs)   # 질의마다 하나, 질의 아닌 발언은 없다
    assert all(v["kind"] in ("agency", "procedural", "expert", "deliberation") for v in t.values())
    assert any(v["orgs"] for v in t.values())
    assert c.get("/api/meetings/nope/targets").status_code == 404
    # 배포마다 고정인 지식그래프 결과라 CDN이 담아 두게 한다(브라우저는 매번 다시 확인)
    cc = c.get("/api/meetings/SAMPLE-2025-1014/targets").headers["cache-control"]
    assert "s-maxage=86400" in cc and "max-age=0" in cc
    html = c.get("/").text
    assert "function targetChip" in html and "/targets`" in html
    # 칩을 누르면 같은 대상 질의만 거른다(거르기 상태는 회의록 거르기와 함께 풀린다)
    for marker in ("function setQTarget", "function matchQTarget", 'class="qtbar"', "target: \"\"",
                   "function qTargetSummary", 'class="qtsum"',
                   # 거른 회의록은 주소(#/meetings/회의ID?q=org:기관)로 나누고 그 주소로 다시 연다
                   "function openQTarget", "function qTargetHash", 'get("q")'):
        assert marker in html, marker


def test_index_has_flow_graph_and_transcript_tools(store, settings):
    """대시보드 관계 흐름도(기본)·3D 전환, 회의록 발언자 거르기·안건 이동·발언 흐름 미니맵."""
    html = TestClient(create_app(settings, store)).get("/").text
    for marker in ('id="netFlow"', 'id="netMode"', 'id="tSpeaker"', 'id="tAgenda"', 'id="tFlow"',
                   "function flowRender", "function jumpToUtt"):
        assert marker in html, marker


def test_index_has_no_governance_display(store, settings):
    """운영 관문(위험평가·경로배정·결정 원장·평가 데이터·정책)은 화면에 표시하지 않고 API로만 제공한다."""
    html = TestClient(create_app(settings, store)).get("/").text
    for marker in ('data-tab="gov"', "govFlow", "govChip", "govchip", "fugov", "/api/governance"):
        assert marker not in html, marker


def test_sparql_blocks_service_even_when_glued_to_a_number(store, settings):
    """SERVICE 는 서버가 외부 주소로 요청을 보내게 하므로 어떤 모양으로 써도 막는다.

    예전 검사(\\bSERVICE\\b)는 '1SERVICE'처럼 숫자를 붙이면 통과했고, pyoxigraph 는 이를 SERVICE 로 실행했다.
    """
    c = TestClient(create_app(settings, store))
    pre = "PREFIX ag: <https://w3id.org/agrisea/ontology#> "
    for q in (pre + "SELECT * WHERE { ?u ag:orderIndex 1SERVICE <http://127.0.0.1:9/x> { ?a ?b ?c } }",
              pre + "select * where { ?u ag:orderIndex 2service <http://127.0.0.1:9/x> { ?a ?b ?c } }",
              "SELECT * WHERE { SeRvIcE <http://127.0.0.1:9/x> { ?s ?p ?o } }",
              "SELECT * WHERE { ?s ?p ?o } 1INSERT"):
        r = c.post("/api/sparql", json={"query": q})
        assert r.status_code == 400 and "읽기 전용" in r.json()["detail"], q
    # 정상 질의는 그대로: 'add'·'load'가 이름 속에 든 변수, 기본 질의 예시 전부
    ok = c.post("/api/sparql", json={"query": "SELECT ?address ?download WHERE { ?address ?p ?download } LIMIT 1"})
    assert ok.status_code == 200
    for preset in c.get("/api/sparql/presets").json().values():
        q = preset["query"] if isinstance(preset, dict) else preset
        assert c.post("/api/sparql", json={"query": q}).status_code == 200


def test_index_has_no_support_program_sections(store, settings):
    """대시보드·쟁점 상세·국감 브리핑·데이터 현황에서 지원사업 공고 섹션을 뺐다."""
    html = TestClient(create_app(settings, store)).get("/").text
    for marker in ('id="progDash"', "function progList", "function progCard", "/api/programs/overview",
                   '"pg", `지원사업 공고', '["지원사업 공고"'):
        assert marker not in html, marker


def test_index_has_no_ontology_wording(store, settings):
    """화면 문구에는 '온톨로지' 대신 '지식그래프'를 쓴다. 공유 주소는 #/kg(예전 #/ontology 도 열림)."""
    html = TestClient(create_app(settings, store)).get("/").text
    assert "온톨로지" not in html
    assert '<button data-tab="ontology">지식그래프</button>' in html
    assert 'if(tab === "kg") tab = "ontology"' in html and 'setHash("kg/"' in html


def test_index_handlers_and_tooltips_do_not_run_data_as_code(store, settings):
    """회의록·API·주소창 해시에서 온 값을 onclick JS 문자열에 넣을 때 esc만 쓰면 &#39; 가 속성에서 ' 로 풀려
    문자열을 벗어난다(#/kg/…issue/x'+alert(1)+' 같은 링크). 툴팁도 data-tip을 그대로 innerHTML에 넣으면 안 된다."""
    import re
    html = TestClient(create_app(settings, store)).get("/").text
    assert "const jsq = s => esc(JSON.stringify(" in html
    assert not re.search(r"'\$\{esc\(", html)                      # onclick="fn('${esc(x)}')" 형태가 남지 않게
    assert "decodeURIComponent('${encodeURIComponent(" not in html  # encodeURIComponent 는 ' 를 그대로 둔다
    assert "tip.innerHTML = t.dataset.tip" not in html
    assert 'tip.innerHTML = esc(t.dataset.tip).replace(/&lt;(\\/?b|br)&gt;/g, "<$1>")' in html
    assert 'const dot = d => esc(d || "")' in html
    assert "${safeUrl(m.pdf_url) ?" in html


def test_admin_collect_params_cannot_override_api_key_or_paging(store, settings, monkeypatch):
    """직접 수집의 params 는 국회 API 거르기 인자만: 인증키·쪽 번호·파이썬 인자를 바꿔 쓰지 못한다."""
    import agrisea.pipeline as pipeline
    seen = {}

    def fake_collect(store, settings, params, progress=print, **kw):
        seen.update(params)
        return []

    monkeypatch.setattr(pipeline, "collect", fake_collect)
    c = TestClient(create_app(settings, store))
    r = c.post("/api/admin/collect", json={"date": "2026-09-01", "params": {
        "KEY": "attacker", "Type": "xml", "pIndex": "9", "pSize": "100000", "p_size": "1", "CMIT_NM": "농해수위"}})
    assert r.status_code == 200
    assert seen == {"DAE_NUM": "22", "CMIT_NM": "농해수위", "CONF_DATE": "2026-09-01"}
    assert c.post("/api/admin/collect", json={"date": "2026-09-01", "params": "KEY=x"}).status_code == 400


def test_security_headers_and_param_bounds(store, settings):
    c = TestClient(create_app(settings, store))
    assert c.get("/").headers["x-content-type-options"] == "nosniff"
    assert c.get("/api/stats").headers["x-content-type-options"] == "nosniff"
    # 중계는 json·xml 형식만(공공데이터포털 오류 페이지가 임의 값을 되비추지 않게)
    assert c.get("/api/kstartup", params={"returnType": "<script>"}).status_code == 422
    # 음수 개수는 SPARQL 문법 오류(500) 대신 입력 오류
    assert c.get("/api/ontology/instances", params={"cls": "https://w3id.org/agrisea/ontology#Meeting",
                                                    "limit": -1}).status_code == 422


def test_detail_views_ignore_stale_responses(store, settings):
    """회의·쟁점을 빠르게 연달아 고르면 늦게 온 앞선 응답이 새 선택을 덮어쓰지 않는다(최신 요청 번호만 그림).
    브라우저 재현: 첫 응답을 늦추고 57590→57571을 고르면 고치기 전에는 주소는 57571인데 57590 내용이 보였다."""
    import re
    html = TestClient(create_app(settings, store)).get("/").text
    for fn, key, box in (("showMeeting", "meeting", "mDetail"), ("showIssue", "issue", "iDetail")):
        body = re.search(rf"async function {fn}\(.*?\n}}\n", html, re.S).group(0)
        assert f"const tok = ++seq.{key};" in body
        first_render = body.index(f'$("#{box}").innerHTML = `\n')   # 본문 그리기(오류 안내 한 줄은 제외)
        assert body.index(f"if(tok !== seq.{key}) return;") < first_render


def test_list_items_are_keyboard_accessible(store, settings):
    """회의·의원·이행 추적·쟁점 목록, 쟁점 표 행, 지식그래프 클래스·검색 결과는 마우스로만 고를 수 있었다(WCAG 2.1.1).
    Tab으로 포커스를 받고(tabindex), Enter·Space로 열리게(role=button + 공통 키 처리) 한다."""
    html = TestClient(create_app(settings, store)).get("/").text
    for marker in ('<div class="item ${m.id === selMeeting ? "sel" : ""}" tabindex="0" role="button"',
                   '<div class="item withava ${r.name === mbState.sel ? "sel" : ""}" tabindex="0" role="button"',
                   '<div class="item fuitem ${x.id === fuState.sel ? "sel" : ""}" tabindex="0" role="button"',
                   '<th class="rowh" tabindex="0" role="button"', '<div class="ot-row" tabindex="0" role="button"',
                   '<div class="item" tabindex="0" role="button" onclick="showEntity('):
        assert marker in html, marker
    # Shared handler supports both HTML and SVG; native controls retain browser behavior.
    assert 't instanceof Element' in html
    assert """matches('[role="button"][tabindex="0"]:not(button):not(a):not(input)')""" in html
    assert 'e.key !== "Enter" && e.key !== " "' in html
    assert 'if(e.repeat) return;' in html
    assert 'if(e.key === "Enter") activateCustom(t);' in html
    assert 'else spaceTarget = t;' in html
    assert 'document.addEventListener("keyup"' in html
    assert 't === e.target && t.isConnected && document.activeElement === t' in html
    assert 'document.addEventListener("focusout"' in html
    assert 'new MouseEvent("click", {bubbles:true, cancelable:true' in html


def test_flow_graph_has_equivalent_accessible_navigation(store, settings):
    """Keep SVG nodes keyboard reachable and expose equivalent native buttons and relationship counts."""
    html = TestClient(create_app(settings, store)).get("/").text
    assert 'class="fnode" data-id="${esc(n.id)}" tabindex="0" role="button"' in html
    assert 'role="group" aria-label="${esc(spec.aria || "관계 흐름도")}"' in html
    assert 'g.onkeydown = e =>' not in html
    assert 'alt.className = "graph-access"' in html
    assert 'button.addEventListener("click", () => spec.onPick && spec.onPick(n))' in html
    assert '[...n.ins, ...n.outs].map' in html
    assert 'alt.open = oldAlt.open' in html
    assert '(target || summary).focus({preventScroll:true})' in html
    assert "this.setAttribute('aria-expanded', String(this.classList.toggle('open')))" in html
    assert '--member: var(--spk-member-ink); --member-weak: var(--spk-member-weak);' in html


def test_in_app_navigation_adds_history_entries(store, settings):
    """앱 안 이동은 history.pushState 로 기록을 남겨 뒤로 가기가 앞 화면으로 돌아온다(예전엔 replaceState 뿐이라
    뒤로 가기가 앱을 벗어났다). 주소에서 다시 그리는 동안은 기록을 늘리지 않고, 깨진 주소는 대시보드로 연다."""
    import re
    html = TestClient(create_app(settings, store)).get("/").text
    body = re.search(r"function setHash\(h, replace = false\)\{.*?\n\}\n", html, re.S).group(0)
    assert "history.pushState(null, \"\", nh)" in body and "routing || now - lastPush < 400" in body
    route = re.search(r"function routeFromHash\(\)\{.*?\n\}\n", html, re.S).group(0)
    assert "try{ path = decodeURIComponent(path) }catch(e){ path = \"\" }" in route
    assert 'addEventListener("hashchange", () => { if(!routeFromHash())' in html


def test_index_readability_settings(store, settings):
    """긴 글 가독성: 한국어 낱말 단위 줄바꿈, 본문 글자 크기 고르기(보통·크게·아주 크게, 이 브라우저에 기억)."""
    html = TestClient(create_app(settings, store)).get("/").text
    assert "word-break:keep-all" in html.split("<body")[0]
    for v in ('data-read=""', 'data-read="l"', 'data-read="xl"'):
        assert v in html
    assert 'aria-label="본문 글자 크기"' in html and "agrisea-read" in html
    assert ':root[data-read="xl"]{--read-size:' in html


def test_net_mode_toggle_state_and_copy(store, settings):
    """관계 흐름 보기 전환: 단추에 눌림 상태(aria-pressed)를 주고, 흐름도로 돌아오면 처음과 같은 설명 문장."""
    html = TestClient(create_app(settings, store)).get("/").text
    assert 'id="netMode" role="group"' in html and 'aria-pressed="true" data-k="flow"' in html
    assert 'b.setAttribute("aria-pressed"' in html
    assert "const NET_FLOW_SUB = $(\"#netSub\").innerHTML;" in html and "많습니다, 항목에" not in html


def test_readme_documents_meeting_targets(store, settings):
    """README가 안내하는 질의 대상 API와 회의록 공유 주소가 실제 경로·화면과 맞는다."""
    from pathlib import Path
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    assert "/api/meetings/{회의ID}/targets" in readme and "#/meetings/회의ID?q=org:기관" in readme
    app = create_app(settings, store)
    assert any(getattr(r, "path", "") == "/api/meetings/{meeting_id}/targets" for r in app.routes)
    assert 'get("q")' in TestClient(app).get("/").text


def test_meeting_summary_upgrades_old_cache_and_marks_missing_body(store, settings):
    from agrisea.analysis import MEETING_SUMMARY_VERSION

    mid = "SAMPLE-2025-1014"
    store.save_summary(mid, "rule", {"key_point_items": [], "overview": "old summary"})
    c = TestClient(create_app(settings, store))
    s = c.get("/api/meetings/" + mid + "/summary").json()
    assert s["summary_version"] == MEETING_SUMMARY_VERSION
    assert s["key_point_items"][0]["source_idx"] is not None
    assert store.summary(mid, "rule")["summary_version"] == MEETING_SUMMARY_VERSION

    pending = {**store.meeting(mid), "meeting_id": "PENDING-TEST", "text_status": "pending"}
    store.upsert_meeting(pending)
    s = c.get("/api/meetings/PENDING-TEST/summary").json()
    assert s["coverage"]["has_text"] is False
    assert s["qa_highlights"] == s["commitments"] == []
    assert store.summary("PENDING-TEST", "rule") is None


def test_index_conditions_are_shareable_by_address(store, settings):
    """검색·브리핑·이행 추적에서 고른 조건과 회기가 주소에 남고, 그 주소로 같은 화면이 열린다."""
    html = TestClient(create_app(settings, store)).get("/").text
    for marker in ('setHash("search" + hashQuery(', 'setHash("brief" + briefShown)', 'const fuHash = id =>',
                   'if(screen[0] === "search")', 'if(screen[0] === "brief")', 'if(screen[0] === "followups")',
                   "applyHashSession(query)"):
        assert marker in html, marker
    # 조건은 디코딩 전 주소에서 읽는다(검색어에 든 %·& 가 다른 조건으로 풀리지 않게)
    assert html.index("new URLSearchParams(qAt") < html.index("path = decodeURIComponent(path)")


def test_followup_states_have_distinct_colors(store, settings):
    """이행 추적 막대에서 상태마다 색이 달라야 한다(이행 보고와 진행 중이 같은 파랑이던 문제)."""
    import re
    html = TestClient(create_app(settings, store)).get("/").text
    colors = re.findall(r'"(var\(--[\w-]+\))"', re.search(r"const FU_COLOR = \{(.*?)\}", html).group(1))
    assert len(colors) == 6 and len(set(colors)) == 6
