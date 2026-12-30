"""리포트의 글을 LLM(OpenAI)으로 쓴다. 숫자와 판정은 서버가 계산하고, LLM은 그 분석 결과를 읽고 해석을 쓴다.

    write(facts)  facts는 collect(report)의 결과. {"summary": 총평, "items": {id: 글}}을 돌려준다

글에 근거 자료에 없는 숫자가 있으면 그 글만 한 번 다시 쓰게 하고, 그래도 틀리면 버린다.
미리 써 둔 문장으로 빈자리를 채우지 않는다. 화면에는 수치와 그래프만 남는다.
닉네임과 고객 이름은 보내지 않는다. API 키는 환경변수나 레포 맨 위 .env의 OPENAI_API_KEY (git에 올리지 않음).
"""
import json
import os
import re
from collections import Counter
from pathlib import Path

import httpx

ENV_PATH = Path(__file__).parents[2] / ".env"
URL = "https://api.openai.com/v1/responses"
DEFAULT_MODEL = "gpt-6-luna"
TIMEOUT = 90  # 초
STATUS = {"valid": "검증됨: 우연으로 보기 어려운 차이가 있음",
          "reversed": "반대 방향: 우연으로 보기 어려운 차이가 있지만 기대와 거꾸로임. 거절한 쪽이 오히려 더 안전했거나, 승인한 쪽이 오히려 더 위험했음",
          "insignificant": "유효하지 않음: 우연과 구분되지 않음. 틀렸다는 뜻은 아님",
          "insufficient_sample": "표본 부족: 건수가 적어 판단할 수 없음"}
DECISION = {"approve": "승인", "reject": "거절"}
WHO = {"me": "나", "ai": "AI", "all": "전부 승인했다면 (기준선)"}
VIEWS = {"balance_chart": "잔액 그래프", "transactions": "거래내역"}

PROMPT = """너는 은행의 선임 여신 심사역이고, 방금 심사를 마친 신입(플레이어)의 기록을 분석해 리포트를 쓴다.
입력 JSON은 서버가 모델(의사결정나무, XGBoost, SHAP, Fisher 검정)로 계산한 결과다. 한국어 존댓말로 쓴다.

[무엇을 쓰나]
- 숫자를 읽어 주지 말고 해석한다. 화면에 수치와 그래프가 이미 있으니, 그 수치들을 이어 보면 이 플레이어에 대해 무엇을 알 수 있는지 쓴다.
- 누구나 눈으로 아는 상식은 쓰지 않는다. 예: '잔액이 적으면 위험하다', '연체 기록이 있으면 조심해야 한다', '꼼꼼히 보세요'.
  플레이어가 본 것과 놓친 것의 차이, 겉보기와 결과가 어긋난 지점, 서로 다른 항목 사이의 연결을 찾아 쓴다.
- 이 플레이어, 이 고객에게만 맞는 말을 쓴다. 다른 사람의 리포트에 그대로 붙여도 말이 되는 문장은 지운다.
- 항목마다 첫 문장과 구성을 다르게 한다. 같은 문장 틀에 숫자만 바꿔 넣지 않는다. 할 말이 적은 항목은 한 문장으로 끝낸다.

[자리마다]
- summary: 총평 3~4문장, 띄어쓰기를 포함해 250자 안팎. 이 플레이어의 판단 방식을 한마디로 짚고, 그 방식이 어디서 통했고 어디서 돈을 잃게 했는지 '숨은 신호'와 '틀린 고객들의 공통점'에
  연결해 설명한다. 다음 심사에서 바꿀 행동 하나로 끝낸다. 가장 큰 손실은 '돈을 가장 많이 잃은 결과'에 적힌 것만 말한다.
- blind_spots.*: 가장 중요한 항목. 이 조건이 화면에서 왜 눈에 안 띄는지, 무엇과 무엇을 견줘 봐야 보이는지 2~3문장, 200자 안팎으로 푼다. '비슷해 보이는 두 고객'이 있으면 그 대비를 쓴다.
- tree.0: 규칙을 다시 읊지 말고, 질문이 갈라지는 순서에서 드러나는 판단 습관을 2~3문장으로 쓴다.
- duel.0: 첫 문장에서 내 규칙이 '전부 승인'보다 나았는지 못했는지를 '전부 승인과 비교'대로 분명히 말한다. 못했다면 규칙으로 고객을 고른 것이 오히려 손해였다는 뜻이다.
  그다음 나와 AI가 갈린 이유를 쓴다. 모두 2~3문장.
- focus.0: 나와 AI가 본 것이 어떻게 다른지 2~3문장으로 쓴다.
- rule_feedback.*: 판정이 '반대 방향'이면 이 규칙이 고객을 거꾸로 고르고 있다고 분명히 말한다. 우연이라고 쓰지 않는다.
- wrong_notes.*: AI의 요인과 플레이어의 규칙을 견줘 왜 그렇게 판단하기 쉬웠는지 2~3문장으로 쓴다. AI도 틀렸으면 그렇게 말하고 플레이어 탓으로 몰지 않는다.
- 나머지: 1~3문장.
입력 items의 id마다 하나씩 쓴다.

[지킬 것]
- 숫자는 그 항목에 있는 것만 쉼표까지 그대로 쓴다. 새로 계산하거나 반올림하거나 어림잡지 않는다. 순서나 개수를 숫자로 새로 세지 않는다. 숫자가 꼭 필요하지 않으면 쓰지 않는다.
- '판정'의 뜻을 바꾸지 않는다. 표본 부족이나 유효하지 않음을 사실로 확인된 것처럼 쓰지 않는다.
  총평에서도 같다. '승인·거절 치우침'의 판정이 '검증됨'이 아니면 '한쪽으로 기울었다', '지나치게 거절한다'처럼 성향으로 단정하지 않는다.
- 잔액의 움직임은 '잔액 흐름'에 적힌 대로만 쓴다. '계속 늘어남'이나 '계속 줄어듦'인 고객을 '출렁였다', '오르내렸다'고 쓰지 않는다.
- '범위'가 '첫날부터 누적'인 항목을 오늘 하루의 일처럼 쓰지 않는다.
- AI의 요인과 숨은 신호는 부실과 함께 나타난 특징일 뿐이다. 부실의 원인이라고 쓰지 않는다. 입력에 없는 고객 사정이나 플레이어의 속마음을 지어내지 않는다.
- 규칙은 도장 기록으로 추정한 것이다. 플레이어가 실제로 그렇게 생각했다고 단정하지 않는다.
- 정상 상환 중, 연체 중인 대출은 아직 끝나지 않았다. '다 갚았다'고 쓰지 않는다.
- 문장은 '~습니다', '~하세요'로 끝낸다. '~십시오'는 쓰지 않는다. 제목, 목록 기호, 이모지, 영어 id 없이 문장만 쓴다."""

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["summary", "items"],
    "properties": {
        "summary": {"type": "string"},
        "items": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "text"],
            "properties": {"id": {"type": "string"}, "text": {"type": "string"}}}},
    },
}


class WriterError(Exception):
    """LLM이 글을 쓰지 못함. str(e)는 서버 창에 보일 이유 (키는 넣지 않는다)."""


def settings() -> tuple[str, str]:
    """(API 키, 모델 이름). 키가 없으면 빈 문자열. 환경변수가 .env보다 먼저다."""
    saved = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep and not name.strip().startswith("#"):
                saved[name.strip()] = value.strip().strip("\"'")
    get = lambda name: os.environ.get(name) or saved.get(name) or ""
    return get("OPENAI_API_KEY"), get("OPENAI_MODEL") or DEFAULT_MODEL


def collect(report: dict) -> dict:
    """리포트에서 글에 쓸 분석 결과만 모은다. id는 화면이 글을 끼워 넣을 자리 (예: blind_spots.0)."""
    items, total = [], "days" in report
    today, so_far = "3일 전체" if total else f"DAY {report['day']} 하루", "3일 전체" if total else "첫날부터 누적"

    def add(id_, scope, facts):
        items.append({"id": id_, "범위": scope, **facts})

    rules, duel, focus = report["rules"], report["duel"], report["focus"]
    add("tree.0", so_far, {"도장 기록으로 추정한 내 규칙": rules["items"], "학습에 쓴 도장": f"{rules['n_used']}건",
                           "나무": _outline(rules["tree"]) if rules["tree"] else "규칙을 찾기에는 도장이 적거나 기준이 뚜렷하지 않음",
                           "추정의 정도": "초기 추정" if rules["n_used"] < 20 else "추정"})
    if duel:
        profit = {s["who"]: s["profit"] for s in duel["sides"]}
        add("duel.0", so_far, {"방법": "심사하지 않은 실제 고객 전원을 내 규칙과 AI(XGBoost)가 각각 심사 (평소 점수)",
                               "고객": f"{duel['customers']}명", "그중 부실": f"{duel['defaults']}명",
                               "결과": {WHO[s["who"]]: {"손익": _won(s["profit"]), "승인한 부실": f"{s['missed_defaults']}명",
                                                      "거절한 정상": f"{s['rejected_normals']}명"} for s in duel["sides"]},
                               "전부 승인과 비교": {WHO[w]: _versus(profit[w] - profit["all"]) for w in ("me", "ai")},
                               "나와 AI가 갈린 고객": f"{duel['differ']}명", "그중 AI가 맞은 고객": f"{duel['ai_right']}명"})
    if focus:
        add("focus.0", so_far, {"방법": "판단에서 차지한 비중. 나는 의사결정나무, AI는 SHAP",
                                "비중": {f["label"]: {"나": _pct(f["me"]), "AI": _pct(f["ai"])} for f in focus}})
    for i, s in enumerate(report["blind_spots"]):
        trap, a, b = s["kind"] == "trap", s["matched"], s["others"]
        facts = {"뜻": "내 규칙이라면 승인했을 고객 중 부실이 몰린 숨은 조건" if trap else "내 규칙이라면 거절했을 고객 중 정상이 몰린 숨은 조건",
                 "판정": STATUS[s["status"]], "조건": s["text"],
                 "조건에 맞는 고객": {"수": f"{a['customers']}명", "부실률": _rate(a)},
                 "맞지 않는 고객": {"수": f"{b['customers']}명", "부실률": _rate(b)},
                 "내가 심사한 고객 중 이 조건에 걸려 " + ("승인" if trap else "거절") + "한 고객":
                     {"수": f"{s['mine']['count']}명", "그중 틀림": f"{s['mine']['wrong']}명", "손익": _won(s["mine"]["profit"])}}
        if s["ai_rejected"] is not None:
            facts["조건에 맞는 고객 중 AI가 거절"] = f"{s['ai_rejected']}명"
        if s["twins"]:
            facts["비슷해 보이는 두 고객"] = [
                {"지금 잔액": _money(t["balance_now"]), "한 달 입금액": _money(t["monthly_income"]),
                 "매달 갚을 돈": _money(t["monthly_payment"]), "최근 6개월 잔액": [_money(v) for v in t["balance_series"]],
                 "잔액 흐름": _flow(t["balance_series"]),
                 s["signal"]: f"{s['base']}의 {t['ratio']:g}배", "실제": "부실" if t["is_default"] else "정상"} for t in s["twins"]]
        add(f"blind_spots.{i}", so_far, facts)
    for name, slots in [("rule_feedback", report["rule_feedback"]), *report["key_items"].items()]:
        for i, s in enumerate(slots):
            add(f"{name}.{i}", so_far, {"판정": STATUS[s["status"]], "내용": s["rule_text"],
                                        "근거": {f["label"]: f["value"] for f in s["facts"]}})
    for i, w in enumerate(report["wrong_notes"]):
        facts = {"플레이어의 판단": DECISION[w["decision"]], "실제 결과": w["outcome"], "손익": _won(w["profit"]),
                 "추정한 내 규칙으로는": w["my_rule"] or "해당 없음", "펼쳐 본 자료": [VIEWS[v] for v in w["viewed"]] or "없음"}
        if w["missed"]:
            facts["승인했다면 더 벌었을 돈"] = f"{w['missed']:,}만 원"
        if w["risk"] is not None:
            facts |= {"AI 위험도": _pct(w["risk"]), "AI의 거절 기준": _pct(w["cutoff"]), "AI의 판단": DECISION[w["ai_decision"]],
                      "AI가 본 요인 (영향이 큰 순서)": [
                          {"신호": f["label"], "방향": "위험을 높임" if f["effect"] > 0 else "위험을 낮춤",
                           **({"값": f["value"]} if f["value"] else {})} for f in w["factors"]]}
        add(f"wrong_notes.{i}", f"DAY {w['day']}", facts)
    behavior = report["behavior"]
    if behavior["judged"]:
        add("behavior.0", so_far, {"보류를 뺀 도장": f"{behavior['judged']}건", "비교": [
            {"판정": STATUS[b["status"]], **{g["label"]: f"{g['count']}건 중 {g['correct']}건 맞힘" for g in b["groups"]}}
            for b in behavior["items"]]})

    results = [{"결과": r["label"], "건수": f"{r['count']}건", "손익": _won(r["profit"])} for r in report["results"]]
    worst = min(r["profit"] for r in report["results"])
    ai, overall = report["ai_comparison"], {
        "범위": today, "손익": _won(report["total_profit"]), "결과별": results,
        "돈을 가장 많이 잃은 결과": [r for r in results if r["손익"] == _won(worst)] if worst < 0 else "없음",
        "틀린 고객들의 공통점": _shared(report["wrong_notes"]),
    }
    if not total and report["day"] > 1:
        overall["첫날부터 누적 손익"] = _won(report["cumulative_profit"])
    if ai and (total or report["day"] == 1):  # 그 밖에는 범위가 달라(누적) 하루 손익과 비교하면 안 된다
        overall["같은 고객을 AI가 심사했을 때 손익"] = _won(ai["ai_profit"])
    if total:
        overall["DAY별"] = [{"DAY": d["day"], "이벤트": d["event"], "보류를 뺀 도장": d["judged"], "맞힘": d["correct"],
                            "손익": _won(d["profit"])} for d in report["days"]]
    return {"overall": overall, "items": items}


def _shared(notes: list[dict]) -> list[dict] | str:
    """부실 승인과 정상 거절마다, AI가 판단한 방향으로 크게 작용한 신호가 몇 명에게서 겹쳤는지."""
    result = []
    for decision, sign, name in (("approve", 1, "승인했는데 부실"), ("reject", -1, "거절했는데 정상")):
        rows = [w for w in notes if w["decision"] == decision]
        if not rows:
            continue
        count = Counter(f["label"] for w in rows for f in w["factors"] if f["effect"] * sign > 0)
        result.append({"유형": name, "고객": f"{len(rows)}명",
                       "AI도 똑같이 틀린 고객": f"{sum(w['ai_decision'] == decision for w in rows)}명",
                       "여러 명에게 겹친 AI 요인": {k: f"{n}명" for k, n in count.most_common(3) if n > 1} or "없음"})
    return result or "틀린 고객 없음"


def _outline(node: dict):
    """나무를 LLM이 읽기 쉬운 모양으로."""
    if "decision" in node:
        return {"결론": DECISION[node["decision"]], "승인": f"{node['approve']}건", "거절": f"{node['reject']}건"}
    return {"질문": f"{node['label']} > {node['cut']}", "예": _outline(node["yes"]), "아니오": _outline(node["no"])}


def _pct(rate: float) -> str:
    return f"{rate:.1%}"


def _rate(group: dict) -> str:
    return _pct(group["defaults"] / group["customers"]) if group["customers"] else "-"


def _money(value: float) -> str:
    return f"{value:,.0f}만 원"


def _won(amount: int) -> str:
    return f"{amount:+,}만 원" if amount else "0만 원"


def _versus(gap: int) -> str:
    return f"전부 승인보다 {abs(gap):,}만 원 {'더' if gap > 0 else '덜'} 벎" if gap else "전부 승인과 같음"


def _flow(series: list[float]) -> str:
    """달마다의 잔액이 한 방향으로만 움직였는지."""
    steps = [b - a for a, b in zip(series, series[1:])]
    if not any(steps):
        return "변화 없음"
    if min(steps) >= 0:
        return "계속 늘어남"
    return "계속 줄어듦" if max(steps) <= 0 else "오르내림"


def write(facts: dict) -> dict:
    """글을 쓰고 검사한다. 버려진 글이 있으면 그 자리만 한 번 더 쓰게 한다."""
    written = check(facts, _ask(facts))
    left = [item for item in facts["items"] if item["id"] not in written["items"]]
    if left or not written["summary"]:
        note = ("앞서 쓴 글에 입력에 없는 숫자가 있거나 글이 빠져서 다시 쓴다. 입력에 글자 그대로 있는 숫자만 쓰거나 숫자 없이 쓴다."
                + ("" if not written["summary"] else " summary는 빈 문자열로 둔다."))
        try:
            # 총평은 모든 항목을 봐야 쓸 수 있다
            again = check(facts, _ask({**facts, "items": facts["items"] if not written["summary"] else left, "다시 쓰는 이유": note}))
        except WriterError as e:  # 처음에 통과한 글은 살린다
            print(f"[리포트 글] 다시 쓰기 실패: {e}")
        else:
            written = {"summary": written["summary"] or again["summary"], "items": {**again["items"], **written["items"]}}
    if not written["summary"] and not written["items"]:
        raise WriterError("검사를 통과한 글이 없습니다")
    return written


def _ask(facts: dict) -> dict:
    """LLM을 한 번 부른다. SCHEMA 모양의 답을 돌려준다."""
    key, model = settings()
    if not key:
        raise WriterError("OPENAI_API_KEY가 없습니다")
    try:
        response = httpx.post(URL, timeout=TIMEOUT, headers={"Authorization": f"Bearer {key}"}, json={
            "model": model, "instructions": PROMPT, "input": json.dumps(facts, ensure_ascii=False),
            "reasoning": {"effort": "low"}, "max_output_tokens": 16000, "store": False,
            "text": {"format": {"type": "json_schema", "name": "report_text", "schema": SCHEMA, "strict": True}},
        })
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeError) as e:
        raise WriterError(f"OpenAI에 연결하지 못했습니다 ({type(e).__name__})") from None
    if response.status_code != 200:
        try:
            code = response.json()["error"]["code"]
        except (ValueError, KeyError, TypeError):
            code = None
        raise WriterError(f"OpenAI 오류 {response.status_code} ({code})")
    try:
        body = response.json()
        text = "".join(part["text"] for out in body["output"] if out["type"] == "message"
                       for part in out["content"] if part["type"] == "output_text")
        if body["status"] != "completed" or not text:
            raise WriterError(f"글이 완성되지 않았습니다 ({body['status']})")
        written = json.loads(text)
        return {"summary": str(written["summary"]), "items": [{"id": i["id"], "text": str(i["text"])} for i in written["items"]]}
    except (ValueError, KeyError, TypeError) as e:
        raise WriterError(f"응답 형식이 다릅니다 ({type(e).__name__})") from None


def check(facts: dict, written: dict) -> dict:
    """근거에 있는 숫자만 쓴 글을 남긴다. 총평은 전체 사실과, 항목은 그 항목의 사실과 비교한다."""
    sources = {item["id"]: {k: v for k, v in item.items() if k != "id"} for item in facts["items"]}
    summary = written["summary"].strip()
    items = {i["id"]: i["text"].strip() for i in written["items"]
             if i["id"] in sources and i["text"].strip() and _numbers(i["text"]) <= _numbers(sources[i["id"]])}
    all_facts = {"overall": facts["overall"], "items": list(sources.values())}
    return {"summary": summary if _numbers(summary) <= _numbers(all_facts) else "", "items": items}


def _numbers(value) -> set[float]:
    """글이나 사실에 나온 숫자. 부호는 뺀다 ("-500만 원"을 "500만 원 손실"로 쓸 수 있게)."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return {float(n.replace(",", "")) for n in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", text)}
