"""국내 공개 채용을 프로필 키워드로 골라 data/jobs.json에 저장합니다."""

from __future__ import annotations

import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "profile.json"
OUTPUT = ROOT / "data" / "jobs.json"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
WANTED = "https://www.wanted.co.kr/api/chaos/search/v1/results"
DETAIL = "https://www.wanted.co.kr/api/v4/jobs/"
OTHER_STACKS = ("python", "java", "typescript", "golang", "javascript", "c++", "kotlin", "php", "ruby")
ROLE_WORDS = (
    "개발",
    "엔지니어",
    "engineer",
    "developer",
    "프로그래머",
    "퍼블리셔",
    "풀스택",
    "백엔드",
    "backend",
    "back-end",
    "프론트",
)
BLOCK_WORDS = (
    "마케팅",
    "마케터",
    "영업",
    "디자이너",
    "인사",
    "회계",
    "총무",
    "고객센터",
    "콘텐츠 제작",
    "사업개발",
    "기획",
    "legal",
    "법무",
    "변호사",
    "pm",
    "신입",
    "인턴",
    "주니어",
    "junior",
    "병역특례",
    "전문연구요원",
)
PER_GROUP = 6
TARGET = 18
EMPLOYMENT = {
    "regular": "정규직",
    "contract": "계약직",
    "intern": "인턴",
    "freelance": "프리랜서",
}
KOREA = {"한국", "대한민국", "korea", "kr"}


def fetch(url: str, data: bytes | None = None, headers: dict[str, str] | None = None) -> bytes:
    request_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if "wanted.co.kr" in url:
        request_headers["Referer"] = "https://www.wanted.co.kr/"
        request_headers["Accept-Language"] = "ko-KR,ko;q=0.9"
    request_headers.update(headers or {})
    request = urllib.request.Request(url, data=data, headers=request_headers)
    with urllib.request.urlopen(request, timeout=25) as response:
        return response.read()


def clean_text(value: str | None) -> str:
    text = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def load_profile() -> dict:
    profile = json.loads(PROFILE.read_text(encoding="utf-8"))
    groups = profile.get("groups") or []
    if not groups:
        raise RuntimeError("profile.json에 검색 그룹이 없습니다.")
    for group in groups:
        if not group.get("name") or not group.get("queries") or not group.get("keywords"):
            raise RuntimeError("각 그룹에는 name, queries, keywords가 필요합니다.")
    return profile


def contains(text: str, keyword: str) -> bool:
    if any(char in keyword for char in ".#"):
        return keyword.casefold() in text.casefold()
    if re.fullmatch(r"[a-z0-9+.-]+", keyword, re.I):
        return re.search(
            rf"(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])",
            text,
            re.I,
        ) is not None
    return keyword.casefold() in text.casefold()


def matched_keywords(text: str, keywords: list[str]) -> list[str]:
    found = [keyword for keyword in keywords if keyword and contains(text, keyword)]
    return [
        keyword
        for keyword in found
        if not any(
            keyword.casefold() in other.casefold() and len(other) > len(keyword)
            for other in found
        )
    ]


def keyword_is_focused(text: str, keyword: str) -> bool:
    sentences = [part for part in re.split(r"[\n•]", text) if contains(part, keyword)]
    if not sentences:
        return False
    return any(
        sum(1 for name in OTHER_STACKS if contains(sentence, name)) < 2
        for sentence in sentences
    )


def relevant_title(title: str) -> bool:
    if any(contains(title, word) for word in BLOCK_WORDS):
        return False
    return any(contains(title, word) for word in ROLE_WORDS)


def deadline(value: object) -> str:
    if not value:
        return "상시"
    match = re.search(r"\d{4}-\d{2}-\d{2}", str(value))
    return match.group(0) if match else "상시"


def rows_from(payload: dict) -> list[dict]:
    data = payload.get("data")
    if isinstance(data, list):
        return data
    positions = payload.get("positions") or {}
    nested = positions.get("data") if isinstance(positions, dict) else None
    return nested if isinstance(nested, list) else []


def fetch_wanted(query: str) -> list[dict]:
    url = WANTED + "?" + urllib.parse.urlencode(
        {"query": query, "country": "kr", "limit": 20, "offset": 0}
    )
    payload = json.loads(fetch(url).decode("utf-8"))
    return rows_from(payload)


def location_of(address: dict | None) -> str | None:
    address = address or {}
    country = clean_text(str(address.get("country") or ""))
    if country and country.casefold() not in KOREA:
        return None
    city = clean_text(address.get("location"))
    district = clean_text(address.get("district"))
    if city.casefold() in KOREA:
        city = ""
    place = " ".join(part for part in (city, district) if part)
    return place or "한국"


def load_detail(job_id: int) -> dict:
    payload = json.loads(fetch(DETAIL + str(job_id)).decode("utf-8"))
    job = payload.get("job") or {}
    if job.get("hidden"):
        return {}
    status = str(job.get("status") or "active").lower()
    if status in {"closed", "expired", "draft", "hidden"}:
        return {}
    return job


def section_text(detail: dict) -> str:
    body = detail.get("detail") or {}
    if not isinstance(body, dict):
        return ""
    return "\n".join(str(body.get(key) or "") for key in (
        "intro",
        "main_tasks",
        "requirements",
        "benefits",
        "preferred_points",
    ))


def as_int(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def load_private() -> dict:
    path = ROOT / "private.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


CORE_SKILLS = ("c#", ".net", "닷넷", "wpf", "winform", "winforms", "vb.net", "asp.net")
MEDICAL_WORDS = ("emr", "ocs", "전자의무기록", "의료정보", "병원정보")


def core_is_preferred_only(title: str) -> bool:
    clauses = re.split(r"[()/,·]", title)
    in_preferred = False
    in_required = False
    for clause in clauses:
        if not any(contains(clause, skill) for skill in CORE_SKILLS):
            continue
        if "우대" in clause:
            in_preferred = True
        else:
            in_required = True
    return in_preferred and not in_required


def year_label(start: int | None, end: int | None) -> str:
    if start is None and end is None:
        return "경력 연차 없음"
    if start in (None, 0) and end:
        return f"신입~{end}년"
    if start and end:
        return f"경력 {start}–{end}년"
    if start:
        return f"경력 {start}년 이상"
    return f"경력 {end}년 이하"


def skill_score(title: str, text: str) -> tuple[int, str]:
    preferred_only = core_is_preferred_only(title)
    core_title = any(contains(title, skill) for skill in CORE_SKILLS)
    core_body = any(contains(text, skill) for skill in CORE_SKILLS)
    points = 0
    note = "제목과 하는 일에서 C#이나 .NET을 찾지 못했습니다."
    if core_title and not preferred_only:
        points = 24
        note = "제목에 C# 또는 .NET이 있습니다."
    elif core_title and preferred_only:
        points = 14
        note = "C#은 우대 조건입니다."
    elif core_body:
        points = 14
        note = "하는 일에 C# 또는 .NET이 있습니다."
    haystack = f"{title}\n{text}"
    if re.search(r"winforms|wpf|windows|응용프로그램|응용 프로그램", haystack, re.I):
        points += 10
        note = note.rstrip(".") + ". Windows 응용 경험과 겹칩니다."
    if any(contains(title, word) for word in MEDICAL_WORDS):
        points += 12
        note = note.rstrip(".") + ". 병원 정보 분야입니다."
    if points and re.search(r"mssql|sql\s*server|oracle", haystack, re.I):
        points += 4
    return min(40, points), note


def year_span(start: int | None, end: int | None) -> str:
    if start in (None, 0) and end:
        return f"신입부터 {end}년"
    if start and end:
        return f"{start}년에서 {end}년"
    if start:
        return f"{start}년 이상"
    return f"{end}년 이하"


def career_score(start: int | None, end: int | None, years: int) -> tuple[int, str]:
    if start is None and end is None:
        return 14, "요구 경력 연차가 없습니다."
    span = year_span(start, end)
    if end is not None and end <= 5:
        return 4, f"요구 연차는 {span}입니다. 15년 경력과는 거리가 큽니다."
    if end is not None and (start or 0) <= years <= end:
        return 25, f"요구 연차는 {span}입니다. 15년 경력이 그 안에 들어갑니다."
    if end is not None and years > end:
        if end <= 8:
            return 10, f"요구 연차는 {span}입니다. 15년보다 짧습니다."
        return 16, f"요구 연차는 {span}입니다. 15년보다 조금 짧습니다."
    if start and years >= start:
        return 22, f"경력 {start}년 이상을 찾아 15년 경력과 맞습니다."
    return 12, "경력 조건을 일부만 확인했습니다."


def salary_numbers(text: str) -> list[int]:
    found = []
    for line in text.splitlines():
        if not re.search(r"연봉|급여", line):
            continue
        if re.search(r"식대|복지|포인트", line) and "연봉" not in line:
            continue
        for match in re.finditer(r"(\d{1,3}(?:,\d{3})+|\d{4,5})\s*만", line):
            value = int(match.group(1).replace(",", ""))
            if value >= 1000:
                found.append(value)
    return found


def salary_score(text: str, current: int | None) -> tuple[int, str, str]:
    numbers = salary_numbers(text)
    if not numbers:
        return 6, "연봉이 공고에 없습니다.", "연봉 미기재"
    low, high = min(numbers), max(numbers)
    shown = f"연봉 {low}만" if low == high else f"연봉 {low}~{high}만"
    if not current:
        return 8, "연봉이 적혀 있습니다.", shown
    if high < int(current * 0.9):
        return 3, "적힌 연봉이 지금 수준보다 낮습니다.", shown
    if low >= current:
        return 15, "적힌 연봉이 지금 수준보다 높거나 같습니다.", shown
    return 12, "적힌 연봉이 지금 수준과 겹칩니다.", shown


def work_score(title: str, text: str, location: str, employment: str, home: str) -> tuple[int, str, list[str]]:
    blob = f"{title}\n{text}"
    remote = re.search(r"재택|원격\s*근무|풀재택", blob) is not None
    flexible = re.search(r"유연근무|유연 근무|유연한 업무|시차출근|자율\s*출근|자유롭게 출근", text) is not None
    overtime = re.search(r"야근이\s*많|야근\s*필수|주말\s*근무", text) is not None
    tags = []
    if home and home in location:
        points = 16
        note = f"근무지가 {location}입니다."
    elif remote:
        points = 14
        note = "재택이나 원격 근무가 있습니다."
        tags.append("재택")
    else:
        points = 6
        note = f"근무지는 {location}이고 재택 설명이 없습니다."
    if flexible:
        points += 4
        tags.append("유연근무")
    if employment == "정규직":
        points += 2
    elif employment == "계약직":
        points -= 4
        tags.append("계약직")
    if overtime:
        points -= 4
        tags.append("야근")
    if tags:
        note = note.rstrip(".") + ". 반영: " + ", ".join(tags) + "."
    return max(0, min(20, points)), note, tags


def score_job(job: dict, detail: dict, profile: dict, private: dict) -> None:
    text = section_text(detail)
    start = as_int(detail.get("annual_from"))
    end = as_int(detail.get("annual_to"))
    if end == 0:
        end = None
    years = int(profile.get("careerYears") or 15)
    home = str(profile.get("home") or "제주")
    current_pay = as_int(private.get("salaryManwon"))
    skill, skill_note = skill_score(job["title"], text)
    career, career_note = career_score(start, end, years)
    pay, pay_note, pay_label = salary_score(text, current_pay)
    place, place_note, tags = work_score(
        job["title"], text, job["location"], job.get("employment") or "", home
    )
    junior_penalty = 20 if end is not None and end <= 5 else 0
    if junior_penalty:
        career_note = career_note.rstrip(".") + ". 요구 상한이 5년 이하라 점수를 더 낮췄습니다."
    fit = max(0, min(100, skill + career + pay + place - junior_penalty))
    if fit >= 70:
        level = "추천"
    elif fit >= 50:
        level = "보통"
    else:
        level = "낮음"
    job["fit"] = fit
    job["score"] = fit
    job["fitLevel"] = level
    job["parts"] = f"기술 {skill} · 경력 {career} · 연봉 {pay} · 근무 {place}"
    if junior_penalty:
        job["parts"] += f" · 연차 -{junior_penalty}"
    job["yearLabel"] = year_label(start, end)
    job["payLabel"] = pay_label
    job["workTags"] = tags
    job["summary"] = " ".join((skill_note, career_note, pay_note, place_note))


def apply_scores(jobs: list[dict], profile: dict) -> None:
    private = load_private()
    cache: dict[int, dict] = {}
    for job in jobs:
        if job["id"] not in cache:
            try:
                cache[job["id"]] = load_detail(job["id"])
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as error:
                print(f"조건 확인 실패 ({job['id']}): {error}", file=sys.stderr)
                cache[job["id"]] = {}
            time.sleep(0.2)
        score_job(job, cache[job["id"]], profile, private)


def posting_text(job_id: int) -> str:
    payload = json.loads(fetch(DETAIL + str(job_id)).decode("utf-8"))
    job = payload.get("job") or {}
    if job.get("hidden"):
        return ""
    status = str(job.get("status") or "active").lower()
    if status in {"closed", "expired", "draft", "hidden"}:
        return ""
    detail = job.get("detail") or {}
    if not isinstance(detail, dict):
        return ""
    return clean_text(" ".join(str(detail.get(key) or "") for key in ("main_tasks", "requirements")))


def normalize(row: dict) -> dict | None:
    job_id = row.get("id")
    title = clean_text(row.get("position"))
    company = clean_text((row.get("company") or {}).get("name"))
    place = location_of(row.get("address"))
    if job_id is None or not title or not company or place is None:
        return None
    return {
        "id": int(job_id),
        "title": title,
        "company": company,
        "location": place,
        "employment": EMPLOYMENT.get(str(row.get("employment_type") or "").strip(), ""),
        "newbie": bool(row.get("is_newbie")),
        "deadline": deadline(row.get("due_time")),
        "url": f"https://www.wanted.co.kr/wd/{job_id}",
        "source": "원티드",
        "country": "한국",
        "storyKey": f"wanted:{job_id}",
        "hits": {},
    }


def remember(found: dict[str, dict], job: dict, group_name: str, keywords: list[str], where: str) -> None:
    current = found.setdefault(job["storyKey"], job)
    bucket = current["hits"].setdefault(group_name, {"keywords": [], "where": where})
    if where == "제목":
        bucket["where"] = "제목"
    for keyword in keywords:
        if keyword not in bucket["keywords"]:
            bucket["keywords"].append(keyword)


def collect(profile: dict) -> list[dict]:
    found: dict[str, dict] = {}
    bodies: dict[int, str] = {}
    for group in profile["groups"]:
        keywords = list(group["keywords"])
        for query in group["queries"]:
            try:
                rows = fetch_wanted(str(query))
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as error:
                print(f"검색 실패 ({query}): {error}", file=sys.stderr)
                continue
            for row in rows:
                job = normalize(row)
                if job is None or job["employment"] == "인턴" or not relevant_title(job["title"]):
                    continue
                title_hits = matched_keywords(job["title"], keywords)
                if title_hits:
                    remember(found, job, group["name"], title_hits, "제목")
                    continue
                if job["id"] not in bodies:
                    try:
                        bodies[job["id"]] = posting_text(job["id"])
                    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as error:
                        print(f"본문 확인 실패 ({job['id']}): {error}", file=sys.stderr)
                        bodies[job["id"]] = ""
                    time.sleep(0.25)
                body = bodies.get(job["id"], "")
                body_hits = [
                    keyword
                    for keyword in matched_keywords(body, keywords)
                    if keyword_is_focused(body, keyword)
                ]
                if body_hits:
                    remember(found, job, group["name"], body_hits, "모집 내용")
            time.sleep(0.3)
    return list(found.values())


def decorate(job: dict, order: list[str]) -> None:
    ranked = sorted(
        job["hits"].items(),
        key=lambda item: (
            0 if item[1]["where"] == "제목" else 1,
            -len(item[1]["keywords"]),
            order.index(item[0]) if item[0] in order else 99,
        ),
    )
    category, bucket = ranked[0]
    keywords = list(bucket["keywords"])
    job["category"] = category
    job["keywords"] = keywords
    job["score"] = sum(
        len(item["keywords"]) + (2 if item["where"] == "제목" else 0)
        for item in job["hits"].values()
    )
    job["summary"] = (
        f"{category} 기준과 맞습니다. {bucket['where']}에서 찾은 단어: {', '.join(keywords[:4])}"
    )
    job.pop("hits", None)


def choose(jobs: list[dict], names: list[str]) -> list[dict]:
    buckets = {name: [] for name in names}
    for job in jobs:
        buckets.setdefault(job["category"], []).append(job)
    for bucket in buckets.values():
        bucket.sort(key=lambda job: (-job.get("fit", 0), -job["id"]))

    selected: list[dict] = []
    used: set[str] = set()
    while len(selected) < TARGET:
        added = False
        for name in names:
            count = sum(1 for job in selected if job["category"] == name)
            if count >= PER_GROUP:
                continue
            while buckets.get(name):
                job = buckets[name].pop(0)
                if job["storyKey"] in used:
                    continue
                selected.append(job)
                used.add(job["storyKey"])
                added = True
                break
        if not added:
            break

    rest = sorted(jobs, key=lambda job: (-job.get("fit", 0), -job["id"]))
    for job in rest:
        if len(selected) >= TARGET:
            break
        if job["storyKey"] not in used:
            selected.append(job)
            used.add(job["storyKey"])
    selected.sort(key=lambda job: (-job.get("fit", 0), -job["id"]))
    return selected


def rule_briefing(items: list[dict]) -> list[str]:
    best = max(items, key=lambda item: item.get("fit", 0))
    lines = [
        f"오늘 {len(items)}개 공고에 적합 점수를 붙였습니다.",
        f"가장 높은 점수는 {best['company']}의 {best['fit']}점입니다.",
        "15년 경력보다 요구 연차가 짧으면 경력 점수가 낮아집니다.",
    ]
    if not any(item.get("payLabel") not in (None, "", "연봉 미기재") for item in items):
        lines.append("이번 목록에는 연봉이 적힌 공고가 없습니다. 그 항목은 낮게 두었습니다.")
    if not any("제주" in item["location"] or "재택" in (item.get("workTags") or []) for item in items):
        lines.append("제주나 재택 공고는 없습니다. 다른 지역 출근은 근무 점수가 낮습니다.")
    return lines


def gemini_briefing(items: list[dict]) -> list[str]:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key or not items:
        return []
    compact = [
        {"company": item["company"], "title": item["title"], "category": item["category"]}
        for item in items
    ]
    prompt = (
        "아래는 오늘 고른 국내 채용 공고입니다. 입력에 있는 회사명, 제목, 분야만 사용해 "
        "지원자가 오늘 볼 포인트를 한국어 세 문장으로 쓰세요. 연봉, 자격, 합격 가능성은 추측하지 마세요. "
        'JSON 객체만 반환하세요: {"briefing":["문장1","문장2","문장3"]}\n'
        + json.dumps(compact, ensure_ascii=False)
    )
    payload = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
        }
    ).encode("utf-8")
    endpoint = (
        f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent?"
        + urllib.parse.urlencode({"key": api_key})
    )
    try:
        response = json.loads(fetch(endpoint, payload, {"Content-Type": "application/json"}))
        parts = response["candidates"][0]["content"]["parts"]
        text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
        briefing = json.loads(text).get("briefing", [])
        return [clean_text(str(line)) for line in briefing[:3] if clean_text(str(line))]
    except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError, OSError, TypeError) as error:
        print(f"Gemini 처리 실패, 집계 문장으로 저장합니다: {error}", file=sys.stderr)
        return []


def previous_story_keys() -> set[str]:
    if not OUTPUT.exists():
        return set()
    try:
        previous = json.loads(OUTPUT.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    return {item["storyKey"] for item in previous.get("items", []) if item.get("storyKey")}


def main() -> None:
    profile = load_profile()
    known = previous_story_keys()
    names = [group["name"] for group in profile["groups"]]
    jobs = collect(profile)
    for job in jobs:
        decorate(job, names)
    apply_scores(jobs, profile)
    selected = choose(jobs, names)
    if not selected:
        if OUTPUT.exists():
            print("새 공고를 가져오지 못했습니다. 기존 목록을 유지합니다.", file=sys.stderr)
            return
        raise RuntimeError("조건에 맞는 국내 공고가 없습니다.")
    for job in selected:
        job["isNew"] = bool(known) and job["storyKey"] not in known
    briefing = rule_briefing(selected)
    ai_lines = []
    keywords = []
    for group in profile["groups"]:
        for keyword in group["keywords"]:
            if keyword not in keywords:
                keywords.append(keyword)
    output = {
        "generatedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "region": "한국",
        "source": "원티드",
        "briefingSource": "gemini" if ai_lines else "rules",
        "briefing": briefing,
        "profile": {
            "headline": profile.get("headline", ""),
            "note": profile.get("note", ""),
            "groups": names,
            "keywords": keywords,
        },
        "items": selected,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for job in selected:
        print(f"{job['fit']:3} {job['fitLevel']} {job['parts']} | {job['company']} | {job['title']}")
    print(f"{len(selected)}개 국내 공고를 {OUTPUT}에 저장했습니다.")


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass
    main()
