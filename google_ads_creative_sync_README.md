# Google Ads Creative Sync

구글 앱 캠페인에 텍스트·이미지 소재를 대량으로 추가하는 로컬 실행 도구입니다.

## 흐름

1. 소재 텍스트와 이미지 경로를 manifest CSV 또는 Google Sheet에 적습니다.
2. 스크립트가 대상 캠페인의 ad group inventory를 조회합니다.
3. 한 줄의 creative pack을 대상 ad group들로 fan-out 하면서 기존 `APP_AD`를 업데이트합니다.
4. `--apply` 없이는 `validate_only=True`로 실제 Google Ads API 검증만 수행합니다.
5. 적용 후에는 state 파일에 기록해서 같은 `creative_id`가 같은 ad group에 중복 반영되지 않게 합니다.

앱 캠페인 실계정 검증 결과, ad group당 활성 `APP_AD`는 1개 제한이 있으므로 기본 동작은 새 광고 생성이 아니라 기존 광고 asset 교체/병합입니다.

## Manifest 형식

- `creative_id`: 고유 ID. state dedupe 키에 사용됩니다.
- `status`: `READY` 또는 공란이면 실행, `SKIP`/`HOLD`면 건너뜁니다.
- `asset_mode`: `REPLACE` 또는 `MERGE`. 기본값은 `REPLACE`.
- `campaign_name` 또는 `campaign_id`: 대상 캠페인 식별자.
- `ad_group_names`: 비우면 해당 캠페인의 enabled ad group 전체에 배포합니다. 여러 개면 `|`로 구분합니다.
- `mandatory_ad_text`: 선택.
- `headline_1..5`
- `description_1..5`
- `image_1..20`: 로컬 파일 경로 또는 기존 asset resource name(`customers/.../assets/...`)

샘플 파일: `google_ads_creative_manifest_template.csv`

`REPLACE`는 manifest에 적은 headline/description/image 세트로 기존 app ad asset 구성을 교체합니다.
`MERGE`는 기존 asset 뒤에 새 asset을 붙이되, 앱 캠페인 한도(headline 5, description 5, image 20)를 넘으면 실패합니다.

## 실행

현재 로컬 Ads 환경:

- OAuth 설정 파일: `~/google-ads.yaml`
- Python 환경: `~/google-ads-stable-env/bin/python`

대상 inventory 확인:

```bash
../../google-ads-stable-env/bin/python google_ads_creative_sync.py \
  --csv google_ads_creative_manifest_template.csv \
  --customer-id 4729772776 \
  --google-ads-yaml ../../google-ads.yaml \
  --list-targets
```

validate-only:

```bash
../../google-ads-stable-env/bin/python google_ads_creative_sync.py \
  --csv google_ads_creative_manifest_template.csv \
  --customer-id 4729772776 \
  --google-ads-yaml ../../google-ads.yaml
```

실반영:

```bash
../../google-ads-stable-env/bin/python google_ads_creative_sync.py \
  --csv google_ads_creative_manifest_template.csv \
  --customer-id 4729772776 \
  --google-ads-yaml ../../google-ads.yaml \
  --apply
```

Google Sheet manifest 사용:

```bash
../../google-ads-stable-env/bin/python google_ads_creative_sync.py \
  --sheet-url "https://docs.google.com/spreadsheets/d/FILE_ID/edit?gid=123456789" \
  --asset-root /absolute/path/to/creative/files \
  --customer-id 4729772776 \
  --google-ads-yaml ../../google-ads.yaml
```

## 출력

- 실행 리포트: `agent_reports/google_ads_creative_sync/*.json`
- dedupe state: `agent_reports/google_ads_creative_state.json`

## 현재 계정 기준 활성 앱 캠페인

- `AOS_GA_ACa_first_attendance_bonus_day3`
- `AOS_GA_ACa_first_attendance_day2`
- `AOS_GA_ACa_SignUp_09`
- `AOS_GA_ACa_treasure_comp`
- `AOS_GA_ACa_bonus_treasure`
