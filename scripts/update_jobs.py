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
from collections import Counter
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
        bucket.sort(key=lambda job: (-job["score"], -job["id"]))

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

    rest = sorted(jobs, key=lambda job: (-job["score"], -job["id"]))
    for job in rest:
        if len(selected) >= TARGET:
            break
        if job["storyKey"] not in used:
            selected.append(job)
            used.add(job["storyKey"])
    selected.sort(key=lambda job: (
        0 if "제주" in job["location"] else 1,
        0 if any(word in job["title"] for word in ("재택", "원격")) else 1,
        -job["score"],
        -job["id"],
    ))
    return selected


def rule_briefing(items: list[dict]) -> list[str]:
    counts = Counter(item["category"] for item in items)
    lines = [f"오늘 국내 공고 {len(items)}개를 골랐습니다."]
    parts = [f"{name} {counts[name]}개" for name in counts if counts[name]]
    if parts:
        lines.append("분야별로 " + ", ".join(parts) + "입니다.")
    if items:
        lines.append(f"먼저 볼 만한 공고는 {items[0]['company']}의 {items[0]['title']}입니다.")
    if not any("제주" in item["location"] for item in items):
        lines.append("이번 수집에는 제주 근무 공고가 없습니다.")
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
    selected = choose(jobs, names)
    if not selected:
        if OUTPUT.exists():
            print("새 공고를 가져오지 못했습니다. 기존 목록을 유지합니다.", file=sys.stderr)
            return
        raise RuntimeError("조건에 맞는 국내 공고가 없습니다.")
    for job in selected:
        job["isNew"] = bool(known) and job["storyKey"] not in known
    ai_lines = gemini_briefing(selected)
    briefing = ai_lines or rule_briefing(selected)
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
    print(f"{len(selected)}개 국내 공고를 {OUTPUT}에 저장했습니다.")


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass
    main()
