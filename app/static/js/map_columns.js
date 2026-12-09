(function () {
  'use strict';

  const PREVIEW = JSON.parse(
    document.getElementById('preview-data').textContent
  );
  const SELECTED = JSON.parse(
    document.getElementById('selected-data').textContent
  );

  const ROWNUM_W = 44;
  const PARK_W = 104;
  const LANE_H = 36;
  const FIELDS = {
    name: { label: 'Наименование', color: '#059669', lane: 0, required: true },
    barcode: { label: 'Штрих-код', color: '#2563eb', lane: 1, required: false },
    qty: { label: 'Количество', color: '#7c3aed', lane: 2, required: true },
  };

  const nCols = PREVIEW.columns.length;
  const rowOffset = PREVIEW.rows.length ? PREVIEW.rows[0].excel_row - 1 : 0;
  const PARK = nCols;

  const state = {
    header: SELECTED.header_row || 0,
    map: {
      name: (SELECTED.name || 1) - 1,
      barcode: SELECTED.barcode ? SELECTED.barcode - 1 : null,
      qty: (SELECTED.qty || (nCols > 1 ? 2 : 1)) - 1,
    },
  };
  const INITIAL = JSON.parse(JSON.stringify(state));

  const $ = (selector) => document.querySelector(selector);
  const area = $('#area');
  const inner = $('#inner');
  const markers = $('#markers');
  const sheet = $('#sheet');
  const tbody = $('#tbody');
  const handle = $('#handle');
  const letters = $('#letters');
  const park = $('#park');
  const errorMsg = $('#error-msg');
  const headerSelect = $('#header-select');
  const form = $('#map-form');
  const submitBtn = $('#submit-btn');

  const esc = (value) => String(value == null ? '' : value)
    .replace(/[&<>"]/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;',
    }[c]));

  const widths = [];
  for (let j = 0; j < nCols; j++) {
    let maxLen = (PREVIEW.columns[j].label || '').length;
    PREVIEW.rows.forEach((row) => {
      const value = row.cells[j] || '';
      if (value.length > maxLen) {
        maxLen = value.length;
      }
    });
    widths.push(Math.max(72, Math.min(300, Math.round(maxLen * 7) + 22)));
  }
  const totalW = widths.reduce((a, b) => a + b, 0);
  const leftOf = (j) => ROWNUM_W + widths.slice(0, j).reduce((a, b) => a + b, 0);

  $('#colgroup').innerHTML = `<col style="width:${ROWNUM_W}px">` +
    widths.map((w) => `<col style="width:${w}px">`).join('');
  $('#table').style.width = (ROWNUM_W + totalW) + 'px';
  inner.style.width = (ROWNUM_W + totalW + PARK_W) + 'px';
  park.style.left = (ROWNUM_W + totalW + 6) + 'px';
  park.style.width = (PARK_W - 12) + 'px';

  letters.innerHTML = PREVIEW.columns.map((column, j) =>
    `<div class="letter" style="left:${leftOf(j)}px;width:${widths[j]}px">` +
    `${esc(column.letter)}</div>`
  ).join('');

  const fieldAt = (j) => Object.keys(state.map).find((key) => state.map[key] === j);
  const headerCells = () => {
    const row = PREVIEW.rows[state.header - rowOffset];
    return row ? row.cells : [];
  };
  const labelOf = (j) => (
    j == null ? null : (headerCells()[j] || PREVIEW.columns[j].letter)
  );

  function colAt(clientX) {
    const x = clientX - sheet.getBoundingClientRect().left - ROWNUM_W;
    if (x < 0) {
      return 0;
    }
    let acc = 0;
    for (let j = 0; j < nCols; j++) {
      acc += widths[j];
      if (x < acc) {
        return j;
      }
    }
    return PARK;
  }

  function rowAt(clientY) {
    const rows = [...tbody.children];
    for (let i = 0; i < rows.length; i++) {
      if (clientY < rows[i].getBoundingClientRect().bottom) {
        return rowOffset + i;
      }
    }
    return rowOffset + rows.length - 1;
  }

  function renderTable() {
    tbody.innerHTML = PREVIEW.rows.map((row, i) => {
      const fileIdx = rowOffset + i;
      const cls = fileIdx < state.header
        ? 'skip'
        : fileIdx === state.header ? 'head' : 'data';
      const tds = row.cells.map((value, j) => {
        const field = (cls === 'data' || cls === 'head') ? fieldAt(j) : null;
        return `<td class="${field ? 'hl-' + field : ''}" title="${esc(value)}">` +
          `${esc(value)}</td>`;
      }).join('');
      return `<tr class="${cls}"><td class="rownum">${row.excel_row}</td>` +
        `${tds}</tr>`;
    }).join('');
  }

  const pills = {};
  for (const [key, field] of Object.entries(FIELDS)) {
    const pill = document.createElement('div');
    pill.className = 'pill';
    pill.tabIndex = 0;
    pill.textContent = field.label;
    pill.style.background = field.color;
    pill.style.top = (field.lane * LANE_H) + 'px';
    pill.title = 'Перетащите на нужный столбец или используйте стрелки ← →';
    markers.appendChild(pill);
    pills[key] = pill;

    pill.addEventListener('pointerdown', (event) => {
      pill.setPointerCapture(event.pointerId);
      pill.classList.add('drag');
      event.preventDefault();
    });
    pill.addEventListener('pointermove', (event) => {
      if (!pill.hasPointerCapture(event.pointerId)) {
        return;
      }
      let j = colAt(event.clientX);
      if (field.required) {
        j = Math.min(j, nCols - 1);
      }
      state.map[key] = (j === PARK) ? null : j;
      update();
    });
    const end = () => pill.classList.remove('drag');
    pill.addEventListener('pointerup', end);
    pill.addEventListener('pointercancel', end);
    pill.addEventListener('keydown', (event) => {
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') {
        return;
      }
      event.preventDefault();
      const current = state.map[key] == null ? PARK : state.map[key];
      let j = current + (event.key === 'ArrowRight' ? 1 : -1);
      j = Math.max(0, Math.min(field.required ? nCols - 1 : PARK, j));
      state.map[key] = (j === PARK) ? null : j;
      update();
    });
  }

  handle.addEventListener('pointerdown', (event) => {
    handle.setPointerCapture(event.pointerId);
    handle.classList.add('drag');
    event.preventDefault();
  });
  handle.addEventListener('pointermove', (event) => {
    if (!handle.hasPointerCapture(event.pointerId)) {
      return;
    }
    state.header = rowAt(event.clientY);
    update();
  });
  const endHandle = () => handle.classList.remove('drag');
  handle.addEventListener('pointerup', endHandle);
  handle.addEventListener('pointercancel', endHandle);
  handle.addEventListener('keydown', (event) => {
    if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') {
      return;
    }
    event.preventDefault();
    const last = rowOffset + PREVIEW.rows.length - 1;
    state.header = Math.max(
      rowOffset,
      Math.min(last, state.header + (event.key === 'ArrowDown' ? 1 : -1))
    );
    update();
  });

  function placePills() {
    for (const [key, field] of Object.entries(FIELDS)) {
      const pill = pills[key];
      const j = state.map[key];
      if (j == null) {
        pill.style.left = (ROWNUM_W + totalW + 6) + 'px';
        pill.style.width = (PARK_W - 12) + 'px';
        pill.classList.add('parked');
        pill.textContent = 'нет ШК';
      } else {
        pill.style.left = leftOf(j) + 'px';
        pill.style.width = widths[j] + 'px';
        pill.classList.remove('parked');
        pill.textContent = field.label;
      }
    }
  }

  function placeHandle() {
    const row = tbody.children[state.header - rowOffset];
    if (!row) {
      handle.style.display = 'none';
      return;
    }
    handle.style.display = 'flex';
    const areaRect = area.getBoundingClientRect();
    const rowRect = row.getBoundingClientRect();
    handle.style.top = (rowRect.top - areaRect.top) + 'px';
    handle.style.height = rowRect.height + 'px';
  }

  function computeRecords() {
    const records = [];
    let skipped = 0;
    PREVIEW.rows.forEach((row, i) => {
      const fileIdx = rowOffset + i;
      if (fileIdx <= state.header) {
        if (fileIdx < state.header) {
          skipped++;
        }
        return;
      }
      const name = (row.cells[state.map.name] || '').trim();
      if (!name || /^(итого|всего|total)/i.test(name)) {
        skipped++;
        return;
      }
      records.push({
        name: name,
        barcode: state.map.barcode == null
          ? ''
          : (row.cells[state.map.barcode] || ''),
        qty: (row.cells[state.map.qty] || '').trim(),
      });
    });
    return { records, skipped };
  }

  function renderStatus() {
    $('#mapping').innerHTML = Object.entries(FIELDS).map(([key, field]) => {
      const j = state.map[key];
      const value = j == null
        ? '<span class="lbl">не используется</span>'
        : `столбец <b>${esc(PREVIEW.columns[j].letter)}</b> ` +
          `<span class="lbl">— ${esc(labelOf(j))}</span>`;
      return `<div class="map-line"><span class="dot" ` +
        `style="background:${field.color}"></span>${field.label} → ${value}</div>`;
    }).join('');

    const { records, skipped } = computeRecords();
    const messages = [];
    const hints = [];
    const used = Object.values(state.map).filter((value) => value != null);
    if (state.map.name == null || state.map.qty == null) {
      messages.push('Укажите колонки наименования и количества.');
    }
    if (new Set(used).size < used.length) {
      messages.push('Два поля указывают на один столбец — разведите плашки.');
    }
    if (!records.length) {
      messages.push(
        'После шапки не осталось строк с товарами. ' +
        'Возможно, плашка шапки стоит слишком низко.'
      );
    }
    if (!PREVIEW.suggestion_source) {
      hints.push(
        'Автоопределение не нашло столбцы — проверьте плашки вручную.'
      );
    }

    const notes = messages.concat(hints);
    $('#messages').innerHTML = notes.length
      ? notes.map((text) => `<div class="msg">⚠ ${esc(text)}</div>`).join('')
      : '<div class="ok">✓ Всё определено, можно создавать заявку</div>';

    $('#summary').textContent =
      `В показанных строках: ${records.length} позиций, ` +
      `пропущено ${skipped}. Всего строк в файле: ${PREVIEW.total_rows}.`;
    $('#sample').innerHTML = records.slice(0, 3).map((record) =>
      `<div class="sample-row"><span title="${esc(record.name)}">` +
      `${esc(record.name)}</span><span class="bc">` +
      `${esc(record.barcode) || '—'}</span><span class="q">` +
      `${esc(record.qty) || '—'}</span></div>`
    ).join('') || '<span class="lbl">Пока нечего показать</span>';

    submitBtn.disabled = messages.length > 0;
    if (PREVIEW.rows.length) {
      $('#rows-note').textContent =
        `Показаны строки ${PREVIEW.rows[0].excel_row}–` +
        `${PREVIEW.rows[PREVIEW.rows.length - 1].excel_row} ` +
        `из ${PREVIEW.total_rows}`;
    }
  }

  function syncInputs() {
    $('#in-header').value = state.header;
    $('#in-name').value = state.map.name + 1;
    $('#in-qty').value = state.map.qty + 1;
    $('#in-barcode').value = state.map.barcode == null
      ? ''
      : state.map.barcode + 1;
    headerSelect.value = String(state.header);
  }

  function showError(message) {
    errorMsg.textContent = message;
    errorMsg.hidden = false;
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function hideError() {
    errorMsg.textContent = '';
    errorMsg.hidden = true;
  }

  function update() {
    renderTable();
    placePills();
    placeHandle();
    renderStatus();
    syncInputs();
    hideError();
  }

  $('#reset').addEventListener('click', () => {
    state.header = INITIAL.header;
    state.map = { ...INITIAL.map };
    update();
  });

  headerSelect.addEventListener('change', () => {
    state.header = parseInt(headerSelect.value, 10);
    update();
  });

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const { name, qty, barcode } = state.map;
    let message = '';
    if (name == null || qty == null) {
      message = 'Укажите колонки наименования и количества.';
    } else if (name === qty) {
      message = 'Наименование и количество не могут быть одним столбцом.';
    } else if (barcode != null && (barcode === name || barcode === qty)) {
      message = 'Штрих-код не может совпадать с наименованием или количеством.';
    }
    if (message) {
      showError(message);
      return;
    }

    const payload = {
      upload_id: document.querySelector('input[name="upload_id"]').value,
      client_name: document.querySelector('input[name="client_name"]').value,
      shipment_date: document.querySelector('input[name="shipment_date"]').value,
      address: document.querySelector('input[name="address"]').value,
      note: document.querySelector('input[name="note"]').value,
      header_row: state.header,
      force_cols: {
        name: state.map.name + 1,
        qty: state.map.qty + 1,
        barcode: state.map.barcode == null ? null : state.map.barcode + 1,
      },
    };

    submitBtn.disabled = true;
    try {
      const response = await fetch(form.action, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        showError(data.error || 'Не удалось создать заявку.');
        return;
      }
      if (data.redirect) {
        window.location = data.redirect;
      } else {
        showError('Сервер не вернул адрес заявки.');
      }
    } catch (error) {
      showError('Не удалось создать заявку.');
    } finally {
      submitBtn.disabled = false;
    }
  });

  window.addEventListener('resize', placeHandle);
  update();
})();
