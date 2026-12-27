# 프리스토리지 3채널 · 파트너스 보드 (웹 대시보드)

프리스토리지(@freestorage_kr)의 유튜브 쇼츠 · 쓰레드 · 인스타그램 3채널 발행 현황과
쿠팡 파트너스 상품(deals)을 한 화면에서 보는 정적 웹 대시보드입니다.

- 주소: https://apthink-cyber.github.io/freestorage-board/
- 원본: Pickle 미니앱 `mini-apps/shorts-partners-board` (같은 UI·데이터를 정적 페이지로 이식)
- 모든 개별 링크(YouTube Shorts · Threads · Instagram · 쿠팡 파트너스 · deals)는 새 탭에서 바로 열립니다.

## 구성

| 파일 | 설명 |
| --- | --- |
| `index.html` | 대시보드 화면 (3개 탭: 3채널 피드 · deals · 루틴·수익) |
| `data.json` | 빌드 시점의 데이터 스냅샷 (쇼츠·오늘 6회차 매트릭스·deals·파트너스) |
| `images/p<id>.jpg` | deals 상품 이미지 (`deals/images` 복사본) |
| `build_data.py` | `data.json` + `images/` 를 만드는 빌더 (Python 3 표준 라이브러리만 사용) |

## 다시 빌드하기

```bash
python3 build_data.py
git add -A && git commit -m "data: refresh" && git push
```

`build_data.py` 가 읽는 것 (기본 작업 폴더 `/workspace`):

- `deals/products.json`, `deals/images/`
- `scheduled-actions/…/notes.md` 6개
  - 📰 살림·절약·생활꿀팁 쇼츠 · 🛍️ 쿠팡 꿀템 쇼츠
  - 🧵 쓰레드 살림 · 🧵 쓰레드 쿠팡
  - 📸 인스타 살림 · 📸 인스타 쿠팡
- 프리스토리지 유튜브 채널 RSS (`UCxegvDK3-5_y73hurMirgOw`)
  - RSS가 일시 오류(503 등)면 `.rss_cache.json` 또는 `.mini-apps/*/rss_cache.json` 캐시로 대체합니다.
- `partners_snapshot.json` (있으면 파트너스 클릭·구매·수익 스냅샷으로 사용, 없으면 기본값)

옵션:

```bash
python3 build_data.py --workspace /workspace --out .
python3 build_data.py --no-rss          # RSS 새로 받지 않고 캐시만 사용
python3 build_data.py --rss-cache <path>
```

## 시간표 (2026-12-27 개편: 5+1)

| 회차 | 유튜브 | 쓰레드 | 인스타 | 카테고리 |
| --- | --- | --- | --- | --- |
| 살림 ① | 07:30 | 07:38 | 07:42 | 절약·생활비 |
| 살림 ② | 11:00 | 11:08 | 11:12 | 청소·수납·주방 |
| 살림 ③ | 14:30 | 14:38 | 14:42 | 생활꿀팁·팩트체크 |
| 살림 ④ | 17:30 | 17:38 | 17:42 | 가성비·다이소·쿠팡템 |
| 쿠팡 집중 | 19:30 | 19:50 | 19:54 | 쿠팡 꿀템 1편 |
| 살림 ⑤ | 22:00 | 22:08 | 22:12 | 1인가구·자취·주방 |

- `data.json` 의 `schedule` 은 현재(5+1) 시간표, `schedule_legacy` 는 개편 전 3+3(이슈 07:30·14:30·20:00 / 쿠팡 11:00·17:30·22:30)입니다.
- **2026-12-27 이전 날짜**의 `daily_status` 는 구 3+3 슬롯 그대로, **2026-12-27부터**는 5+1 슬롯으로 매핑됩니다(`SCHEDULE_CUTOVER_DATE` 기준).

## 참고

- 화면의 "빠른 실행"(콘텐츠 발행·실적 동기화 요청)은 Pickle 앱 전용이라 웹에서는 안내 문구로만 표시됩니다.
- 파트너스 실적 입력값은 브라우저 `localStorage` 에만 저장되며, 빌드 데이터의 기본값은 `data.json` 의 `partners` 입니다.
- 오늘 6회차 매트릭스는 `data.json` 을 빌드한 시점의 `today_matrix` 입니다. 새 회차를 반영하려면 `build_data.py` 를 다시 실행해 커밋·푸시하세요.
