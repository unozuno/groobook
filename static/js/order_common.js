/* 공통발주서 페이지 공용 유틸 (order_form.js, order_settings.js 에서 사용) */
window.OF = (() => {
  const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ESC[c]);

  async function fetchJson(url, opts = {}) {
    const res = await fetch(url, opts);
    let data = null;
    try { data = await res.json(); } catch { /* 본문 없음 */ }
    return { res, data };
  }

  function postJson(url, body, method = 'POST') {
    return fetch(url, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  }

  function filenameFromDisposition(header) {
    const m = /filename\*=UTF-8''([^;]+)/i.exec(header || '');
    return m ? decodeURIComponent(m[1]) : null;
  }

  function downloadBlob(blob, filename) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }

  function fillDatalist(id, options) {
    let dl = document.getElementById(id);
    if (!dl) {
      dl = document.createElement('datalist');
      dl.id = id;
      document.body.appendChild(dl);
    }
    dl.innerHTML = '';
    for (const o of options) {
      if (o === '' || o == null) continue;
      const opt = document.createElement('option');
      opt.value = o;
      dl.appendChild(opt);
    }
    return dl;
  }

  /**
   * 드롭다운 + 직접 입력 콤보박스.
   * input 에 datalist 를 연결한다. 목록 화살표는 브라우저 기본 것 하나만 쓴다
   * (별도 토글 버튼은 값을 비워서 초기화처럼 보이므로 두지 않는다).
   */
  function makeCombobox(input, datalistId) {
    input.setAttribute('list', datalistId);
    input.setAttribute('autocomplete', 'off');
    if (input.parentElement && input.parentElement.classList.contains('combo')) return input;
    const wrap = document.createElement('div');
    wrap.className = 'combo';
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    return input;
  }

  function debounce(fn, ms) {
    let t = null;
    return (...args) => {
      clearTimeout(t);
      t = setTimeout(() => fn(...args), ms);
    };
  }

  let toastEl = null;
  let toastTimer = null;
  function toast(msg, kind = '') {
    if (!toastEl) {
      toastEl = document.createElement('div');
      toastEl.className = 'toast';
      document.body.appendChild(toastEl);
    }
    toastEl.textContent = msg;
    toastEl.className = 'toast show' + (kind ? ' ' + kind : '');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove('show'), 2600);
  }

  /**
   * 확인 모달. items 가 있으면 목록으로 보여준다. resolve(true|false).
   */
  function confirmDialog({ title, message = '', items = [], okText = '확인', cancelText = '취소', danger = false }) {
    return new Promise(resolve => {
      const overlay = document.createElement('div');
      overlay.className = 'modal-overlay';
      overlay.innerHTML = `
        <div class="modal-box">
          <h3>${esc(title)}</h3>
          ${message ? `<p class="modal-subtitle">${esc(message)}</p>` : ''}
          ${items.length ? `<ul class="issue-list" style="margin-bottom:20px;">${items.map(i =>
            `<li class="issue ${esc(i.level || 'warning')}"><span class="badge badge-${esc(i.level || 'warning')}">${i.level === 'error' ? '오류' : '경고'}</span><span>${esc(i.message || i)}</span></li>`
          ).join('')}</ul>` : ''}
          <div class="modal-actions">
            <button class="btn-secondary" data-act="cancel">${esc(cancelText)}</button>
            <button class="btn-primary" data-act="ok" ${danger ? 'style="background:var(--danger)"' : ''}>${esc(okText)}</button>
          </div>
        </div>`;
      const done = v => { overlay.remove(); resolve(v); };
      overlay.querySelector('[data-act="ok"]').addEventListener('click', () => done(true));
      overlay.querySelector('[data-act="cancel"]').addEventListener('click', () => done(false));
      overlay.addEventListener('click', e => { if (e.target === overlay) done(false); });
      document.body.appendChild(overlay);
      overlay.querySelector('[data-act="ok"]').focus();
    });
  }

  /**
   * 여러 버튼 중 하나를 고르는 모달. items 는 {status, title, message, file} 목록.
   * buttons: [{label, value, primary, disabled}]. 바깥 클릭/취소는 'cancel'.
   */
  const STATUS_LABEL = { ok: '예정', done: '완료', skip: '건너뜀', error: '불가' };
  function planItemsHtml(items) {
    return items.map(i => `<li class="issue ${esc(i.status)}" style="cursor:default;">
        <span class="badge badge-${esc(i.status)}">${esc(STATUS_LABEL[i.status] || i.status)}</span>
        <span><strong>${esc(i.title || '')}</strong> ${esc(i.message || '')}
        ${i.file ? `<small style="display:block;opacity:.75;word-break:break-all;">${esc(i.file)}</small>` : ''}</span>
      </li>`).join('');
  }

  function choiceDialog({ title, message = '', items = [], buttons }) {
    return new Promise(resolve => {
      const overlay = document.createElement('div');
      overlay.className = 'modal-overlay';
      overlay.innerHTML = `
        <div class="modal-box">
          <h3>${esc(title)}</h3>
          ${message ? `<p class="modal-subtitle">${esc(message)}</p>` : ''}
          ${items.length ? `<ul class="issue-list" style="margin-bottom:20px;">${planItemsHtml(items)}</ul>` : ''}
          <div class="modal-actions">
            ${buttons.map((b, k) => `<button class="${b.primary ? 'btn-primary' : 'btn-secondary'}" data-k="${k}" ${b.disabled ? 'disabled' : ''}>${esc(b.label)}</button>`).join('')}
          </div>
        </div>`;
      const done = v => { overlay.remove(); resolve(v); };
      overlay.querySelectorAll('[data-k]').forEach(el => el.addEventListener('click', () => done(buttons[Number(el.dataset.k)].value)));
      overlay.addEventListener('click', e => { if (e.target === overlay) done('cancel'); });
      document.body.appendChild(overlay);
    });
  }

  /**
   * 체크박스 목록에서 여러 개를 고르는 모달. options: [{value, label}].
   * resolve(선택한 value 배열) — 취소하면 null.
   */
  function checklistDialog({ title, message = '', options, okText = '확인', cancelText = '취소' }) {
    return new Promise(resolve => {
      const overlay = document.createElement('div');
      overlay.className = 'modal-overlay';
      overlay.innerHTML = `
        <div class="modal-box">
          <h3>${esc(title)}</h3>
          ${message ? `<p class="modal-subtitle">${esc(message)}</p>` : ''}
          <div class="check-list">
            <label class="check-all"><input type="checkbox" data-all> 전체 선택</label>
            ${options.map((o, k) => `<label><input type="checkbox" data-k="${k}"> ${esc(o.label)}</label>`).join('')}
          </div>
          <div class="modal-actions">
            <button class="btn-secondary" data-act="cancel">${esc(cancelText)}</button>
            <button class="btn-primary" data-act="ok" disabled>${esc(okText)}</button>
          </div>
        </div>`;
      const boxes = [...overlay.querySelectorAll('[data-k]')];
      const all = overlay.querySelector('[data-all]');
      const okBtn = overlay.querySelector('[data-act="ok"]');
      const sync = () => { okBtn.disabled = !boxes.some(b => b.checked); };
      all.addEventListener('change', () => { boxes.forEach(b => { b.checked = all.checked; }); sync(); });
      boxes.forEach(b => b.addEventListener('change', () => { all.checked = boxes.every(x => x.checked); sync(); }));
      const done = v => { overlay.remove(); resolve(v); };
      okBtn.addEventListener('click', () => done(boxes.filter(b => b.checked).map(b => options[Number(b.dataset.k)].value)));
      overlay.querySelector('[data-act="cancel"]').addEventListener('click', () => done(null));
      overlay.addEventListener('click', e => { if (e.target === overlay) done(null); });
      document.body.appendChild(overlay);
    });
  }

  function uid(prefix = 'id') {
    return prefix + '_' + Math.random().toString(16).slice(2, 10);
  }

  function isBlank(v) {
    return v == null || String(v).trim() === '';
  }

  /** 서버 validation.parse_int 와 동일한 규칙. 반환: {ok, value} */
  function parseInt0(v) {
    if (isBlank(v)) return { ok: true, value: null };
    const s = String(v).trim().replace(/,/g, '');
    if (!/^-?\d+(\.0+)?$/.test(s)) return { ok: false, value: null };
    const n = parseInt(s, 10);
    if (n < 0) return { ok: false, value: null };
    return { ok: true, value: n };
  }

  /** 파일을 끌어다 놓아 <input type=file> 에 넣는다. 놓으면 input 의 change 이벤트가 발생하므로 기존 핸들러가 그대로 동작한다.
   *  zone: 드롭 영역(다시 그려지지 않는 요소), accept: '.xlsx,.csv' 처럼 확장자 목록. 여러 개를 놓으면 첫 번째만 쓴다. */
  function enableFileDrop(zone, input, accept) {
    const exts = String(accept || '').split(',').map(x => x.trim().toLowerCase()).filter(Boolean);
    const hasFiles = e => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files');
    zone.addEventListener('dragover', e => {
      if (!hasFiles(e)) return;
      e.preventDefault();                       // 기본 동작을 막아야 drop 이 발생하고 브라우저가 파일을 열지 않는다
      e.dataTransfer.dropEffect = 'copy';
      zone.classList.add('drag-over');
    });
    zone.addEventListener('dragleave', e => {
      if (!zone.contains(e.relatedTarget)) zone.classList.remove('drag-over');
    });
    zone.addEventListener('drop', e => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      zone.classList.remove('drag-over');
      const file = e.dataTransfer.files[0];
      if (!file) return;
      if (exts.length && !exts.some(x => file.name.toLowerCase().endsWith(x))) {
        toast(`${exts.join(' · ')} 파일만 올릴 수 있습니다. (${file.name})`, 'error');
        return;
      }
      const dt = new DataTransfer();
      dt.items.add(file);
      input.files = dt.files;
      input.dispatchEvent(new Event('change', { bubbles: true }));
    });
  }

  return { esc, fetchJson, postJson, filenameFromDisposition, downloadBlob, fillDatalist,
           makeCombobox, enableFileDrop, debounce, toast, confirmDialog, choiceDialog, checklistDialog, planItemsHtml, uid, isBlank, parseInt0 };
})();
