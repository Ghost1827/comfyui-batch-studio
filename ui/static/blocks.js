(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);

  function escHtml(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function notify(msg, kind = 'info') {
    const stack = $('toastStack');
    if (!stack) return;
    const el = document.createElement('div');
    el.className = `toast ${kind}`;
    el.textContent = msg;
    stack.appendChild(el);
    setTimeout(() => el.remove(), 3800);
  }

  async function reqJson(url, opts = {}) {
    const res = await fetch(url, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || data.message || `HTTP ${res.status}`);
    return data;
  }

  const bState = {
    catalog: { slots: [], axes: {}, unique_tags: {}, packs: [], blocks: [], max_lora_slots: 3, lora_total_cap: 2.2 },
    blockMap: new Map(),
    availableLoras: [],
    selected: [],
    randomSlots: [],
    loraOverrides: {},
    extraPos: '',
    extraNeg: '',
    safetyBase: true,
    allowConflicts: false,
    lastPreview: null,
    previewTimer: null,
  };

  function normLora(name) {
    return String(name || '').replace(/\//g, '\\').trim().toLowerCase();
  }

  function getSelectedCharObjs() {
    const ctx = window.StudioAppBridge?.getContext?.() || {};
    return Array.isArray(ctx.selectedCharObjs) ? ctx.selectedCharObjs : [];
  }

  function getMaxLoraSlots() {
    return Number(bState.catalog.max_lora_slots || 3);
  }

  /* ---------- Isomorphic Dual-Layer Conflict & LoRA Guard ---------- */
  function parseAxes(exclTags) {
    const map = {};
    for (const raw of exclTags || []) {
      const s = String(raw || '').trim().toLowerCase();
      const idx = s.indexOf(':');
      if (idx > 0) map[s.slice(0, idx).trim()] = s.slice(idx + 1).trim();
    }
    return map;
  }

  function checkPairConflict(a, b) {
    if (!a || !b || a.id === b.id) return null;

    if ((a.conflicts || []).includes(b.id) || (b.conflicts || []).includes(a.id)) {
      return '显式规则互斥';
    }

    const axA = parseAxes(a.excl_tags);
    const axB = parseAxes(b.excl_tags);
    const axesMeta = bState.catalog.axes || {};
    for (const [ax, va] of Object.entries(axA)) {
      const vb = axB[ax];
      if (vb !== undefined && vb !== va) {
        const meta = axesMeta[ax];
        if (meta) {
          return `${meta.label}冲突（${meta.values?.[va] || va} vs ${meta.values?.[vb] || vb}）`;
        }
        return `语义轴冲突（${ax}:${va} vs ${ax}:${vb}）`;
      }
    }

    const uA = new Set((a.unique_tags || []).map((x) => String(x).toLowerCase()));
    const uB = new Set((b.unique_tags || []).map((x) => String(x).toLowerCase()));
    const uMeta = bState.catalog.unique_tags || {};
    for (const t of uA) {
      if (uB.has(t)) return `独占资源冲突（${uMeta[t] || t}）`;
    }
    if (
      (uA.has('res:both_hands') && uB.has('res:one_hand_busy')) ||
      (uA.has('res:one_hand_busy') && uB.has('res:both_hands'))
    ) {
      return '手部占用冲突（双手动作无法再叠手持道具）';
    }
    return null;
  }

  function checkCharBanAction(blk) {
    const chars = getSelectedCharObjs();
    const lLow = String(blk.lora || '').toLowerCase();
    const pLow = String(blk.pos || '').toLowerCase();
    for (const ch of chars) {
      for (const b of ch.ban_action || []) {
        const bl = String(b || '').trim().toLowerCase();
        if (!bl) continue;
        if ((lLow && lLow.includes(bl)) || (pLow && pLow.includes(bl))) {
          return { charName: ch.cn || ch.key, ban: b };
        }
      }
    }
    return null;
  }

  function computeLoraUsageExcludingSlot(excludeSlotKey = null) {
    const chars = getSelectedCharObjs();
    // Use worst-case: if any selected char uses a LoRA, reserve Slot 1
    let maxUsed = new Set();
    const charLoras = chars.filter((c) => c.lora && Number(c.str || 0) > 0).map((c) => normLora(c.lora));
    if (charLoras.length) {
      maxUsed.add(charLoras[0]);
    }
    for (const sid of bState.selected) {
      const blk = bState.blockMap.get(sid);
      if (!blk) continue;
      if (excludeSlotKey && blk.slot === excludeSlotKey) continue;
      if (blk.lora && Number(blk.lora_str || 0) > 0) {
        maxUsed.add(normLora(blk.lora));
      }
    }
    return maxUsed;
  }

  function checkLoraLimitForCandidate(candidate) {
    if (!candidate.lora || Number(candidate.lora_str || 0) <= 0) return null;
    const slotDef = (bState.catalog.slots || []).find((s) => s.key === candidate.slot);
    const excludeSlot = slotDef && slotDef.mode === 'single' ? candidate.slot : null;
    const used = computeLoraUsageExcludingSlot(excludeSlot);
    const cNorm = normLora(candidate.lora);
    if (!used.has(cNorm) && used.size >= getMaxLoraSlots()) {
      return `LoRA 槽位已满 (${used.size}/${getMaxLoraSlots()})，角色已保底占槽，请先取消一个带 ⚡ 的积木`;
    }
    return null;
  }

  function getActiveLoraErrors() {
    const errs = [];
    const maxSlots = getMaxLoraSlots();
    const chars = getSelectedCharObjs();
    const selObjs = bState.selected.map((id) => bState.blockMap.get(id)).filter(Boolean);

    for (const blk of selObjs) {
      const ban = checkCharBanAction(blk);
      if (ban) {
        errs.push(`角色「${ban.charName}」的 ban_action(${ban.ban}) 禁用积木「${blk.label}」`);
      }
    }

    const targets = chars.length ? chars : [{ key: '', lora: '', str: 0 }];
    for (const ch of targets) {
      const used = new Set();
      if (ch.lora && Number(ch.str || 0) > 0) used.add(normLora(ch.lora));
      for (const blk of selObjs) {
        if (blk.lora && Number(blk.lora_str || 0) > 0) used.add(normLora(blk.lora));
      }
      if (used.size > maxSlots) {
        errs.push(`当前 LoRA 槽位已达 ${used.size} 个（上限 ${maxSlots} 槽），请取消多余的 ⚡ 积木`);
        break;
      }
    }
    return errs;
  }

  function findConflictWithSelection(candidate) {
    for (const sid of bState.selected) {
      if (sid === candidate.id) continue;
      const other = bState.blockMap.get(sid);
      if (!other) continue;
      const slotDef = (bState.catalog.slots || []).find((s) => s.key === candidate.slot);
      if (slotDef && slotDef.mode === 'single' && other.slot === candidate.slot) continue;
      const reason = checkPairConflict(candidate, other);
      if (reason) return { other, reason };
    }
    return null;
  }

  function getActiveConflicts() {
    const out = [];
    for (let i = 0; i < bState.selected.length; i += 1) {
      for (let j = i + 1; j < bState.selected.length; j += 1) {
        const a = bState.blockMap.get(bState.selected[i]);
        const b = bState.blockMap.get(bState.selected[j]);
        const reason = checkPairConflict(a, b);
        if (reason) out.push({ a, b, reason });
      }
    }
    return out;
  }

  /* ---------- Catalog & LoRA List Loading ---------- */
  function applyCatalog(cat) {
    bState.catalog = cat || { slots: [], axes: {}, unique_tags: {}, packs: [], blocks: [], max_lora_slots: 3, lora_total_cap: 2.2 };
    bState.blockMap = new Map((bState.catalog.blocks || []).map((b) => [b.id, b]));
    bState.selected = bState.selected.filter((id) => bState.blockMap.has(id));
    renderSlots();
    schedulePreview();
    renderPackList();
    populateCustomBlockForm();
    window.StudioAppBridge?.onBlocksChanged?.();
  }

  async function loadBlocks(refresh = false) {
    try {
      const data = await reqJson(`/api/blocks${refresh ? '?refresh=1' : ''}`);
      applyCatalog(data);
    } catch (err) {
      const box = $('blockSlotsContainer');
      if (box) box.innerHTML = `<div class="log-empty">加载积木词库失败：${escHtml(err.message)}</div>`;
    }
  }

  async function loadAvailableLoras() {
    try {
      const data = await reqJson('/api/blocks/loras');
      if (Array.isArray(data.loras)) {
        bState.availableLoras = data.loras;
        populateLoraDropdown();
        return;
      }
    } catch (_) {}
    try {
      const data = await reqJson('/api/comfy/models');
      if (Array.isArray(data.loras)) {
        bState.availableLoras = data.loras;
        populateLoraDropdown();
      }
    } catch (_) {}
  }

  function populateLoraDropdown() {
    const sel = $('cbLoraSelect');
    if (!sel) return;
    const cur = sel.value;
    sel.innerHTML = '<option value="">不绑定 LoRA</option>';
    for (const name of bState.availableLoras) {
      const opt = document.createElement('option');
      opt.value = name;
      opt.textContent = name;
      sel.appendChild(opt);
    }
    if (cur && bState.availableLoras.includes(cur)) sel.value = cur;
  }

  /* ---------- Render 8 Slots ---------- */
  function renderSlots() {
    const box = $('blockSlotsContainer');
    if (!box) return;
    const slots = bState.catalog.slots || [];
    if (!slots.length) {
      box.innerHTML = '<div class="log-empty">暂无可用积木，请检查「📦 积木包管理」是否启用了积木包。</div>';
      return;
    }

    const activeConflicts = getActiveConflicts();
    const loraErrors = getActiveLoraErrors();
    const banner = $('blockConflictBanner');
    if (banner) {
      const parts = [];
      if (loraErrors.length) {
        parts.push(`<div class="banner-err"><strong>⛔ LoRA 护栏拦截：</strong>${loraErrors.map(escHtml).join('；')}</div>`);
      }
      if (activeConflicts.length) {
        parts.push(
          `<div><strong>⚠ 当前存在 ${activeConflicts.length} 组冲突积木（老手解锁态）：</strong>` +
            activeConflicts.map((c) => `「${escHtml(c.a.label)}」×「${escHtml(c.b.label)}」(${escHtml(c.reason)})`).join('；') +
            '</div>',
        );
      }
      if (parts.length) {
        banner.hidden = false;
        banner.className = `block-conflict-banner ${loraErrors.length ? 'has-error' : ''}`;
        banner.innerHTML = parts.join('');
      } else {
        banner.hidden = true;
        banner.innerHTML = '';
      }
    }

    const bySlot = new Map(slots.map((s) => [s.key, []]));
    for (const blk of bState.catalog.blocks || []) {
      if (bySlot.has(blk.slot)) bySlot.get(blk.slot).push(blk);
    }

    box.innerHTML = slots
      .map((slot) => {
        const items = bySlot.get(slot.key) || [];
        const selInSlot = bState.selected.filter((id) => bState.blockMap.get(id)?.slot === slot.key);
        const isRand = bState.randomSlots.includes(slot.key);
        const ruleTxt = slot.mode === 'single'
          ? (slot.replaces_char_outfit ? '单选 · 留空保原装' : '单选互斥')
          : `多选 ${selInSlot.length}/${slot.max_select}`;

        const chipsHtml = items.length
          ? items
              .map((blk) => {
                const isSel = bState.selected.includes(blk.id);
                const conf = !isSel ? findConflictWithSelection(blk) : null;
                const banHit = checkCharBanAction(blk);
                const loraCapHit = !isSel ? checkLoraLimitForCandidate(blk) : null;
                const hardBlocked = Boolean(banHit || loraCapHit);
                const isLocked = Boolean(hardBlocked || (conf && !bState.allowConflicts));
                const isWarnConf = Boolean(!hardBlocked && conf && bState.allowConflicts);
                const atCap = !isSel && !isRand && slot.mode === 'multi' && selInSlot.length >= slot.max_select;
                const isCustom = blk.pack_id === '_custom';
                const hasLora = Boolean(blk.lora && Number(blk.lora_str || 0) > 0);
                const classes = [
                  'blk-chip',
                  isSel ? 'selected' : '',
                  isLocked ? 'conflicted' : '',
                  hardBlocked ? 'hard-blocked' : '',
                  isWarnConf ? 'warn-conflict' : '',
                  atCap && !isLocked ? 'capped' : '',
                  hasLora ? 'has-lora' : '',
                ]
                  .filter(Boolean)
                  .join(' ');
                const tipLines = [
                  blk.desc || blk.label,
                  `词条: ${blk.pos}`,
                  hasLora ? `⚡ 绑定 LoRA: ${blk.lora} (权重 ${blk.lora_str})` : '',
                  blk.neg_off?.length ? `自动解除负面: ${blk.neg_off.join(', ')}` : '',
                  banHit ? `⛔ 角色「${banHit.charName}」的 ban_action(${banHit.ban}) 禁用此积木` : '',
                  loraCapHit ? `⛔ ${loraCapHit}` : '',
                  conf ? `⚠ 与「${conf.other.label}」冲突：${conf.reason}` : '',
                  atCap ? `已达本槽上限 (${slot.max_select} 项)，请先取消一项` : '',
                ].filter(Boolean);
                return `<button type="button" class="${classes}" data-blk-id="${escHtml(blk.id)}" data-blk-slot="${escHtml(slot.key)}" title="${escHtml(tipLines.join('\n'))}">
                  ${isLocked ? '<span class="blk-lock-ico" aria-hidden="true">⊘</span>' : ''}
                  <span class="blk-chip-label">${escHtml(blk.label)}</span>
                  ${hasLora ? `<span class="blk-lora-badge" title="LoRA: ${escHtml(blk.lora)} @ ${escHtml(blk.lora_str)}">⚡${escHtml(blk.lora_str)}</span>` : ''}
                  ${isCustom ? `<span class="blk-del-x" data-del-custom="${escHtml(blk.id)}" title="删除此自定义积木">&times;</span>` : ''}
                </button>`;
              })
              .join('')
          : '<span class="field-hint">当前已启用的积木包在该槽位无词条</span>';

        return `<div class="block-slot-card ${isRand ? 'is-random' : ''}" data-slot-card="${escHtml(slot.key)}">
          <div class="block-slot-head">
            <div class="block-slot-title">
              <span class="block-slot-name">${escHtml(slot.label)}</span>
              <span class="block-slot-rule">${escHtml(ruleTxt)}</span>
            </div>
            <button type="button" class="blk-rand-btn ${isRand ? 'active' : ''}" data-slot-rand="${escHtml(slot.key)}" title="开启后每张图都会自动避开冲突与超槽 LoRA，随机抽 1 块本槽积木">
              🎲 ${isRand ? '每张随机中' : '每张随机'}
            </button>
          </div>
          <div class="block-chip-wrap">${chipsHtml}</div>
        </div>`;
      })
      .join('');
    renderLoraSliders();
  }

  /* ---------- Block Click & Slot Random ---------- */
  function toggleBlock(blockId) {
    const blk = bState.blockMap.get(blockId);
    if (!blk) return;
    const slot = (bState.catalog.slots || []).find((s) => s.key === blk.slot);
    if (!slot) return;

    const existIdx = bState.selected.indexOf(blockId);
    if (existIdx >= 0) {
      bState.selected.splice(existIdx, 1);
      renderSlots();
      schedulePreview();
      window.StudioAppBridge?.onBlocksChanged?.();
      return;
    }

    const banHit = checkCharBanAction(blk);
    if (banHit) {
      notify(`不可选择：角色「${banHit.charName}」的 ban_action(${banHit.ban}) 禁用积木「${blk.label}」`, 'error');
      return;
    }

    const loraLimitMsg = checkLoraLimitForCandidate(blk);
    if (loraLimitMsg) {
      notify(loraLimitMsg, 'error');
      return;
    }

    const conf = findConflictWithSelection(blk);
    if (conf && !bState.allowConflicts) {
      notify(`不可叠放：「${blk.label}」与「${conf.other.label}」${conf.reason}（可先取消旧项或开启「允许冲突」）`, 'error');
      return;
    }

    bState.randomSlots = bState.randomSlots.filter((s) => s !== blk.slot);

    if (slot.mode === 'single') {
      bState.selected = bState.selected.filter((id) => bState.blockMap.get(id)?.slot !== blk.slot);
      bState.selected.push(blockId);
    } else {
      const inSlot = bState.selected.filter((id) => bState.blockMap.get(id)?.slot === blk.slot);
      if (inSlot.length >= slot.max_select) {
        notify(`「${slot.label}」最多叠选 ${slot.max_select} 项，请先点掉一个已选项`, 'error');
        return;
      }
      bState.selected.push(blockId);
    }

    renderSlots();
    schedulePreview();
    window.StudioAppBridge?.onBlocksChanged?.();
  }

  function toggleRandomSlot(slotKey) {
    const idx = bState.randomSlots.indexOf(slotKey);
    if (idx >= 0) {
      bState.randomSlots.splice(idx, 1);
    } else {
      bState.randomSlots.push(slotKey);
      bState.selected = bState.selected.filter((id) => bState.blockMap.get(id)?.slot !== slotKey);
    }
    renderSlots();
    schedulePreview();
    window.StudioAppBridge?.onBlocksChanged?.();
  }

  function enableBlindboxMode() {
    const targetSlots = ['framing', 'pose', 'outfit', 'scene', 'lighting', 'expression', 'style', 'props'];
    const blocks = bState.catalog.blocks || [];
    const activeSlots = targetSlots.filter((sk) => blocks.some((b) => b.slot === sk));
    if (!activeSlots.length) {
      notify('当前没有可用的积木槽位，请先在积木包管理中启用词包', 'warn');
      return;
    }
    bState.selected = [];
    bState.randomSlots = activeSlots;
    renderSlots();
    schedulePreview();
    window.StudioAppBridge?.onBlocksChanged?.();
    notify(`已开启「每张盲盒」模式（${activeSlots.length} 槽每张自动防重样重抽，想固定某项直接点选即可）`, 'ok');
  }

  function rollInspirationCombo() {
    const rollOrder = ['framing', 'scene', 'pose', 'lighting', 'expression', 'style', 'props'];
    const picked = [];
    const usedLoras = new Set();
    const chars = getSelectedCharObjs();
    if (chars.some((c) => c.lora && Number(c.str || 0) > 0)) {
      usedLoras.add(normLora(chars.find((c) => c.lora && Number(c.str || 0) > 0).lora));
    }
    const maxSlots = getMaxLoraSlots();

    for (const slotKey of rollOrder) {
      const cands = (bState.catalog.blocks || []).filter((b) => b.slot === slotKey);
      const compat = cands.filter((c) => {
        if (!picked.every((p) => !checkPairConflict(c, p))) return false;
        if (checkCharBanAction(c)) return false;
        if (c.lora && Number(c.lora_str || 0) > 0) {
          const n = normLora(c.lora);
          if (!usedLoras.has(n) && usedLoras.size >= maxSlots) return false;
        }
        return true;
      });
      if (!compat.length) continue;
      if (slotKey === 'props' && Math.random() < 0.35) continue;
      const choice = compat[Math.floor(Math.random() * compat.length)];
      picked.push(choice);
      if (choice.lora && Number(choice.lora_str || 0) > 0) usedLoras.add(normLora(choice.lora));
    }
    bState.selected = picked.map((b) => b.id);
    bState.randomSlots = [];
    renderSlots();
    schedulePreview();
    window.StudioAppBridge?.onBlocksChanged?.();
    notify(`已生成一套无冲突灵感搭配（共 ${picked.length} 块积木）`, 'ok');
  }

  function clearBlocks() {
    bState.selected = [];
    bState.randomSlots = [];
    bState.loraOverrides = {};
    bState.extraPos = '';
    bState.extraNeg = '';
    if ($('inputBlockExtraPos')) $('inputBlockExtraPos').value = '';
    if ($('inputBlockExtraNeg')) $('inputBlockExtraNeg').value = '';
    renderSlots();
    schedulePreview();
    window.StudioAppBridge?.onBlocksChanged?.();
  }

  /* ---------- Live Prompt & LoRA Preview ---------- */
  function schedulePreview() {
    if (bState.previewTimer) clearTimeout(bState.previewTimer);
    bState.previewTimer = setTimeout(fetchPreview, 90);
  }

  function getEffectiveLoraStr(blk) {
    if (!blk || !blk.lora) return 0;
    if (Object.prototype.hasOwnProperty.call(bState.loraOverrides, blk.id)) {
      const v = Number(bState.loraOverrides[blk.id]);
      if (Number.isFinite(v)) return v;
    }
    return Number(blk.lora_str || 0);
  }

  function renderLoraSliders() {
    const wrap = $('blockLoraSliders');
    if (!wrap) return;
    const loraBlocks = bState.selected
      .map((id) => bState.blockMap.get(id))
      .filter((b) => b && b.lora);
    if (!loraBlocks.length) {
      wrap.hidden = true;
      wrap.innerHTML = '';
      return;
    }
    wrap.hidden = false;
    wrap.innerHTML = `
      <div class="block-lora-sliders-head">⚡ 已选积木 LoRA / 滑块权重实时调节</div>
      <div class="block-lora-sliders-list">
        ${loraBlocks.map((b) => {
          const isSlider = /slider/i.test(String(b.lora || ''));
          const min = isSlider ? -2.0 : 0.0;
          const max = isSlider ? 2.0 : 1.5;
          const defVal = Number(b.lora_str || 0);
          const curVal = getEffectiveLoraStr(b);
          const valStr = (curVal > 0 && isSlider ? '+' : '') + curVal.toFixed(2);
          const isModified = Math.abs(curVal - defVal) > 0.001;
          return `<div class="block-lora-slider-row" data-slider-blk="${escHtml(b.id)}">
            <div class="block-lora-slider-meta">
              <span class="block-lora-slider-label">${escHtml(b.label)}</span>
              ${isSlider ? '<span class="block-lora-slider-tag">双极滑块</span>' : ''}
              <code class="block-lora-slider-file">${escHtml(b.lora)}</code>
            </div>
            <div class="block-lora-slider-ctrl">
              <span class="block-lora-slider-bound">${min.toFixed(1)}</span>
              <input type="range" class="block-lora-range" data-lora-range="${escHtml(b.id)}"
                min="${min}" max="${max}" step="0.05" value="${curVal.toFixed(2)}" />
              <span class="block-lora-slider-bound">${isSlider ? '+' : ''}${max.toFixed(1)}</span>
              <strong class="block-lora-slider-val" data-lora-val="${escHtml(b.id)}">${escHtml(valStr)}</strong>
              <button type="button" class="text-btn block-lora-reset" data-lora-reset="${escHtml(b.id)}"
                title="恢复默认权重 (${defVal.toFixed(2)})"${isModified ? '' : ' style="opacity:0.45"'}>↺</button>
            </div>
          </div>`;
        }).join('')}
      </div>`;
  }

  function renderLoraPreview(res) {
    const loraEl = $('blockPreviewLoras');
    if (!loraEl) return;
    const slots = res?.lora_slots || [];
    if (!slots.length) {
      loraEl.innerHTML = '<span class="field-hint">无 LoRA（纯底模运行）</span>';
      return;
    }
    const maxSlots = getMaxLoraSlots();
    const total = Number(res.lora_total_str || 0).toFixed(2).replace(/\.?0+$/, '');
    const pills = slots.map((s, idx) => {
      const roleTag = s.role === 'char' ? '角色' : '⚡积木';
      const cls = ['lora-slot-pill', s.role === 'char' ? 'is-char' : 'is-blk', s.missing ? 'missing' : '', s.scaled ? 'scaled' : '']
        .filter(Boolean)
        .join(' ');
      const strTxt = s.scaled ? `${s.orig_str}→${s.str}` : `${s.str}`;
      const flags = [
        s.scaled ? '已衰减' : '',
        s.missing ? '⚠文件缺失' : '',
      ].filter(Boolean).join(' · ');
      return `<span class="${cls}" title="${escHtml(`${roleTag} [${s.source || ''}] ${s.name} @ ${strTxt}`)}">
        <span class="lora-slot-idx">#${idx + 1}</span>
        <span>${escHtml(roleTag)}</span>
        <code>${escHtml(s.name)}</code>
        <strong>${escHtml(strTxt)}</strong>
        ${flags ? `<span class="lora-slot-flag">${escHtml(flags)}</span>` : ''}
      </span>`;
    });
    pills.push(`<span class="lora-slot-summary">槽位 ${slots.length}/${maxSlots} · 总权重 ${escHtml(total)}/${bState.catalog.lora_total_cap || 2.2}</span>`);
    loraEl.innerHTML = pills.join('');
  }

  async function fetchPreview() {
    const posEl = $('blockPreviewPos');
    const negEl = $('blockPreviewNeg');
    const loraEl = $('blockPreviewLoras');
    const rmEl = $('blockPreviewRemoved');
    const warnEl = $('blockPreviewWarns');
    const outfitBadge = $('blockOutfitBadge');
    const randBadge = $('blockRandBadge');
    if (!posEl || !negEl) return;

    if (randBadge) {
      randBadge.hidden = bState.randomSlots.length === 0;
      if (bState.randomSlots.length) {
        const names = bState.randomSlots
          .map((k) => (bState.catalog.slots || []).find((s) => s.key === k)?.label || k)
          .join(' / ');
        randBadge.textContent = `🎲 每张随机：${names}`;
      }
    }

    if (!bState.selected.length && !bState.randomSlots.length && !bState.extraPos.trim()) {
      posEl.textContent = '点选上方积木、开启单槽「🎲 每张随机」，或点击「🎲 一键灵感搭配」开始拼装...';
      negEl.textContent = '—';
      if (loraEl) loraEl.textContent = '—';
      renderLoraSliders();
      if (rmEl) rmEl.hidden = true;
      if (warnEl) warnEl.hidden = true;
      if (outfitBadge) outfitBadge.hidden = true;
      bState.lastPreview = null;
      return;
    }

    try {
      const ctx = window.StudioAppBridge?.getContext?.() || {};
      const res = await reqJson('/api/blocks/preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          chars: ctx.selectedChars || [],
          selected: bState.selected,
          random_slots: bState.randomSlots,
          extra_pos: bState.extraPos,
          extra_neg: bState.extraNeg,
          safety_base: bState.safetyBase,
          allow_conflicts: bState.allowConflicts,
          lora_overrides: bState.loraOverrides,
          drop: ctx.drop || '',
          sfw: Boolean(ctx.sfw),
          body: ctx.body || '',
        }),
      });
      bState.lastPreview = res;
      posEl.textContent = res.prompt || '（空）';
      negEl.textContent = res.negative || '（空）';
      renderLoraPreview(res);

      if (outfitBadge) outfitBadge.hidden = !res.outfit_replaced;
      if (rmEl) {
        if (res.removed_neg && res.removed_neg.length) {
          rmEl.hidden = false;
          rmEl.innerHTML = `<span>已按 neg_off 自动从基础负面剔除：</span>` +
            res.removed_neg.map((t) => `<code>${escHtml(t)}</code>`).join(' ');
        } else {
          rmEl.hidden = true;
        }
      }
      if (warnEl) {
        const allWarns = [...(res.lora_errors || []).map((e) => `⛔ ${e}`), ...(res.warnings || [])];
        if (allWarns.length) {
          warnEl.hidden = false;
          warnEl.textContent = allWarns.join(' ｜ ');
        } else {
          warnEl.hidden = true;
        }
      }
    } catch (err) {
      posEl.textContent = `预览计算失败：${err.message}`;
    }
  }

  /* ---------- Pack Manager Modal ---------- */
  function renderPackList() {
    const box = $('packListBox');
    if (!box) return;
    const packs = bState.catalog.packs || [];
    if (!packs.length) {
      box.innerHTML = '<div class="log-empty">未检测到积木包。</div>';
      return;
    }
    box.innerHTML = packs
      .map((p) => {
        const badges = [
          p.builtin ? '<span class="block-badge ok">内置</span>' : '',
          p.is_custom ? '<span class="block-badge warn">个人</span>' : '',
          !p.builtin && !p.is_custom ? '<span class="block-badge">外置包</span>' : '',
        ].join('');
        return `<div class="pack-row ${p.enabled ? '' : 'disabled'}">
          <div class="pack-row-info">
            <div class="pack-row-top">
              <strong>${escHtml(p.name)}</strong>
              <code class="pack-id-code">${escHtml(p.pack_id)}</code>
              ${badges}
              <span class="pack-count">${p.block_count} 块</span>
            </div>
            <div class="pack-row-desc">${escHtml(p.description || p.file)}</div>
          </div>
          <div class="pack-row-actions">
            <button type="button" class="text-btn" data-pack-toggle="${escHtml(p.pack_id)}" data-next-en="${p.enabled ? '0' : '1'}">${p.enabled ? '停用' : '启用'}</button>
            <a class="text-btn" href="/api/blocks/pack/export?pack_id=${encodeURIComponent(p.pack_id)}" download>导出</a>
            ${!p.builtin ? `<button type="button" class="text-btn danger-text" data-pack-del="${escHtml(p.pack_id)}">删除</button>` : ''}
          </div>
        </div>`;
      })
      .join('');
  }

  function showValidateOutput(res) {
    const out = $('packValidateOut');
    if (!out) return;
    out.hidden = false;
    out.className = `pack-validate-out ${res.ok ? 'ok' : 'err'}`;
    const lines = [];
    if (res.ok) {
      const lcnt = res.stats?.lora_block_count ? `（其中 ${res.stats.lora_block_count} 块绑定 LoRA）` : '';
      lines.push(`✓ 校验通过：${res.stats?.name || ''}（${res.stats?.pack_id}），共 ${res.stats?.block_count || 0} 块积木${lcnt}。`);
    } else {
      lines.push(`✕ 发现 ${(res.errors || []).length} 处错误：`);
      for (const e of res.errors || []) lines.push(`  • ${e}`);
    }
    if (res.warnings && res.warnings.length) {
      lines.push(`⚠ 智能提示（${res.warnings.length} 条）：`);
      for (const w of res.warnings) lines.push(`  • ${w}`);
    }
    out.textContent = lines.join('\n');
  }

  function parsePackTextarea() {
    const raw = ($('packJsonInput')?.value || '').trim();
    if (!raw) throw new Error('请先选择 .json 文件或在输入框中粘贴积木包 JSON');
    try {
      return JSON.parse(raw);
    } catch (err) {
      throw new Error(`JSON 语法解析失败：${err.message}`);
    }
  }

  async function validatePackInput() {
    try {
      const obj = parsePackTextarea();
      const res = await reqJson('/api/blocks/validate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pack: obj }),
      });
      showValidateOutput(res);
    } catch (err) {
      showValidateOutput({ ok: false, errors: [err.message], warnings: [] });
    }
  }

  async function importPackInput() {
    const btn = $('btnImportPack');
    if (btn) btn.disabled = true;
    try {
      const obj = parsePackTextarea();
      const res = await reqJson('/api/blocks/pack/import', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pack: obj }),
      });
      applyCatalog(res.catalog);
      showValidateOutput({ ok: true, stats: res.stats, warnings: res.warnings || [], errors: [] });
      notify(`已导入积木包「${res.stats?.name || res.pack_id}」（${res.stats?.block_count || 0} 块）`, 'ok');
    } catch (err) {
      showValidateOutput({ ok: false, errors: [err.message], warnings: [] });
      notify(`导入失败：${err.message}`, 'error');
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  /* ---------- Custom Single Block Modal ---------- */
  function populateCustomBlockForm() {
    const sel = $('cbSlotSelect');
    if (sel) {
      const cur = sel.value;
      sel.innerHTML = (bState.catalog.slots || [])
        .map((s) => `<option value="${escHtml(s.key)}">${escHtml(s.label)} (${escHtml(s.key)})</option>`)
        .join('');
      if (cur) sel.value = cur;
    }
    const grid = $('cbExclTagGrid');
    if (grid && !grid.children.length) {
      const presets = [
        ['env:indoor', '室内'],
        ['env:outdoor', '室外'],
        ['env:studio', '棚拍'],
        ['time:day', '白天'],
        ['time:sunset', '日落'],
        ['time:night', '夜晚'],
        ['weather:clear', '晴朗'],
        ['weather:rain', '雨天'],
        ['light:highkey', '明亮高调'],
        ['light:lowkey', '暗场低调'],
        ['scope:closeup', '特写'],
        ['scope:upper', '半身/牛仔'],
        ['scope:fullbody', '需全身'],
        ['posture:stand', '站姿'],
        ['posture:sit', '坐姿'],
        ['color:monochrome', '黑白单色'],
      ];
      grid.innerHTML = presets
        .map(
          ([tag, cn]) => `<label class="cb-tag-opt">
            <input type="checkbox" value="${escHtml(tag)}" />
            <span>${escHtml(cn)}</span>
          </label>`,
        )
        .join('');
    }
  }

  async function openCustomBlockModal() {
    populateCustomBlockForm();
    $('cbLabelInput').value = '';
    $('cbIdInput').value = '';
    $('cbPosInput').value = '';
    $('cbNegInput').value = '';
    $('cbNegOffInput').value = '';
    $('cbDescInput').value = '';
    if ($('cbLoraSelect')) $('cbLoraSelect').value = '';
    if ($('cbLoraStrInput')) $('cbLoraStrInput').value = '0.6';
    $('cbExclTagGrid')?.querySelectorAll('input[type="checkbox"]').forEach((c) => {
      c.checked = false;
    });
    $('customBlockModal').hidden = false;
    if (!bState.availableLoras.length) {
      await loadAvailableLoras();
    } else {
      populateLoraDropdown();
    }
  }

  async function saveCustomBlock() {
    const btn = $('btnSaveCustomBlock');
    if (btn) btn.disabled = true;
    try {
      const excl = [];
      $('cbExclTagGrid')?.querySelectorAll('input[type="checkbox"]:checked').forEach((c) => excl.push(c.value));
      const loraName = ($('cbLoraSelect')?.value || '').trim();
      const loraStr = parseFloat($('cbLoraStrInput')?.value || '0.6');
      const payload = {
        id: ($('cbIdInput').value || '').trim(),
        slot: $('cbSlotSelect').value,
        label: ($('cbLabelInput').value || '').trim(),
        pos: ($('cbPosInput').value || '').trim(),
        neg: ($('cbNegInput').value || '').trim(),
        neg_off: ($('cbNegOffInput').value || '').trim(),
        desc: ($('cbDescInput').value || '').trim(),
        excl_tags: excl,
        lora: loraName,
        lora_str: loraName ? (Number.isFinite(loraStr) ? loraStr : 0.6) : 0.0,
      };
      const res = await reqJson('/api/blocks/item', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      applyCatalog(res.catalog);
      $('customBlockModal').hidden = true;
      notify(`已添加自定义积木「${res.block.label}」${loraName ? ` (⚡${loraName})` : ''}`, 'ok');
    } catch (err) {
      notify(`保存积木失败：${err.message}`, 'error');
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  /* ---------- Save Block Combo as Custom Theme (public studio) ---------- */
  function openSaveThemeModal() {
    if (!$('saveBlockThemeModal')) return;
    if (!bState.selected.length && !bState.randomSlots.length && !bState.extraPos.trim()) {
      notify('请先至少选 1 块积木、开启 1 个随机槽或填写补充词再保存主题', 'error');
      return;
    }
    const selObjs = bState.selected.map((id) => bState.blockMap.get(id)).filter(Boolean);
    const labels = selObjs.map((b) => b.label || b.id);
    const loraObjs = selObjs.filter((b) => b.lora && Math.abs(getEffectiveLoraStr(b)) > 0);
    const stamp = String(Date.now()).slice(-4);
    $('stKeyInput').value = `custom_blk_${stamp}`;
    $('stCnInput').value = labels.slice(0, 3).join(' · ') || '我的积木主题';
    $('stDescInput').value = `积木组合：${labels.join(' + ') || '自定义拼装'}${bState.randomSlots.length ? `（含随机槽：${bState.randomSlots.join(',')}）` : ''}`;
    const hasOutfit = selObjs.some((b) => b.slot === 'outfit');
    const notes = [];
    if (hasOutfit) notes.push('含服装积木（自动标记 replace_outfit=true 防混穿）');
    if (loraObjs.length) notes.push(`将保留 ${Math.min(2, loraObjs.length)} 个积木 LoRA（${loraObjs.slice(0, 2).map((b) => `${b.lora}@${getEffectiveLoraStr(b)}`).join(' + ')}）`);
    $('stSummaryHint').textContent = notes.length
      ? `提示：${notes.join('；')}。`
      : '提示：保存后将写入 presets.json，立即出现在「自选主题 → 自定义」中。';
    $('saveBlockThemeModal').hidden = false;
  }

  async function confirmSaveTheme() {
    const btn = $('btnConfirmSaveTheme');
    if (btn) btn.disabled = true;
    try {
      const selectedObjs = bState.selected.map((id) => bState.blockMap.get(id)).filter(Boolean);
      const poses = [];
      const faces = [];
      const scenes = [];
      const posExtra = [];
      const negParts = [];
      const negOff = [];
      const blockLoras = [];
      let replaceOutfit = false;

      for (const blk of selectedObjs) {
        if (blk.slot === 'pose') poses.push(blk.pos);
        else if (blk.slot === 'expression') faces.push(blk.pos);
        else if (blk.slot === 'scene') scenes.push(blk.pos);
        else {
          posExtra.push(blk.pos);
          if (blk.slot === 'outfit') replaceOutfit = true;
        }
        if (blk.neg) negParts.push(blk.neg);
        for (const no of blk.neg_off || []) negOff.push(no);
        const effStr = getEffectiveLoraStr(blk);
        if (blk.lora && Math.abs(effStr) > 0) {
          if (!blockLoras.some((x) => normLora(x.name) === normLora(blk.lora))) {
            blockLoras.push({ name: blk.lora, str: effStr });
          }
        }
      }
      if (bState.extraPos.trim()) posExtra.push(bState.extraPos.trim());
      if (bState.extraNeg.trim()) negParts.push(bState.extraNeg.trim());

      for (const rs of bState.randomSlots) {
        const compat = (bState.catalog.blocks || [])
          .filter((b) => b.slot === rs && selectedObjs.every((s) => !checkPairConflict(b, s)))
          .map((b) => b.pos);
        if (rs === 'pose' && compat.length) poses.push(...compat);
        else if (rs === 'expression' && compat.length) faces.push(...compat);
        else if (rs === 'scene' && compat.length) scenes.push(...compat);
      }

      const payload = {
        key: ($('stKeyInput').value || '').trim(),
        cn: ($('stCnInput').value || '').trim(),
        desc: ($('stDescInput').value || '').trim(),
        sfw: true,
        poses,
        faces,
        scenes,
        pos: posExtra.join(', '),
        neg: negParts.join(', '),
        neg_off: Array.from(new Set(negOff)),
        replace_outfit: replaceOutfit,
        action_lora: blockLoras[0]?.name || '',
        action_str: blockLoras[0]?.str || 0,
        extra_lora: blockLoras[1]?.name || '',
        extra_str: blockLoras[1]?.str || 0,
      };
      await reqJson('/api/presets/theme', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      $('saveBlockThemeModal').hidden = true;
      notify(`已保存自定义主题「${payload.cn}」`, 'ok');
      $('btnRefreshMeta')?.click();
    } catch (err) {
      notify(`保存主题失败：${err.message}`, 'error');
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  /* ---------- Event Wiring ---------- */
  function bindEvents() {
    $('blockSlotsContainer')?.addEventListener('click', async (e) => {
      const delCustom = e.target.closest('[data-del-custom]');
      if (delCustom) {
        e.stopPropagation();
        const bid = delCustom.dataset.delCustom;
        if (!confirm(`确定删除自定义积木「${bid}」？`)) return;
        try {
          const res = await reqJson('/api/blocks/item/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id: bid }),
          });
          applyCatalog(res.catalog);
          notify('已删除自定义积木', 'info');
        } catch (err) {
          notify(`删除失败：${err.message}`, 'error');
        }
        return;
      }

      const randBtn = e.target.closest('[data-slot-rand]');
      if (randBtn) {
        toggleRandomSlot(randBtn.dataset.slotRand);
        return;
      }

      const chip = e.target.closest('[data-blk-id]');
      if (chip) toggleBlock(chip.dataset.blkId);
    });

    $('btnBlockBlindbox')?.addEventListener('click', enableBlindboxMode);
    $('btnBlockInspire')?.addEventListener('click', rollInspirationCombo);
    $('btnBlockClear')?.addEventListener('click', clearBlocks);

    $('blockLoraSliders')?.addEventListener('input', (e) => {
      const range = e.target.closest('[data-lora-range]');
      if (!range) return;
      const bid = range.dataset.loraRange;
      const blk = bState.blockMap.get(bid);
      if (!blk) return;
      const val = Number(range.value);
      if (!Number.isFinite(val)) return;
      bState.loraOverrides[bid] = Number(val.toFixed(2));
      const isSlider = /slider/i.test(String(blk.lora || ''));
      const valEl = $('blockLoraSliders')?.querySelector(`[data-lora-val="${CSS.escape(bid)}"]`);
      if (valEl) valEl.textContent = (val > 0 && isSlider ? '+' : '') + val.toFixed(2);
      schedulePreview();
      window.StudioAppBridge?.onBlocksChanged?.();
    });

    $('blockLoraSliders')?.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-lora-reset]');
      if (!btn) return;
      const bid = btn.dataset.loraReset;
      delete bState.loraOverrides[bid];
      renderLoraSliders();
      schedulePreview();
      window.StudioAppBridge?.onBlocksChanged?.();
    });

    $('chkBlockSafety')?.addEventListener('change', (e) => {
      bState.safetyBase = e.target.checked;
      schedulePreview();
      window.StudioAppBridge?.onBlocksChanged?.();
    });

    $('chkBlockAllowConflict')?.addEventListener('change', (e) => {
      bState.allowConflicts = e.target.checked;
      renderSlots();
      schedulePreview();
      window.StudioAppBridge?.onBlocksChanged?.();
    });

    $('inputBlockExtraPos')?.addEventListener('input', (e) => {
      bState.extraPos = e.target.value;
      schedulePreview();
      window.StudioAppBridge?.onBlocksChanged?.();
    });

    $('inputBlockExtraNeg')?.addEventListener('input', (e) => {
      bState.extraNeg = e.target.value;
      schedulePreview();
      window.StudioAppBridge?.onBlocksChanged?.();
    });

    $('btnCopyBlockPrompt')?.addEventListener('click', () => {
      const txt = bState.lastPreview?.prompt || '';
      if (!txt) {
        notify('当前暂无可复制的提示词', 'info');
        return;
      }
      navigator.clipboard?.writeText(txt);
      notify('已复制最终正向提示词', 'ok');
    });

    const closePackMgr = () => { $('packManagerModal').hidden = true; };
    $('btnOpenPackMgr')?.addEventListener('click', () => {
      loadBlocks(true);
      if ($('packValidateOut')) $('packValidateOut').hidden = true;
      $('packManagerModal').hidden = false;
    });
    $('btnClosePackMgr')?.addEventListener('click', closePackMgr);
    $('btnDonePackMgr')?.addEventListener('click', closePackMgr);
    $('packManagerBackdrop')?.addEventListener('click', closePackMgr);
    $('btnChoosePackFile')?.addEventListener('click', () => $('packFileInput')?.click());
    $('packFileInput')?.addEventListener('change', async (e) => {
      const f = e.target.files?.[0];
      if (!f) return;
      try {
        $('packJsonInput').value = await f.text();
        validatePackInput();
      } catch (err) {
        notify(`读取文件失败：${err.message}`, 'error');
      } finally {
        e.target.value = '';
      }
    });
    $('btnValidatePack')?.addEventListener('click', validatePackInput);
    $('btnImportPack')?.addEventListener('click', importPackInput);
    $('btnOpenBlockPacksDir')?.addEventListener('click', async () => {
      try {
        await reqJson('/api/system/open_dir', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ which: 'block_packs' }),
        });
      } catch (err) {
        notify(`打开目录失败：${err.message}`, 'error');
      }
    });
    $('packListBox')?.addEventListener('click', async (e) => {
      const tog = e.target.closest('[data-pack-toggle]');
      if (tog) {
        try {
          const pid = tog.dataset.packToggle;
          const en = tog.dataset.nextEn === '1';
          const res = await reqJson('/api/blocks/pack/toggle', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pack_id: pid, enabled: en }),
          });
          applyCatalog(res.catalog);
          notify(en ? `已启用积木包 ${pid}` : `已停用积木包 ${pid}`, 'ok');
        } catch (err) {
          notify(`切换失败：${err.message}`, 'error');
        }
        return;
      }
      const del = e.target.closest('[data-pack-del]');
      if (del) {
        const pid = del.dataset.packDel;
        if (!confirm(`确定删除积木包「${pid}」及其 JSON 文件？`)) return;
        try {
          const res = await reqJson('/api/blocks/pack/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pack_id: pid }),
          });
          applyCatalog(res.catalog);
          notify(`已删除积木包 ${pid}`, 'info');
        } catch (err) {
          notify(`删除失败：${err.message}`, 'error');
        }
      }
    });

    const closeCb = () => { $('customBlockModal').hidden = true; };
    $('btnOpenAddBlock')?.addEventListener('click', openCustomBlockModal);
    $('btnCloseCustomBlock')?.addEventListener('click', closeCb);
    $('btnCancelCustomBlock')?.addEventListener('click', closeCb);
    $('customBlockBackdrop')?.addEventListener('click', closeCb);
    $('btnSaveCustomBlock')?.addEventListener('click', saveCustomBlock);

    const closeSt = () => { if ($('saveBlockThemeModal')) $('saveBlockThemeModal').hidden = true; };
    $('btnSaveBlockTheme')?.addEventListener('click', openSaveThemeModal);
    $('btnCloseSaveTheme')?.addEventListener('click', closeSt);
    $('btnCancelSaveTheme')?.addEventListener('click', closeSt);
    $('saveBlockThemeBackdrop')?.addEventListener('click', closeSt);
    $('btnConfirmSaveTheme')?.addEventListener('click', confirmSaveTheme);

    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      if ($('packManagerModal') && !$('packManagerModal').hidden) closePackMgr();
      if ($('customBlockModal') && !$('customBlockModal').hidden) closeCb();
      if ($('saveBlockThemeModal') && !$('saveBlockThemeModal').hidden) closeSt();
    });
  }

  /* ---------- Public Bridge for app.js ---------- */
  window.StudioBlocks = {
    refresh: () => {
      loadBlocks(true);
      loadAvailableLoras();
    },
    refreshPreview: () => {
      renderSlots();
      schedulePreview();
    },
    getRunPayload: () => ({
      selected: [...bState.selected],
      random_slots: [...bState.randomSlots],
      lora_overrides: { ...bState.loraOverrides },
      extra_pos: bState.extraPos.trim(),
      extra_neg: bState.extraNeg.trim(),
      safety_base: Boolean(bState.safetyBase),
      allow_conflicts: Boolean(bState.allowConflicts),
    }),
    getSummaryText: () => {
      const parts = [];
      if (bState.selected.length) parts.push(`已选 ${bState.selected.length} 块`);
      if (bState.randomSlots.length) parts.push(`${bState.randomSlots.length} 槽随机`);
      const loraCnt = bState.selected.filter((id) => {
        const b = bState.blockMap.get(id);
        return b && b.lora && Number(b.lora_str || 0) > 0;
      }).length;
      if (loraCnt) parts.push(`⚡${loraCnt} LoRA`);
      if (bState.extraPos.trim()) parts.push('含补充词');
      return parts.length ? `积木模式 · ${parts.join(' · ')}` : '积木模式 · 请点选积木';
    },
    validateBeforeRun: () => {
      if (!bState.selected.length && !bState.randomSlots.length && !bState.extraPos.trim()) {
        return '积木模式下请至少点选 1 块积木、开启 1 个「每张随机」槽位或填写补充正向词';
      }
      const loraErrs = getActiveLoraErrors();
      if (loraErrs.length) return loraErrs[0];
      if (!bState.allowConflicts) {
        const confs = getActiveConflicts();
        if (confs.length) {
          return `积木存在冲突：「${confs[0].a.label}」与「${confs[0].b.label}」${confs[0].reason}`;
        }
      }
      return null;
    },
  };

  function init() {
    bindEvents();
    loadBlocks(false);
    loadAvailableLoras();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
