# da_auto

야핏무브용 광고 소재 자동화 도구 모음입니다.

현재 기준 흐름:

1. Meta Ad Library / Google Ads Transparency Center / 커머스 레퍼런스 페이지에서 레퍼런스를 수집
2. `people` / `icon` 두 트랙으로 reference plan 생성
3. 배경 생성
4. 최종 배너 렌더
5. Figma 반영은 선택
6. Google Ads 업로드는 기본 `hold` (`skip`) 상태

## 핵심 특징

- Google Ads 업로드는 기본 `skip`
- `people` 트랙: 한국인처럼 보이는 현실적인 인물 중심 커머스 비주얼
- `icon` 트랙: 아이콘, 뱃지, 코인, 오브젝트 중심 퍼포먼스 비주얼
- Firefly + ComfyUI / MLX / ChatGPT web fallback 체인 지원
- Figma bridge / plugin 유지

## 주요 파일

- `creative_chat_pipeline.py`
  - 전체 파이프라인 오케스트레이터
- `creative_background_generator.py`
  - 배경 생성기
- `creative_banner_renderer.py`
  - 텍스트 합성 및 최종 배너 렌더
- `creative_reference_plan.py`
  - `people/icon` reference plan 생성기
- `browser_automation/capture_reference_images.js`
  - ad library / commerce 페이지 레퍼런스 캡처기
- `google_ads_creative_sync.py`
  - Google App campaign 업로드기

## 다른 맥에서 세팅

1. Python 의존성 설치

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

2. 브라우저 자동화 설치

```bash
cd browser_automation
npm install
npx playwright install chromium
cd ..
```

3. 선택 세팅

- Firefly: `FIREFLY_ACCESS_TOKEN` 또는 `FIREFLY_CLIENT_ID` + `FIREFLY_CLIENT_SECRET`
- OpenAI fallback: `OPENAI_API_KEY`
- Gemini fallback: `GEMINI_API_KEY`
- Google Ads: `google-ads.yaml`
- ComfyUI: 로컬 설치 후 `./start_comfyui_flux_server.sh`

## 레퍼런스 구조

```text
references/
  people/
    meta/
    google/
    commerce/
  icon/
    meta/
    google/
    commerce/
```

## 레퍼런스 캡처

```bash
node browser_automation/capture_reference_images.js \
  --url "https://www.facebook.com/ads/library/..." \
  --provider meta \
  --track people \
  --output-dir references

node browser_automation/capture_reference_images.js \
  --url "https://adstransparency.google.com/..." \
  --provider google \
  --track icon \
  --output-dir references
```

## reference plan 생성

```bash
python3 creative_reference_plan.py \
  --reference-root references
```

## 기본 실행

Google Ads는 기본 hold 상태입니다.

```bash
python3 creative_chat_pipeline.py \
  --csv creative_background_brief_template.csv \
  --creative-tracks people,icon \
  --reference-dir references \
  --reference-plan-json references/reference_plan.json
```

Google Ads validate:

```bash
python3 creative_chat_pipeline.py \
  --csv creative_background_brief_template.csv \
  --creative-tracks people,icon \
  --reference-dir references \
  --reference-plan-json references/reference_plan.json \
  --customer-id 4729772776 \
  --google-ads-yaml /path/to/google-ads.yaml \
  --google-ads-mode validate
```

Google Ads apply:

```bash
python3 creative_chat_pipeline.py \
  --csv creative_background_brief_template.csv \
  --creative-tracks people,icon \
  --reference-dir references \
  --reference-plan-json references/reference_plan.json \
  --customer-id 4729772776 \
  --google-ads-yaml /path/to/google-ads.yaml \
  --google-ads-mode apply
```

## 참고

- `creative_pipeline_project.json`: Figma 프로젝트 기본값
- `figma_creative_background_plugin/`: Figma 개발용 플러그인
- `comfyui_workflows/`: ComfyUI API workflow 템플릿
