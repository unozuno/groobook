# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

그루북 업무 자동화 웹앱 — an internal tool for Groobook (Korean educational publisher) that automates these workflows:
1. **포장전표 생성**: Parses Excel files, generates print-ready A4 PDF packaging slips
2. **청구서 메일 발송**: Parses billing Excel filenames, looks up campus emails, sends via Gmail SMTP
3. **공통발주서**: Form-driven generation of a 발주서 (purchase order) sheet plus 납품서 (delivery note) sheets in one xlsx, with an admin settings page for option lists, defaults and the campus address book
4. **분기발주서**: Upload a campus order Excel (추가발주 list / 최초발주 matrix) → one 발주서 sheet + one 납품서 sheet per campus, using per-quarter book specs and a price table kept in 설정; optionally appends the 납품서 sheets to the quarter's 견적서 workbook and re-totals its 견적서 sheet

## Running the App

```bash
python -m venv venv
venv\Scripts\activate       # Windows
# source venv/bin/activate  # macOS/Linux
pip install -r requirements.txt
uvicorn main:app --reload
```

Server runs at `http://127.0.0.1:8000`. There are no build or lint commands.

**Tests** (공통발주서 · 분기발주서):
```bash
pip install -r requirements-dev.txt
python -m pytest -q
```
Tests set `GROOBOOK_DATA_DIR` to a temp dir (see `tests/conftest.py`) so they never touch the real `data/` folder.

## Required Configuration

**`.env` file** (git-ignored, required for email feature only):
```env
GMAIL_ADDRESS=your-gmail@gmail.com
GMAIL_APP_PASSWORD=your-16-char-app-password
```

**청구서 수신 메일 주소**: 설정(`/order-settings`, two-level tabs: 공통발주서 [제작 종류·전달사항 문구·단가표] / 분기발주서 [교재정보·단가표·기타(납품처 순서)] / 공통 [주소록·기타]) → 주소록의 `이메일` 칸(학원당 1개)에서 관리한다. `campus_emails.json`(project root) 은 폐기 예정으로, schema v1→v2 마이그레이션 때 주소록으로 한 번 가져오는 용도로만 읽는다(주소록에 이미 값이 있으면 주소록 우선, 주소록에 없는 학원은 새 항목으로 추가). 모든 PC(EC2 포함)가 새 버전을 한 번 실행한 뒤 이 파일을 `git rm` 한다. `data/` 는 PC별이라 서버와 로컬 PC 의 주소록은 각자이며, 설정의 내보내기/가져오기로 맞춘다.

**`data/` directory** (git-ignored, auto-created on first use; override location with env `GROOBOOK_DATA_DIR`):
- `data/order_settings.json` — 공통발주서 admin settings (제작 종류, 선택지/기본값, 전달사항 문구, 주소록, 조건부 규칙). Seeded from `processors/order_form/seed.py` when missing; edited via `/order-settings`. Never hand-edit while the server runs.
- `data/orders/*.json` — archived source data of every generated 발주서 (source of truth for later 청구서 연동).
- Back up by copying the folder; `git pull` never touches it.

**WeasyPrint system libraries** (required for PDF generation):
- Windows: GTK3 runtime (tschoonj installer)
- macOS: `brew install pango glib`
- Linux: `libpango-1.0-0 libpangoft2-1.0-0 libgdk-pixbuf2.0-0`

## Architecture

### Request Flow — Packaging Slips

```
Browser upload → POST /api/process/{proc_type}
  → background threading.Thread
  → processors/{naeshin,quarterly,midterm}.py → slip_list[]
  → renderer/pdf_renderer.py (Jinja2 template → WeasyPrint → PDF bytes)
  → stored in tasks[task_id]
Browser polls GET /api/progress/{task_id} → GET /api/download/{task_id}
```

### Request Flow — Email Dispatch (two-step)

```
Browser upload → POST /api/email/scan
  → filename regex parse + 주소록(address_book) 이메일 lookup (공백·NFC 무시 비교)
  → preview table returned (stored in email_scans[scan_id])
User confirms → POST /api/email/send
  → background thread → email_sender.py → Gmail SMTP (port 587, STARTTLS)
```

### Request Flow — 공통발주서 (synchronous, no polling)

```
Browser loads /order-form → GET /api/order-settings (settings + field meta + today)
User fills form (vanilla JS in static/js/order_form.js mirrors server validation live)
  → POST /api/order-form/generate {order, force}
  → processors/order_form/service.generate()
      validation.validate()  → errors: 422 {errors}, warnings & !force: 409 {warnings}
      xlsx_builder.build_workbook() → verify.verify_workbook() (re-evaluates formulas vs compute.py)
      archive.archive_order() → data/orders/*.json
  → 200 xlsx bytes (Content-Disposition filename*=UTF-8''…) → browser downloads via blob
Admin: /order-settings ↔ GET/PUT /api/order-settings (+ /export, /reset); PUT checks expected_updated_at (409 on conflict)
```

Optional **file reflection** (checkboxes under the form, all **checked by default**; the 초기화 button leaves them as is; needs the server to run on the PC that owns the files, i.e. the local launcher, not EC2):
```
POST /api/order-form/reflect {order, targets:{invoice,marketing}, dry_run:true}  → plan (ok/skip/error per campus)
User confirms in a modal → generate (download) → POST /api/order-form/reflect {dry_run:false}
  processors/order_form/reflect.py → desktop_paths (find files) → workbook_io.safe_save (backup, verify, replace)
```
- 청구서: `<Desktop>/{YYYY}년 {MM}월 매출청구서_소모품/{YYYY}년 {MM}월 {납품학원} 청구서_소모품.xlsx` → append a sheet at the **end**, named `MMDD` + first 제품명 with all spaces removed (제작 종류가 명함이면 `MMDD명함`, max 31 chars). Existing sheet of the same name → skip.
  - Same save also adds one line to sheet 1 `견적서` (`estimate_sheet.py`): 품목 `소모품`, 적요 = the new sheet's first 제품명, 페이지·단가 blank, 수량 `='시트명'!C{합계행}`, 금액 `='시트명'!F{합계행}` (합계행 = `xlsx_builder.delivery_total_row`), 비고 `M/D 납품` (no zero padding, e.g. `10/8 납품`).
  - Line position: the 견적서 frame is found by the 머리글 row (품목·적요·수량·금액·비고) down to the first full-width merged separator row. First empty line (품목·적요·수량·금액 all blank) is used; when none is left a row is **inserted** at the separator (cells/merges/row heights/print area/in-sheet formulas are shifted by our own code because openpyxl's `insert_rows` moves none of those; ranges ending right above the separator grow). Formulas on other sheets pointing at 견적서 are not handled.
  - An **inserted** row keeps the per-cell styles of the row above it (merged edge cells restored, not recomputed by openpyxl). On every reflect the 견적서's last column (O) right border is removed for **all rows** (`estimate_sheet.strip_last_column_right_border`, user decision; other styles untouched).
  - If the 견적서 sheet/frame is not recognized → that campus is an `error` and nothing is written (sheet and 견적서 stay consistent). Safe-save compares the shifted 견적서 against the expected shifted snapshot (`compare_snapshots(expected=…)`).
- 마케팅팀: `<Desktop>/{YYYY}년 {MM}월 소모품 제작내역_Marketing팀.xlsx`, sheet `소모품출고내역`: find the campus block by the row-2 header, append below its last used row (일자·제품명·부수·페이지·단가, 금액 `=부수*단가` when 단가 given). No row insertion; same 일자+제품명+부수 → skip; not enough free rows → error.
- 발주집계: `<Desktop>/발주집계({M}월).xlsx` (월은 접수일자, 0 채움 `01월` 도 허용), 시트 `기타집계`. 6행부터 **A~Q열이 모두 빈 첫 구간**(필요한 줄 수만큼 연속)에 한 줄씩 입력, R열 이후는 무시. 모든 줄에 A=접수일자(날짜값, 서식 `m"월" d"일"`) · B=`Order.campus`(단일=납품학원, 다중=설정의 다중 표기) · D=제작종류 · E/F/G=규격/제본(C4)/용지를 `Order.spec`에서 — 표지형(안내문·명함·상품권·스템프보드·빙고판·포스터·상장·졸업장·초대장·엽서)은 표지 사이즈/용지(E7·C7), 그 외는 내지(E5·C5). H~P=발주서 표 A~I열 값(표지no·학교·교재명·본문no·수량·1도·청간지→2도 칸·4도·페이지합계), 추가 항목은 J=항목명·L=수량·Q=단가. 같은 일자+분원+교재명+수량이 있으면 skip, 납품서 모드는 skip. 납기일자가 없어도 발주집계는 반영한다 (`reflect._reflect_summary`).
- The year/month used to find the target files comes from the 접수일자 (empty → error); sheet-name MMDD, 견적서 비고 and 마케팅 일자 come from the 납품서 납품일 (발주서 납기일자). Missing file/campus block → skip (never creates files).
- Desktop resolution: 설정 `desktop_dir` > env `GROOBOOK_DESKTOP_DIR` > OS auto (Windows shell API, handles OneDrive-redirected Desktop). Names are compared ignoring spaces and in NFC (macOS stores Hangul as NFD).
- Cached values: openpyxl saves formulas without their calculated result, so viewers that do not (fully) recalculate (Quick Look, Numbers, Protected View) show 0/`-` for e.g. 견적서 수량·금액 that point at other sheets. Before every save `calc_cache.compute_cached` computes the result of **every** formula in the workbook (numbers, cell refs incl. other sheets, SUM, + - * / and parentheses, the 납품서 `=IF(AND(C>0,E<>""),C*E,"")` amount) and `safe_save(cached=…)` → `inject_cached_values` patches them into the sheet XML next to the formulas. Formulas it cannot evaluate (external-file links, VLOOKUP, ROUND …) keep the value stored in the original file, but only when the formula text is unchanged and the sheet is not the one whose values change (견적서 / 소모품출고내역). This also heals older rows whose cache was lost by earlier saves. Excel still recalculates on open (`fullCalcOnLoad`).
- 견적서 비고 cell: the 참조1 frame formats it `@\ "납""품"` (appends ' 납품'), so we write only `M/D`; if the cell has no such format we write `M/D 납품`.
- Package parts (`workbook_io.restore_original_parts` / `check_package_integrity`): openpyxl rewrites external links with a dangling `r:id` (Excel files carry 2 rels per link, openpyxl keeps 1) and re-serialises drawings, which makes Excel show the 'repair the workbook' prompt. After saving, `safe_save` puts the original `externalLinkN.xml` + rels (and drawing XML when its images are unchanged and, for a sheet with an inserted row, anchored above it) back byte-for-byte, then refuses to replace the file if any relationship is still dangling.
- Safety (`workbook_io.py`): refuses if `~$` lock file / not writable; backs up to `data/backups/` (last 30); saves to a temp file, **re-opens and compares** every pre-existing sheet (values, styles, merges, widths, images, external links) and only then `os.replace`s. openpyxl drops cached formula values and printer settings, so `fullCalcOnLoad` is set and Excel recalculates on open.
- Edits made in Excel after download are NOT reflected; reflection uses the values typed in the form (hence the 단가 column) plus the auto 단가 below.

**단가표 (unit price table)** — `settings.price_rules`, seeded from `processors/order_form/seed_prices.py` (the `단가표` sheet of `sample/발주서 단일화.xlsx`, rows 3–100; the 납품명세서 block from row 102 is NOT included) and edited in 설정 → 단가표 tab:
- A rule = 제작 종류 (`type_id`) + `when` (spec field → allowed values; empty = any; list = any of) + total 발주수량 range (`qty_min/max`) + exact 페이지합계 (`pages`) + `price` (`fixed` amount, `per_page` = 페이지합계×rate+base, or `None` = 직접 입력). **First matching rule wins**, so order matters. Spec values are compared with all whitespace removed (`200 스노우` == `200스노우`).
- Multi orders use the column-sum 발주수량 for tiers; one 단가 per 교재 for every campus 납품서.
- Precedence per 납품서 line: typed 단가 > auto 단가 > blank. If there is no auto 단가 (상장·초대장 계열, 빈 발주서/납품서 모드, combination not in the table) and the 단가 is blank while qty > 0 → error `PRICE_REQUIRED` (mirrored in `order_form.js`, which gets the auto value from `POST /api/order-form/price-quote`; the rule engine itself is NOT duplicated in JS).
- **납품서 모드 (UI label '납품서', mode `blank_delivery`; formerly 빈 납품서/납품명세서)**: rows 104–120 of the 단가표 sheet are seeded as rules with the reserved `type_id: "delivery"` (제품명 `product` + 납품학원 `campuses`, `price` fixed or `None`). Match = same 제품명 (spaces ignored) and 납품학원 in `campuses` (empty = every 납품학원); **first match wins**, so campus-specific lines (비닐봉투 → 대치·하남·송파크레오 300, 엘자화일 → 대치·하남·송파크레오·키비즈 500) sit above the general ones. 고3 모의고사 대봉투 / 고2 봉투모의고사 대봉투 (blue cells) and unknown products → 직접 입력 필수. `blank_order` stays always manual. Edited in 설정 → 단가표 → '납품서'; the 납품서 제품명 input suggests these product names (`dl-products`). Settings schema is v3 (v2 files get the delivery rules added on load).
- Deleting a 제작 종류 drops its rules on save (`delivery` rules are kept); a settings file without the `price_rules` key is seeded on load (an explicit `[]` is respected).

Modes: `order` (registered type), `blank_order` (빈 발주서, free-text spec), `blank_delivery` (UI '납품서', delivery sheet only; the 납품학원 field is always called 납품학원, not 수령자). `order_type: multi` adds a per-campus distribution matrix → one 납품서 sheet per campus (`납품서_{캠퍼스}`), 발주수량 = column sums.

### Request Flow — 분기발주서 (two-step, stateless)

```
Admin first: /order-settings → 분기발주서 > 교재정보 탭 → 분기 슬롯 추가 → 교재정보 엑셀/csv 업로드
  → POST /api/quarterly-order/parse-books (parse only) → slot.books in page state → [저장] (PUT /api/order-settings)
/quarterly-order → GET /api/quarterly-order/slots (slots + today)
  → POST /api/quarterly-order/scan (multipart: file, slot_id, kind=additional|initial)
      processors/quarterly_order/parse_orders.py → rows [(분원, 교재명, 부수)]
      → campuses (name/alias match), books (match + difflib candidates), slot_books (with auto_price)
  → browser: user fixes unmatched 교재명 (candidate buttons / 전체보기 popup) and may edit 단가
  → POST /api/quarterly-order/generate {slot_id, dates, campus_text, rows, book_map, prices}
      service.build_doc() re-validates everything → 422 {errors} or 200 xlsx (builder.build_workbook)
```
- The server keeps **no state between scan and generate**: the browser sends the scanned `rows` back. `generate` never trusts the scan and blocks (no file) on any error: unknown 교재명 (`'○○' 교재명을 찾을 수 없어서 다음으로 진행할 수 없습니다.`), 분원 not in the address book by 캠퍼스명 or 약칭, missing/≤0 단가, bad 부수, missing dates/납품학원.
- **Order files** (`.xlsx`, always the **last sheet**, header on row 2, data from row 3): 추가발주 = A 분원명 · B 교재명 · C 부수 until the `계` row; 최초발주 = 교재명 column + one column per 분원 up to the `계` column (line breaks inside header cells removed), rows until `계`; blank/0 cells = no order. A header that does not fit the chosen kind is an error.
- **교재정보 file** (`books.parse_book_file`, xlsx or csv utf-8/cp949): same columns as the 발주서 table (NO·규격·제본·내지 2·표지 2·코팅·교재명·발주수량·1도·청간지·4도·페이지합계). The header row is found by the `교재명` cell (must be column I), so both a row-1 table and the row-7 발주서 layout work; reading stops at `합계`. Uploading replaces the slot's books. Duplicate names in a slot are an error.
- **Matching**: `models.norm_text` (NFC, all whitespace removed, case-insensitive) for 교재명, 분원명 and price conditions; `norm_size` also treats `×`/`x`/`*` alike.
- **Settings (schema v7)**: `address_book[].aliases` (약칭, unique across the whole book incl. names; v4→v5 fills `quarterly_order/seed.SEED_ALIASES` for known campuses), `quarterly_slots[{id, year, quarter, books}]` ((year, quarter) unique), `quarterly_price_rules[{sizes, papers, prints, page_min, page_max, rate, base}]` — 단가 = 페이지합계 × rate + base, **first matching rule wins**, empty list = any; seeded only when the key is missing. v5→v6 adds `quarterly_campus_order` (견적서 납품처 order, seeded from `quarterly_order/seed.SEED_CAMPUS_ORDER` only when the key is missing); v6→v7 drops the short-lived per-slot `estimate_path` (the 견적서 file is found by 접수일자 now). Edited in 설정 → 분기발주서 tabs '교재정보' (book table is read-only; re-upload to change), '단가표' and '기타' (납품처 order list). 초기값으로 되돌리기 also clears the slots.
- **Output** (`builder.py`, layout from `newtaskasset/분기발주서sample.xlsx`, git-untracked):
  - `발주서`: row-1 title in 3 merged cells over A~O, all bold 20pt: `A1:G1` `그루북 최선` (right) · `H1` `{quarter}분기` on yellow `FFFF00` · `I1:O1` `교재 제작 요청서` (left); no year; `N2:O2` = 작업번호 (text `@`, bold 20pt, 0 prefix kept; optional), rows 2–5 접수일자/납기일자 (date value in the same `xlsx_builder.DATE_FMT` as 공통발주서 = Excel's long date → `2027년 12월 31일 금요일` on Korean settings; the cell is merged `C:E` because Excel shows `###` for a date wider than its cell — never overflows like text) / 납품학원 (`C4:E4`, merged + centered; **최초발주는 서버가 `최선전분원` 으로 고정** — request `kind=initial`) / 포장 (`C5:E5`, merged + centered) (납품학원 auto-filled by the browser after `scan` with the 분원 names as written in the order file that ordered ≥1 copy, joined by `, `; kept in a hidden input, not shown or editable on screen) (포장 fixed text), header row 7, books from row 8 sorted by the **교재정보 NO ascending** (no NO → last, ties keep first-appearance order; 납품서 lines follow the same order) with quantities summed over campuses and the **registered** 교재명, column A = that registered NO (not a running number; the 납품서 `no` column stays 1,2,3…), 합계 row with SUMs. Only columns A–O: the sample's P column (`=J*N`) and `/8000` cell are intentionally omitted, 덩이수 (O) stays blank, no yellow fills. N = `=K+L+M` when the registered parts add up to 페이지합계, else the registered number.
  - `납품서_{약칭}` — 공통발주서 납품서와 같은 A~F columns (`builder.write_delivery_sheet`, own `QC_*` constants) but with its own Excel column widths — A no 7.25 · B 제품명 43.85 (left-aligned, 10pt bold) · C 수량 / D 페이지 / E 단가 11.6 · F 공급액 17 — and a **single header row 7** (no·제품명·수량·페이지·단가·공급액, no 인쇄단가 row) so the first item row is **8** (`builder.DELIV_FIRST_ROW`); 납품일/수령자 **labels in A, values in B** (no merging; date uses `DATE_FMT`; the 3·4행 underline only under A~B, no vertical line between C5 and D5), 공급자/그루북 E5/F5; double line between header (7) and first item (8), 합계 in column A (SUM of C / F, amount `=C*E`). 작업번호 in merged `E2:F2` (row 2, no border, centered, bold 20pt, `@`; left blank in sheets reflected into the 견적서). **최초발주**: every book of the slot is listed in 교재정보(설정) order for each campus; books the campus did not order have 수량·공급액 cells completely empty (no formula) but keep 페이지·단가 (단가 = typed > auto, may stay blank — never an error for unordered books). (sheet name uses the address book's **first 약칭**, or the official 캠퍼스명 when it has none, e.g. `납품서_송파`, `납품서_대치본원`; the 수령자 cell uses the same 약칭 (or official name when none); sheets in address-book order; campuses resolving to the same entry are merged): amount `=D*F`, 납품일 = 납기일자, rows per `xlsx_builder.delivery_row_count` (5/10/n), address/contact from the address book (no external VLOOKUPs).
  - One 단가 per 교재 for every campus: typed in the review screen > auto quote. A **blank** 단가 cell means 'use the auto quote' (same display as 공통발주서: the auto price is the placeholder, a small note below says `자동 단가` / `수정됨 (자동 N)` / `자동 단가와 같음` / `직접 입력 필요`; no reset button — clear the cell to go back; the browser sends only non-blank prices, and the server also treats ''/None as blank). A typed value must be a number ≥ 1; with neither a typed value nor an auto quote → error. Saved through `xlsx_builder.workbook_bytes` (cached formula values injected).
- Both file inputs (발주 엑셀 on the 작성 화면, 교재정보 in 설정) use the 중등 청구서-style dashed **drag & drop / click area** (`.upload-area.compact`) (`OF.enableFileDrop` puts the dropped file into the hidden `<input type=file>` and fires `change`; wrong extension → toast).
- Download name: `{YYMMDD of 접수일자} 그루북 최선 {N}분기 교재발주.xlsx` (e.g. `261230 그루북 최선 1분기 교재발주.xlsx`). Nothing is archived.
- **생성 후 파일 반영** (own section '생성 후 파일에 반영' below the review section like 공통발주서 — add new post-generate jobs as checkboxes there; both **on by default**; same local-PC limitation as 공통발주서 reflection). Flow: `POST /api/quarterly-order/reflect {generate body, targets:{estimate, summary}, dry_run:true}` → choiceDialog (반영하고 생성 / 파일만 생성 / 취소) → generate download → reflect `dry_run:false` → report list (`[견적서]` / `[발주집계]` items, each file saved independently). Input errors → the same 422 as generate. Duplicates are never compared (the same 납품일·교재·수량 can legitimately come in again), so repeating a reflect adds again.
  - **견적서** (`estimate.py`) file: `<Desktop>/{YYYY}년 {MM}월 매출청구서_내신교재/{YYYY}년 {MM}월 윤이사님 SEC {1~4}분기 교재 청구서.xlsx` — year/month from the **접수일자**, the quarter digit is ignored (names compared without spaces/NFC; per-campus `… 청구서_내신교재.xlsx` files never match). Missing 접수일자 / folder / file, or 2+ candidates → `error`, nothing written. Never creates the file. No path setting exists any more.
  - 견적서 table = first sheet, rows below the B-column `납품처` header until the first empty B. B values and sheet names map to campuses via address book name/alias; values not in the address book (e.g. SIS) are matched by their text. A campus not in the table → `skip` (others continue).
  - Sheet name `{첫 약칭 or 캠퍼스명}{n}`, n = max existing number + 1 (a sheet without a number, e.g. `죽전`, counts as 1). Position: right after the campus's last sheet; otherwise before the first sheet of a campus later in `quarterly_campus_order`; otherwise at the end (`safe_save(order_after=…)`).
  - No duplicate check: every run appends a new numbered sheet.
  - Every 견적서 row whose campus has sheets gets G = `=시트1!C{합계}+시트2!C{합계}…` and K = same with column F (합계 row = the `합계` cell in column A of each sheet; **older sheets already in a 견적서 may use the A~F layout (합계 in A, 수량 header in C7 → C/F) or the B~G layout (합계 in B → D/G); the short-lived A~G layout (제품명 B:C merged) has 합계 in A and `수량` in D7 → D/G; all are read per sheet so they can be mixed); sheet names quoted only when needed (`'1동탄1'`, `'MPC1'`). 비고 and other cells untouched. Saved with backup + verification + original external-link parts restored + cached values.
  - **발주집계** (`summary.py`): `<Desktop>/발주집계({N}월).xlsx` (N = **접수일자** month — the 일자 column A still gets the 납기일자; `01월` also accepted), sheet `기타집계`; missing file / sheet / locked → `error`. One row per **발주서 line** (quantity = the summed 발주수량), written to the first block of free rows (A~Q all empty, from row 6, same as 공통발주서): A 일자=납기일자 (`m"월" d"일"`) · B 분원=납품학원(`, ` 구분)의 맨 앞 분원 + ` 외 N` (하나면 이름만, 발주 엑셀에 적힌 그대로; 최초발주는 `최선전분원`) · C 학년·I 학교·Q 단가 blank · D 구분=`{N}분기` (e.g. `1분기`) · E 규격/F 제본/G 용지(내지) from the registered book · H 표지no = K 본문No = 교재정보 `NO` · J 교재명 · L 수량 · M 1도 / N 2도(청간지) / O 4도 / P 합계.

### State Management

All task state lives in two in-memory dicts in `main.py` (`tasks`, `email_scans`). State is lost on server restart. Do **not** run with `--workers > 1` (multi-process would break shared state). 공통발주서 settings are file-backed (`data/order_settings.json`) behind a module lock with atomic replace.

## Key Files

| File | Role |
|---|---|
| `main.py` | All FastAPI routes + in-memory task store |
| `processors/naeshin.py` | "비법전수 내신노트" Excel parser — fixed banding of 30 |
| `processors/quarterly.py` | Quarterly textbook parser — reads banding from Excel |
| `processors/midterm.py` | Midterm/finals parser — 3 sub-types (본책/미니북/교사용) |
| `processors/email_sender.py` | Filename regex, campus email lookup, SMTP sender |
| `renderer/pdf_renderer.py` | Selects Jinja2 template by `proc_type`, renders PDF bytes |
| `renderer/templates/slip_naeshin.html` | A4 landscape, 2×2 slip grid |
| `renderer/templates/slip_midterm.html` | A4 landscape, 2×3 slip grid (also used for quarterly) |
| `templates/work.html` | Reusable upload page — `{{ show_banding }}` flag controls midterm banding inputs |
| `campus_emails.json` | Legacy campus → email map; read once by the v1→v2 settings migration only (to be removed) |
| `processors/formula_eval.py` | Minimal Excel formula evaluator (cell refs, SUM, arithmetic chains); shared by 중등 청구서 and 공통발주서 verification |
| `processors/order_form/fields.py` | The 14 spec field ids/labels/groups — single source of truth for settings JSON, request JSON and the JS |
| `processors/order_form/pricing_models.py` / `seed_prices.py` | 단가표 rule schema; seed rules transcribed from the sample 단가표 sheet |
| `processors/order_form/seed.py` | Initial settings: 15 제작 종류 (지시서 4-1/4-2), rules, 53-campus address book |
| `processors/order_form/settings_models.py` / `settings_store.py` | Pydantic schema + validation; load/save/reset of `data/order_settings.json` |
| `processors/order_form/models.py` | `OrderRequest` (raw strings from the browser) and normalized `Order`/`Item`/`DeliveryNote` dataclasses |
| `processors/order_form/validation.py` | Error/warning codes with Korean messages and `path`s; builds `Order` incl. per-campus deliveries |
| `processors/order_form/compute.py` / `naming.py` / `pricing.py` / `rules.py` | Pure calculations; filename & sheet-name rules; `pricing.quote` / `fill_unit_prices` (단가표 engine); JS-rule reference impl |
| `processors/order_form/xlsx_builder.py` / `verify.py` | openpyxl sheet writers (cell map documented inline) and post-build formula verification |
| `processors/order_form/service.py` / `archive.py` | Generate pipeline; JSON archive of each order |
| `templates/order_form.html` + `static/js/order_form.js` | 발주서 작성 UI (state → render; combobox = `<input list>` + `<datalist>`) |
| `templates/order_settings.html` + `static/js/order_settings.js` | Admin settings UI (types, options/defaults, messages, address book, export/import/reset) |
| `static/js/order_common.js` | Shared helpers: combobox, confirm modal, toast, blob download |
| `processors/order_form/desktop_paths.py` / `workbook_io.py` / `reflect.py` | Desktop & target-file lookup; safe in-place editing of existing xlsx; invoice-sheet / marketing-row reflection |
| `processors/quarterly_order/models.py` / `seed.py` | 분기발주서 settings schema (book, slot, price rule), text normalizers; seed price table and campus aliases |
| `processors/quarterly_order/books.py` / `parse_orders.py` | 교재정보 file parser, book lookup + similar-name suggestions; 추가발주/최초발주 order file parsers |
| `processors/quarterly_order/pricing.py` / `campuses.py` | Price quote from `quarterly_price_rules`; 분원명 → address-book entry by name or alias |
| `processors/quarterly_order/builder.py` / `service.py` | 발주서 + 납품서 sheet writers; `scan` / `build_doc` / `generate` / `reflect` |
| `processors/quarterly_order/estimate.py` / `summary.py` | 견적서 file lookup (접수일자 year·month), 납품서 sheet insertion/numbering, 견적서 G/K re-totals / 발주집계 '기타집계' rows |
| `templates/quarterly_order.html` + `static/js/quarterly_order.js` | 분기발주서 작성 UI (upload → review with candidates / 전체보기 popup / editable 단가 → download) |
| `tests/` | pytest suite for 공통발주서 and 분기발주서 (`test_quarterly_order.py`, `test_quarterly_estimate.py`, `test_quarterly_summary.py` — the `newtaskasset/초기견적서.xlsx` / `발주집계(12월).xlsx` cases run only when present) (compute, validation, naming, builder, settings store, API, reflect); `tests/xlsx_fixtures.py` builds fake invoice/marketing workbooks, `sample/참조*.xlsx` tests run only when present |

## Excel Parsing Conventions

- **naeshin**: Row 3 = campus names, Row 4 = quantities
- **quarterly**: "밴딩" column in sheet contains banding value; rows = books, cols = campuses
- **midterm**: Books are columns, campuses are rows; even/odd rows alternate teacher vs. total quantities
- **email filenames**: Must match pattern `YYYY년 MM월 캠퍼스명 청구서_내신교재.xlsx`

## 공통발주서 Conventions

- Reference workbook: `sample/발주서 단일화.xlsx` (git-ignored). Sheet `발주서(sample)` / `납품서((sample)` define the output layout; `발주서단일화` holds the option matrix; `인수처주소및담당자` the address book.
- Output deviations from the sample (intentional): no yellow input-cell fills (white; only the green header row keeps a fill); 표지 row has 사이즈/코팅/동판 in E7/F7/G7; row 9 = 생산처 전달사항 (red, bold 14, merged B9:J9); 페이지합계 I column is a formula; the `/8000` cell is omitted; 공급액 = `=IF(AND(C>0,E<>""),C*E,"")`; no external links.
- 납품서 합계 행의 페이지(D)·단가(E) 칸은 합산하지 않고 공란(None). Item rows: 발주서 = exactly as many as items (min 1); 납품서 = 5 rows for ≤5 items, 10 for 6–10, otherwise item count (`delivery_row_count`); totals row formulas follow. 발주서/납품서 표 바깥 테두리는 medium, 안쪽은 thin; 발주서 열 너비(엑셀 단위) C=33·A~J 나머지 11; 납기일자 라벨 E2, 값 F2:H2 병합(가운데). Numeric blanks are written as `None`, never 0.
- 간지/표지 사이즈의 '내지 따름' is **off by default** and a type's `null` default leaves the field blank. The toggle works only when the current 내지 사이즈 is among that field's options (공백 무시 비교); otherwise clicking it shows a transient amber note (only after the click, floating over the input so the label row never wraps), and changing 내지 사이즈 to a value outside the options switches it off. Typing a value by hand is always allowed (`rules.can_follow` is the reference impl of `canFollow` in `order_form.js`).
- **납품서 추가 항목** (택배비·퀵배송비·디자인비·표지디자인비·내지디자인비 + 직접 입력, `EXTRA_PRESETS`): request `extras` (single / 납품서 mode) or `extras_by_campus` (multi, keyed by 분배표 학원명), columns 항목·수량·단가(공급액 = 수량×단가). 단가 precedence = typed > 추가 항목 단가표 auto > error `EXTRA_PRICE_REQUIRED` when qty > 0 (`POST /api/order-form/price-quote` also returns `extras` / `extras_by_campus` quotes). 단가표 = `price_rules` with reserved `type_id: "extra"` (항목명 `product` + 납품학원 `campuses`, 고정 금액 or 직접 입력, first match wins; edited in 설정 → 단가표 → '추가 항목'; `pricing.quote_extra`), no seed rows. They are appended after the 품목 lines of the 납품서 only (never on the 발주서 sheet), count toward the 5/10/n row rule and the totals, and are also written to 마케팅팀 파일 (페이지 blank) and the 청구서 sheet. UI: `order_form.js` keeps `state.extras` / `state.distExtras[분배표 행 id]`; multi shows one block per campus with 선택 학원/전체 학원 복사(덮어쓰기).
- Filenames: `{YYMMDD 오늘, Asia/Seoul} 그루북 {학원|다중이름} {종류}발주.xlsx`; 납품서 mode: `… {납품학원} 납품서.xlsx`. Sheet names sanitized to Excel rules (31 chars, no `\ / ? * [ ] :`) and de-duplicated with ` (2)`.
- 작업번호 is optional: empty → warning `JOB_NO_MISSING` (blank cell in the sheets), never an error.
- Validation codes (`validation.py`) are mirrored in `order_form.js` — change both together.
- 빈 발주서 / 납품서 are **reserved 제작 종류** (`OrderType.kind` = `blank_order` / `blank_delivery`, ids/names fixed, seeded at the end of `types`, schema v4 appends them to older files). They cannot be renamed/duplicated/deleted in 설정, but can be reordered (the 발주서 작성 dropdown follows `types` order). `blank_order` has editable defaults/options/item defaults like other types (mode stays `blank_order`, free-text spec); `blank_delivery` has no content (only its dropdown position) and is excluded from the 단가표 type select. 졸업장/엽서 are independent copies of 상장/초대장 in the seed.
- 작업번호는 앞자리 0 보존을 위해 항상 문자열(`@` 서식)로 쓴다. 발주서 I3 과 납품서 F3 에 들어가지만, 청구서 파일에 붙는 납품서 시트(`reflect.py`, `include_job_no=False`)에는 넣지 않는다. `blank_delivery` 모드에서는 작업번호 입력란을 숨기고 `JOB_NO_MISSING` 경고도 내지 않는다(F3 도 비움). 발주서 제목의 제작 종류 셀(D1:E1)은 검정 글씨 + 배경 RGB(252,213,130)=`FCD582`. 납품서 8행(머리글)·9행(첫 품목) 사이는 이중선. 숫자 서식 `NUM_FMT`=`#,##0;-#,##0;;@` 이라 0은 공란으로 보인다(값은 0 그대로).

## Git & Commit Guidelines

- **Atomic Commits:** Follow `.claude/rules/commit-convention.md` strictly.
- **State Management:** Keep track of unpushed local commits.
- **Push Strategy:** Do not push automatically. After completing a logical set of tasks, ask the user if they want to:
  1. **Squash & Push:** Combine multiple local commits into one clean commit and push.
  2. **Straight Push:** Push all local commits as they are.
  3. **Wait:** Keep working without pushing.
