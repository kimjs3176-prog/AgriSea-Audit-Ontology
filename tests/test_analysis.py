from agrisea.analysis import briefing, briefing_markdown, issue_overview, summarize_meeting
from agrisea.nlp import extractive_summary, tokenize


def test_tokenize_strips_josa_and_keeps_domain_terms():
    toks = tokenize("쌀값이 떨어지고 수산물 소비가 위축되었습니다")
    assert "쌀값" in toks and "수산물 소비" in toks


def test_extractive_summary_keeps_order():
    text = "첫 문장은 인사입니다. 쌀값 폭락으로 농가소득이 20% 줄었습니다. 날씨가 좋습니다. 양곡관리법 개정이 필요합니다."
    out = extractive_summary(text, 2)
    assert out == ["쌀값 폭락으로 농가소득이 20% 줄었습니다.", "양곡관리법 개정이 필요합니다."]


def test_store_search(store):
    assert store.search("시장격리")  # FTS(3글자 이상)
    assert store.search("쌀값")  # LIKE(2글자)
    assert all("오염수" in r["text"] for r in store.search("오염수"))
    assert store.search("존재하지않는단어") == []


def test_summarize_meeting(store):
    s = summarize_meeting(store, "SAMPLE-2025-1024")
    assert s["key_issues"][0]["label"] == "스마트농업·R&D"
    assert len(s["agenda_summaries"]) == 3
    assert s["agenda_summaries"][1]["speakers"][0] == "정하늘"
    assert s["commitments"] and s["qa_highlights"]


def test_briefing_by_org_and_issue(store):
    b = briefing(store, org="한국농업기술진흥원")
    assert b["counts"]["commitments"] == 2
    assert {m["name"] for m in b["active_members"]} == {"정하늘"}
    b2 = briefing(store, issue="sea")
    assert all(m["date"] == "2025-10-20" for m in b2["meetings"])
    md = briefing_markdown(b2)
    assert "이행약속 추적표" in md and "해양수산부장관" in md


def test_issue_overview_rolls_up(store):
    ov = {i["id"]: i for i in issue_overview(store)}
    assert ov["sea"]["count"] >= ov["fishery"]["count"] > 0


def test_role_classification_and_commitments():
    from agrisea.lexicon import classify_role, commitment_sentences, match_issues
    assert classify_role("소위원장") == "chair" and classify_role("농촌진흥청장") == "official"
    assert classify_role("진술인") == "reference" and classify_role("농협손해보험대표이사") == "official"
    # 직무대리·직무대행·후보자는 본래 직위로(예전에는 '기타'로 빠져 정부 답변·약속이 누락됨)
    assert classify_role("해양경찰청장 직무대행") == "official"
    assert classify_role("해양경찰청구조안전국장 전담직무대리") == "official"
    assert classify_role("해양수산부장관 후보자") == "official"
    assert classify_role("위원장 직무대리") == "chair" and classify_role("조정위원장 직무대행") == "chair"
    assert classify_role("위원") == "member" and classify_role("속기사") == "other"
    assert commitment_sentences("추가 시장격리 여부를 이달 중 검토하겠습니다.")
    assert not commitment_sentences("바쁘신 일정 중에도 의결해 주셔서 깊이 감사드립니다. 최선을 다하겠습니다.")
    assert not commitment_sentences("어촌어항재생과장 보고드리겠습니다.")
    # 기관·위원회명 속 키워드는 쟁점으로 세지 않음
    assert "livestock" not in match_issues("농림축산식품부장관님께 묻겠습니다")
    assert "livestock" in match_issues("축산 농가 방역 대책")


def test_org_from_role_finds_added_agencies():
    from agrisea.lexicon import org_from_role
    assert org_from_role("한국해양수산연수원장") == "한국해양수산연수원"
    assert org_from_role("한국해양교통안전공단이사장") == "한국해양교통안전공단"
    assert org_from_role("해양수산과학기술진흥원장") == "해양수산과학기술진흥원"
    assert org_from_role("가축위생방역지원본부장") == "가축위생방역지원본부"
    assert org_from_role("한국수목원정원관리원이사장 직무대행") == "한국수목원정원관리원"
    assert org_from_role("전국한우협회장") is None   # 업계 단체는 피감기관 사전에 넣지 않는다


def test_reclassify_fixes_stored_rows(store):
    from agrisea.precompute import reclassify
    with store.tx() as c:
        c.execute("UPDATE utterances SET speaker_type='official', "
                  "text=text || ' 16 제430회-농림축산식품해양수산제1차(2025년10월14일)' "
                  "WHERE speaker_role='위원장'")
    assert reclassify(store) > 0
    chair = [u for u in store.utterances() if u["speaker_role"] == "위원장"]
    assert chair and all(u["speaker_type"] == "chair" and "제430회-" not in u["text"] for u in chair)


def test_running_header_removed():
    from agrisea.parser import clean_utterance_text
    assert clean_utterance_text("들어온 다음에 16 제439회-농림축산식품해양수산제2차(2026년9월17일) 그동안") \
        == "들어온 다음에 그동안"


def test_summary_skips_bill_lists_and_short_replies():
    from agrisea.nlp import extractive_summary
    bills = " ".join(f"{d}일 회부됨 농지법 일부개정법률안 (2026.8.{d}.김종양 의원 대표발의)(의안번호22205{d:02d})"
                     for d in range(1, 12))
    text = (f"쌀값 하락에 대한 정부 대책을 묻습니다. {bills}. 3번 사업과 같은 내용입니다. "
            "예, 맞습니다. 수확기 쌀값 안정을 위해 정부가 시장격리 물량을 추가로 검토하겠습니다.")
    out = extractive_summary(text, 3)
    assert out and not any("의안번호" in s or s.startswith(("3번", "예,")) for s in out)


def test_role_qualifier_moves_to_role():
    from agrisea.parser import fix_role_qualifier
    assert fix_role_qualifier("해양경찰청장", "직무대", "행장인식 존경하는 위원장님") == \
        ("해양경찰청장 직무대행", "장인식", "존경하는 위원장님")
    assert fix_role_qualifier("해양수산부장관", "후보자", "황종우 위원님 말씀 주신 대로") == \
        ("해양수산부장관 후보자", "황종우", "위원님 말씀 주신 대로")
    assert fix_role_qualifier("해양경찰청장", "김용진", "예, 동의합니다.")[1] == "김용진"


def test_agenda_headline_and_specific_promise():
    from agrisea.analysis import _specific_promise, agenda_headline
    assert agenda_headline(["1. 2025회계연도 결산(의안번호 2219079)", "가. 농림축산식품부 소관",
                            "2. 동물보호법 일부개정법률안(신영대 의원 대표발의)(의안번호 2200730)"]) \
        == "2025회계연도 결산 외 1건"
    assert not _specific_promise("지적하신 취지에는 공감하고 시정하겠습니다")
    assert _specific_promise("수확기 쌀값 안정을 위해 시장격리 물량을 추가 검토하겠습니다")


def test_search_prefers_substantive_speakers(store):
    rows = store.search("쌀값", limit=3)
    assert rows and rows[0]["speaker_type"] != "chair"


def test_key_point_items_carry_speaker(store):
    from agrisea.analysis import summarize_meeting
    s = summarize_meeting(store, "SAMPLE-2025-1014")
    assert s["key_point_items"] and all(p["speaker"] for p in s["key_point_items"])
    assert set(s["composition"]) == {"member", "gov", "chair", "other"}


def test_search_ignores_spacing_and_treats_wildcards_literally():
    from agrisea.pipeline import load_sample
    from agrisea.store import Store
    s = Store(":memory:", fts=False)  # 배포 환경과 같은 LIKE 검색
    load_sample(s)
    row = s.search("쌀값")[0]
    s.conn.execute("UPDATE utterances SET text=? WHERE id=?", ("가나다 라마바사 점검을 100% 완료_했습니다", row["id"]))
    assert [r["id"] for r in s.search("가나다라마바사")] == [row["id"]]  # PDF 띄어쓰기 복원 차이 무시
    assert all("100%" in r["text"] for r in s.search("100%"))            # %는 글자 그대로
    assert [r["id"] for r in s.search("료_했")] == [row["id"]]             # _도 글자 그대로
    assert s.search("\x00") == [] and s.search("%") == [r for r in s.search("%") if "%" in r["text"]]
    st = s.search_stats("쌀값")
    assert st["total"] == len(s.search("쌀값", limit=500)) and sum(st["by_session"].values()) <= st["total"]


def test_briefing_unknown_issue_and_org_commitments(store):
    import pytest
    with pytest.raises(KeyError):
        briefing(store, issue="없는쟁점")
    b = briefing(store, org="해양수산부")
    assert b["commitments"] and all(c["org"] == "해양수산부" for c in b["commitments"])


def test_dashboard_and_briefing_show_the_same_promises_as_followups(store):
    """대시보드(overview)·브리핑·위원 분석이 보여 주는 약속은 이행 추적이 추적하는 약속과 같은 기준이다
    (예전엔 화면마다 기준이 달라 대시보드의 약속이 이행 추적에선 '추적 불가'였다). 추적 결과가 없으면 예전 판정."""
    from agrisea import analysis, followup, members
    store.kv_set("followups", followup.track_all(store))
    tracked = analysis.tracked_promises(store)
    ov = analysis.overview(store)
    br = analysis.briefing(store)
    keys = lambda vs: {(v["meeting_id"], v.get("idx")) for v in vs}  # noqa: E731
    assert all(c["meeting_id"] in {m for m, _ in tracked} for c in ov["commitments"])
    assert len(br["commitments"]) == sum(1 for u in store.utterances() if u["is_commitment"]
                                         and (u["meeting_id"], u["idx"]) in tracked)
    profiles = members.member_profiles(store)["members"]
    shown = [p for prof in profiles.values() for p in prof.get("promises", [])]
    assert all(p["meeting_id"] in {m for m, _ in tracked} for p in shown)
    # 추적 결과가 없으면 낱말 기준으로 되돌아간다
    store.conn.execute("DELETE FROM kv WHERE key='followups'"); store.conn.commit()
    assert analysis.tracked_promises(store) is None
    assert analysis.shown_promise(None, {"meeting_id": "x", "idx": 0}, "쌀값 안정 대책을 마련하겠습니다")
    del keys


def test_meeting_summary_does_not_attach_a_reply_across_turn_or_agenda():
    from agrisea.analysis import meeting_pair_view, meeting_qa

    def u(i, kind, name, agenda, text, question=False, promise=False):
        return {"idx": i, "meeting_id": "example", "agenda_idx": agenda, "speaker_type": kind,
                "speaker_name": name, "speaker_role": kind, "text": text, "is_question": question,
                "is_commitment": promise, "issues": {}}

    q = "수확기 쌀값 안정 대책과 시장격리 물량을 공개할 수 있습니까?"
    a = "수확기 쌀값 안정을 위해 시장격리 물량을 추가 검토하겠습니다."
    rows = [u(0, "member", "김", 1, q, True), u(1, "official", "홍", 1, "예."),
            u(2, "member", "이", 1, "제가 다음 안건을 설명하겠습니다."),
            u(3, "official", "홍", 1, a), u(4, "member", "김", 1, q, True),
            u(5, "official", "홍", 2, a), u(6, "member", "이", 2, q, True),
            u(7, "official", "홍", 2, a, promise=True)]
    first, second, third = map(meeting_pair_view, meeting_qa(rows))
    assert (first["question_idx"], first["answer_idx"], first["answer_status"]) == (0, 1, "brief")
    assert first["answer"] is None
    assert (second["answer_idx"], second["answer_status"]) == (None, "not_linked")
    assert (third["answer_idx"], third["answer_status"], third["commitment"]) == (7, "substantive", True)


def test_summary_excerpts_and_followups_have_exact_sources(store):
    mid = "SAMPLE-2025-1024"
    meeting = summarize_meeting(store, mid)
    source = {u["idx"]: u for u in store.utterances(meeting_id=mid)}
    for item in meeting["key_point_items"] + [p for a in meeting["agenda_summaries"] for p in a["evidence"]]:
        assert item["text"] in source[item["source_idx"]]["text"]
        assert item["meeting_id"] == mid
    assert all(source[c["source_idx"]]["speaker_type"] == "official" for c in meeting["commitments"])
    assert all(source[c["source_idx"]]["is_data_request"] for c in meeting["data_requests"])
    c = meeting["coverage"]
    assert c["questions"] == c["substantive"] + c["brief"] + c["not_linked"]


def test_meeting_excerpt_without_punctuation_stays_with_its_own_speaker():
    from agrisea.analysis import meeting_excerpts
    a = "수확기에 쌀값이 크게 떨어져 시장격리 물량을 추가로 질의"
    b = "신청 기간을 이달 말까지 연장하는 방안을 검토하겠습니다"
    def u(i, text):
        return {"idx": i, "speaker_type": "member", "speaker_name": str(i), "speaker_role": "위원",
                "meeting_id": "m", "text": text, "issues": {}}
    assert [(x["source_idx"], x["text"]) for x in meeting_excerpts([u(0, a), u(1, b)], 2)] == [(0, a), (1, b)]
