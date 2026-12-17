(function () {
  'use strict';

  const configEl = document.getElementById('draft-config');
  const stateEl = document.getElementById('draft-state');
  if (!configEl || !stateEl) {
    return;
  }

  const CFG = JSON.parse(configEl.textContent);
  let STATE = JSON.parse(stateEl.textContent);
  let busy = false;
  let editingId = null;
  let pickedProductId = null;
  let catalogItems = [];

  const $ = function (id) { return document.getElementById(id); };

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }

  /* ---------- Сообщения и запросы ---------- */

  function flash(message, kind) {
    const list = $('draft-flash');
    if (!list) return;
    const item = document.createElement('div');
    item.className = 'flash flash--' + kind;
    item.setAttribute('role', 'alert');
    item.textContent = message;
    list.appendChild(item);
    window.setTimeout(function () {
      if (item.parentNode) item.parentNode.removeChild(item);
    }, 4000);
  }

  function showError(message) { flash(message, 'error'); }
  function showSuccess(message) { flash(message, 'success'); }

  async function request(url, options) {
    const response = await fetch(url, options);
    const data = await response.json().catch(function () { return {}; });
    if (!response.ok) {
      const message = data.error || 'Ошибка запроса';
      showError(message);
      throw new Error(message);
    }
    return data;
  }

  function postJson(url, body) {
    return request(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
  }

  /* ---------- Отрисовка ---------- */

  function badgesHtml(item) {
    if (item.is_removed) {
      return '';
    }
    const list = [];
    if (item.is_ai) {
      list.push('<span class="ai-badge">распознано ИИ</span>');
    }
    if (item.ai_check_label) {
      const check = item.ai_check || 'none';
      list.push('<span class="ai-check-badge ai-check-' + esc(check) + '">' +
        esc(item.ai_check_label) + '</span>');
    }
    if (item.is_ai_unconfirmed) {
      list.push('<span class="problem-badge">требует подтверждения</span>');
    }
    if (item.is_duplicate) list.push('<span class="problem-badge">дубликат</span>');
    if (item.is_barcode_unknown) list.push('<span class="problem-badge">ШК не найден</span>');
    if (item.is_unrecognized && !item.is_barcode_unknown) list.push('<span class="problem-badge">не распознано</span>');
    if (item.is_zero_qty) list.push('<span class="problem-badge">нулевое количество</span>');
    if (item.qty_note) list.push('<span class="problem-badge">' + esc(item.qty_note) + '</span>');
    if (!list.length) return '';
    return '<span class="badges">' + list.join('') + '</span>';
  }

  function candidateHtml(item) {
    if (!item.candidate_name) return '';
    const barcode = item.candidate_barcode
      ? ' (' + esc(item.candidate_barcode) + ')' : '';
    return '<div class="candidate-hint">Кандидат: ' +
      esc(item.candidate_name) + barcode +
      ' <button class="btn-icon" data-action="confirm-candidate" data-item-id="' +
      esc(item.id) + '" title="Принять подсказку">Принять подсказку</button></div>';
  }

  function qtyHtml(item) {
    if (item.is_removed) {
      return '<span class="qty-static">' + esc(item.ordered_qty) + '</span>';
    }
    return '<input type="number" class="qty-input" min="0" data-item-id="' +
      esc(item.id) + '" value="' + esc(item.ordered_qty) + '">';
  }

  function actionHtml(item) {
    if (item.is_removed) {
      return '<button class="btn-icon" data-action="restore" data-item-id="' +
        esc(item.id) + '" title="Вернуть">↩</button>';
    }
    let confirm = '';
    if (item.is_ai && !item.ai_confirmed) {
      confirm = '<button class="btn-icon" data-action="ai-confirm" data-item-id="' +
        esc(item.id) + '" title="Подтвердить строку ИИ">Подтвердить</button>';
    }
    return confirm +
      '<button class="btn-icon" data-action="choose" data-item-id="' +
      esc(item.id) + '" title="Выбрать товар">✎</button>' +
      '<button class="btn-icon" data-action="remove" data-item-id="' +
      esc(item.id) + '" title="Удалить">✕</button>';
  }

  function rowHtml(item, index) {
    const cls = ['item-row'];
    if (item.is_problem && !item.is_removed) cls.push('problem-row');
    if (item.is_removed) cls.push('removed-row');
    if (item.is_ai) cls.push('ai-row');
    if (item.is_ai_unconfirmed) cls.push('ai-unconfirmed-row');

    let html = '<tr class="' + cls.join(' ') + '" data-item-id="' + esc(item.id) +
      '" data-item-name="' + esc(item.product_name) +
      '" data-item-barcode="' + esc(item.barcode) +
      '" data-raw-name="' + esc(item.raw_name) +
      '" data-is-ai="' + (item.is_ai ? '1' : '0') +
      '" data-ai-check="' + esc(item.ai_check) +
      '" data-ai-confirmed="' + (item.ai_confirmed ? '1' : '0') + '">';
    html += '<td class="col-num">' + (index + 1) + '</td>';
    html += '<td class="src-cell">' + (esc(item.raw_name) || '—') + '</td>';
    html += '<td class="src-cell">' + (esc(item.raw_qty) || '—') + '</td>';
    html += '<td class="src-cell">' + (esc(item.raw_barcode) || '—') + '</td>';
    html += '<td class="res-name"><span class="name-text">' +
      (esc(item.product_name) || esc(item.raw_name) || '(без названия)') +
      '</span>' + candidateHtml(item) + badgesHtml(item) + '</td>';
    html += '<td class="res-bc">' + (esc(item.barcode) || '—') + '</td>';
    html += '<td class="res-qty">' + qtyHtml(item) + '</td>';
    html += '<td class="res-match">' + esc(item.match_label) + '</td>';
    html += '<td class="res-act">' + actionHtml(item) + '</td>';
    return html + '</tr>';
  }

  function blockersHtml(blockers) {
    return (blockers || []).map(function (blocker) {
      return '<li>' + esc(blocker.text) + '</li>';
    }).join('');
  }

  function warningsHtml(warnings) {
    return (warnings || []).map(function (warning) {
      return '<li>' + esc(warning.text) + '</li>';
    }).join('');
  }

  function syncHeader(order) {
    const client = $('header-client');
    if (client) client.value = order.client_name || '';
    const address = $('header-address');
    if (address) address.value = order.address || '';
    const date = $('header-date');
    if (date) date.value = order.shipment_date || '';
    const note = $('header-note');
    if (note) note.value = order.note || '';
  }

  function applyAiFilter() {
    const checkbox = $('ai-only-filter');
    const onlyAi = !!(checkbox && checkbox.checked);
    const body = $('items-body');
    if (!body) return;
    body.querySelectorAll('tr.item-row').forEach(function (row) {
      row.hidden = onlyAi && row.dataset.isAi !== '1';
    });
  }

  function applyState(state, syncHeaderFields) {
    STATE = state;
    const active = document.activeElement;
    const focusId = active && active.classList && active.classList.contains('qty-input')
      ? active.dataset.itemId : null;

    const body = $('items-body');
    if (body) body.innerHTML = state.items.map(rowHtml).join('');
    applyAiFilter();
    const empty = $('empty-order');
    if (empty) empty.hidden = state.items.length > 0;

    if (focusId && body) {
      const el = body.querySelector('.qty-input[data-item-id="' + focusId + '"]');
      if (el) { el.focus(); el.select(); }
    }

    const banner = $('problems-banner');
    if (banner) {
      banner.hidden = !state.blockers.length;
      const list = $('problems-list');
      if (list) list.innerHTML = blockersHtml(state.blockers);
    }

    const warnings = $('warnings-banner');
    if (warnings) {
      warnings.hidden = !state.warnings.length;
      const list = $('warnings-list');
      if (list) list.innerHTML = warningsHtml(state.warnings);
    }

    const positions = $('stat-positions');
    if (positions) positions.textContent = state.totals.positions;
    const units = $('stat-units');
    if (units) units.textContent = state.totals.units;

    if (syncHeaderFields) syncHeader(state.order);
  }

  /* ---------- Мутации ---------- */

  async function mutate(url, body, options) {
    if (busy) return null;
    busy = true;
    try {
      const state = await postJson(url, body);
      if (state && state.order) {
        applyState(state, options && options.syncHeader);
      }
      return state;
    } catch (error) {
      // request() уже показал текст ошибки.
      return null;
    } finally {
      busy = false;
    }
  }

  /* ---------- Таблица ---------- */

  const body = $('items-body');
  if (body) {
    body.addEventListener('click', function (event) {
      const btn = event.target.closest('[data-action]');
      if (!btn) return;
      event.stopPropagation();
      const id = btn.dataset.itemId;
      const action = btn.dataset.action;
      if (action === 'remove') {
        mutate('/order/' + CFG.order_id + '/items/' + id + '/remove');
      } else if (action === 'restore') {
        mutate('/order/' + CFG.order_id + '/items/' + id + '/restore');
      } else if (action === 'choose') {
        openProductModal(btn.closest('.item-row'));
      } else if (action === 'confirm-candidate') {
        mutate('/order/' + CFG.order_id + '/items/' + id + '/confirm-candidate');
      } else if (action === 'ai-confirm') {
        mutate('/order/' + CFG.order_id + '/items/' + id + '/ai-confirm');
      }
    });

    body.addEventListener('change', function (event) {
      if (!event.target.classList.contains('qty-input')) return;
      const id = event.target.dataset.itemId;
      const raw = event.target.value;
      const qty = parseInt(raw, 10);
      if (raw === '' || isNaN(qty) || qty < 0) {
        showError('Введите целое неотрицательное количество');
        applyState(STATE);
        return;
      }
      mutate('/order/' + CFG.order_id + '/items/' + id + '/quantity', {
        quantity: qty,
      });
    });

    body.addEventListener('keydown', function (event) {
      if (event.target.classList.contains('qty-input') && event.key === 'Enter') {
        event.preventDefault();
        event.target.blur();
      }
    });
  }

  /* ---------- Строки ИИ ---------- */

  const aiFilter = $('ai-only-filter');
  if (aiFilter) {
    aiFilter.addEventListener('change', applyAiFilter);
  }

  const aiConfirmMatched = $('ai-confirm-matched');
  if (aiConfirmMatched) {
    aiConfirmMatched.addEventListener('click', function () {
      mutate('/order/' + CFG.order_id + '/ai-confirm-matched').then(function (state) {
        if (state) showSuccess('Совпавшие строки ИИ подтверждены');
      });
    });
  }

  /* ---------- Шапка ---------- */

  const headerSave = $('header-save');
  if (headerSave) {
    headerSave.addEventListener('click', function () {
      const client = $('header-client');
      const address = $('header-address');
      const date = $('header-date');
      const note = $('header-note');
      mutate('/order/' + CFG.order_id + '/header', {
        client_name: client ? client.value : '',
        address: address ? address.value : '',
        shipment_date: date ? date.value : '',
        note: note ? note.value : '',
      }, { syncHeader: true }).then(function (state) {
        if (state) showSuccess('Шапка сохранена');
      });
    });
  }

  /* ---------- Модалка выбора товара ---------- */

  function openModal() {
    const modal = $('product-modal');
    if (modal) modal.hidden = false;
  }

  function closeModal() {
    const modal = $('product-modal');
    if (modal) modal.hidden = true;
    const error = $('modal-error');
    if (error) {
      error.hidden = true;
      error.textContent = '';
    }
  }

  function showModalError(message) {
    const error = $('modal-error');
    if (error) {
      error.textContent = message;
      error.hidden = false;
    }
  }

  function fillCatalog() {
    const select = $('catalog-select');
    if (!select) return;
    let html = '<option value="">— выберите товар —</option>';
    html += catalogItems.map(function (product) {
      const barcode = product.barcode ? esc(product.barcode) + ' — ' : '';
      return '<option value="' + esc(product.id) + '">' +
        barcode + esc(product.name) + '</option>';
    }).join('');
    select.innerHTML = html;
    select.value = '';
    pickedProductId = null;
  }

  async function loadCatalog(query) {
    const url = '/order/' + CFG.order_id + '/catalog?q=' +
      encodeURIComponent(query || '');
    const data = await request(url);
    catalogItems = (data && data.items) || [];
    fillCatalog();
  }

  async function openProductModal(row) {
    if (!row) return;
    editingId = row.dataset.itemId;
    pickedProductId = null;
    const raw = $('modal-raw-name');
    if (raw) raw.textContent = row.dataset.rawName || row.dataset.itemName || '';
    const search = $('catalog-search');
    if (search) search.value = '';
    const remember = $('remember-match');
    if (remember) remember.checked = false;
    closeModal();
    openModal();
    try {
      await loadCatalog('');
    } catch (error) {
      showModalError('Не удалось загрузить каталог');
    }
    if (search) search.focus();
  }

  const searchInput = $('catalog-search');
  if (searchInput) {
    let timer = null;
    searchInput.addEventListener('input', function () {
      window.clearTimeout(timer);
      timer = window.setTimeout(function () {
        loadCatalog(searchInput.value).catch(function () {
          showModalError('Не удалось загрузить каталог');
        });
      }, 250);
    });
  }

  const catalogSelect = $('catalog-select');
  if (catalogSelect) {
    catalogSelect.addEventListener('change', function () {
      pickedProductId = catalogSelect.value
        ? parseInt(catalogSelect.value, 10) : null;
    });
  }

  const modalSave = $('modal-save');
  if (modalSave) {
    modalSave.addEventListener('click', function () {
      if (!pickedProductId) {
        showModalError('Выберите товар из списка');
        return;
      }
      const remember = $('remember-match');
      mutate('/order/' + CFG.order_id + '/items/' + editingId + '/product', {
        product_id: pickedProductId,
        remember: remember ? remember.checked : false,
      }).then(function (state) {
        if (!state) return;
        if (state.remember) {
          if (state.remember.status === 'conflict') {
            showError(state.remember.message);
          } else if (state.remember.status === 'saved') {
            showSuccess(state.remember.message);
          }
        }
        closeModal();
      });
    });
  }

  const modalCancel = $('modal-cancel');
  if (modalCancel) {
    modalCancel.addEventListener('click', closeModal);
  }

  const modal = $('product-modal');
  if (modal) {
    modal.addEventListener('click', function (event) {
      if (event.target === modal) closeModal();
    });
  }

  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') closeModal();
  });

  /* ---------- Split-view исходника ---------- */

  function setupSourcePanel() {
    const panel = $('source-panel');
    const layout = $('draft-layout');
    const hideBtn = $('source-hide');
    const showBtn = $('source-show');

    if (hideBtn && panel && layout) {
      hideBtn.addEventListener('click', function () {
        layout.classList.remove('has-source');
        panel.hidden = true;
        if (showBtn) showBtn.hidden = false;
      });
    }
    if (showBtn && panel && layout) {
      showBtn.addEventListener('click', function () {
        layout.classList.add('has-source');
        panel.hidden = false;
        showBtn.hidden = true;
      });
    }

    const img = $('source-image');
    const wrap = $('source-image-wrap');
    if (!img || !wrap) return;

    let scale = 1;
    let rotation = 0;
    let tx = 0;
    let ty = 0;
    let dragging = false;
    let startX = 0;
    let startY = 0;
    let baseX = 0;
    let baseY = 0;

    function applyTransform() {
      img.style.transform = 'translate(' + tx + 'px,' + ty + 'px) rotate(' +
        rotation + 'deg) scale(' + scale + ')';
    }

    wrap.addEventListener('wheel', function (event) {
      event.preventDefault();
      const delta = event.deltaY < 0 ? 0.1 : -0.1;
      scale = Math.min(5, Math.max(0.2, scale + delta));
      applyTransform();
    }, { passive: false });

    wrap.addEventListener('mousedown', function (event) {
      dragging = true;
      startX = event.clientX;
      startY = event.clientY;
      baseX = tx;
      baseY = ty;
      event.preventDefault();
    });
    window.addEventListener('mousemove', function (event) {
      if (!dragging) return;
      tx = baseX + (event.clientX - startX);
      ty = baseY + (event.clientY - startY);
      applyTransform();
    });
    window.addEventListener('mouseup', function () { dragging = false; });

    const rotateBtn = document.querySelector('[data-source-action="rotate"]');
    if (rotateBtn) {
      rotateBtn.addEventListener('click', function () {
        rotation = (rotation + 90) % 360;
        applyTransform();
      });
    }
    const zoomIn = document.querySelector('[data-source-action="zoom-in"]');
    if (zoomIn) {
      zoomIn.addEventListener('click', function () {
        scale = Math.min(5, scale + 0.2);
        applyTransform();
      });
    }
    const zoomOut = document.querySelector('[data-source-action="zoom-out"]');
    if (zoomOut) {
      zoomOut.addEventListener('click', function () {
        scale = Math.max(0.2, scale - 0.2);
        applyTransform();
      });
    }
  }

  setupSourcePanel();
  applyState(STATE, true);
})();
