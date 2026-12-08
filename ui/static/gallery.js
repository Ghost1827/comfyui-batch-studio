(() => {
  'use strict';

  const state = {
    root: 'out',
    folder: '',
    char: '',
    theme: '',
    q: '',
    favOnly: false,
    sort: 'newest',
    page: 1,
    pages: 1,
    total: 0,
    favTotal: 0,
    hasMark: false,
    pendingHighlightRel: '',
    items: [],
    lbIndex: -1,
  };

  const $ = (id) => document.getElementById(id);

  function escHtml(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function toast(msg, kind = 'info') {
    const stack = $('toastStack');
    const el = document.createElement('div');
    el.className = `toast ${kind}`;
    el.textContent = msg;
    stack.appendChild(el);
    setTimeout(() => el.remove(), 3200);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || data.message || `HTTP ${res.status}`);
    return data;
  }

  async function loadFacets(force = false) {
    const qs = new URLSearchParams({ root: state.root, refresh: force ? '1' : '0' });
    const data = await api(`/api/gallery/folders?${qs}`);
    state.favTotal = data.fav_total || 0;
    state.hasMark = Boolean(data.has_mark);
    updateJumpMarkBtn();

    const fSel = $('gfFolder');
    const prevF = state.folder;
    fSel.innerHTML = `<option value="">全部目录 (${data.folders.length} 个 / ${data.total} 张)</option>`;
    data.folders.forEach((f) => {
      const opt = document.createElement('option');
      opt.value = f.folder;
      opt.textContent = `${f.folder} (${f.count})`;
      fSel.appendChild(opt);
    });
    if (prevF && data.folders.some((f) => f.folder === prevF)) fSel.value = prevF;
    else state.folder = '';

    const cSel = $('gfChar');
    const prevC = state.char;
    cSel.innerHTML = '<option value="">全部角色</option>';
    data.chars.forEach((c) => {
      const opt = document.createElement('option');
      opt.value = c.key;
      opt.textContent = `${c.cn} (${c.key}) · ${c.count}`;
      cSel.appendChild(opt);
    });
    if (prevC && data.chars.some((c) => c.key === prevC)) cSel.value = prevC;
    else state.char = '';

    const tSel = $('gfTheme');
    const prevT = state.theme;
    tSel.innerHTML = '<option value="">全部主题</option>';
    data.themes.forEach((t) => {
      const opt = document.createElement('option');
      opt.value = t.key;
      opt.textContent = `${t.key} · ${t.cn.slice(0, 14)} (${t.count})`;
      tSel.appendChild(opt);
    });
    if (prevT && data.themes.some((t) => t.key === prevT)) tSel.value = prevT;
    else state.theme = '';
  }

  async function loadItems(force = false) {
    const qs = new URLSearchParams({
      root: state.root,
      folder: state.folder,
      char: state.char,
      theme: state.theme,
      q: state.q,
      fav: state.favOnly ? '1' : '0',
      sort: state.sort,
      page: String(state.page),
      page_size: '48',
      refresh: force ? '1' : '0',
    });
    const grid = $('galleryGrid');
    grid.innerHTML = '<div class="g-empty">正在加载缩略图...</div>';

    try {
      const data = await api(`/api/gallery/items?${qs}`);
      state.items = data.items || [];
      state.total = data.total || 0;
      state.page = data.page || 1;
      state.pages = data.pages || 1;
      state.hasMark = Boolean(data.has_mark);
      updateJumpMarkBtn();
      renderGrid();
    } catch (err) {
      grid.innerHTML = `<div class="g-empty">加载失败：${escHtml(err.message)}</div>`;
    }
  }

  function updateJumpMarkBtn() {
    const btn = $('btnJumpMark');
    if (!btn) return;
    btn.classList.toggle('has', Boolean(state.hasMark));
  }

  function renderGrid() {
    $('gfStats').textContent = `命中 ${state.total} 张 · 全局收藏 ${state.favTotal} 张 · 第 ${state.page}/${state.pages} 页`;
    const grid = $('galleryGrid');

    if (!state.items.length) {
      grid.innerHTML = '<div class="g-empty">当前筛选条件下没有图片。</div>';
      $('pager').hidden = true;
      return;
    }

    grid.innerHTML = state.items
      .map((it, idx) => {
        const label = [it.char_cn || it.char, it.theme].filter(Boolean).join(' · ') || it.name;
        return `<article class="g-card ${it.is_marked ? 'marked' : ''}" data-idx="${idx}" data-rel="${escHtml(it.rel)}">
          <button type="button" class="g-mark-btn ${it.is_marked ? 'active' : ''}" data-mark-idx="${idx}" title="${it.is_marked ? '已标记看到这里（点击取消）' : '标记上次看到这里'}" aria-label="标记位置">🔖</button>
          <button type="button" class="g-fav-btn ${it.is_fav ? 'active' : ''}" data-fav-idx="${idx}" aria-label="收藏切换">${it.is_fav ? '★' : '☆'}</button>
          <button type="button" class="g-thumb-btn" data-open-idx="${idx}">
            <img src="${escHtml(it.thumb_url)}" alt="${escHtml(it.name)}" loading="lazy" />
          </button>
          <div class="g-card-foot">
            <div class="g-card-title" title="${escHtml(it.folder)} / ${escHtml(it.name)}">${escHtml(label)}</div>
            <div class="g-card-sub" title="${escHtml(it.name)}">${escHtml(it.name)}</div>
          </div>
        </article>`;
      })
      .join('');

    $('pager').hidden = state.pages <= 1;
    $('pagerInfo').textContent = `第 ${state.page} / ${state.pages} 页`;
    $('btnPrevPage').disabled = state.page <= 1;
    $('btnNextPage').disabled = state.page >= state.pages;

    if (state.pendingHighlightRel) {
      const targetRel = state.pendingHighlightRel;
      state.pendingHighlightRel = '';
      const targetIdx = state.items.findIndex((x) => x.rel === targetRel);
      if (targetIdx >= 0) {
        const card = grid.querySelector(`[data-idx="${targetIdx}"]`);
        if (card) {
          card.scrollIntoView({ behavior: 'smooth', block: 'center' });
          card.classList.remove('mark-flash');
          void card.offsetWidth;
          card.classList.add('mark-flash');
        }
      }
    }
  }

  async function toggleFav(idx) {
    const it = state.items[idx];
    if (!it) return;
    const next = !it.is_fav;
    try {
      await api('/api/gallery/fav', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root: it.root, rel: it.rel, fav: next }),
      });
      it.is_fav = next;
      state.favTotal = Math.max(0, state.favTotal + (next ? 1 : -1));
      const cardBtn = $('galleryGrid').querySelector(`[data-fav-idx="${idx}"]`);
      if (cardBtn) {
        cardBtn.classList.toggle('active', next);
        cardBtn.textContent = next ? '★' : '☆';
      }
      if (state.lbIndex === idx) updateLightboxFavBtn(next);
      $('gfStats').textContent = `命中 ${state.total} 张 · 全局收藏 ${state.favTotal} 张 · 第 ${state.page}/${state.pages} 页`;
      toast(next ? '已收藏（与电脑图库互通）' : '已取消收藏', 'ok');
    } catch (err) {
      toast(`收藏失败：${err.message}`, 'error');
    }
  }

  function updateLightboxFavBtn(isFav) {
    const btn = $('btnLbFav');
    btn.classList.toggle('is-fav', isFav);
    btn.textContent = isFav ? '★ 已收藏' : '☆ 收藏';
  }

  function updateLightboxMarkBtn(isMarked) {
    const btn = $('btnLbMark');
    if (!btn) return;
    btn.classList.toggle('is-marked', Boolean(isMarked));
    btn.textContent = isMarked ? '🔖 已标记位置' : '🔖 标记位置';
  }

  async function toggleMark(idx) {
    const it = state.items[idx];
    if (!it) return;
    const next = !it.is_marked;
    try {
      await api('/api/gallery/mark', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root: it.root, rel: it.rel, mark: next }),
      });
      state.items.forEach((x, i) => {
        x.is_marked = next && i === idx;
      });
      state.hasMark = next;
      updateJumpMarkBtn();
      $('galleryGrid').querySelectorAll('.g-card').forEach((card) => {
        const ci = Number(card.dataset.idx);
        const m = Boolean(state.items[ci]?.is_marked);
        card.classList.toggle('marked', m);
        const mb = card.querySelector('.g-mark-btn');
        if (mb) {
          mb.classList.toggle('active', m);
          mb.title = m ? '已标记看到这里（点击取消）' : '标记上次看到这里';
        }
      });
      if (state.lbIndex === idx) updateLightboxMarkBtn(next);
      toast(next ? `已标记看到这里：${it.name}（与电脑图库互通）` : '已取消位置标记', 'ok');
    } catch (err) {
      toast(`标记失败：${err.message}`, 'error');
    }
  }

  async function jumpToMark() {
    const qs = new URLSearchParams({
      root: state.root,
      folder: state.folder,
      char: state.char,
      theme: state.theme,
      q: state.q,
      fav: state.favOnly ? '1' : '0',
      sort: state.sort,
      page_size: '48',
    });
    try {
      const res = await api(`/api/gallery/mark_loc?${qs}`);
      if (!res.has_mark) {
        toast('当前目录还没设置标记，点卡片右上角 🔖 或大图点「标记位置」即可记录', 'info');
        return;
      }
      if (!res.found) {
        toast('上次标记的图片已不在当前目录中（可能已删除或移至另一目录）', 'error');
        return;
      }
      if (res.cleared_filters) {
        state.folder = '';
        state.char = '';
        state.theme = '';
        state.q = '';
        state.favOnly = false;
        $('gfSearch').value = '';
        $('gfFolder').value = '';
        $('gfChar').value = '';
        $('gfTheme').value = '';
        $('chkFavOnly').checked = false;
      }
      const needReload = res.cleared_filters || state.page !== res.page;
      state.page = res.page;
      if (needReload) {
        state.pendingHighlightRel = res.rel;
        await loadItems(false);
      } else {
        const idx = state.items.findIndex((x) => x.rel === res.rel);
        const card = idx >= 0 ? $('galleryGrid').querySelector(`[data-idx="${idx}"]`) : null;
        if (card) {
          card.scrollIntoView({ behavior: 'smooth', block: 'center' });
          card.classList.remove('mark-flash');
          void card.offsetWidth;
          card.classList.add('mark-flash');
        }
      }
      toast(
        res.cleared_filters
          ? `已清空筛选并定位到标记（第 ${res.page} 页）：${res.name}`
          : `已定位到上次看到的位置（第 ${res.page} 页）：${res.name}`,
        'ok'
      );
    } catch (err) {
      toast(`定位标记失败：${err.message}`, 'error');
    }
  }

  async function openLightbox(idx) {
    if (idx < 0 || idx >= state.items.length) return;
    state.lbIndex = idx;
    const it = state.items[idx];
    $('gLightbox').hidden = false;
    $('gLbImg').src = it.full_url;
    $('gLbTitle').textContent = it.name;
    $('gLbFolder').textContent = `${it.root === 'out' ? 'Output' : 'Archive'} / ${it.folder}`;
    $('gLbCounter').textContent = `${idx + 1} / ${state.items.length}`;
    $('btnLbDownload').href = it.download_url;
    $('btnLbDownload').setAttribute('download', it.name);
    updateLightboxFavBtn(it.is_fav);
    updateLightboxMarkBtn(it.is_marked);
    $('btnLbPrev').disabled = idx <= 0;
    $('btnLbNext').disabled = idx >= state.items.length - 1;

    $('gLbMeta').innerHTML = '正在读取 PNG 内嵌配方...';
    try {
      const data = await api(it.meta_url);
      if (state.lbIndex !== idx) return;
      const p = data.parsed || {};
      if (!data.has_prompt) {
        if ($('btnLbRefine')) {
          $('btnLbRefine').disabled = true;
          $('btnLbRefine').textContent = '✨ 一键精修';
        }
        $('gLbMeta').innerHTML = '<div class="field-hint">该图片不含 ComfyUI 内嵌配方元数据。</div>';
        return;
      }
      if ($('btnLbRefine')) {
        $('btnLbRefine').disabled = false;
        $('btnLbRefine').textContent = p.fast_draft
          ? '✨ 精修放大 (卸DMD2 1.5x)'
          : (p.hires ? '✨ 重新精修' : '✨ 一键精修');
      }
      const loras = (p.loras || []).map((l) => `${l.name} (${l.strength})`).join('\n') || '无';
      $('gLbMeta').innerHTML = `
        <div class="meta-kv">
          <div class="meta-cell"><div class="meta-cell-k">Seed</div><div class="meta-cell-v">${escHtml(p.seed ?? '-')}</div></div>
          <div class="meta-cell"><div class="meta-cell-k">CFG / Steps</div><div class="meta-cell-v">${escHtml(p.cfg ?? '-')} / ${escHtml(p.steps ?? '-')}</div></div>
          <div class="meta-cell"><div class="meta-cell-k">采样器</div><div class="meta-cell-v">${escHtml(p.sampler ?? '-')} / ${escHtml(p.scheduler ?? '-')}</div></div>
          <div class="meta-cell"><div class="meta-cell-k">Hires Fix</div><div class="meta-cell-v">${p.hires ? `开启 (${p.hires_denoise})` : '关闭'}</div></div>
        </div>
        <div>
          <div class="meta-cell-k" style="margin-bottom:4px">LoRA 槽位</div>
          <div class="dry-prompt">${escHtml(loras)}</div>
        </div>
        <div>
          <div class="slider-label-row" style="margin-bottom:4px">
            <span class="meta-cell-k">正向 Prompt</span>
            <button type="button" class="text-btn" id="btnCopyGalleryPos">复制正向</button>
          </div>
          <div class="dry-prompt">${escHtml(p.positive || '')}</div>
        </div>
        <div>
          <div class="meta-cell-k" style="margin-bottom:4px">负向 Negative</div>
          <div class="dry-prompt" style="color:var(--text-2)">${escHtml(p.negative || '')}</div>
        </div>
      `;
      const copyBtn = $('btnCopyGalleryPos');
      if (copyBtn) {
        copyBtn.onclick = () => {
          navigator.clipboard?.writeText(p.positive || '');
          toast('已复制正向 Prompt', 'ok');
        };
      }
    } catch (err) {
      $('gLbMeta').innerHTML = `<div class="field-hint danger">读取失败：${escHtml(err.message)}</div>`;
    }
  }

  async function refineCurrent() {
    const it = state.items[state.lbIndex];
    if (!it) return;
    const btn = $('btnLbRefine');
    if (btn) btn.disabled = true;
    try {
      await api('/api/refine', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root: it.root, rel: it.rel, hires_denoise: 0.45 }),
      });
      toast(`已发送一键精修任务到主控制台（同 Seed + Hires Fix）：${it.name}`, 'ok');
    } catch (err) {
      toast(`一键精修启动失败：${err.message}`, 'error');
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function trashCurrent() {
    const idx = state.lbIndex;
    const it = state.items[idx];
    if (!it) return;
    if (!confirm(`确认将这张图片移入电脑 Windows 回收站吗？\n${it.name}`)) return;
    try {
      await api('/api/gallery/trash', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root: it.root, rel: it.rel }),
      });
      toast(`已移入回收站：${it.name}`, 'ok');
      state.items.splice(idx, 1);
      state.total = Math.max(0, state.total - 1);
      renderGrid();
      if (!state.items.length) {
        $('gLightbox').hidden = true;
        state.lbIndex = -1;
      } else {
        openLightbox(Math.min(idx, state.items.length - 1));
      }
    } catch (err) {
      toast(`删除失败：${err.message}`, 'error');
    }
  }

  function bindEvents() {
    $('rootSeg').addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-root]');
      if (!btn || btn.dataset.root === state.root) return;
      state.root = btn.dataset.root;
      state.folder = '';
      state.char = '';
      state.theme = '';
      state.page = 1;
      $('rootSeg').querySelectorAll('.seg-item').forEach((b) => b.classList.toggle('active', b === btn));
      await loadFacets(false);
      await loadItems(false);
    });

    $('btnRefreshGallery').onclick = async () => {
      await loadFacets(true);
      await loadItems(true);
      toast('图库索引已刷新', 'ok');
    };

    let searchTimer = null;
    $('gfSearch').addEventListener('input', (e) => {
      state.q = e.target.value;
      state.page = 1;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => loadItems(false), 260);
    });

    $('gfFolder').addEventListener('change', (e) => {
      state.folder = e.target.value;
      state.page = 1;
      loadItems(false);
    });
    $('gfChar').addEventListener('change', (e) => {
      state.char = e.target.value;
      state.page = 1;
      loadItems(false);
    });
    $('gfTheme').addEventListener('change', (e) => {
      state.theme = e.target.value;
      state.page = 1;
      loadItems(false);
    });
    $('gfSort').addEventListener('change', (e) => {
      state.sort = e.target.value;
      state.page = 1;
      loadItems(false);
    });
    $('chkFavOnly').addEventListener('change', (e) => {
      state.favOnly = e.target.checked;
      state.page = 1;
      loadItems(false);
    });
    $('btnJumpMark').onclick = jumpToMark;
    $('btnResetFilters').onclick = () => {
      state.folder = '';
      state.char = '';
      state.theme = '';
      state.q = '';
      state.favOnly = false;
      state.sort = 'newest';
      state.page = 1;
      $('gfSearch').value = '';
      $('gfFolder').value = '';
      $('gfChar').value = '';
      $('gfTheme').value = '';
      $('gfSort').value = 'newest';
      $('chkFavOnly').checked = false;
      loadItems(false);
    };

    $('btnPrevPage').onclick = () => {
      if (state.page > 1) {
        state.page -= 1;
        loadItems(false);
        window.scrollTo({ top: 0, behavior: 'smooth' });
      }
    };
    $('btnNextPage').onclick = () => {
      if (state.page < state.pages) {
        state.page += 1;
        loadItems(false);
        window.scrollTo({ top: 0, behavior: 'smooth' });
      }
    };

    $('galleryGrid').addEventListener('click', (e) => {
      const markBtn = e.target.closest('[data-mark-idx]');
      if (markBtn) {
        e.stopPropagation();
        toggleMark(Number(markBtn.dataset.markIdx));
        return;
      }
      const favBtn = e.target.closest('[data-fav-idx]');
      if (favBtn) {
        e.stopPropagation();
        toggleFav(Number(favBtn.dataset.favIdx));
        return;
      }
      const openBtn = e.target.closest('[data-open-idx]');
      if (openBtn) openLightbox(Number(openBtn.dataset.openIdx));
    });

    $('btnLbClose').onclick = () => { $('gLightbox').hidden = true; state.lbIndex = -1; };
    $('gLbBackdrop').onclick = () => { $('gLightbox').hidden = true; state.lbIndex = -1; };
    $('btnLbPrev').onclick = () => openLightbox(state.lbIndex - 1);
    $('btnLbNext').onclick = () => openLightbox(state.lbIndex + 1);
    if ($('btnLbRefine')) $('btnLbRefine').onclick = refineCurrent;
    $('btnLbFav').onclick = () => toggleFav(state.lbIndex);
    $('btnLbMark').onclick = () => toggleMark(state.lbIndex);
    $('btnLbTrash').onclick = trashCurrent;

    document.addEventListener('keydown', (e) => {
      if ($('gLightbox').hidden) return;
      if (e.key === 'Escape') { $('gLightbox').hidden = true; state.lbIndex = -1; }
      else if (e.key === 'ArrowLeft') openLightbox(state.lbIndex - 1);
      else if (e.key === 'ArrowRight') openLightbox(state.lbIndex + 1);
      else if (e.key === 'm' || e.key === 'M') toggleMark(state.lbIndex);
      else if (e.key === 's' || e.key === 'S') toggleFav(state.lbIndex);
    });

    // Touch swipe in lightbox for phone
    let touchX = 0;
    $('gLbStage').addEventListener('touchstart', (e) => {
      touchX = e.changedTouches?.[0]?.clientX || 0;
    }, { passive: true });
    $('gLbStage').addEventListener('touchend', (e) => {
      const dx = (e.changedTouches?.[0]?.clientX || 0) - touchX;
      if (Math.abs(dx) > 48) {
        if (dx < 0) openLightbox(state.lbIndex + 1);
        else openLightbox(state.lbIndex - 1);
      }
    }, { passive: true });
  }

  async function init() {
    bindEvents();
    const params = new URLSearchParams(window.location.search);
    if (params.get('root') === 'archive') {
      state.root = 'archive';
      $('rootSeg').querySelectorAll('.seg-item').forEach((b) => b.classList.toggle('active', b.dataset.root === 'archive'));
    }
    if (params.get('char')) state.char = params.get('char');
    if (params.get('folder')) state.folder = params.get('folder');

    try {
      await loadFacets(false);
      await loadItems(false);
    } catch (err) {
      $('galleryGrid').innerHTML = `<div class="g-empty">初始化图库失败：${escHtml(err.message)}</div>`;
    }
  }

  init();
})();
