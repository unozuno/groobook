/* 분기발주서 작성 페이지: 발주 엑셀 확인(scan) → 교재명·단가 확인 → 생성(generate) */
(() => {
  const { esc, fetchJson, postJson, toast, confirmDialog, choiceDialog, planItemsHtml, filenameFromDisposition, downloadBlob, parseInt0 } = OF;
  const $ = id => document.getElementById(id);

  const KIND_HINT = {
    additional: '추가발주: 마지막 시트를 읽습니다. 2행 머리글(분원명·교재명·부수), 3행부터 "계" 전까지.',
    initial: '최초발주: 행이 교재명, 열이 분원명인 표를 읽습니다. 칸의 숫자가 그 분원의 부수입니다.',
  };

  const state = {
    slots: [],
    scan: null,       // 서버 scan 결과
    bookMap: {},      // 발주 엑셀의 교재명 → 등록된 교재명
    prices: {},       // 등록된 교재명 → 직접 입력한 단가(문자열). 비어 있으면 자동 단가를 쓴다
    busy: false,
  };

  const kind = () => document.querySelector('input[name="kind"]:checked').value;
  const slotBook = name => state.scan.slot_books.find(b => b.name === name) || null;
  const priceOk = v => { const p = parseInt0(v); return p.ok && p.value > 0; };
  const autoPrice = name => { const b = state.scan && slotBook(name); return b && b.auto_price != null ? b.auto_price : null; };
  /** 공통발주서와 같은 안내: 자동 단가 / 수정됨 (자동 N) / 자동 단가와 같음 / 직접 입력 필요 */
  function priceNote(name) {
    const typed = String(state.prices[name] ?? '').trim();
    const auto = autoPrice(name);
    if (auto == null) return typed === '' ? { text: '직접 입력 필요', kind: 'manual' } : { text: '', kind: '' };
    if (typed === '' ) return { text: '자동 단가', kind: 'auto' };
    const v = priceOk(typed) ? parseInt0(typed).value : null;
    if (v == null) return { text: '', kind: '' };
    return v !== auto ? { text: `수정됨 (자동 ${auto.toLocaleString()})`, kind: 'edited' } : { text: '자동 단가와 같음', kind: 'auto' };
  }

  /** 칸이 비어 있으면 자동 단가가 적용된다. 값을 적었다면 올바른 숫자여야 한다. */
  const priceState = name => {
    const typed = String(state.prices[name] ?? '').trim();
    const auto = autoPrice(name);
    if (typed === '') return { ok: auto != null, effective: auto, custom: false };
    const ok = priceOk(typed);
    return { ok, effective: ok ? parseInt0(typed).value : null, custom: ok && typed.replace(/,/g, '') !== String(auto) };
  };

  // ───────────── 기본 정보 ─────────────
  function renderSlots() {
    const sel = $('slotSelect');
    sel.innerHTML = state.slots.map(s => `<option value="${esc(s.id)}">${esc(s.label)} (교재 ${s.count}권)</option>`).join('');
    $('slotHint').innerHTML = state.slots.length ? ''
      : '등록된 분기가 없습니다. <a href="/order-settings">설정 → 분기발주서 → 교재정보</a>에서 먼저 등록해 주세요.';
    syncScanBtn();
  }

  function syncScanBtn() {
    $('scanBtn').disabled = state.busy || !state.slots.length || !$('orderFile').files.length;
    $('kindHint').textContent = KIND_HINT[kind()];
  }

  function clearReview() {
    state.scan = null;
    state.bookMap = {};
    state.prices = {};
    for (const id of ['reviewSection', 'reflectSection', 'generateRow']) $(id).style.display = 'none';
    $('errorSection').style.display = 'none';
  }

  function showErrors(errors) {
    $('errorList').innerHTML = errors.map(m =>
      `<li class="issue error" style="cursor:default;"><span class="badge badge-error">오류</span><span>${esc(m)}</span></li>`).join('');
    $('errorSection').style.display = '';
    $('errorSection').scrollIntoView({ block: 'nearest' });
  }

  // ───────────── 확인 화면 ─────────────
  function setBook(raw, name) {
    state.bookMap[raw] = name;
    if (!(name in state.prices)) state.prices[name] = '';
  }

  function renderCampuses() {
    const list = state.scan.campuses;
    const missing = list.filter(c => !c.name);
    $('campusCount').textContent = `${list.length}곳`;
    $('campusList').innerHTML = list.map(c => c.name
      ? `<li>${esc(c.raw)}${c.raw === c.name ? '' : ` → ${esc(c.name)}`} · ${c.qty.toLocaleString()}부</li>`
      : `<li class="missing">${esc(c.raw)} · 주소록에 없음</li>`).join('');
    $('campusErrors').innerHTML = missing.length ? missing.map(c =>
      `<li class="issue error" style="cursor:default;"><span class="badge badge-error">오류</span>
        <span>'${esc(c.raw)}' 분원을 주소록(캠퍼스명·약칭)에서 찾을 수 없어서 다음으로 진행할 수 없습니다.</span></li>`).join('')
      + `<li class="issue-empty" style="list-style:none;"><span class="hint"><a href="/order-settings">설정 → 공통 → 주소록</a>의 약칭 칸에 위 이름을 적고 저장한 뒤, [발주 엑셀 확인]을 다시 눌러 주세요.</span></li>` : '';
  }

  function renderBooks() {
    const books = state.scan.books;
    $('bookCount').textContent = `${books.length}종`;
    $('bookBody').innerHTML = books.map((b, i) => {
      const name = state.bookMap[b.raw];
      const reg = name ? slotBook(name) : null;
      let cell;
      if (!name) {
        cell = `<p class="qo-missing-msg">'${esc(b.raw)}' 교재명을 찾을 수 없어서 다음으로 진행할 수 없습니다.</p>
          <div class="qo-cands">
            ${b.candidates.map(c => `<button type="button" class="btn-small" data-pick="${esc(c)}" title="이 교재로 바꾸기">${esc(c)}</button>`).join('')}
            ${b.candidates.length ? '' : '<span class="hint">비슷한 교재가 없습니다.</span>'}
            <button type="button" class="btn-small primary" data-all="1">전체보기</button>
          </div>`;
      } else if (b.matched) {
        cell = `<span>${esc(name)}</span>`;
      } else {
        cell = `<div class="qo-chosen"><strong>${esc(name)}</strong><span class="badge badge-warning">바꿈</span>
          <button type="button" class="btn-small" data-all="1">다시 고르기</button></div>`;
      }
      const price = name ? (state.prices[name] ?? '') : '';
      const ps = name ? priceState(name) : null;
      const auto = name ? autoPrice(name) : null;
      const note = name ? priceNote(name) : null;
      return `<tr data-i="${i}" class="${name ? '' : 'qo-row-missing'}">
        <td class="idx">${i + 1}</td>
        <td style="text-align:left;">${esc(b.raw)}</td>
        <td style="text-align:left;">${cell}</td>
        <td style="text-align:right;">${b.qty.toLocaleString()}</td>
        <td style="text-align:right;">${reg && reg.pages != null ? reg.pages.toLocaleString() : ''}</td>
        <td class="qo-price-cell">${name ? `<input type="text" class="num qo-price${ps.ok ? '' : ' cell-error'}${price.trim() === '' && auto != null ? ' price-auto' : ''}" data-price="${esc(name)}" value="${esc(price)}" inputmode="numeric" placeholder="${auto != null ? auto.toLocaleString() : '직접 입력'}"><small class="price-note ${note.kind}">${esc(note.text)}</small>` : ''}</td>
      </tr>`;
    }).join('');
  }

  function syncReady() {
    const s = state.scan;
    const todo = [];
    const noCampus = s.campuses.filter(c => !c.name).length;
    const noBook = s.books.filter(b => !state.bookMap[b.raw]).length;
    const noPrice = new Set(s.books.map(b => state.bookMap[b.raw]).filter(n => n && !priceState(n).ok)).size;
    if (noCampus) todo.push(`주소록에 없는 분원 ${noCampus}곳`);
    if (noBook) todo.push(`찾을 수 없는 교재명 ${noBook}종`);
    if (noPrice) todo.push(`단가를 확인할 교재 ${noPrice}종 (단가표에 없거나 잘못 입력됨)`);
    $('readyHint').textContent = todo.length ? `남은 확인: ${todo.join(' · ')}` : '모든 확인이 끝났습니다.';
    $('generateBtn').disabled = state.busy || todo.length > 0;
  }

  function renderReview() {
    renderCampuses();
    renderBooks();
    syncReady();
    for (const id of ['reviewSection', 'reflectSection', 'generateRow']) $(id).style.display = '';
  }

  /** 그 분기에 등록된 교재 전체에서 하나를 고르는 팝업. resolve(교재명 | null) */
  function pickBook(raw) {
    return new Promise(resolve => {
      const overlay = document.createElement('div');
      overlay.className = 'modal-overlay';
      overlay.innerHTML = `
        <div class="modal-box" style="max-width:640px;width:92%;">
          <h3>${esc(state.scan.slot.label)} 교재 전체보기</h3>
          <p class="modal-subtitle">'${esc(raw)}' 대신 넣을 교재를 고르세요.</p>
          <div class="field"><input type="text" data-q placeholder="교재명 검색"></div>
          <div class="qo-picker-list" data-list></div>
          <div class="modal-actions"><button class="btn-secondary" data-act="cancel">닫기</button></div>
        </div>`;
      const list = overlay.querySelector('[data-list]');
      const done = v => { overlay.remove(); resolve(v); };
      const draw = q => {
        // 띄어 쓴 낱말이 모두 들어 있는 교재 (예: "essay 6a" → Essay Workbook 6A)
        const words = q.toLowerCase().split(/\s+/).filter(Boolean);
        const items = state.scan.slot_books.filter(b => words.every(w => b.name.toLowerCase().includes(w)));
        list.innerHTML = items.map(b => `<button type="button" data-name="${esc(b.name)}">${esc(b.name)}
            <small>${esc([b.size, b.inner_paper, b.inner_print, b.pages != null ? `${b.pages}쪽` : ''].filter(Boolean).join(' · '))}</small></button>`).join('')
          || '<p class="hint" style="padding:14px;margin:0;">검색 결과가 없습니다.</p>';
      };
      draw('');
      overlay.querySelector('[data-q]').addEventListener('input', e => draw(e.target.value));
      list.addEventListener('click', e => { const b = e.target.closest('[data-name]'); if (b) done(b.dataset.name); });
      overlay.querySelector('[data-act="cancel"]').addEventListener('click', () => done(null));
      overlay.addEventListener('click', e => { if (e.target === overlay) done(null); });
      document.body.appendChild(overlay);
      overlay.querySelector('[data-q]').focus();
    });
  }

  // ───────────── 서버 호출 ─────────────
  async function scan() {
    clearReview();
    const fd = new FormData();
    fd.append('file', $('orderFile').files[0]);
    fd.append('slot_id', $('slotSelect').value);
    fd.append('kind', kind());
    state.busy = true; syncScanBtn();
    const { res, data } = await fetchJson('/api/quarterly-order/scan', { method: 'POST', body: fd });
    state.busy = false; syncScanBtn();
    if (!res.ok || !data) {
      showErrors((data && data.errors) || [(data && typeof data.detail === 'string' && data.detail) || '발주 엑셀을 확인하지 못했습니다.']);
      return;
    }
    state.scan = data;
    // 납품학원 = 발주 엑셀에서 1부 이상 발주한 분원 (엑셀에 적힌 이름, 쉼표로 구분). 이후 직접 고칠 수 있다.
    $('campusText').value = data.campuses.map(c => c.raw).join(', ');
    for (const b of data.books) if (b.matched) setBook(b.raw, b.matched);
    renderReview();
    $('reviewSection').scrollIntoView({ block: 'start', behavior: 'smooth' });
  }

  function requestBody() {
    const s = state.scan;
    const used = new Set(s.books.map(b => state.bookMap[b.raw]));
    return {
      slot_id: s.slot.id,
      received_date: $('receivedDate').value,
      due_date: $('dueDate').value,
      campus_text: $('campusText').value,
      kind: kind(),
      job_no: $('jobNo').value.trim(),
      rows: s.rows,
      book_map: state.bookMap,
      // 비워 둔 교재는 보내지 않는다 → 서버가 단가표로 계산한 자동 단가를 쓴다
      prices: Object.fromEntries(Object.entries(state.prices).filter(([n, v]) => used.has(n) && String(v).trim() !== '')),
    };
  }

  async function readJson(res) {
    try { return await res.json(); } catch { return null; }
  }

  async function showBlocking(data, fallback) {
    const errors = (data && data.errors) || [(data && typeof data.detail === 'string' && data.detail) || fallback];
    await confirmDialog({ title: '진행할 수 없습니다', items: errors.map(m => ({ level: 'error', message: m })), okText: '확인', cancelText: '닫기' });
  }

  const TARGET_LABEL = { estimate: '견적서', summary: '발주집계' };
  const toPlanItems = items => items.map(i => ({ status: i.status, title: `[${TARGET_LABEL[i.target] || i.target}] ${i.campus}`, message: i.message, file: i.file }));
  const selectedTargets = () => ({ estimate: $('reflectEstimate').checked, summary: $('reflectSummary').checked });

  /** 엑셀 생성·다운로드. 성공하면 true. */
  async function download() {
    const res = await postJson('/api/quarterly-order/generate', requestBody());
    if (!res.ok) { await showBlocking(await readJson(res), '분기발주서를 만들지 못했습니다.'); return false; }
    const filename = filenameFromDisposition(res.headers.get('Content-Disposition')) || '분기발주서.xlsx';
    downloadBlob(await res.blob(), filename);
    toast(`'${filename}' 을(를) 내려받았습니다.`);
    return true;
  }

  async function generate() {
    $('reflectReport').innerHTML = '';
    state.busy = true; syncReady();
    try {
      const targets = selectedTargets();
      if (!targets.estimate && !targets.summary) { await download(); return; }

      // 1) 파일 반영 계획 확인 (파일을 바꾸지 않음)
      let plan;
      try {
        const res = await postJson('/api/quarterly-order/reflect', { ...requestBody(), targets, dry_run: true });
        const data = await readJson(res);
        if (!res.ok) { await showBlocking(data, '파일 반영 계획을 확인하지 못했습니다.'); return; }
        plan = data.items || [];
      } catch { toast('서버 연결에 실패했습니다.', 'error'); return; }

      const okCount = plan.filter(i => i.status === 'ok').length;
      const choice = await choiceDialog({
        title: '파일 반영 확인',
        message: okCount
          ? `분기발주서를 생성한 뒤 아래 ${okCount}건을 바탕화면 파일에 반영합니다. 반영 전 원본은 자동으로 백업됩니다.`
          : '반영할 수 있는 항목이 없습니다. 분기발주서 파일만 생성할 수 있습니다.',
        items: toPlanItems(plan),
        buttons: [
          { label: '취소', value: 'cancel' },
          { label: '파일만 생성', value: 'file' },
          { label: '반영하고 생성', value: 'reflect', primary: true, disabled: okCount === 0 },
        ],
      });
      if (choice !== 'file' && choice !== 'reflect') return;

      // 2) 생성·다운로드 → 3) 반영
      if (!(await download()) || choice !== 'reflect') return;
      try {
        const res = await postJson('/api/quarterly-order/reflect', { ...requestBody(), targets, dry_run: false });
        const data = await readJson(res);
        const items = res.ok && data ? toPlanItems(data.items || [])
          : [{ status: 'error', title: '파일 반영', message: (data && (data.errors || [])[0]) || '파일에 반영하지 못했습니다.' }];
        $('reflectReport').innerHTML = planItemsHtml(items);
        if (items.some(i => i.status === 'error')) toast('파일에 반영하지 못한 항목이 있습니다. 결과를 확인해 주세요.', 'error');
        else if (items.some(i => i.status === 'done')) toast('파일에 반영했습니다.');
      } catch {
        $('reflectReport').innerHTML = planItemsHtml([{ status: 'error', title: '파일 반영', message: '서버 연결에 실패했습니다.' }]);
      }
    } finally {
      state.busy = false; syncReady();
    }
  }

  // ───────────── 이벤트 ─────────────
  function bind() {
    for (const el of [$('slotSelect'), $('orderFile'), ...document.querySelectorAll('input[name="kind"]')]) {
      el.addEventListener('change', () => { clearReview(); syncScanBtn(); });
    }
    OF.enableFileDrop($('orderDrop'), $('orderFile'), '.xlsx');
    $('orderDrop').addEventListener('click', () => $('orderFile').click());
    $('orderFile').addEventListener('change', () => {         // 고른 파일 이름을 업로드 영역에 보여 준다
      const f = $('orderFile').files[0];
      $('orderDropEmpty').style.display = f ? 'none' : '';
      $('orderDropPicked').style.display = f ? 'flex' : 'none';
      $('orderDropName').textContent = f ? f.name : '';
    });
    $('scanBtn').addEventListener('click', scan);
    $('generateBtn').addEventListener('click', generate);

    $('bookBody').addEventListener('click', async e => {
      const tr = e.target.closest('tr[data-i]');
      if (!tr) return;
      const raw = state.scan.books[Number(tr.dataset.i)].raw;
      const pick = e.target.closest('[data-pick]');
      const all = e.target.closest('[data-all]');
      let name = null;
      if (pick) name = pick.dataset.pick;
      else if (all) name = await pickBook(raw);
      if (!name) return;
      setBook(raw, name);
      renderBooks(); syncReady();
    });

    $('bookBody').addEventListener('input', e => {
      const inp = e.target;
      if (!inp.dataset.price) return;
      state.prices[inp.dataset.price] = inp.value;
      // 같은 교재로 바꾼 줄이 여러 개면 단가 칸도 함께 맞춘다
      const ps = priceState(inp.dataset.price);
      for (const other of $('bookBody').querySelectorAll('input[data-price]')) {
        if (other.dataset.price !== inp.dataset.price) continue;
        if (other !== inp) other.value = inp.value;
        other.classList.toggle('cell-error', !ps.ok);
        other.classList.toggle('price-auto', String(inp.value).trim() === '' && autoPrice(inp.dataset.price) != null);
        const small = other.parentElement.querySelector('.price-note');
        if (small) { const nt = priceNote(inp.dataset.price); small.textContent = nt.text; small.className = 'price-note ' + nt.kind; }
      }
      syncReady();
    });
  }

  async function init() {
    bind();
    const { res, data } = await fetchJson('/api/quarterly-order/slots');
    if (!res.ok || !data) { toast('분기 목록을 불러오지 못했습니다.', 'error'); return; }
    state.slots = data.slots;
    $('receivedDate').value = data.today;
    $('dueDate').value = data.today;
    renderSlots();
  }

  init();
})();
