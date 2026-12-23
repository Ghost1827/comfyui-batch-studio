(() => {
  'use strict';

  const PRESET_KEY = 'comfy_studio_presets_v1';
  const BODY_LABELS = {
    standard: '标准',
    petite: '娇小',
    mature: '成年',
    teen: '少女',
    adult: '成年',
    sfw: '中性',
  };
  const SCENE_FEATURED = ['blinds', 'spotlight', 'sunset', 'fogmirror', 'neonwindow'];

  const state = {
    meta: { chars: [], themes: [], bodies: [], scenes: [], defaults: {} },
    selectedChars: [],
    charBodyFilter: 'all',
    showAutoChars: false,
    charSearch: '',

    favChars: [],
    favThemes: [],
    favViewOpen: false,

    themeMode: 'pick', // 'pick' | 'roulette' | 'blocks'
    selectedThemes: ['portrait'],
    themeCatFilter: 'all',
    themeSearch: '',

    sceneMode: 'default', // 'default' | 'pick' | 'roulette'
    selectedScenes: [],

    stopMode: 'count', // 'count' | 'time'
    timeKind: 'duration', // 'duration' | 'clock'
    durationMin: 30,
    stopClock: '23:30',

    count: 6,
    skipHires: true,
    fastDraft: false,
    sfw: false,
    body: '',
    drop: '',

    customCfg: false,
    cfg: 5.0,
    customDenoise: false,
    hiresDenoise: 0.45,
    customLoraStr: false,
    loraStr: 0.6,
    seed: '',

    ref: null, // { src, name, url }
    cnType: 'hed/pidi/scribble/ted',
    cnStrength: 0.7,
    cnEnd: 1.0,
    cnPrep: 'auto',

    comfyStatus: { state: 'down', label: '检测中' },
    running: false,
    runMode: null,
    runStopMode: 'count',
    runStopTime: '',
    runStopAt: null,
    runStartedAt: null,
    runDone: 0,
    runTotal: 0,
    activeBatch: '',
    runImages: [],
    previewItems: [],
    lbIndex: -1,
    dryJobs: [],
    batches: [],
    selectedBatchView: '',
    presets: [],
  };

  let batchFilesReqSeq = 0;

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
    setTimeout(() => el.remove(), 3400);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || data.message || `HTTP ${res.status}`);
    }
    return data;
  }

  /* ---------- Presets ---------- */
  function loadPresets() {
    try {
      const raw = localStorage.getItem(PRESET_KEY);
      if (raw) {
        const arr = JSON.parse(raw);
        if (Array.isArray(arr)) {
          state.presets = arr;
          renderPresets();
          return;
        }
      }
    } catch (_) {}
    state.presets = [
      {
        name: '快速打样 (6张)',
        data: {
          selectedChars: [],
          themeMode: 'pick',
          selectedThemes: ['portrait'],
          sceneMode: 'default',
          selectedScenes: [],
          count: 6,
          skipHires: true,
          sfw: true,
          body: '',
        },
      },
      {
        name: '智能轮盘精修 (10张)',
        data: {
          selectedChars: [],
          themeMode: 'roulette',
          selectedThemes: [],
          sceneMode: 'roulette',
          selectedScenes: [],
          count: 10,
          skipHires: false,
          sfw: true,
          body: '',
        },
      },
      {
        name: '治愈日常 (6张)',
        data: {
          selectedChars: [],
          themeMode: 'pick',
          selectedThemes: ['cozy_cafe', 'rainy_window'],
          sceneMode: 'default',
          selectedScenes: [],
          count: 6,
          skipHires: false,
          sfw: true,
          body: '',
        },
      },
    ];
    savePresets();
    renderPresets();
  }

  function savePresets() {
    try {
      localStorage.setItem(PRESET_KEY, JSON.stringify(state.presets));
    } catch (_) {}
  }

  function renderPresets() {
    const sel = $('selectPreset');
    const prev = sel.value;
    sel.innerHTML = '<option value="">套用快捷配方...</option>';
    state.presets.forEach((p, idx) => {
      const opt = document.createElement('option');
      opt.value = String(idx);
      opt.textContent = p.name;
      sel.appendChild(opt);
    });
    if (prev && Number(prev) < state.presets.length) sel.value = prev;
    $('btnDeletePreset').hidden = !sel.value;
  }

  function applyPreset(idx) {
    const p = state.presets[idx];
    if (!p || !p.data) return;
    const d = p.data;
    state.selectedChars = Array.isArray(d.selectedChars) && d.selectedChars.length ? [...d.selectedChars] : (state.meta.chars[0] ? [state.meta.chars[0].key] : []);
    state.themeMode = d.themeMode || 'pick';
    state.selectedThemes = Array.isArray(d.selectedThemes) ? [...d.selectedThemes] : ['mixed'];
    state.sceneMode = d.sceneMode || 'default';
    state.selectedScenes = Array.isArray(d.selectedScenes) ? [...d.selectedScenes] : [];
    state.count = Number(d.count || 6);
    state.stopMode = d.stopMode === 'time' ? 'time' : 'count';
    state.timeKind = d.timeKind === 'clock' ? 'clock' : 'duration';
    state.durationMin = Number(d.durationMin || 30);
    state.stopClock = d.stopClock || '23:30';
    state.fastDraft = Boolean(d.fastDraft);
    state.skipHires = state.fastDraft ? true : Boolean(d.skipHires);
    state.sfw = Boolean(d.sfw);
    state.body = d.body || '';
    state.drop = d.drop || '';
    syncControlsFromState();
    renderAll();
    toast(`已套用配方：${p.name}`, 'ok');
  }

  /* ---------- Time-Stop Helpers ---------- */
  function pad2(n) {
    return String(n).padStart(2, '0');
  }

  function formatDurationZh(totalMin) {
    const m = Math.max(1, Math.round(totalMin));
    const h = Math.floor(m / 60);
    const rem = m % 60;
    if (h > 0 && rem > 0) return `${h} 小时 ${rem} 分钟`;
    if (h > 0) return `${h} 小时`;
    return `${rem} 分钟`;
  }

  function formatCountdownZh(totalSec) {
    const s = Math.max(0, Math.floor(totalSec));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const sec = s % 60;
    if (h > 0) return `${h} 小时 ${pad2(m)} 分 ${pad2(sec)} 秒`;
    return `${m} 分 ${pad2(sec)} 秒`;
  }

  function computeTimePlan() {
    const now = new Date();
    const nowMs = now.getTime();
    let targetMs;
    if (state.timeKind === 'clock') {
      const m = /^(\d{2}):(\d{2})$/.exec((state.stopClock || '').trim());
      const hh = m ? Number(m[1]) : 23;
      const mm = m ? Number(m[2]) : 30;
      const cand = new Date(now.getFullYear(), now.getMonth(), now.getDate(), hh, mm, 0, 0);
      if (cand.getTime() <= nowMs + 30000) {
        cand.setDate(cand.getDate() + 1);
      }
      targetMs = cand.getTime();
    } else {
      const mins = Math.max(1, Math.min(1439, Number(state.durationMin) || 30));
      const raw = nowMs + mins * 60000;
      targetMs = Math.ceil(raw / 60000) * 60000;
      if (targetMs - nowMs < 45000) targetMs += 60000;
      if (targetMs - nowMs >= 24 * 3600000 - 60000) {
        targetMs = Math.floor((nowMs + 24 * 3600000 - 120000) / 60000) * 60000;
      }
    }
    const targetDate = new Date(targetMs);
    const stopTime = `${pad2(targetDate.getHours())}:${pad2(targetDate.getMinutes())}`;
    const isTomorrow = targetDate.getDate() !== now.getDate() || targetDate.getMonth() !== now.getMonth();
    const dayPrefix = isTomorrow ? '明天 ' : '';
    const remMin = Math.max(1, (targetMs - nowMs) / 60000);
    const secPerImg = state.fastDraft ? 6 : (state.skipHires ? 22 : 55);
    const estImgs = Math.max(1, Math.floor((remMin * 60) / secPerImg));
    const rate = state.fastDraft ? 10.0 : (state.skipHires ? 5.0 : 2.5);
    const autoCount = Math.max(20, Math.min(2000, Math.ceil(remMin * rate)));
    return { stopTime, targetMs, isTomorrow, dayPrefix, remMin, estImgs, autoCount };
  }

  /* ---------- Command Preview & Payload ---------- */
  function buildPayload(dryRun = false) {
    const isTime = state.stopMode === 'time';
    const isBlocks = state.themeMode === 'blocks';
    return {
      chars: [...state.selectedChars],
      theme_mode: state.themeMode,
      themes: isBlocks ? ['blocks'] : (state.themeMode === 'roulette' ? ['roulette'] : [...state.selectedThemes]),
      blocks_config: isBlocks ? (window.StudioBlocks?.getRunPayload?.() || null) : null,
      scene_mode: isBlocks ? 'default' : state.sceneMode,
      scenes: isBlocks ? [] : (state.sceneMode === 'roulette' ? ['roulette'] : (state.sceneMode === 'pick' ? [...state.selectedScenes] : [])),
      stop_mode: state.stopMode,
      stop_kind: state.timeKind,
      duration_min: Math.max(1, Math.min(1439, Number(state.durationMin) || 30)),
      count: Number(state.count) || 1,
      skip_hires: Boolean(state.skipHires || state.fastDraft),
      fast_draft: Boolean(state.fastDraft),
      dry_run: Boolean(dryRun),
      sfw: Boolean(state.sfw),
      body: state.sfw ? '' : state.body,
      drop: state.drop.trim(),
      cfg: state.customCfg ? Number(state.cfg) : 0,
      hires_denoise: state.customDenoise ? Number(state.hiresDenoise) : 0,
      lora_str: state.customLoraStr ? Number(state.loraStr) : -1,
      seed: state.seed === '' ? -1 : Number(state.seed),
      stop_time: isTime && state.timeKind === 'clock' ? state.stopClock.trim() : '',
      ref: state.ref ? { src: state.ref.src, name: state.ref.name } : null,
      cn_type: state.cnType,
      cn_strength: Number(state.cnStrength),
      cn_end: Number(state.cnEnd),
      cn_prep: state.cnPrep || 'auto',
    };
  }

  function buildCommandPreview() {
    const p = buildPayload(false);
    const parts = ['studio-engine'];
    parts.push('--chars', p.chars.length ? p.chars.join(',') : '<请选择角色>');
    if (p.theme_mode === 'blocks') {
      const bc = p.blocks_config || { selected: [], random_slots: [] };
      parts.push('--mode', 'blocks', '--blocks', `${(bc.selected || []).length}sel/${(bc.random_slots || []).length}rand`);
    } else {
      const themes = p.theme_mode === 'roulette' ? ['roulette'] : (p.themes.length ? p.themes : ['portrait']);
      parts.push('--themes', themes.join(','));
      if (p.scenes.length) parts.push('--scenes', p.scenes.join(','));
    }
    if (p.stop_mode === 'time') {
      const plan = computeTimePlan();
      parts.push('--count', String(plan.autoCount), '--stop-time', plan.stopTime);
    } else {
      parts.push('--count', String(p.count));
    }
    if (p.skip_hires) parts.push('--skip-hires');
    if (p.sfw) parts.push('--sfw');
    if (p.body) parts.push('--body', p.body);
    if (p.drop) parts.push('--drop', `"${p.drop}"`);
    if (p.seed >= 0) parts.push('--seed', String(p.seed));
    if (p.cfg > 0) parts.push('--cfg', String(p.cfg));
    if (p.hires_denoise > 0) parts.push('--hires-denoise', String(p.hires_denoise));
    if (p.lora_str >= 0) parts.push('--lora-str', String(p.lora_str));
    if (p.ref) {
      parts.push('--ref', `"${p.ref.name}"`, '--cn-type', `"${p.cn_type}"`, '--cn-str', String(p.cn_strength), '--cn-end', String(p.cn_end));
      if (p.cn_prep && p.cn_prep !== 'auto') parts.push('--cn-prep', p.cn_prep);
    }
    return parts.join(' ');
  }

  function updateCommandAndEta() {
    $('cmdPreview').textContent = buildCommandPreview();
    const qualityLabel = state.fastDraft ? '⚡极速抽卡' : (state.skipHires ? '打样快速' : '精修定稿');
    const cCount = state.selectedChars.length;
    const tLabel = state.themeMode === 'blocks'
      ? '积木拼装'
      : (state.themeMode === 'roulette' ? '轮盘' : (state.selectedThemes.join(',') || 'portrait'));

    if (state.stopMode === 'time') {
      const plan = computeTimePlan();
      $('etaSummary').textContent = `${qualityLabel} · 至 ${plan.dayPrefix}${plan.stopTime}（约 ${plan.estImgs} 张）`;
      $('stopTimeHint').textContent = `画完当前这张后于 ${plan.dayPrefix}${plan.stopTime} 自动停机（约 ${formatDurationZh(plan.remMin)}，预计可出 ~${plan.estImgs} 张；自动预留上限 ${plan.autoCount} 张）`;
      $('mobileDockInfo').textContent = cCount
        ? `${cCount} 角色 · ${tLabel} · 至 ${plan.stopTime}`
        : '请先选择至少 1 个角色';
    } else {
      const secPerImg = state.skipHires ? 22 : 55;
      const totalSec = (Number(state.count) || 0) * secPerImg;
      const mins = Math.floor(totalSec / 60);
      const secs = totalSec % 60;
      const eta = mins > 0 ? `约 ${mins} 分 ${secs ? secs + ' 秒' : ''}` : `约 ${secs} 秒`;
      $('etaSummary').textContent = `${qualityLabel} · ${eta}`;
      $('mobileDockInfo').textContent = cCount
        ? `${cCount} 角色 · ${tLabel} · ${state.count} 张`
        : '请先选择至少 1 个角色';
    }

    // Advanced summary
    const advBits = [];
    advBits.push(`CFG ${state.customCfg ? state.cfg.toFixed(1) : '5.0'}`);
    advBits.push(`Denoise ${state.customDenoise ? state.hiresDenoise.toFixed(2) : '0.45'}`);
    if (state.customLoraStr) advBits.push(`动作LoRA ${state.loraStr.toFixed(2)}`);
    if (state.ref) advBits.push(`CN ${state.ref.name}`);
    $('advSummary').textContent = advBits.join(' / ');
  }

  /* ---------- Cross-Device Favorites (Chars & Themes) ---------- */
  async function loadPrefs() {
    try {
      const data = await api('/api/prefs');
      state.favChars = Array.isArray(data.fav_chars) ? data.fav_chars : [];
      state.favThemes = Array.isArray(data.fav_themes) ? data.fav_themes : [];
    } catch (_) {}
    updateFavBadges();
  }

  function updateFavBadges() {
    const total = state.favChars.length + state.favThemes.length;
    const navBadge = $('favNavCount');
    navBadge.textContent = String(total);
    navBadge.hidden = total === 0;
    const charFavBtn = $('charBodyFilter')?.querySelector('[data-body="fav"]');
    if (charFavBtn) charFavBtn.textContent = state.favChars.length ? `★ 收藏 ${state.favChars.length}` : '★ 收藏';
    const themeFavBtn = $('themeCatFilter')?.querySelector('[data-cat="fav"]');
    if (themeFavBtn) themeFavBtn.textContent = state.favThemes.length ? `★ 收藏 ${state.favThemes.length}` : '★ 收藏';
  }

  async function toggleFav(kind, key) {
    const listField = kind === 'char' ? 'favChars' : 'favThemes';
    const curFav = state[listField].includes(key);
    const next = !curFav;
    // Optimistic update
    state[listField] = state[listField].filter((x) => x !== key);
    if (next) state[listField].unshift(key);
    updateFavBadges();
    renderChars();
    renderThemes();
    renderFavView();
    try {
      const res = await api('/api/prefs/fav', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind, key, fav: next }),
      });
      if (Array.isArray(res.fav_chars)) state.favChars = res.fav_chars;
      if (Array.isArray(res.fav_themes)) state.favThemes = res.fav_themes;
      updateFavBadges();
      renderChars();
      renderThemes();
      renderFavView();
      toast(next ? `已收藏并置顶（电脑/手机同步）` : '已取消收藏', 'ok');
    } catch (err) {
      // Revert on failure
      await loadPrefs();
      renderChars();
      renderThemes();
      renderFavView();
      toast(`保存收藏失败：${err.message}`, 'error');
    }
  }

  function setFavView(open, syncHash = true) {
    state.favViewOpen = Boolean(open);
    $('favViewSection').hidden = !state.favViewOpen;
    $('secChars').hidden = state.favViewOpen;
    $('secThemes').hidden = state.favViewOpen;
    if ($('secScenes')) $('secScenes').hidden = state.favViewOpen || state.themeMode === 'blocks';
    const btn = $('btnToggleFavView');
    btn.classList.toggle('active', state.favViewOpen);
    btn.setAttribute('aria-pressed', String(state.favViewOpen));
    if (state.favViewOpen) {
      renderFavView();
      window.scrollTo({ top: 0, behavior: 'smooth' });
      if (syncHash && location.hash !== '#favorites') {
        history.pushState({ favView: true }, '', '#favorites');
      }
    } else if (syncHash && location.hash === '#favorites') {
      history.replaceState(null, '', location.pathname + location.search);
    }
  }

  function renderCharCardHtml(c) {
    const sel = state.selectedChars.includes(c.key);
    const isFav = state.favChars.includes(c.key);
    const banTxt = c.ban_action && c.ban_action.length ? ` · 禁${c.ban_action.join('/')}` : '';
    const metaCls = c.ban_action && c.ban_action.length ? 'pick-meta meta-warn' : 'pick-meta';
    const tip = [
      c.trig ? `触发词: ${c.trig}` : '无触发词',
      c.look ? `外貌: ${c.look}` : '',
      c.outfit ? `默认服装: ${c.outfit}` : '',
    ].filter(Boolean).join('\n');
    return `<div role="option" tabindex="0" aria-selected="${sel}" class="pick-item ${sel ? 'selected' : ''} ${isFav ? 'is-fav' : ''}" data-char="${escHtml(c.key)}" title="${escHtml(tip)}">
      <div class="pick-top">
        <span class="pick-name">${escHtml(c.cn || c.key)}</span>
        <button type="button" class="fav-star-btn ${isFav ? 'is-fav' : ''}" data-fav-kind="char" data-fav-key="${escHtml(c.key)}" aria-label="${isFav ? '取消收藏' : '收藏并置顶'} ${escHtml(c.cn || c.key)}" title="${isFav ? '取消收藏' : '收藏并置顶'}">${isFav ? '★' : '☆'}</button>
      </div>
      <div class="pick-bottom">
        <span class="pick-key">${escHtml(c.key)}</span>
        <span class="${metaCls}">${escHtml(BODY_LABELS[c.body] || c.body)} · ${c.str}${escHtml(banTxt)}</span>
      </div>
    </div>`;
  }

  function renderThemeCardHtml(t) {
    const sel = state.selectedThemes.includes(t.key);
    const isFav = state.favThemes.includes(t.key);
    let hint = '';
    let hintCls = 'pick-meta';
    if (t.custom) {
      hint = '自定义';
      hintCls = 'pick-meta meta-warn';
    } else if (t.sfw) {
      hint = 'SFW';
      hintCls = 'pick-meta meta-sfw';
    } else if (t.force_body) {
      hint = `自动切 ${t.force_body}`;
      hintCls = 'pick-meta meta-warn';
    } else if (t.for_body && t.for_body.length) {
      hint = `限 ${t.for_body.join('/')}`;
    } else if (t.no_roulette) {
      hint = '实验/测试';
    }
    return `<div role="option" tabindex="0" aria-selected="${sel}" class="pick-item ${sel ? 'selected' : ''} ${isFav ? 'is-fav' : ''}" data-theme="${escHtml(t.key)}" title="${escHtml(t.desc || t.key)}">
      <div class="pick-top">
        <span class="pick-name">${escHtml(t.key)}</span>
        <span class="pick-top-right">
          ${hint ? `<span class="${hintCls}">${escHtml(hint)}</span>` : ''}
          <button type="button" class="fav-star-btn ${isFav ? 'is-fav' : ''}" data-fav-kind="theme" data-fav-key="${escHtml(t.key)}" aria-label="${isFav ? '取消收藏' : '收藏并置顶'} ${escHtml(t.key)}" title="${isFav ? '取消收藏' : '收藏并置顶'}">${isFav ? '★' : '☆'}</button>
        </span>
      </div>
      <div class="pick-sub">${escHtml(t.desc || t.cn || '')}</div>
    </div>`;
  }

  function renderFavView() {
    if (!state.favViewOpen) return;
    const charMap = new Map(state.meta.chars.map((c) => [c.key, c]));
    const themeMap = new Map(state.meta.themes.map((t) => [t.key, t]));

    const favCharObjs = state.favChars.map((k) => charMap.get(k)).filter(Boolean);
    const favThemeObjs = state.favThemes
      .map((k) => themeMap.get(k))
      .filter((t) => t && (!state.sfw || t.sfw));

    $('favCharCount').textContent = `${favCharObjs.length} 个`;
    $('favThemeCount').textContent = `${favThemeObjs.length} 个`;
    $('favViewSummary').textContent = `已收藏 ${favCharObjs.length} 角色 · ${favThemeObjs.length} 主题（跨设备同步）`;

    const cTray = $('favSelectedCharTray');
    cTray.innerHTML = '';
    state.selectedChars.forEach((k) => {
      const c = charMap.get(k);
      const chip = document.createElement('span');
      chip.className = 'sel-chip';
      chip.innerHTML = `<span>${escHtml(c?.cn || k)}</span><span class="sel-chip-key">${escHtml(k)}</span><button type="button" class="sel-chip-rm" data-rm-char="${escHtml(k)}" aria-label="移除 ${escHtml(k)}">&times;</button>`;
      cTray.appendChild(chip);
    });

    const tTray = $('favSelectedThemeTray');
    tTray.innerHTML = '';
    if (state.themeMode === 'pick') {
      state.selectedThemes.forEach((k) => {
        const t = themeMap.get(k);
        const chip = document.createElement('span');
        chip.className = 'sel-chip';
        chip.innerHTML = `<span>${escHtml(t?.cn || k)}</span><span class="sel-chip-key">${escHtml(k)}</span><button type="button" class="sel-chip-rm" data-rm-theme="${escHtml(k)}" aria-label="移除 ${escHtml(k)}">&times;</button>`;
        tTray.appendChild(chip);
      });
    }

    const cGrid = $('favCharGrid');
    cGrid.innerHTML = favCharObjs.length
      ? favCharObjs.map(renderCharCardHtml).join('')
      : '<div class="log-empty">还没有收藏角色。点「← 返回全部列表」，在任意角色卡右上角点 ☆ 即可收藏置顶。</div>';

    const tGrid = $('favThemeGrid');
    tGrid.innerHTML = favThemeObjs.length
      ? favThemeObjs.map(renderThemeCardHtml).join('')
      : '<div class="log-empty">还没有收藏主题。点「← 返回全部列表」，在任意主题卡右上角点 ☆ 即可收藏置顶。</div>';
  }

  /* ---------- Render Characters ---------- */
  function renderChars() {
    const charMap = new Map(state.meta.chars.map((c) => [c.key, c]));
    const tray = $('selectedCharTray');
    tray.innerHTML = '';
    state.selectedChars.forEach((k) => {
      const c = charMap.get(k);
      const chip = document.createElement('span');
      chip.className = 'sel-chip';
      chip.innerHTML = `<span>${escHtml(c?.cn || k)}</span><span class="sel-chip-key">${escHtml(k)}</span><button type="button" class="sel-chip-rm" data-rm-char="${escHtml(k)}" aria-label="移除 ${escHtml(k)}">&times;</button>`;
      tray.appendChild(chip);
    });

    const n = state.selectedChars.length;
    if (n === 0) {
      $('charSelectedSummary').textContent = '未选角色';
    } else if (n === 1) {
      const c = charMap.get(state.selectedChars[0]);
      $('charSelectedSummary').textContent = `已选 ${c?.cn || state.selectedChars[0]}`;
    } else if (state.stopMode === 'time') {
      $('charSelectedSummary').textContent = `已选 ${n} 角色 · 轮流平均出图`;
    } else {
      const per = Math.floor(state.count / n);
      $('charSelectedSummary').textContent = `已选 ${n} 角色 · 每人约 ${per} 张`;
    }

    const q = state.charSearch.trim().toLowerCase();
    const favOnly = state.charBodyFilter === 'fav';
    const list = state.meta.chars.filter((c) => {
      if (favOnly) {
        if (!state.favChars.includes(c.key)) return false;
      } else {
        if (!state.showAutoChars && c.is_auto) return false;
        if (state.charBodyFilter !== 'all' && c.body !== state.charBodyFilter) return false;
      }
      if (!q) return true;
      return (
        c.key.toLowerCase().includes(q) ||
        (c.cn || '').toLowerCase().includes(q) ||
        (c.trig || '').toLowerCase().includes(q) ||
        (c.lora || '').toLowerCase().includes(q)
      );
    });

    // Sort: selected first, then starred (in starred order), then tier, then alphabetical
    const tierRank = { teen: 0, adult: 1, sfw: 2 };
    list.sort((a, b) => {
      const sa = state.selectedChars.includes(a.key) ? 0 : 1;
      const sb = state.selectedChars.includes(b.key) ? 0 : 1;
      if (sa !== sb) return sa - sb;
      const fa = state.favChars.indexOf(a.key);
      const fb = state.favChars.indexOf(b.key);
      const isFa = fa >= 0 ? 0 : 1;
      const isFb = fb >= 0 ? 0 : 1;
      if (isFa !== isFb) return isFa - isFb;
      if (fa >= 0 && fb >= 0 && fa !== fb) return fa - fb;
      const ra = tierRank[a.body] ?? 9;
      const rb = tierRank[b.body] ?? 9;
      if (ra !== rb) return ra - rb;
      return a.key.localeCompare(b.key);
    });

    const grid = $('charGrid');
    if (!list.length) {
      grid.innerHTML = favOnly
        ? '<div class="log-empty">还没有收藏角色，点任意角色卡右上角的 ☆ 即可收藏置顶。</div>'
        : '<div class="log-empty">没有匹配的角色，试试切换筛选条件或点右上角「+ 添加角色」。</div>';
      return;
    }

    grid.innerHTML = list.map(renderCharCardHtml).join('');
  }

  /* ---------- Render Themes ---------- */
  function renderThemes() {
    const isRoulette = state.themeMode === 'roulette';
    const isBlocks = state.themeMode === 'blocks';
    $('themeRouletteNote').hidden = !isRoulette;
    $('themePickerBody').hidden = isRoulette || isBlocks;
    if ($('blockBuilderBody')) $('blockBuilderBody').hidden = !isBlocks;
    if ($('secScenes')) $('secScenes').hidden = isBlocks || state.favViewOpen;

    if (isBlocks) {
      $('themeSelectedSummary').textContent = window.StudioBlocks?.getSummaryText?.() || '积木拼装模式';
      return;
    }

    if (isRoulette) {
      const poolCount = state.meta.themes.filter((t) => (!state.sfw || t.sfw) && !t.no_roulette).length;
      $('themeSelectedSummary').textContent = `轮盘模式 · 候选 ${poolCount} 个主题`;
      return;
    }

    const themeMap = new Map(state.meta.themes.map((t) => [t.key, t]));
    const tray = $('selectedThemeTray');
    tray.innerHTML = '';
    state.selectedThemes.forEach((k) => {
      const t = themeMap.get(k);
      const chip = document.createElement('span');
      chip.className = 'sel-chip';
      chip.innerHTML = `<span>${escHtml(t?.cn || k)}</span><span class="sel-chip-key">${escHtml(k)}</span><button type="button" class="sel-chip-rm" data-rm-theme="${escHtml(k)}" aria-label="移除 ${escHtml(k)}">&times;</button>`;
      tray.appendChild(chip);
    });

    const n = state.selectedThemes.length;
    $('themeSelectedSummary').textContent = n === 0 ? '默认首项主题' : (n === 1 ? `单主题：${state.selectedThemes[0]}` : `多选轮抽：${n} 个主题`);

    const q = state.themeSearch.trim().toLowerCase();
    const favOnly = state.themeCatFilter === 'fav';
    const list = state.meta.themes.filter((t) => {
      if (state.sfw && !t.sfw) return false;
      if (favOnly) {
        if (!state.favThemes.includes(t.key)) return false;
      } else {
        if (state.themeCatFilter === 'sfw' && !t.sfw) return false;
        if (state.themeCatFilter === 'custom' && !t.custom) return false;
      }
      if (!q) return true;
      return (
        t.key.toLowerCase().includes(q) ||
        (t.cn || '').toLowerCase().includes(q) ||
        (t.desc || '').toLowerCase().includes(q)
      );
    });

    list.sort((a, b) => {
      const sa = state.selectedThemes.includes(a.key) ? 0 : 1;
      const sb = state.selectedThemes.includes(b.key) ? 0 : 1;
      if (sa !== sb) return sa - sb;
      const fa = state.favThemes.indexOf(a.key);
      const fb = state.favThemes.indexOf(b.key);
      const isFa = fa >= 0 ? 0 : 1;
      const isFb = fb >= 0 ? 0 : 1;
      if (isFa !== isFb) return isFa - isFb;
      if (fa >= 0 && fb >= 0 && fa !== fb) return fa - fb;
      return a.key.localeCompare(b.key);
    });

    const grid = $('themeGrid');
    if (!list.length) {
      grid.innerHTML = favOnly
        ? '<div class="log-empty">还没有收藏主题，点任意主题卡右上角的 ☆ 即可收藏置顶。</div>'
        : '<div class="log-empty">没有匹配的主题。</div>';
      return;
    }

    grid.innerHTML = list.map(renderThemeCardHtml).join('');
  }

  /* ---------- Render Scenes ---------- */
  function renderScenes() {
    $('sceneRouletteNote').hidden = state.sceneMode !== 'roulette';
    $('scenePickerBody').hidden = state.sceneMode !== 'pick';

    if (state.sceneMode === 'default') {
      $('sceneSelectedSummary').textContent = '跟随主题自带';
      return;
    }
    if (state.sceneMode === 'roulette') {
      $('sceneSelectedSummary').textContent = '全表随机场景';
      return;
    }
    $('sceneSelectedSummary').textContent = state.selectedScenes.length
      ? `已选 ${state.selectedScenes.length} 个场景`
      : '请点选至少 1 个场景';

    const list = [...state.meta.scenes].sort((a, b) => {
      const ia = SCENE_FEATURED.indexOf(a.key);
      const ib = SCENE_FEATURED.indexOf(b.key);
      if (ia !== -1 || ib !== -1) {
        if (ia === -1) return 1;
        if (ib === -1) return -1;
        return ia - ib;
      }
      return a.key.localeCompare(b.key);
    });

    $('sceneGrid').innerHTML = list
      .map((s) => {
        const sel = state.selectedScenes.includes(s.key);
        const feat = SCENE_FEATURED.includes(s.key) ? '新光影' : '';
        return `<button type="button" class="pick-item ${sel ? 'selected' : ''}" data-scene="${escHtml(s.key)}" title="${escHtml(s.tags)}">
          <div class="pick-top">
            <span class="pick-name">${escHtml(s.key)}</span>
            ${feat ? `<span class="pick-meta meta-warn">${feat}</span>` : ''}
          </div>
          <div class="pick-sub">${escHtml(s.cn)}</div>
        </button>`;
      })
      .join('');
  }

  /* ---------- Render Bodies & Hints ---------- */
  function renderBodyOptions() {
    const sel = $('selectBody');
    const current = state.body;
    sel.innerHTML = '<option value="">跟随角色默认体态</option>';
    state.meta.bodies.forEach((b) => {
      const opt = document.createElement('option');
      opt.value = b.key;
      opt.textContent = `${b.key} (${b.cn || b.desc})`;
      sel.appendChild(opt);
    });
    sel.value = current;
    updateBodyHint();
  }

  function updateBodyHint() {
    const sel = $('selectBody');
    const hint = $('bodyHint');
    sel.disabled = state.sfw;
    hint.className = 'field-hint';
    if (state.sfw) {
      hint.textContent = 'SFW 模式已自动锁定中性体态档 sfw';
    } else if (state.body === 'sfw') {
      hint.textContent = '提示：已指定中性体态档 sfw';
      hint.classList.add('warn');
    } else {
      hint.textContent = '留空时自动沿用角色预设中自带的体态档位';
    }
  }

  function updateAdvancedHints() {
    $('valCfg').textContent = state.customCfg ? state.cfg.toFixed(1) : '默认 (5.0)';
    $('rangeCfg').disabled = !state.customCfg;
    const cfgHint = $('cfgHint');
    cfgHint.className = 'field-hint';
    if (state.customCfg && state.cfg >= 6.5) {
      cfgHint.textContent = '警告：CFG >= 6.5 进入高危过烤区，易出现粗黑边与发色偏绿';
      cfgHint.classList.add('danger');
    } else if (state.customCfg && state.cfg > 6.0) {
      cfgHint.textContent = '提示：CFG > 6.0 略偏高，SDXL / Illustrious 推荐保持在 5.0 到 5.5';
      cfgHint.classList.add('warn');
    } else {
      cfgHint.textContent = 'SDXL / Illustrious 推荐 5.0 到 5.5，上限建议不超过 6.0';
    }

    $('valDenoise').textContent = state.customDenoise ? state.hiresDenoise.toFixed(2) : '默认 (0.45)';
    $('rangeDenoise').disabled = !state.customDenoise;
    const dHint = $('denoiseHint');
    dHint.className = 'field-hint';
    if (state.customDenoise && state.hiresDenoise >= 0.55) {
      dHint.textContent = '警告：Hires Denoise >= 0.55 极易引发二阶段过烤变形';
      dHint.classList.add('danger');
    } else {
      dHint.textContent = '仅精修档生效，推荐 0.40 到 0.45';
    }

    $('valLoraStr').textContent = state.customLoraStr ? state.loraStr.toFixed(2) : '主题默认';
    $('rangeLoraStr').disabled = !state.customLoraStr;
    $('valCnStr').textContent = Number(state.cnStrength).toFixed(2);
    $('valCnEnd').textContent = Number(state.cnEnd).toFixed(2);
  }

  function syncControlsFromState() {
    const isTime = state.stopMode === 'time';
    $('stopModeSeg').querySelectorAll('.seg-item').forEach((b) => {
      b.classList.toggle('active', b.dataset.stopMode === state.stopMode);
    });
    $('stopByCountBox').hidden = isTime;
    $('stopByTimeBox').hidden = !isTime;
    $('timeKindSeg').querySelectorAll('.seg-item').forEach((b) => {
      b.classList.toggle('active', b.dataset.timeKind === state.timeKind);
    });
    $('timeDurationRow').hidden = state.timeKind !== 'duration';
    $('timeClockRow').hidden = state.timeKind !== 'clock';

    $('inputCount').value = String(state.count);
    $('countQuickSeg').querySelectorAll('.seg-item').forEach((b) => {
      b.classList.toggle('active', Number(b.dataset.count) === Number(state.count));
    });
    $('inputDurationMin').value = String(state.durationMin);
    $('durationQuickSeg').querySelectorAll('.seg-item').forEach((b) => {
      b.classList.toggle('active', Number(b.dataset.min) === Number(state.durationMin));
    });
    $('inputStopClock').value = state.stopClock;
    $('clockQuickSeg').querySelectorAll('.seg-item').forEach((b) => {
      b.classList.toggle('active', b.dataset.clock === state.stopClock);
    });
    const qMode = state.fastDraft ? 'fast_draft' : (state.skipHires ? 'fast' : 'hires');
    $('qualitySeg').querySelectorAll('.seg-item').forEach((b) => {
      b.classList.toggle('active', b.dataset.quality === qMode);
    });
    $('themeModeSeg').querySelectorAll('.seg-item').forEach((b) => {
      b.classList.toggle('active', b.dataset.mode === state.themeMode);
    });
    $('sceneModeSeg').querySelectorAll('.seg-item').forEach((b) => {
      b.classList.toggle('active', b.dataset.mode === state.sceneMode);
    });
    $('chkSfw').checked = state.sfw;
    $('selectBody').value = state.body;
    $('inputDrop').value = state.drop;
    updateBodyHint();
    updateAdvancedHints();
  }

  function renderAll() {
    renderChars();
    renderThemes();
    renderScenes();
    renderFavView();
    updateCommandAndEta();
  }

  /* ---------- ComfyUI Status ---------- */
  async function pollComfyStatus() {
    try {
      const st = await api('/api/comfy/status');
      state.comfyStatus = st;
      const dot = $('comfyDot');
      dot.className = `status-dot ${st.state}`;
      $('comfyLabel').textContent = `ComfyUI ${st.label || st.state}`;
      if (st.state === 'ok') {
        const vram = st.vram_used_gb != null ? `${st.vram_used_gb}/${st.vram_total_gb} GB` : '';
        $('comfyMeta').textContent = [st.version ? `v${st.version}` : '', vram].filter(Boolean).join(' · ');
        $('btnComfyAction').hidden = true;
        $('btnComfyStop').hidden = false;
      } else if (st.state === 'down') {
        $('comfyMeta').textContent = '';
        $('btnComfyAction').hidden = false;
        $('btnComfyAction').disabled = false;
        $('btnComfyAction').textContent = '拉起服务';
        $('btnComfyStop').hidden = true;
      } else if (st.state === 'starting') {
        $('comfyMeta').textContent = '加载底模中...';
        $('btnComfyAction').hidden = true;
        $('btnComfyStop').hidden = true;
      } else {
        $('comfyMeta').textContent = st.detail || '';
        $('btnComfyAction').hidden = true;
        $('btnComfyStop').hidden = true;
      }
    } catch (_) {
      $('comfyDot').className = 'status-dot down';
      $('comfyLabel').textContent = '控制台连接中断';
    }
  }

  /* ---------- Network URLs ---------- */
  async function loadNetwork() {
    try {
      const data = await api('/api/network');
      const box = $('remoteUrlList');
      box.innerHTML =
        (data.urls || [])
          .map(
            (u) => `<div class="remote-row ${u.kind === 'lan' ? 'featured' : ''}">
              <div>
                <div class="remote-label">${escHtml(u.label)}</div>
                <div class="remote-url">${escHtml(u.url)}</div>
              </div>
              <button type="button" class="text-btn" data-copy-url="${escHtml(u.url)}">复制</button>
            </div>`
          )
          .join('') +
        '<div class="popover-tip">已开启 IP 白名单保护：仅放行本机与配置的局域网/私网隧道网段（默认 192.168.* / 10.* / 172.16.* / 100.*，可用 UI_ALLOW_PREFIXES 收紧）。切勿直接暴露到公网。</div>';
    } catch (_) {}
  }

  /* ---------- ControlNet Refs ---------- */
  async function loadRefs() {
    try {
      const data = await api('/api/refs');
      const box = $('existingRefList');
      if (!data.items || !data.items.length) {
        box.innerHTML = '<span class="field-hint">暂无历史参考图</span>';
        return;
      }
      box.innerHTML = data.items
        .slice(0, 12)
        .map((it) => {
          const active = state.ref && state.ref.name === it.name && state.ref.src === it.src;
          return `<button type="button" class="ref-thumb-btn ${active ? 'active' : ''}" data-ref-src="${escHtml(it.src)}" data-ref-name="${escHtml(it.name)}" data-ref-url="${escHtml(it.url)}">
            <img src="${escHtml(it.url)}" alt="" loading="lazy" />
            <span>${escHtml(it.name)}</span>
          </button>`;
        })
        .join('');
    } catch (_) {}
  }

  function setSelectedRef(refObj) {
    state.ref = refObj;
    if (refObj) {
      $('uploadPlaceholder').hidden = true;
      $('uploadPreview').hidden = false;
      $('refPreviewImg').src = refObj.url;
      $('refPreviewName').textContent = refObj.name;
      $('btnClearRef').hidden = false;
    } else {
      $('uploadPlaceholder').hidden = false;
      $('uploadPreview').hidden = true;
      $('refPreviewImg').removeAttribute('src');
      $('refPreviewName').textContent = '';
      $('btnClearRef').hidden = true;
    }
    loadRefs();
    updateCommandAndEta();
  }

  async function uploadRefFile(file) {
    if (!file) return;
    try {
      const data = await api('/api/refs/upload', {
        method: 'POST',
        headers: { 'X-Filename': encodeURIComponent(file.name) },
        body: file,
      });
      setSelectedRef({ src: data.src, name: data.name, url: data.url });
      toast(`参考图已上传：${data.name}`, 'ok');
    } catch (err) {
      toast(`上传失败：${err.message}`, 'error');
    }
  }

  /* ---------- Live Logs, Progress, Batches, DryRun ---------- */
  function appendLogLine(entry) {
    const term = $('logTerminal');
    const empty = term.querySelector('.log-empty');
    if (empty) empty.remove();
    const div = document.createElement('div');
    div.className = `log-line ${entry.level || 'info'}`;
    div.innerHTML = `<span class="log-ts">${escHtml(entry.t || '')}</span><span class="log-text">${escHtml(entry.text || '')}</span>`;
    term.appendChild(div);
    term.scrollTop = term.scrollHeight;
  }

  function updateProgressBar() {
    if (state.running && state.runMode === 'generate' && state.runStopMode === 'time' && state.runStopAt) {
      const nowSec = Date.now() / 1000;
      const startSec = state.runStartedAt || nowSec;
      const span = Math.max(1, state.runStopAt - startSec);
      const elapsed = Math.max(0, nowSec - startSec);
      const pct = Math.min(100, Math.round((elapsed / span) * 100));
      const remSec = Math.max(0, Math.round(state.runStopAt - nowSec));
      $('progressFill').style.width = `${pct}%`;
      $('progressStat').textContent = `已出 ${state.runDone} 张`;
      $('progressText').textContent = remSec > 0
        ? `定时出图中 · 剩余 ${formatCountdownZh(remSec)}（${state.runStopTime} 自动停）`
        : `已到设定时间 ${state.runStopTime}，画完当前张后自动停机...`;
      return;
    }
    const pct = state.runTotal > 0 ? Math.min(100, Math.round((state.runDone / state.runTotal) * 100)) : 0;
    $('progressFill').style.width = `${pct}%`;
    const qNote = state.queueLen > 0 ? ` · 排队 +${state.queueLen}` : '';
    $('progressStat').textContent = `${state.runDone} / ${state.runTotal} (${pct}%)${qNote}`;
  }

  function renderRunState(snap) {
    state.running = Boolean(snap.running);
    state.runMode = snap.mode;
    state.runStopMode = snap.stop_mode || 'count';
    state.runStopTime = snap.stop_time || '';
    state.runStopAt = snap.stop_at || null;
    state.runStartedAt = snap.started_at || null;
    state.runDone = Number(snap.done || 0);
    state.runTotal = Number(snap.total || 0);
    state.queueLen = Number(snap.queue_len || 0);
    state.activeBatch = snap.batch_name || '';

    $('btnStartGen').hidden = state.running;
    $('btnStopGen').hidden = !state.running;
    $('btnDryRun').disabled = state.running;

    $('btnMobileStart').hidden = state.running;
    $('btnMobileStop').hidden = !state.running;
    $('btnMobileDry').disabled = state.running;

    if (snap.running || snap.total > 0) {
      $('progressWrap').hidden = false;
      updateProgressBar();
      if (snap.running) {
        if (!(snap.mode === 'generate' && state.runStopMode === 'time' && state.runStopAt)) {
          $('progressText').textContent = snap.mode === 'dryrun' ? '正在执行 DryRun 干跑校验...' : '正在出图...';
        }
      } else if (snap.error) {
        $('progressText').textContent = snap.error;
      } else {
        $('progressText').textContent = snap.mode === 'dryrun'
          ? 'DryRun 完成'
          : (state.runStopMode === 'time' ? `定时任务已完成（共出 ${state.runDone} 张）` : '本批出图已完成');
      }
      $('progressSub').textContent = snap.batch_dir || '';
    }

    if (Array.isArray(snap.logs) && snap.logs.length) {
      $('logTerminal').innerHTML = '';
      snap.logs.forEach(appendLogLine);
    }

    if (Array.isArray(snap.images)) {
      state.runImages = snap.images;
      if (!state.selectedBatchView) renderImages(state.runImages);
      $('tabImgCount').textContent = String(state.selectedBatchView ? $('imageGrid').querySelectorAll('.img-card').length : snap.images.length);
    }

    if (Array.isArray(snap.dry_jobs)) {
      state.dryJobs = snap.dry_jobs;
      renderDryJobs(snap.dry_jobs);
    }
  }

  function renderImages(items) {
    state.previewItems = Array.isArray(items) ? items : [];
    const grid = $('imageGrid');
    $('tabImgCount').textContent = String(state.previewItems.length);
    if (!state.previewItems.length) {
      grid.innerHTML = '<div class="log-empty">该批次暂无图片。</div>';
      return;
    }
    grid.innerHTML = state.previewItems
      .map((it, idx) => {
        const rel = `${it.batch}/${it.file}`;
        const thumbUrl = `/api/gallery/thumb?root=out&rel=${encodeURIComponent(rel)}`;
        return `<button type="button" class="img-card" data-img-idx="${idx}">
          <img src="${escHtml(thumbUrl)}" alt="${escHtml(it.file)}" loading="lazy" />
          <div class="img-cap">${escHtml(it.file)}</div>
        </button>`;
      })
      .join('');
  }

  function renderDryJobs(jobs) {
    $('tabDryCount').textContent = String(jobs.length);
    const box = $('dryList');
    if (!jobs.length) {
      box.innerHTML = '<div class="log-empty">暂无干跑配方记录。</div>';
      return;
    }
    box.innerHTML = jobs
      .map((j) => {
        const loras = (j.slots || []).map((s) => `${s.name} (${s.str})`).join(' + ') || '无 LoRA';
        return `<div class="dry-item">
          <div class="dry-item-head">
            <span class="dry-prefix">${escHtml(j.prefix)}</span>
            <span class="dry-meta">theme=${escHtml(j.theme)} · body=${escHtml(j.body)} · scene=${escHtml(j.scene || '-')} · cfg=${escHtml(j.cfg)}</span>
          </div>
          <div class="dry-loras">LoRA: ${escHtml(loras)}</div>
          <div class="dry-prompt">${escHtml(j.prompt || '')}</div>
          <div class="dry-neg">NEG: ${escHtml(j.negative || '')}</div>
        </div>`;
      })
      .join('');
  }

  async function loadBatches() {
    try {
      const data = await api('/api/batches');
      state.batches = data.batches || [];
      const sel = $('selectBatch');
      const cur = state.selectedBatchView;
      sel.innerHTML = '<option value="">当前运行批次</option>';
      state.batches.forEach((b) => {
        const opt = document.createElement('option');
        opt.value = b.name;
        opt.textContent = `${b.name} (${b.count} 张)`;
        sel.appendChild(opt);
      });
      if (cur && state.batches.some((b) => b.name === cur)) sel.value = cur;
    } catch (_) {}
  }

  async function viewBatch(batchName) {
    state.selectedBatchView = batchName;
    if (!batchName) {
      batchFilesReqSeq += 1;
      renderImages(state.runImages);
      return;
    }
    try {
      const reqSeq = ++batchFilesReqSeq;
      const data = await api(`/api/batches/files?batch=${encodeURIComponent(batchName)}`);
      if (reqSeq !== batchFilesReqSeq || state.selectedBatchView !== batchName) return;
      renderImages(data.files || []);
    } catch (err) {
      if (state.selectedBatchView !== batchName) return;
      toast(`加载批次失败：${err.message}`, 'error');
    }
  }

  function switchOutputTab(tab) {
    $('outputTabSeg').querySelectorAll('.seg-item').forEach((b) => {
      b.classList.toggle('active', b.dataset.tab === tab);
    });
    $('paneLogs').hidden = tab !== 'logs';
    $('paneImages').hidden = tab !== 'images';
    $('paneDryrun').hidden = tab !== 'dryrun';
    $('btnClearLogs').hidden = tab !== 'logs';
  }

  /* ---------- Lightbox ---------- */
  function updateConLbFavBtn(isFav) {
    const btn = $('btnConLbFav');
    btn.classList.toggle('is-fav', Boolean(isFav));
    btn.textContent = isFav ? '★ 已收藏' : '☆ 收藏';
  }

  async function syncFavStatusForBatch(batch) {
    try {
      const data = await api(`/api/gallery/items?root=out&folder=${encodeURIComponent(batch)}&page_size=120`);
      const favMap = new Map((data.items || []).map((x) => [x.name, Boolean(x.is_fav)]));
      state.previewItems.forEach((it) => {
        if (it.batch === batch && favMap.has(it.file)) it.is_fav = favMap.get(it.file);
      });
    } catch (_) {}
  }

  async function openLightboxByIndex(idx) {
    if (idx < 0 || idx >= state.previewItems.length) return;
    state.lbIndex = idx;
    const it = state.previewItems[idx];
    const rel = `${it.batch}/${it.file}`;
    const fullUrl = it.url || `/api/gallery/file?root=out&rel=${encodeURIComponent(rel)}`;
    const dlUrl = `/api/gallery/file?root=out&rel=${encodeURIComponent(rel)}&download=1`;

    $('lightbox').hidden = false;
    $('lightboxImg').src = fullUrl;
    $('lightboxFilename').textContent = `${it.batch} / ${it.file}`;
    $('conLbCounter').textContent = `${idx + 1} / ${state.previewItems.length}`;
    $('btnConLbPrev').disabled = idx <= 0;
    $('btnConLbNext').disabled = idx >= state.previewItems.length - 1;
    $('btnConLbDownload').href = dlUrl;
    $('btnConLbDownload').setAttribute('download', it.file);
    updateConLbFavBtn(Boolean(it.is_fav));
    $('lightboxMetaBody').innerHTML = '正在读取 PNG 内嵌配方...';

    if (typeof it.is_fav !== 'boolean') {
      syncFavStatusForBatch(it.batch).then(() => {
        if (state.lbIndex === idx) updateConLbFavBtn(Boolean(state.previewItems[idx]?.is_fav));
      });
    }

    try {
      const data = await api(`/api/batches/meta?batch=${encodeURIComponent(it.batch)}&file=${encodeURIComponent(it.file)}`);
      if (state.lbIndex !== idx) return;
      if (data.abs_path) it.abs_path = data.abs_path;
      const p = data.parsed || {};
      if (!data.has_prompt) {
        if ($('btnConLbRefine')) {
          $('btnConLbRefine').disabled = true;
          $('btnConLbRefine').textContent = '✨ 一键精修';
        }
        if ($('btnConLbRerun')) {
          $('btnConLbRerun').disabled = true;
          $('btnConLbRerun').dataset.mode = 'reroll';
          $('btnConLbRerun').textContent = '🎲 同词换种精修';
        }
        $('lightboxMetaBody').innerHTML = '<div class="field-hint">该图片不含 ComfyUI 内嵌工作流元数据。</div>';
        return;
      }
      if ($('btnConLbRefine')) {
        $('btnConLbRefine').disabled = false;
        $('btnConLbRefine').textContent = p.fast_draft
          ? '✨ 一键精修 (原图1.5x)'
          : (p.hires ? '✨ 重新精修' : '✨ 一键精修');
      }
      if ($('btnConLbRerun')) {
        $('btnConLbRerun').disabled = false;
        $('btnConLbRerun').dataset.mode = p.fast_draft ? 'rerun' : 'reroll';
        $('btnConLbRerun').textContent = p.fast_draft ? '🔁 同参重跑精修' : '🎲 同词换种精修';
      }
      const loras = (p.loras || []).map((l) => `${l.name} (${l.strength})`).join('\n') || '无';
      $('lightboxMetaBody').innerHTML = `
        <div class="meta-kv">
          <div class="meta-cell">
            <div class="slider-label-row">
              <span class="meta-cell-k">Seed</span>
              ${p.seed != null ? '<button type="button" class="text-btn" id="btnCopyLightboxSeed">复制</button>' : ''}
            </div>
            <div class="meta-cell-v">${escHtml(p.seed ?? '-')}</div>
          </div>
          <div class="meta-cell"><div class="meta-cell-k">CFG / Steps</div><div class="meta-cell-v">${escHtml(p.cfg ?? '-')} / ${escHtml(p.steps ?? '-')}</div></div>
          <div class="meta-cell"><div class="meta-cell-k">采样器</div><div class="meta-cell-v">${escHtml(p.sampler ?? '-')} / ${escHtml(p.scheduler ?? '-')}</div></div>
          <div class="meta-cell"><div class="meta-cell-k">Hires Fix</div><div class="meta-cell-v">${p.hires ? `开启 (denoise ${escHtml(String(p.hires_denoise ?? '-'))})` : '关闭'}</div></div>
        </div>
        <div>
          <div class="slider-label-row" style="margin-bottom:4px">
            <span class="meta-cell-k">LoRA 槽位</span>
            <button type="button" class="text-btn" id="btnCopyLightboxLora">复制 LoRA</button>
          </div>
          <div class="dry-prompt">${escHtml(loras)}</div>
        </div>
        <div>
          <div class="slider-label-row" style="margin-bottom:4px">
            <span class="meta-cell-k">正向 Prompt</span>
            <button type="button" class="text-btn" id="btnCopyLightboxPos">复制正向</button>
          </div>
          <div class="dry-prompt">${escHtml(p.positive || '')}</div>
        </div>
        <div>
          <div class="slider-label-row" style="margin-bottom:4px">
            <span class="meta-cell-k">负向 Negative</span>
            <button type="button" class="text-btn" id="btnCopyLightboxNeg">复制负向</button>
          </div>
          <div class="dry-prompt" style="color:var(--text-2)">${escHtml(p.negative || '')}</div>
        </div>
      `;
      const copySeedBtn = $('btnCopyLightboxSeed');
      if (copySeedBtn) {
        copySeedBtn.onclick = async () => {
          const ok = await copyText(p.seed);
          toast(ok ? `已复制 Seed：${p.seed}` : '复制失败', ok ? 'ok' : 'error');
        };
      }
      const copyLoraBtn = $('btnCopyLightboxLora');
      if (copyLoraBtn) {
        copyLoraBtn.onclick = async () => {
          const ok = await copyText(loras);
          toast(ok ? '已复制 LoRA 槽位' : '复制失败', ok ? 'ok' : 'error');
        };
      }
      const copyBtn = $('btnCopyLightboxPos');
      if (copyBtn) {
        copyBtn.onclick = async () => {
          const ok = await copyText(p.positive || '');
          toast(ok ? '已复制正向 Prompt' : '复制失败', ok ? 'ok' : 'error');
        };
      }
      const copyNegBtn = $('btnCopyLightboxNeg');
      if (copyNegBtn) {
        copyNegBtn.onclick = async () => {
          const ok = await copyText(p.negative || '');
          toast(ok ? '已复制负向 Negative' : '复制失败', ok ? 'ok' : 'error');
        };
      }
    } catch (err) {
      $('lightboxMetaBody').innerHTML = `<div class="field-hint danger">读取失败：${escHtml(err.message)}</div>`;
    }
  }

  async function toggleConLbFav() {
    const it = state.previewItems[state.lbIndex];
    if (!it) return;
    const next = !it.is_fav;
    const rel = `${it.batch}/${it.file}`;
    try {
      await api('/api/gallery/fav', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root: 'out', rel, fav: next }),
      });
      it.is_fav = next;
      updateConLbFavBtn(next);
      toast(next ? '已收藏（与电脑图库互通）' : '已取消收藏', 'ok');
    } catch (err) {
      toast(`收藏失败：${err.message}`, 'error');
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

  async function copyConLbPath() {
    const it = state.previewItems[state.lbIndex];
    if (!it) return;
    const fullPath = it.abs_path || `${it.batch}/${it.file}`;
    const ok = await copyText(fullPath);
    toast(ok ? `已复制路径：${fullPath}` : '复制失败，请手动复制', ok ? 'ok' : 'error');
  }

  async function copyConLbImg() {
    const it = state.previewItems[state.lbIndex];
    if (!it) return;
    const rel = `${it.batch}/${it.file}`;
    const fullUrl = it.url || `/api/gallery/file?root=out&rel=${encodeURIComponent(rel)}`;
    const btn = $('btnConLbCopyImg');
    if (btn) btn.disabled = true;
    try {
      await copyImageToClipboard(fullUrl);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function refineConLbCurrent(mode = 'auto') {
    const it = state.previewItems[state.lbIndex];
    if (!it) return;
    const rel = `${it.batch}/${it.file}`;
    const btn = mode === 'auto' ? $('btnConLbRefine') : $('btnConLbRerun');
    if (btn) btn.disabled = true;
    try {
      const res = await api('/api/refine', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root: 'out', rel, hires_denoise: 0.45, mode }),
      });
      if (res.queued) {
        toast(`📥 已加入精修队列（排队第 ${res.queue_pos} 位，可继续切图连点）：${it.file}`, 'ok');
      } else {
        const msg = mode === 'reroll'
          ? `已启动同词换种精修（相同词/LoRA + 新随机Seed + Hires Fix）：${it.file}`
          : (mode === 'rerun'
            ? `已启动同参从零重跑精修（卸DMD2 → 28步 + Hires Fix）：${it.file}`
            : `已启动一键精修（同 Seed + Hires Fix）：${it.file}`);
        toast(msg, 'ok');
      }
    } catch (err) {
      toast(`${mode === 'auto' ? '一键精修' : '重跑精修'}启动失败：${err.message}`, 'error');
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function trashConLbCurrent() {
    const idx = state.lbIndex;
    const it = state.previewItems[idx];
    if (!it) return;
    if (!confirm(`确认将这张图片移入电脑 Windows 回收站吗？\n${it.file}`)) return;
    const rel = `${it.batch}/${it.file}`;
    try {
      await api('/api/gallery/trash', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root: 'out', rel }),
      });
      toast(`已移入回收站：${it.file}`, 'ok');
      const currentIdx = state.previewItems.findIndex((item) => item.batch === it.batch && item.file === it.file);
      if (currentIdx < 0) return;
      state.previewItems.splice(currentIdx, 1);
      state.runImages = state.runImages.filter((x) => !(x.batch === it.batch && x.file === it.file));
      renderImages(state.previewItems);
      if (!state.previewItems.length) {
        $('lightbox').hidden = true;
        state.lbIndex = -1;
      } else {
        openLightboxByIndex(Math.min(currentIdx, state.previewItems.length - 1));
      }
    } catch (err) {
      toast(`删除失败：${err.message}`, 'error');
    }
  }

  /* ---------- Start / Stop ---------- */
  async function triggerRun(dryRun) {
    if (!state.selectedChars.length) {
      toast('请先至少选择 1 个角色', 'error');
      return;
    }
    if (state.themeMode === 'blocks') {
      const errMsg = window.StudioBlocks?.validateBeforeRun?.();
      if (errMsg) {
        toast(errMsg, 'error');
        return;
      }
    } else if (state.sceneMode === 'pick' && !state.selectedScenes.length) {
      toast('你切到了「指定场景」但还没点选场景哦', 'error');
      return;
    }
    try {
      state.selectedBatchView = '';
      $('selectBatch').value = '';
      switchOutputTab('logs');
      const payload = buildPayload(dryRun);
      const res = await api('/api/run/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      renderRunState(res.state);
      toast(dryRun ? '已启动 DryRun 干跑' : '出图任务已启动', 'ok');
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  async function triggerStop() {
    try {
      const res = await api('/api/run/stop', { method: 'POST' });
      toast(res.message || '已发送中断信号', 'info');
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  /* ---------- SSE Live Stream ---------- */
  function connectStream() {
    const es = new EventSource('/api/stream');
    es.addEventListener('state', (ev) => {
      try {
        renderRunState(JSON.parse(ev.data));
      } catch (_) {}
    });
    es.addEventListener('log', (ev) => {
      try {
        appendLogLine(JSON.parse(ev.data));
      } catch (_) {}
    });
    es.addEventListener('progress', (ev) => {
      try {
        const p = JSON.parse(ev.data);
        state.runDone = Number(p.done || 0);
        state.runTotal = Number(p.total || 0);
        if (p.queue_len !== undefined) state.queueLen = Number(p.queue_len || 0);
        if (p.stop_mode) state.runStopMode = p.stop_mode;
        if (p.stop_time !== undefined) state.runStopTime = p.stop_time || '';
        if (p.stop_at !== undefined) state.runStopAt = p.stop_at;
        if (p.started_at !== undefined) state.runStartedAt = p.started_at;
        $('progressWrap').hidden = false;
        updateProgressBar();
        $('progressSub').textContent = p.batch_dir || '';
      } catch (_) {}
    });
    es.addEventListener('image', (ev) => {
      try {
        const item = JSON.parse(ev.data);
        state.runImages.push(item);
        if (!state.selectedBatchView) {
          renderImages(state.runImages);
        }
      } catch (_) {}
    });
    es.addEventListener('done', (ev) => {
      try {
        const snap = JSON.parse(ev.data);
        renderRunState(snap);
        loadBatches();
        if (snap.mode === 'dryrun' && snap.exit_code === 0) {
          switchOutputTab('dryrun');
          toast(`DryRun 完成，共解析 ${snap.dry_jobs.length} 条任务配方`, 'ok');
        } else if (snap.mode === 'generate' && snap.exit_code === 0) {
          if (!isPrivacyMode()) switchOutputTab('images');
          toast(`本批出图完成，共产出 ${snap.images.length} 张`, 'ok');
        } else if (snap.error) {
          toast(snap.error, 'error');
        }
      } catch (_) {}
    });
    es.onerror = () => {
      es.close();
      setTimeout(connectStream, 3000);
    };
  }

  /* ---------- Events Wiring ---------- */
  function handleCharGridClick(e) {
    const favBtn = e.target.closest('[data-fav-kind="char"]');
    if (favBtn) {
      e.stopPropagation();
      toggleFav('char', favBtn.dataset.favKey);
      return;
    }
    const btn = e.target.closest('[data-char]');
    if (!btn) return;
    const k = btn.dataset.char;
    const idx = state.selectedChars.indexOf(k);
    if (idx >= 0) state.selectedChars.splice(idx, 1);
    else state.selectedChars.push(k);
    renderChars();
    renderFavView();
    updateCommandAndEta();
    window.StudioBlocks?.refreshPreview?.();
  }

  function handleThemeGridClick(e) {
    const favBtn = e.target.closest('[data-fav-kind="theme"]');
    if (favBtn) {
      e.stopPropagation();
      toggleFav('theme', favBtn.dataset.favKey);
      return;
    }
    const btn = e.target.closest('[data-theme]');
    if (!btn) return;
    const k = btn.dataset.theme;
    if (state.themeMode === 'roulette') {
      state.themeMode = 'pick';
      $('themeModeSeg').querySelectorAll('.seg-item').forEach((b) => b.classList.toggle('active', b.dataset.mode === 'pick'));
    }
    const idx = state.selectedThemes.indexOf(k);
    if (idx >= 0) state.selectedThemes.splice(idx, 1);
    else state.selectedThemes.push(k);
    renderThemes();
    renderFavView();
    updateCommandAndEta();
  }

  function bindPickerKeyboard(gridEl, clickHandler) {
    gridEl.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      if (e.target.closest('.fav-star-btn')) return;
      const item = e.target.closest('.pick-item');
      if (!item) return;
      e.preventDefault();
      clickHandler({ target: item, stopPropagation: () => {} });
    });
  }

  function bindEvents() {
    // Dedicated Favorites View
    $('btnToggleFavView').onclick = () => setFavView(!state.favViewOpen);
    $('btnBackAllConfig').onclick = () => setFavView(false);
    window.addEventListener('hashchange', () => {
      setFavView(location.hash === '#favorites', false);
    });

    $('favCharGrid').addEventListener('click', handleCharGridClick);
    $('favThemeGrid').addEventListener('click', handleThemeGridClick);
    bindPickerKeyboard($('favCharGrid'), handleCharGridClick);
    bindPickerKeyboard($('favThemeGrid'), handleThemeGridClick);

    $('favSelectedCharTray').addEventListener('click', (e) => {
      const rm = e.target.closest('[data-rm-char]');
      if (!rm) return;
      state.selectedChars = state.selectedChars.filter((x) => x !== rm.dataset.rmChar);
      renderChars();
      renderFavView();
      updateCommandAndEta();
    });
    $('favSelectedThemeTray').addEventListener('click', (e) => {
      const rm = e.target.closest('[data-rm-theme]');
      if (!rm) return;
      state.selectedThemes = state.selectedThemes.filter((x) => x !== rm.dataset.rmTheme);
      renderThemes();
      renderFavView();
      updateCommandAndEta();
    });

    $('btnSelectAllFavChars').onclick = () => {
      const valid = new Set(state.meta.chars.map((c) => c.key));
      const keys = state.favChars.filter((k) => valid.has(k));
      if (!keys.length) {
        toast('还没有收藏任何角色哦', 'info');
        return;
      }
      state.selectedChars = [...keys];
      renderChars();
      renderFavView();
      updateCommandAndEta();
      toast(`已选中全部 ${keys.length} 个收藏角色`, 'ok');
    };
    $('btnClearFavCharsSel').onclick = () => {
      state.selectedChars = [];
      renderChars();
      renderFavView();
      updateCommandAndEta();
    };
    $('btnSelectAllFavThemes').onclick = () => {
      const valid = new Map(state.meta.themes.map((t) => [t.key, t]));
      const keys = state.favThemes.filter((k) => {
        const t = valid.get(k);
        return t && (!state.sfw || t.sfw);
      });
      if (!keys.length) {
        toast('当前条件下没有可全选的收藏主题', 'info');
        return;
      }
      state.themeMode = 'pick';
      state.selectedThemes = [...keys];
      syncControlsFromState();
      renderThemes();
      renderFavView();
      updateCommandAndEta();
      toast(`已选中全部 ${keys.length} 个收藏主题`, 'ok');
    };
    $('btnClearFavThemesSel').onclick = () => {
      state.selectedThemes = [];
      renderThemes();
      renderFavView();
      updateCommandAndEta();
    };

    // Character selection & filters
    $('charGrid').addEventListener('click', handleCharGridClick);
    bindPickerKeyboard($('charGrid'), handleCharGridClick);

    $('selectedCharTray').addEventListener('click', (e) => {
      const rm = e.target.closest('[data-rm-char]');
      if (!rm) return;
      state.selectedChars = state.selectedChars.filter((x) => x !== rm.dataset.rmChar);
      renderChars();
      renderFavView();
      updateCommandAndEta();
    });

    $('btnQuickDefault').onclick = () => {
      state.selectedChars = state.meta.chars.length ? [state.meta.chars[0].key] : [];
      renderChars();
      renderFavView();
      updateCommandAndEta();
    };

    $('btnSelectAllChars').onclick = () => {
      const q = state.charSearch.trim().toLowerCase();
      const favOnly = state.charBodyFilter === 'fav';
      const keys = (state.meta.chars || [])
        .filter((c) => {
          if (favOnly) {
            if (!state.favChars.includes(c.key)) return false;
          } else {
            if (state.charBodyFilter !== 'all' && c.body !== state.charBodyFilter) return false;
          }
          if (!q) return true;
          return (
            c.key.toLowerCase().includes(q) ||
            (c.cn || '').toLowerCase().includes(q) ||
            (c.trig || '').toLowerCase().includes(q) ||
            (c.lora || '').toLowerCase().includes(q)
          );
        })
        .map((c) => c.key);
      if (!keys.length) {
        toast('当前筛选条件下没有可全选的角色', 'info');
        return;
      }
      for (let i = keys.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [keys[i], keys[j]] = [keys[j], keys[i]];
      }
      state.selectedChars = keys;
      renderChars();
      renderFavView();
      updateCommandAndEta();
      window.StudioBlocks?.refreshPreview?.();
      toast(`已随机打乱并全选当前 ${keys.length} 个角色（轮流平均出图）`, 'ok');
    };

    $('btnClearChars').onclick = () => {
      state.selectedChars = [];
      renderChars();
      renderFavView();
      updateCommandAndEta();
    };

    $('charSearch').addEventListener('input', (e) => {
      state.charSearch = e.target.value;
      renderChars();
    });

    $('charBodyFilter').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-body]');
      if (!btn) return;
      state.charBodyFilter = btn.dataset.body;
      $('charBodyFilter').querySelectorAll('.seg-item').forEach((b) => b.classList.toggle('active', b === btn));
      renderChars();
    });

    $('chkShowAutoChars')?.addEventListener('change', (e) => {
      state.showAutoChars = e.target.checked;
      renderChars();
    });

    // Theme mode & selection
    $('themeModeSeg').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-mode]');
      if (!btn) return;
      state.themeMode = btn.dataset.mode;
      $('themeModeSeg').querySelectorAll('.seg-item').forEach((b) => b.classList.toggle('active', b === btn));
      renderThemes();
      renderFavView();
      updateCommandAndEta();
      if (state.themeMode === 'blocks') {
        window.StudioBlocks?.refreshPreview?.();
      }
    });

    $('themeGrid').addEventListener('click', handleThemeGridClick);
    bindPickerKeyboard($('themeGrid'), handleThemeGridClick);

    $('selectedThemeTray').addEventListener('click', (e) => {
      const rm = e.target.closest('[data-rm-theme]');
      if (!rm) return;
      state.selectedThemes = state.selectedThemes.filter((x) => x !== rm.dataset.rmTheme);
      renderThemes();
      renderFavView();
      updateCommandAndEta();
    });

    $('themeSearch').addEventListener('input', (e) => {
      state.themeSearch = e.target.value;
      renderThemes();
    });

    $('themeCatFilter').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-cat]');
      if (!btn) return;
      state.themeCatFilter = btn.dataset.cat;
      $('themeCatFilter').querySelectorAll('.seg-item').forEach((b) => b.classList.toggle('active', b === btn));
      renderThemes();
    });

    // Scene mode & selection
    $('sceneModeSeg').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-mode]');
      if (!btn) return;
      state.sceneMode = btn.dataset.mode;
      $('sceneModeSeg').querySelectorAll('.seg-item').forEach((b) => b.classList.toggle('active', b === btn));
      renderScenes();
      updateCommandAndEta();
    });

    $('sceneGrid').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-scene]');
      if (!btn) return;
      const k = btn.dataset.scene;
      const idx = state.selectedScenes.indexOf(k);
      if (idx >= 0) state.selectedScenes.splice(idx, 1);
      else state.selectedScenes.push(k);
      renderScenes();
      updateCommandAndEta();
    });

    // Basic Run Options: Stop Mode (Count / Time)
    $('stopModeSeg').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-stop-mode]');
      if (!btn) return;
      state.stopMode = btn.dataset.stopMode;
      syncControlsFromState();
      renderChars();
      updateCommandAndEta();
    });

    $('timeKindSeg').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-time-kind]');
      if (!btn) return;
      state.timeKind = btn.dataset.timeKind;
      syncControlsFromState();
      updateCommandAndEta();
    });

    $('durationQuickSeg').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-min]');
      if (!btn) return;
      state.durationMin = Number(btn.dataset.min);
      $('inputDurationMin').value = String(state.durationMin);
      $('durationQuickSeg').querySelectorAll('.seg-item').forEach((b) => b.classList.toggle('active', b === btn));
      updateCommandAndEta();
    });

    $('inputDurationMin').addEventListener('input', (e) => {
      state.durationMin = Math.max(1, Math.min(1439, Number(e.target.value) || 1));
      $('durationQuickSeg').querySelectorAll('.seg-item').forEach((b) => {
        b.classList.toggle('active', Number(b.dataset.min) === state.durationMin);
      });
      updateCommandAndEta();
    });

    $('inputStopClock').addEventListener('input', (e) => {
      state.stopClock = e.target.value || '23:30';
      $('clockQuickSeg').querySelectorAll('.seg-item').forEach((b) => {
        b.classList.toggle('active', b.dataset.clock === state.stopClock);
      });
      updateCommandAndEta();
    });

    $('clockQuickSeg').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-clock]');
      if (!btn) return;
      state.stopClock = btn.dataset.clock;
      $('inputStopClock').value = state.stopClock;
      $('clockQuickSeg').querySelectorAll('.seg-item').forEach((b) => b.classList.toggle('active', b === btn));
      updateCommandAndEta();
    });

    $('countQuickSeg').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-count]');
      if (!btn) return;
      state.count = Number(btn.dataset.count);
      $('inputCount').value = String(state.count);
      $('countQuickSeg').querySelectorAll('.seg-item').forEach((b) => b.classList.toggle('active', b === btn));
      renderChars();
      updateCommandAndEta();
    });

    $('inputCount').addEventListener('input', (e) => {
      state.count = Math.max(1, Number(e.target.value) || 1);
      $('countQuickSeg').querySelectorAll('.seg-item').forEach((b) => {
        b.classList.toggle('active', Number(b.dataset.count) === state.count);
      });
      renderChars();
      updateCommandAndEta();
    });

    $('qualitySeg').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-quality]');
      if (!btn) return;
      const mode = btn.dataset.quality;
      state.fastDraft = mode === 'fast_draft';
      state.skipHires = mode !== 'hires';
      $('qualitySeg').querySelectorAll('.seg-item').forEach((b) => b.classList.toggle('active', b === btn));
      updateCommandAndEta();
    });

    $('chkSfw').addEventListener('change', (e) => {
      state.sfw = e.target.checked;
      if (state.sfw) {
        state.body = '';
        $('selectBody').value = '';
        if (state.themeMode !== 'blocks') {
          const sfwSet = new Set(state.meta.themes.filter((t) => t.sfw).map((t) => t.key));
          state.selectedThemes = state.selectedThemes.filter((k) => sfwSet.has(k));
          if (!state.selectedThemes.length && sfwSet.has('portrait')) {
            state.selectedThemes = ['portrait'];
          }
          state.themeCatFilter = 'sfw';
          $('themeCatFilter').querySelectorAll('.seg-item').forEach((b) => b.classList.toggle('active', b.dataset.cat === 'sfw'));
        }
      }
      updateBodyHint();
      renderThemes();
      renderFavView();
      updateCommandAndEta();
      window.StudioBlocks?.refreshPreview?.();
    });

    $('selectBody').addEventListener('change', (e) => {
      state.body = e.target.value;
      updateBodyHint();
      updateCommandAndEta();
      window.StudioBlocks?.refreshPreview?.();
    });

    $('inputDrop').addEventListener('input', (e) => {
      state.drop = e.target.value;
      updateCommandAndEta();
      window.StudioBlocks?.refreshPreview?.();
    });

    $('dropQuickTokens').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-drop]');
      if (!btn) return;
      const tok = btn.dataset.drop;
      const existing = state.drop.split(',').map((s) => s.trim()).filter(Boolean);
      if (!existing.includes(tok)) existing.push(tok);
      state.drop = existing.join(', ');
      $('inputDrop').value = state.drop;
      updateCommandAndEta();
    });

    // Advanced sliders
    $('chkCustomCfg').addEventListener('change', (e) => {
      state.customCfg = e.target.checked;
      updateAdvancedHints();
      updateCommandAndEta();
    });
    $('rangeCfg').addEventListener('input', (e) => {
      state.cfg = Number(e.target.value);
      updateAdvancedHints();
      updateCommandAndEta();
    });

    $('chkCustomDenoise').addEventListener('change', (e) => {
      state.customDenoise = e.target.checked;
      updateAdvancedHints();
      updateCommandAndEta();
    });
    $('rangeDenoise').addEventListener('input', (e) => {
      state.hiresDenoise = Number(e.target.value);
      updateAdvancedHints();
      updateCommandAndEta();
    });

    $('chkCustomLoraStr').addEventListener('change', (e) => {
      state.customLoraStr = e.target.checked;
      updateAdvancedHints();
      updateCommandAndEta();
    });
    $('rangeLoraStr').addEventListener('input', (e) => {
      state.loraStr = Number(e.target.value);
      updateAdvancedHints();
      updateCommandAndEta();
    });

    $('inputSeed').addEventListener('input', (e) => {
      state.seed = e.target.value;
      updateCommandAndEta();
    });

    // ControlNet
    const uz = $('uploadZone');
    uz.addEventListener('click', () => $('refFileInput').click());
    $('refFileInput').addEventListener('change', (e) => uploadRefFile(e.target.files?.[0]));
    uz.addEventListener('dragover', (e) => {
      e.preventDefault();
      uz.classList.add('dragover');
    });
    uz.addEventListener('dragleave', () => uz.classList.remove('dragover'));
    uz.addEventListener('drop', (e) => {
      e.preventDefault();
      uz.classList.remove('dragover');
      uploadRefFile(e.dataTransfer?.files?.[0]);
    });
    $('btnClearRef').onclick = () => setSelectedRef(null);
    $('selectCnType').addEventListener('change', (e) => {
      state.cnType = e.target.value;
      updateCommandAndEta();
    });
    if ($('selectCnPrep')) {
      $('selectCnPrep').addEventListener('change', (e) => {
        state.cnPrep = e.target.value || 'auto';
        updateCommandAndEta();
      });
    }
    $('rangeCnStr').addEventListener('input', (e) => {
      state.cnStrength = Number(e.target.value);
      updateAdvancedHints();
      updateCommandAndEta();
    });
    $('rangeCnEnd').addEventListener('input', (e) => {
      state.cnEnd = Number(e.target.value);
      updateAdvancedHints();
      updateCommandAndEta();
    });
    $('existingRefList').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-ref-name]');
      if (!btn) return;
      setSelectedRef({ src: btn.dataset.refSrc, name: btn.dataset.refName, url: btn.dataset.refUrl });
    });

    // Presets
    $('selectPreset').addEventListener('change', (e) => {
      $('btnDeletePreset').hidden = !e.target.value;
      if (e.target.value !== '') applyPreset(Number(e.target.value));
    });
    $('btnSavePreset').onclick = () => {
      const name = prompt('给当前参数配方起个名字：', `${state.selectedChars[0] || '批次'}_${state.themeMode === 'roulette' ? '轮盘' : (state.selectedThemes[0] || 'mixed')}`);
      if (!name || !name.trim()) return;
      state.presets.unshift({
        name: name.trim(),
        data: {
          selectedChars: [...state.selectedChars],
          themeMode: state.themeMode,
          selectedThemes: [...state.selectedThemes],
          sceneMode: state.sceneMode,
          selectedScenes: [...state.selectedScenes],
          count: state.count,
          stopMode: state.stopMode,
          timeKind: state.timeKind,
          durationMin: state.durationMin,
          stopClock: state.stopClock,
          skipHires: state.skipHires,
          fastDraft: state.fastDraft,
          sfw: state.sfw,
          body: state.body,
          drop: state.drop,
        },
      });
      savePresets();
      renderPresets();
      $('selectPreset').value = '0';
      $('btnDeletePreset').hidden = false;
      toast(`已保存配方：${name.trim()}`, 'ok');
    };
    $('btnDeletePreset').onclick = () => {
      const idx = Number($('selectPreset').value);
      if (Number.isNaN(idx)) return;
      const removed = state.presets.splice(idx, 1)[0];
      savePresets();
      $('selectPreset').value = '';
      renderPresets();
      toast(`已删除配方：${removed?.name || ''}`, 'info');
    };

    // Actions
    $('btnCopyCmd').onclick = () => {
      navigator.clipboard?.writeText(buildCommandPreview());
      toast('已复制 PowerShell 命令', 'ok');
    };
    $('btnStartGen').onclick = () => triggerRun(false);
    $('btnDryRun').onclick = () => triggerRun(true);
    $('btnStopGen').onclick = triggerStop;
    $('btnMobileStart').onclick = () => triggerRun(false);
    $('btnMobileDry').onclick = () => triggerRun(true);
    $('btnMobileStop').onclick = triggerStop;

    // Output tabs & batches
    $('outputTabSeg').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-tab]');
      if (!btn) return;
      switchOutputTab(btn.dataset.tab);
      if (btn.dataset.tab === 'images' && !state.batches.length) loadBatches();
    });
    $('btnClearLogs').onclick = () => {
      $('logTerminal').innerHTML = '<div class="log-empty">日志已清空。</div>';
    };
    $('selectBatch').addEventListener('change', (e) => viewBatch(e.target.value));
    $('btnRefreshBatches').onclick = () => {
      loadBatches();
      if (state.selectedBatchView) viewBatch(state.selectedBatchView);
    };

    // Image lightbox
    $('imageGrid').addEventListener('click', (e) => {
      const card = e.target.closest('[data-img-idx]');
      if (!card) return;
      openLightboxByIndex(Number(card.dataset.imgIdx));
    });
    $('btnCloseLightbox').onclick = () => { $('lightbox').hidden = true; state.lbIndex = -1; };
    $('lightboxBackdrop').onclick = () => { $('lightbox').hidden = true; state.lbIndex = -1; };
    $('btnConLbPrev').onclick = () => openLightboxByIndex(state.lbIndex - 1);
    $('btnConLbNext').onclick = () => openLightboxByIndex(state.lbIndex + 1);
    if ($('btnConLbRefine')) $('btnConLbRefine').onclick = () => refineConLbCurrent('auto');
    if ($('btnConLbRerun')) $('btnConLbRerun').onclick = () => refineConLbCurrent($('btnConLbRerun').dataset.mode || 'reroll');
    $('btnConLbFav').onclick = toggleConLbFav;
    if ($('btnConLbCopyPath')) $('btnConLbCopyPath').onclick = copyConLbPath;
    if ($('btnConLbCopyImg')) $('btnConLbCopyImg').onclick = copyConLbImg;
    $('btnConLbTrash').onclick = trashConLbCurrent;
    document.addEventListener('keydown', (e) => {
      if ($('lightbox').hidden) return;
      if (e.key === 'Escape') { $('lightbox').hidden = true; state.lbIndex = -1; }
      else if (e.key === 'ArrowLeft') openLightboxByIndex(state.lbIndex - 1);
      else if (e.key === 'ArrowRight') openLightboxByIndex(state.lbIndex + 1);
    });
    let conTouchX = 0;
    $('lightboxStage').addEventListener('touchstart', (e) => {
      conTouchX = e.changedTouches?.[0]?.clientX || 0;
    }, { passive: true });
    $('lightboxStage').addEventListener('touchend', (e) => {
      const dx = (e.changedTouches?.[0]?.clientX || 0) - conTouchX;
      if (Math.abs(dx) > 48) {
        if (dx < 0) openLightboxByIndex(state.lbIndex + 1);
        else openLightboxByIndex(state.lbIndex - 1);
      }
    }, { passive: true });

    // Topbar tools
    $('btnComfyAction').onclick = async () => {
      $('btnComfyAction').disabled = true;
      try {
        const res = await api('/api/comfy/start', { method: 'POST' });
        toast(res.message, res.ok ? 'ok' : 'error');
        pollComfyStatus();
      } catch (err) {
        toast(err.message, 'error');
      } finally {
        $('btnComfyAction').disabled = false;
      }
    };
    $('btnComfyStop').onclick = async () => {
      if (!confirm('确认停止本机 ComfyUI 服务并释放显存吗？')) return;
      try {
        const res = await api('/api/comfy/stop', { method: 'POST' });
        toast(res.message, 'ok');
        setTimeout(pollComfyStatus, 1000);
      } catch (err) {
        toast(err.message, 'error');
      }
    };
    $('btnRefreshMeta').onclick = async () => {
      try {
        state.meta = await api('/api/meta?refresh=1');
        renderBodyOptions();
        renderAll();
        window.StudioBlocks?.refresh?.();
        toast(`词表已刷新：${state.meta.chars.length} 角色 / ${state.meta.themes.length} 主题`, 'ok');
      } catch (err) {
        toast(`刷新失败：${err.message}`, 'error');
      }
    };
    $('btnOpenGallery').onclick = () => {
      window.location.href = '/gallery';
    };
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

    // Remote popover
    $('btnRemote').onclick = () => {
      const pop = $('remotePopover');
      const next = !pop.hidden;
      pop.hidden = next;
      $('btnRemote').setAttribute('aria-expanded', String(!next));
    };
    $('remoteUrlList').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-copy-url]');
      if (!btn) return;
      navigator.clipboard?.writeText(btn.dataset.copyUrl);
      toast(`已复制：${btn.dataset.copyUrl}`, 'ok');
    });
    document.addEventListener('click', (e) => {
      if (!e.target.closest('.popover-wrap')) {
        $('remotePopover').hidden = true;
        $('btnRemote').setAttribute('aria-expanded', 'false');
      }
    });
  }

  /* ---------- Privacy / Boss-Key Mode ---------- */
  const PRIVACY_KEY = 'studio_privacy_mode';
  const ORIGINAL_TITLE = 'ComfyUI Studio 出图控制台';

  function isPrivacyMode() {
    return document.documentElement.classList.contains('privacy-mode');
  }

  function applyPrivacyMode(enabled, silent = false) {
    const on = Boolean(enabled);
    document.documentElement.classList.toggle('privacy-mode', on);
    document.title = on ? '工作台 · 任务监控' : ORIGINAL_TITLE;
    try { localStorage.setItem(PRIVACY_KEY, on ? '1' : '0'); } catch (_) {}
    const btn = $('btnTogglePrivacy');
    if (btn) {
      btn.classList.toggle('is-active', on);
      btn.setAttribute('aria-pressed', String(on));
      btn.textContent = on ? '🕶️ 隐私中' : '🕶️ 隐私';
    }
    if (on) switchOutputTab('logs');
    if (!silent) {
      toast(on ? '🕶️ 已开启隐私模式：所有预览图已遮罩（按 Alt+H 随时切换）' : '已关闭隐私模式，恢复图片预览', 'ok');
    }
  }

  /* ---------- Init ---------- */
  async function init() {
    applyPrivacyMode(isPrivacyMode(), true);
    loadPresets();
    bindEvents();
    try {
      const [metaData] = await Promise.all([api('/api/meta'), loadPrefs()]);
      state.meta = metaData;
      // Default to first available character if none selected
      if (!state.selectedChars.length && state.meta.chars.length) {
        state.selectedChars = [state.meta.chars[0].key];
      }
      renderBodyOptions();
      syncControlsFromState();
      if (location.hash === '#favorites') {
        setFavView(true, false);
      }
      renderAll();
    } catch (err) {
      toast(`初始化词表失败：${err.message}`, 'error');
    }
    loadNetwork();
    loadRefs();
    loadBatches();
    pollComfyStatus();
    setInterval(pollComfyStatus, 5000);
    setInterval(() => {
      if (state.running && state.runMode === 'generate' && state.runStopMode === 'time' && state.runStopAt) {
        updateProgressBar();
      }
    }, 1000);
    setInterval(() => {
      if (!state.running && state.stopMode === 'time') {
        updateCommandAndEta();
      }
    }, 15000);
    connectStream();
  }

  window.StudioAppBridge = {
    getContext: () => {
      const cmap = new Map((state.meta.chars || []).map((c) => [c.key, c]));
      return {
        selectedChars: [...state.selectedChars],
        selectedCharObjs: state.selectedChars.map((k) => cmap.get(k)).filter(Boolean),
        sfw: state.sfw,
        body: state.body,
        drop: state.drop,
      };
    },
    onBlocksChanged: () => {
      if (state.themeMode === 'blocks') {
        $('themeSelectedSummary').textContent = window.StudioBlocks?.getSummaryText?.() || '积木拼装模式';
        updateCommandAndEta();
      }
    },
  };

  init();
})();
