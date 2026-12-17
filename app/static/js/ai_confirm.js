(function () {
  'use strict';

  const DATA = JSON.parse(
    document.getElementById('ai-confirm-data').textContent
  );
  const form = document.getElementById('ai-confirm-form');
  const preview = document.getElementById('ai-preview');
  const checkboxes = Array.from(
    form.querySelectorAll('input[name="columns"]')
  );

  const esc = (value) => String(value == null ? '' : value)
    .replace(/[&<>"]/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;',
    }[c]));

  function selectedIndices() {
    return checkboxes
      .filter((box) => box.checked)
      .map((box) => parseInt(box.value, 10))
      .filter((value) => Number.isFinite(value));
  }

  function renderPreview() {
    const selected = new Set(selectedIndices());
    const columns = DATA.columns.filter((col) => selected.has(col.index));
    if (!columns.length) {
      preview.innerHTML =
        '<div class="preview-empty">' +
        'Все колонки отключены — отправлять нечего.' +
        '</div>';
      return;
    }
    const head = '<tr>' + columns.map((col) =>
      `<th>${esc(col.label)}</th>`
    ).join('') + '</tr>';
    const rows = DATA.rows.map((row) =>
      '<tr>' + columns.map((col) =>
        `<td>${esc(row[col.index] || '')}</td>`
      ).join('') + '</tr>'
    ).join('');
    const body = rows || (
      '<tr><td colspan="' + columns.length + '">' +
      'Нет строк для предпросмотра</td></tr>'
    );
    const table = '<table><thead>' + head + '</thead><tbody>' +
      body + '</tbody></table>';
    const note = '<div class="preview-note">Показаны первые ' +
      DATA.rows.length + ' из ' + DATA.rows_total + ' строк.</div>';
    preview.innerHTML = table + note;
  }

  checkboxes.forEach((box) => {
    box.addEventListener('change', renderPreview);
  });

  form.addEventListener('submit', (event) => {
    if (!selectedIndices().length) {
      event.preventDefault();
      preview.innerHTML =
        '<div class="preview-empty">' +
        'Не могу обработать: не выбрано ни одной колонки.' +
        '</div>';
      window.scrollTo({ top: 0, behavior: 'smooth' });
    }
  });

  renderPreview();
})();
