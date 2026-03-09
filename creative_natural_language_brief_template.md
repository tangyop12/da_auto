# Natural-Language Intake

이제부터는 아래 형식으로 자연어로 주면 됩니다. 문장형이어도 되고, 키-값 형태여도 됩니다. 빠진 값은 내가 기본값으로 메웁니다.

## 고정값

- Figma 파일: `Steve 작업`
- 템플릿 페이지: `Steve 작업`
- 템플릿 프레임: `template_landscape`, `template_square`
- 배경 슬롯: `slot_bg_image`
- 출력 페이지: `Generated Creatives`
- 기본 asset mode: `REPLACE`

## 매번 주는 값

```text
브랜드/앱:
캠페인명:
ad group:

몇 개 만들지:
USP:
상황:
타깃:
스타일:
색감:
무드:
금지 요소:
레퍼런스 폴더:
스타일 레퍼런스 1장:
구조 레퍼런스 1장:

카피 방향:
필수 문구:
추가 메모:
```

## 실제 예시

```text
야핏무브용 소재 4개 만들어줘.
캠페인명: AOS_GA_ACa_first_attendance_bonus_day3
ad group: Always|Benefit

USP: 걷기만 해도 리워드가 쌓인다
상황: 출근길 걷기, 점심 산책, 퇴근 후 가벼운 이동
타깃: 20-40대 앱테크 관심층
스타일: clean premium lifestyle
색감: mint, cream, warm daylight
무드: energetic, light, rewarding
금지 요소: 텍스트, 로고, UI, 워터마크, 폰 목업
레퍼런스 폴더: /path/to/ad_library_refs
스타일 레퍼런스 1장:
구조 레퍼런스 1장:

카피 방향: 혜택이 바로 이해되는 짧은 성과형 카피
필수 문구: 출석 보너스
추가 메모: 과장된 코인 그래픽 말고 생활 장면 중심
```

## 내가 내부에서 하는 일

1. 자연어를 brief row로 구조화
2. 레퍼런스 이미지를 style / structure reference로 연결
3. 배경 프롬프트를 영어로 정리
4. 배경 이미지 생성
5. headline 1~5, description 1~5 생성
6. `figma_payload.json` 생성
7. Figma 템플릿 복제 + 텍스트 개별 레이어 반영 + PNG export
8. Google Ads 업로드 CSV 생성 및 반영
