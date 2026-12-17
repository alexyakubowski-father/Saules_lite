(function () {
  'use strict';

  const DATA = JSON.parse(
    document.getElementById('crop-data').textContent
  );
  const form = document.getElementById('crop-form');
  const selectionInput = document.getElementById('selection-input');
  const errorBox = document.getElementById('crop-error');

  const pages = {};
  DATA.pages.forEach((page) => {
    pages[page.page] = {
      page: page.page,
      rect: null,
      strips: [],
      mode: 'rect',
      drag: null,
      draw: null,
    };
  });

  function normalizeRect(rect) {
    if (!rect || typeof rect !== 'object') {
      return null;
    }
    const x = Number(rect.x);
    const y = Number(rect.y);
    const w = Number(rect.w);
    const h = Number(rect.h);
    if (![x, y, w, h].every(Number.isFinite)) {
      return null;
    }
    const x0 = Math.max(0, Math.min(1, x));
    const y0 = Math.max(0, Math.min(1, y));
    const x1 = Math.max(0, Math.min(1, x + w));
    const y1 = Math.max(0, Math.min(1, y + h));
    if (x1 <= x0 || y1 <= y0) {
      return null;
    }
    return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
  }

  function normalizeStrip(strip) {
    if (!strip || typeof strip !== 'object') {
      return null;
    }
    const x = Number(strip.x);
    const w = Number(strip.w);
    if (![x, w].every(Number.isFinite) || w <= 0) {
      return null;
    }
    const x0 = Math.max(0, Math.min(1, x));
    const x1 = Math.max(0, Math.min(1, x + w));
    if (x1 <= x0) {
      return null;
    }
    return { x: x0, w: x1 - x0 };
  }

  // Восстановить выделение, если страница показана после ошибки.
  if (DATA.selection && Array.isArray(DATA.selection.pages)) {
    DATA.selection.pages.forEach((item) => {
      const state = pages[item.page];
      if (!state) {
        return;
      }
      const rect = normalizeRect(item.rect);
      if (rect) {
        state.rect = rect;
      }
      if (Array.isArray(item.strips)) {
        state.strips = item.strips
          .map(normalizeStrip)
          .filter(Boolean);
      }
    });
  }

  function showError(message) {
    errorBox.textContent = message;
    errorBox.hidden = false;
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function hideError() {
    errorBox.textContent = '';
    errorBox.hidden = true;
  }

  function setupPage(block) {
    const pageIndex = parseInt(block.dataset.page, 10);
    const state = pages[pageIndex];
    const img = block.querySelector('img');
    const canvas = block.querySelector('canvas');
    const ctx = canvas.getContext('2d');

    function draw() {
      const width = canvas.width;
      const height = canvas.height;
      ctx.clearRect(0, 0, width, height);
      if (!state.rect) {
        return;
      }
      const rx = state.rect.x * width;
      const ry = state.rect.y * height;
      const rw = state.rect.w * width;
      const rh = state.rect.h * height;

      // Затемнить всё вне выделенной области.
      ctx.fillStyle = 'rgba(17, 24, 39, 0.35)';
      ctx.fillRect(0, 0, width, ry);
      ctx.fillRect(0, ry + rh, width, height - (ry + rh));
      ctx.fillRect(0, ry, rx, rh);
      ctx.fillRect(rx + rw, ry, width - (rx + rw), rh);

      // Рамка выделения.
      ctx.strokeStyle = '#059669';
      ctx.lineWidth = 2;
      ctx.strokeRect(
        rx + 1, ry + 1, Math.max(0, rw - 2), Math.max(0, rh - 2)
      );

      // Закрашенные полосы.
      ctx.fillStyle = 'rgba(0, 0, 0, 0.85)';
      state.strips.forEach((strip) => {
        const sx = rx + strip.x * rw;
        const sw = strip.w * rw;
        ctx.fillRect(sx, ry, sw, rh);
      });

      // Текущее перетаскивание.
      if (state.drag) {
        if (state.drag.kind === 'rect') {
          const d = state.drag;
          const x = Math.min(d.startX, d.currentX) * width;
          const y = Math.min(d.startY, d.currentY) * height;
          const w = Math.abs(d.currentX - d.startX) * width;
          const h = Math.abs(d.currentY - d.startY) * height;
          ctx.strokeStyle = '#2563eb';
          ctx.setLineDash([6, 4]);
          ctx.strokeRect(x, y, w, h);
          ctx.setLineDash([]);
        } else if (state.drag.kind === 'strip') {
          const d = state.drag;
          const x = Math.min(d.startX, d.currentX) * width;
          const w = Math.abs(d.currentX - d.startX) * width;
          ctx.fillStyle = 'rgba(0, 0, 0, 0.5)';
          ctx.fillRect(x, ry, w, rh);
        }
      }
    }

    function syncCanvas() {
      const rect = img.getBoundingClientRect();
      const width = Math.max(1, Math.round(rect.width));
      const height = Math.max(1, Math.round(rect.height));
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
      }
      draw();
    }

    function point(event) {
      const rect = canvas.getBoundingClientRect();
      const x = (event.clientX - rect.left) / Math.max(1, rect.width);
      const y = (event.clientY - rect.top) / Math.max(1, rect.height);
      return {
        x: Math.max(0, Math.min(1, x)),
        y: Math.max(0, Math.min(1, y)),
      };
    }

    canvas.addEventListener('pointerdown', (event) => {
      if (event.button !== undefined && event.button !== 0) {
        return;
      }
      event.preventDefault();
      const p = point(event);
      if (state.mode === 'rect') {
        state.drag = {
          kind: 'rect',
          startX: p.x,
          startY: p.y,
          currentX: p.x,
          currentY: p.y,
        };
      } else {
        if (!state.rect) {
          showError(
            'Сначала выделите область таблицы, затем закрашивайте колонки.'
          );
          return;
        }
        const localX = (p.x - state.rect.x) / state.rect.w;
        const clamped = Math.max(0, Math.min(1, localX));
        state.drag = {
          kind: 'strip',
          startX: clamped,
          currentX: clamped,
        };
      }
      canvas.setPointerCapture(event.pointerId);
      draw();
    });

    canvas.addEventListener('pointermove', (event) => {
      if (!state.drag) {
        return;
      }
      event.preventDefault();
      const p = point(event);
      if (state.drag.kind === 'rect') {
        state.drag.currentX = p.x;
        state.drag.currentY = p.y;
      } else {
        const localX = (p.x - state.rect.x) / state.rect.w;
        state.drag.currentX = Math.max(0, Math.min(1, localX));
      }
      draw();
    });

    function finishDrag(event) {
      if (!state.drag) {
        return;
      }
      const drag = state.drag;
      state.drag = null;
      if (
        event && event.pointerId !== undefined
        && canvas.hasPointerCapture(event.pointerId)
      ) {
        canvas.releasePointerCapture(event.pointerId);
      }
      if (drag.kind === 'rect') {
        const x0 = Math.min(drag.startX, drag.currentX);
        const y0 = Math.min(drag.startY, drag.currentY);
        const x1 = Math.max(drag.startX, drag.currentX);
        const y1 = Math.max(drag.startY, drag.currentY);
        if (x1 - x0 < 0.01 || y1 - y0 < 0.01) {
          showError('Выделение слишком маленькое. Обведите таблицу целиком.');
          draw();
          return;
        }
        state.rect = { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
        state.strips = [];
        hideError();
      } else {
        const x0 = Math.min(drag.startX, drag.currentX);
        const x1 = Math.max(drag.startX, drag.currentX);
        if (x1 - x0 < 0.005) {
          draw();
          return;
        }
        state.strips.push({ x: x0, w: x1 - x0 });
        hideError();
      }
      draw();
    }

    canvas.addEventListener('pointerup', finishDrag);
    canvas.addEventListener('pointercancel', finishDrag);

    img.addEventListener('load', syncCanvas);
    window.addEventListener('resize', syncCanvas);
    state.draw = draw;
    if (img.complete) {
      syncCanvas();
    }
  }

  document.querySelectorAll('.page-block').forEach(setupPage);

  document.querySelectorAll('.mode-btn').forEach((button) => {
    button.addEventListener('click', () => {
      const pageIndex = parseInt(button.dataset.page, 10);
      const state = pages[pageIndex];
      if (!state) {
        return;
      }
      state.mode = button.dataset.mode;
      document.querySelectorAll(
        `.mode-btn[data-page="${pageIndex}"]`
      ).forEach((btn) => {
        btn.classList.toggle('active', btn === button);
      });
      hideError();
    });
  });

  document.querySelectorAll('.btn-reset').forEach((button) => {
    button.addEventListener('click', () => {
      const pageIndex = parseInt(button.dataset.page, 10);
      const state = pages[pageIndex];
      if (!state) {
        return;
      }
      state.rect = null;
      state.strips = [];
      state.drag = null;
      hideError();
      if (state.draw) {
        state.draw();
      }
    });
  });

  form.addEventListener('submit', (event) => {
    const selectedPages = Object.values(pages)
      .filter((state) => state.rect)
      .sort((a, b) => a.page - b.page)
      .map((state) => ({
        page: state.page,
        rect: state.rect,
        strips: state.strips,
      }));
    if (!selectedPages.length) {
      event.preventDefault();
      showError(
        'Выделите область таблицы: без выделения изображение не отправляется.'
      );
      return;
    }
    selectionInput.value = JSON.stringify({ pages: selectedPages });
  });
})();
