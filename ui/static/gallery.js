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
    liveSig: '',
    liveTimer: null,
    liveRefreshing: false,
  };

  let facetsReqSeq = 0;
  let itemsReqSeq = 0;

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
    const reqSeq = ++facetsReqSeq;
    const root = state.root;
    const qs = new URLSearchParams({ root, refresh: force ? '1' : '0' });
    const data = await api(`/api/gallery/folders?${qs}`);
    if (reqSeq !== facetsReqSeq || root !== state.root) return;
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

  async function loadItems(force = false, opts = {}) {
    const silent = Boolean(opts.silent);
    const prevRels = state.items.map((x) => x.rel).join('\n');
    const prevTotal = state.total;
    const prevFavTotal = state.favTotal;
    const lbOpen = !$('gLightbox').hidden;
    const openRel = (lbOpen && state.lbIndex >= 0 && state.items[state.lbIndex])
      ? state.items[state.lbIndex].rel
      : '';

    const reqSeq = ++itemsReqSeq;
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
    if (!silent) {
      grid.innerHTML = '<div class="g-empty">正在加载缩略图...</div>';
    }

    try {
      const data = await api(`/api/gallery/items?${qs}`);
      if (reqSeq !== itemsReqSeq) return;
      const nextItems = data.items || [];
      nextItems.forEach((item) => { item.is_marked = Boolean(item.is_mark ?? item.is_marked); });
      const nextRels = nextItems.map((x) => x.rel).join('\n');
      const nextTotal = data.total || 0;
      const changed = !silent || nextRels !== prevRels || nextTotal !== prevTotal || state.favTotal !== prevFavTotal;

      state.items = nextItems;
      state.total = nextTotal;
      state.page = data.page || 1;
      state.pages = data.pages || 1;
      if (typeof data.has_mark === 'boolean') state.hasMark = data.has_mark;
      updateJumpMarkBtn();

      if (openRel) {
        const anchored = state.items.findIndex((x) => x.rel === openRel);
        if (anchored >= 0) state.lbIndex = anchored;
      }
      if (changed) {
        renderGrid();
      }
    } catch (err) {
      if (reqSeq !== itemsReqSeq) return;
      if (!silent) {
        grid.innerHTML = `<div class="g-empty">加载失败：${escHtml(err.message)}</div>`;
      }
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
        body: JSON.stringify(next ? { root: it.root, rel: it.rel } : { root: it.root, rel: it.rel, clear: true }),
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
      if (!res.found) {
        if (res.reason === 'empty') {
          state.hasMark = false;
          updateJumpMarkBtn();
          toast('当前目录还没设置标记，点卡片右上角 🔖 或大图点「标记位置」即可记录', 'info');
        } else {
          toast('上次标记的图片已不在当前目录中（可能已删除或移至另一目录）', 'error');
        }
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
      if (data.abs_path) it.abs_path = data.abs_path;
      const p = data.parsed || {};
      if (!data.has_prompt) {
        if ($('btnLbRefine')) {
          $('btnLbRefine').disabled = true;
          $('btnLbRefine').textContent = '✨ 一键精修';
        }
        if ($('btnLbRerun')) {
          $('btnLbRerun').disabled = true;
          $('btnLbRerun').dataset.mode = 'reroll';
          $('btnLbRerun').textContent = '🎲 同词换种精修';
        }
        $('gLbMeta').innerHTML = '<div class="field-hint">该图片不含 ComfyUI 内嵌配方元数据。</div>';
        return;
      }
      if ($('btnLbRefine')) {
        $('btnLbRefine').disabled = false;
        $('btnLbRefine').textContent = p.fast_draft
          ? '✨ 一键精修 (原图1.5x)'
          : (p.hires ? '✨ 重新精修' : '✨ 一键精修');
      }
      if ($('btnLbRerun')) {
        $('btnLbRerun').disabled = false;
        $('btnLbRerun').dataset.mode = p.fast_draft ? 'rerun' : 'reroll';
        $('btnLbRerun').textContent = p.fast_draft ? '🔁 同参重跑精修' : '🎲 同词换种精修';
      }
      const loras = (p.loras || []).map((l) => `${l.name} (${l.strength})`).join('\n') || '无';
      $('gLbMeta').innerHTML = `
        <div class="meta-kv">
          <div class="meta-cell">
            <div class="slider-label-row">
              <span class="meta-cell-k">Seed</span>
              ${p.seed != null ? '<button type="button" class="text-btn" id="btnCopyGallerySeed">复制</button>' : ''}
            </div>
            <div class="meta-cell-v">${escHtml(p.seed ?? '-')}</div>
          </div>
          <div class="meta-cell"><div class="meta-cell-k">CFG / Steps</div><div class="meta-cell-v">${escHtml(p.cfg ?? '-')} / ${escHtml(p.steps ?? '-')}</div></div>
          <div class="meta-cell"><div class="meta-cell-k">采样器</div><div class="meta-cell-v">${escHtml(p.sampler ?? '-')} / ${escHtml(p.scheduler ?? '-')}</div></div>
          <div class="meta-cell"><div class="meta-cell-k">Hires Fix</div><div class="meta-cell-v">${p.hires ? `开启 (${escHtml(String(p.hires_denoise ?? '-'))})` : '关闭'}</div></div>
        </div>
        <div>
          <div class="slider-label-row" style="margin-bottom:4px">
            <span class="meta-cell-k">LoRA 槽位</span>
            <button type="button" class="text-btn" id="btnCopyGalleryLora">复制 LoRA</button>
          </div>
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
          <div class="slider-label-row" style="margin-bottom:4px">
            <span class="meta-cell-k">负向 Negative</span>
            <button type="button" class="text-btn" id="btnCopyGalleryNeg">复制负向</button>
          </div>
          <div class="dry-prompt" style="color:var(--text-2)">${escHtml(p.negative || '')}</div>
        </div>
      `;
      const copySeedBtn = $('btnCopyGallerySeed');
      if (copySeedBtn) {
        copySeedBtn.onclick = async () => {
          const ok = await copyText(p.seed);
          toast(ok ? `已复制 Seed：${p.seed}` : '复制失败', ok ? 'ok' : 'error');
        };
      }
      const copyLoraBtn = $('btnCopyGalleryLora');
      if (copyLoraBtn) {
        copyLoraBtn.onclick = async () => {
          const ok = await copyText(loras);
          toast(ok ? '已复制 LoRA 槽位' : '复制失败', ok ? 'ok' : 'error');
        };
      }
      const copyBtn = $('btnCopyGalleryPos');
      if (copyBtn) {
        copyBtn.onclick = async () => {
          const ok = await copyText(p.positive || '');
          toast(ok ? '已复制正向 Prompt' : '复制失败', ok ? 'ok' : 'error');
        };
      }
      const copyNegBtn = $('btnCopyGalleryNeg');
      if (copyNegBtn) {
        copyNegBtn.onclick = async () => {
          const ok = await copyText(p.negative || '');
          toast(ok ? '已复制负向 Negative' : '复制失败', ok ? 'ok' : 'error');
        };
      }
    } catch (err) {
      $('gLbMeta').innerHTML = `<div class="field-hint danger">读取失败：${escHtml(err.message)}</div>`;
    }
  }

  async function copyText(text) {
    const str = String(text ?? '');
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(str);
        return true;
      } catch (_) {}
    }
    const ta = document.createElement('textarea');
    ta.value = str;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.top = '-9999px';
    ta.style.left = '-9999px';
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (_) {}
    document.body.removeChild(ta);
    return ok;
  }

  async function copyImageToClipboard(imgUrl) {
    if (!navigator.clipboard || typeof navigator.clipboard.write !== 'function' || typeof ClipboardItem === 'undefined' || !window.isSecureContext) {
      toast('当前为非 HTTPS 局域网，浏览器限制无法直接复制图片；可长按大图复制或点「保存原图」', 'error');
      return;
    }
    try {
      const resp = await fetch(imgUrl, { cache: 'no-cache' });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      let blob = await resp.blob();
      if (blob.type !== 'image/png') {
        const bmp = await createImageBitmap(blob);
        const canvas = document.createElement('canvas');
        canvas.width = bmp.width;
        canvas.height = bmp.height;
        canvas.getContext('2d').drawImage(bmp, 0, 0);
        blob = await new Promise((resolve, reject) =>
          canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('PNG 编码失败'))), 'image/png')
        );
      }
      await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })]);
      toast('已复制原图到剪贴板，可直接 Ctrl+V 粘贴', 'ok');
    } catch (err) {
      toast(`复制图片失败：${err.message}`, 'error');
    }
  }

  async function copyLbPath() {
    const it = state.items[state.lbIndex];
    if (!it) return;
    const fullPath = it.abs_path || it.rel || it.name;
    const ok = await copyText(fullPath);
    toast(ok ? `已复制路径：${fullPath}` : '复制失败，请手动复制', ok ? 'ok' : 'error');
  }

  async function copyLbImg() {
    const it = state.items[state.lbIndex];
    if (!it) return;
    const btn = $('btnLbCopyImg');
    if (btn) btn.disabled = true;
    try {
      await copyImageToClipboard(it.full_url);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function refineCurrent(mode = 'auto') {
    const it = state.items[state.lbIndex];
    if (!it) return;
    const btn = mode === 'auto' ? $('btnLbRefine') : $('btnLbRerun');
    if (btn) btn.disabled = true;
    try {
      const res = await api('/api/refine', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root: it.root, rel: it.rel, hires_denoise: 0.45, mode }),
      });
      if (res.queued) {
        toast(`📥 已加入精修队列（排队第 ${res.queue_pos} 位，可继续切图连点）：${it.name}`, 'ok');
      } else {
        const msg = mode === 'reroll'
          ? `已发送同词换种精修到主控制台（相同词/LoRA + 新随机Seed + Hires Fix）：${it.name}`
          : (mode === 'rerun'
            ? `已发送同参从零重跑精修到主控制台（卸DMD2 → 28步 + Hires Fix）：${it.name}`
            : `已发送一键精修任务到主控制台（同 Seed + Hires Fix）：${it.name}`);
        toast(msg, 'ok');
      }
    } catch (err) {
      toast(`${mode === 'auto' ? '一键精修' : '重跑精修'}启动失败：${err.message}`, 'error');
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
      const currentIdx = state.items.findIndex((item) => item.rel === it.rel);
      if (currentIdx < 0) return;
      state.items.splice(currentIdx, 1);
      state.total = Math.max(0, state.total - 1);
      renderGrid();
      if (!state.items.length) {
        $('gLightbox').hidden = true;
        state.lbIndex = -1;
      } else {
        openLightbox(Math.min(currentIdx, state.items.length - 1));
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
    if ($('btnLbRefine')) $('btnLbRefine').onclick = () => refineCurrent('auto');
    if ($('btnLbRerun')) $('btnLbRerun').onclick = () => refineCurrent($('btnLbRerun').dataset.mode || 'reroll');
    $('btnLbFav').onclick = () => toggleFav(state.lbIndex);
    $('btnLbMark').onclick = () => toggleMark(state.lbIndex);
    if ($('btnLbCopyPath')) $('btnLbCopyPath').onclick = copyLbPath;
    if ($('btnLbCopyImg')) $('btnLbCopyImg').onclick = copyLbImg;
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

  const PRIVACY_KEY = 'studio_privacy_mode';
  const ORIGINAL_TITLE = 'ComfyUI Studio 远程图库';

  function isPrivacyMode() {
    return document.documentElement.classList.contains('privacy-mode');
  }

  function applyPrivacyMode(enabled, silent = false) {
    const on = Boolean(enabled);
    document.documentElement.classList.toggle('privacy-mode', on);
    document.title = on ? '工作台 · 文件浏览' : ORIGINAL_TITLE;
    try { localStorage.setItem(PRIVACY_KEY, on ? '1' : '0'); } catch (_) {}
    const btn = $('btnTogglePrivacy');
    if (btn) {
      btn.classList.toggle('is-active', on);
      btn.setAttribute('aria-pressed', String(on));
      btn.textContent = on ? '🕶️ 隐私中' : '🕶️ 隐私';
    }
    if (!silent) {
      toast(on ? '🕶️ 已开启隐私模式：图库图片已全部遮罩（按 Alt+H 随时切换）' : '已关闭隐私模式，恢复图库预览', 'ok');
    }
  }

  async function refreshGalleryLive() {
    if (state.root !== 'out' || state.liveRefreshing) return;
    state.liveRefreshing = true;
    try {
      await loadFacets(true);
      await loadItems(true, { silent: true });
    } catch (_) {
      // Ignore transient background refresh failures
    } finally {
      state.liveRefreshing = false;
    }
  }

  function scheduleLiveRefresh(delayMs = 450) {
    if (state.root !== 'out') return;
    if (state.liveTimer) clearTimeout(state.liveTimer);
    state.liveTimer = setTimeout(() => {
      state.liveTimer = null;
      refreshGalleryLive();
    }, delayMs);
  }

  async function pollLiveSignature() {
    if (state.root !== 'out' || document.visibilityState !== 'visible') return;
    try {
      const data = await api('/api/gallery/live_sig?root=out');
      const sig = String(data.sig || '');
      if (!sig) return;
      if (state.liveSig && sig !== state.liveSig) {
        state.liveSig = sig;
        scheduleLiveRefresh(150);
      } else if (!state.liveSig) {
        state.liveSig = sig;
      }
    } catch (_) {
      // Ignore transient polling failures
    }
  }

  function connectLiveUpdates() {
    try {
      const es = new EventSource('/api/stream');
      es.addEventListener('image', () => {
        if (state.root === 'out') scheduleLiveRefresh(350);
      });
      es.addEventListener('done', () => {
        if (state.root === 'out') scheduleLiveRefresh(500);
      });
    } catch (_) {
      // Fallback to signature polling
    }
    pollLiveSignature();
    window.setInterval(pollLiveSignature, 4000);
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible' && state.root === 'out') {
        pollLiveSignature();
      }
    });
  }

  async function init() {
    applyPrivacyMode(isPrivacyMode(), true);
    bindEvents();
    const privacyBtn = $('btnTogglePrivacy');
    if (privacyBtn) {
      privacyBtn.onclick = () => applyPrivacyMode(!isPrivacyMode());
    }
    document.addEventListener('keydown', (e) => {
      if (e.altKey && (e.key === 'h' || e.key === 'H')) {
        e.preventDefault();
        applyPrivacyMode(!isPrivacyMode());
      }
    });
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
      connectLiveUpdates();
    } catch (err) {
      $('galleryGrid').innerHTML = `<div class="g-empty">初始化图库失败：${escHtml(err.message)}</div>`;
    }
  }

  init();
})();
