# Figma Bridge

이 브리지는 `채팅 -> 로컬 큐 서버 -> Figma 플러그인` 흐름으로 동작합니다.

## 목적

- 내가 터미널/채팅에서 작업을 적재
- Figma 플러그인이 로컬 큐를 자동 폴링
- 템플릿 생성 또는 payload 적용 자동 실행
- export PNG를 다시 로컬로 업로드

## 1회 세팅

1. Figma에서 `figma_creative_background_plugin` 폴더를 개발용 플러그인으로 import
2. 대상 파일의 `Steve 작업` 페이지에서 플러그인 실행
3. Bridge URL을 `http://127.0.0.1:8765`로 두고 `Start Bridge`
4. 플러그인 창은 닫지 않고 유지

## 로컬 서버 실행

```bash
python3 figma_bridge.py serve
```

## 템플릿 생성 작업 적재

```bash
python3 figma_bridge.py enqueue-bootstrap
```

플러그인이 연결돼 있으면 `template_landscape`, `template_square`가 자동 생성됩니다.

## payload 적용 작업 적재

먼저 배경과 카피 payload를 생성합니다.

```bash
python3 creative_background_generator.py \
  --csv creative_background_brief_template.csv \
  --backend mlx_sdxl_local \
  --local-python /tmp/yanadoo_mlx_flux_venv312/bin/python
```

그 다음 payload를 큐에 넣습니다.

```bash
python3 figma_bridge.py enqueue-payload \
  --payload agent_reports/creative_background_pipeline/figma_payload.json
```

플러그인이 이 작업을 받으면:

1. 템플릿 복제
2. 배경 이미지 반영
3. `slot_headline_1~5`, `slot_description_1~5` 개별 텍스트 채우기
4. PNG export
5. export PNG를 `agent_reports/figma_bridge/exports/<task_id>/`에 저장

## 상태 확인

```bash
python3 figma_bridge.py status
```

특정 task를 보려면:

```bash
python3 figma_bridge.py status --task-id <task_id>
```

## 이후 자동화

이제부터 사용자는 채팅으로 자연어 brief만 주면 됩니다. 나는 그 자연어를 brief row로 정리하고, 배경 생성 -> payload 생성 -> bridge enqueue -> export 수집 -> Google Ads 업로드까지 이어서 처리하면 됩니다.
