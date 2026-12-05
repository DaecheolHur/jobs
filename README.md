# 국내 맞춤 채용

원티드에 공개된 국내 채용 공고를 하루 한 번 모아, `profile.json`의 기술과 제목이 겹치는 것만 보여 줍니다.

페이지: https://daecheolhur.github.io/jobs/

기준은 병원 정보시스템과 Windows 응용 프로그램 경력입니다. 이력서 원문, 전화번호, 메일, 주소, 연봉은 올리지 않습니다. 기준을 바꾸려면 `profile.json`의 `queries`와 `keywords`를 수정한 뒤 올리면 됩니다. 제주 근무 공고가 있으면 목록 위에 옵니다.

GitHub Actions가 한국 시간 오전 9시 23분쯤 수집합니다. 저장소 Secrets에 `GEMINI_API_KEY`가 있으면 같은 공고로 짧은 브리핑을 만들고, 없으면 건수 집계 문장을 사용합니다.
