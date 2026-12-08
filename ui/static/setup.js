(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);

  let cachedConfig = null;
  let cachedModels = { checkpoints: [], vaes: [], loras: [] };

  function notify(msg, kind = 'info') {
    const stack = $('toastStack');
    if (!stack) return;
    const el = document.createElement('div');
    el.className = `toast ${kind}`;
    el.textContent = msg;
    stack.appendChild(el);
    setTimeout(() => el.remove(), 3600);
  }

  async function reqJson(url, opts = {}) {
    const res = await fetch(url, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || data.message || `HTTP ${res.status}`);
    return data;
  }

  function populateSelect(selectEl, items, currentVal, firstOpt) {
    if (!selectEl) return;
    selectEl.innerHTML = '';
    if (firstOpt) {
      const opt = document.createElement('option');
      opt.value = firstOpt.value;
      opt.textContent = firstOpt.label;
      selectEl.appendChild(opt);
    }
    const list = Array.isArray(items) ? [...items] : [];
    if (currentVal && currentVal !== (firstOpt ? firstOpt.value : '') && !list.includes(currentVal)) {
      list.unshift(currentVal);
    }
    for (const item of list) {
      const opt = document.createElement('option');
      opt.value = item;
      opt.textContent = item;
      selectEl.appendChild(opt);
    }
    selectEl.value = currentVal || (firstOpt ? firstOpt.value : '');
  }

  async function probeModels(showToast = false) {
    const statusEl = $('cfgProbeStatus');
    const urlInput = $('cfgComfyUrl');
    if (statusEl) {
      statusEl.className = 'setup-hint';
      statusEl.textContent = '正在探测 ComfyUI 状态与模型列表...';
    }
    try {
      // Save comfy_url briefly if user changed it before probing
      const enteredUrl = (urlInput?.value || '').trim();
      if (enteredUrl && cachedConfig && enteredUrl !== cachedConfig.comfy_url) {
        await reqJson('/api/config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ comfy_url: enteredUrl }),
        });
        cachedConfig.comfy_url = enteredUrl;
      }

      const [st, models] = await Promise.all([
        reqJson('/api/comfy/status'),
        reqJson('/api/comfy/models'),
      ]);
      cachedModels = {
        checkpoints: models.checkpoints || [],
        vaes: models.vaes || [],
        loras: models.loras || [],
      };
      populateSelect(
        $('cfgCheckpoint'),
        cachedModels.checkpoints,
        cachedConfig?.default_checkpoint || '',
        { value: '', label: '自动选用 ComfyUI 首个可用底模' },
      );
      populateSelect(
        $('cfgVae'),
        cachedModels.vaes,
        cachedConfig?.default_vae || 'embedded',
        { value: 'embedded', label: '使用底模内置 VAE（推荐）' },
      );
      populateSelect(
        $('charLoraSelect'),
        cachedModels.loras,
        $('charLoraSelect')?.value || '',
        { value: '', label: '不使用 LoRA（纯底模）' },
      );

      if (statusEl) {
        if (st.state === 'ok') {
          statusEl.className = 'setup-hint ok';
          const gpu = st.gpu_name ? ` · ${st.gpu_name}` : '';
          statusEl.textContent = `已连接 ComfyUI${gpu} — 检测到 ${cachedModels.checkpoints.length} 个底模、${cachedModels.vaes.length} 个 VAE、${cachedModels.loras.length} 个 LoRA。`;
        } else {
          statusEl.className = 'setup-hint err';
          statusEl.textContent = '暂未连接到 ComfyUI（不影响先保存配置，启动 ComfyUI 后随时可再次探测）。';
        }
      }
      if (showToast) {
        notify(st.state === 'ok' ? `探测成功：发现 ${cachedModels.checkpoints.length} 个底模` : '未检测到在线 ComfyUI', st.state === 'ok' ? 'ok' : 'warn');
      }
    } catch (err) {
      if (statusEl) {
        statusEl.className = 'setup-hint err';
        statusEl.textContent = `探测失败：${err.message}`;
      }
    }
  }

  async function openSettingsModal(isFirstRun = false) {
    try {
      const res = await reqJson('/api/config');
      cachedConfig = res.config || {};
      const titleEl = $('settingsModalTitle');
      const subEl = $('settingsModalSub');
      if (titleEl) {
        titleEl.textContent = isFirstRun
          ? `欢迎使用 ComfyUI Batch Studio v${res.version || '1.0.0'} · 首次配置`
          : `系统设置 (v${res.version || '1.0.0'})`;
      }
      if (subEl) {
        subEl.textContent = isFirstRun
          ? '30 秒完成初始化：确认 ComfyUI 连接、底模与出图目录，随时可在右上角重新修改。'
          : `数据与预设目录：${res.data_root || ''}`;
      }

      $('cfgComfyUrl').value = cachedConfig.comfy_url || 'http://127.0.0.1:8188';
      $('cfgStartCmd').value = cachedConfig.comfy_start_cmd || '';
      $('cfgOutputDir').value = cachedConfig.output_dir || '';
      $('cfgArchiveDir').value = cachedConfig.archive_dir || '';
      $('cfgAllowPrefixes').value = (cachedConfig.allow_ip_prefixes || []).join(', ');
      $('cfgDefaultCfg').value = cachedConfig.default_cfg ?? 5.0;
      $('cfgDefaultDenoise').value = cachedConfig.default_hires_denoise ?? 0.45;

      populateSelect(
        $('cfgCheckpoint'),
        cachedModels.checkpoints,
        cachedConfig.default_checkpoint || '',
        { value: '', label: '自动选用 ComfyUI 首个可用底模' },
      );
      populateSelect(
        $('cfgVae'),
        cachedModels.vaes,
        cachedConfig.default_vae || 'embedded',
        { value: 'embedded', label: '使用底模内置 VAE（推荐）' },
      );

      $('settingsModal').hidden = false;
      probeModels(false);
    } catch (err) {
      notify(`读取配置失败：${err.message}`, 'error');
    }
  }

  function closeSettingsModal() {
    $('settingsModal').hidden = true;
  }

  async function saveSettings() {
    const btn = $('btnSaveSettings');
    if (btn) btn.disabled = true;
    try {
      const payload = {
        setup_completed: true,
        comfy_url: ($('cfgComfyUrl').value || '').trim(),
        comfy_start_cmd: ($('cfgStartCmd').value || '').trim(),
        default_checkpoint: $('cfgCheckpoint').value || '',
        default_vae: $('cfgVae').value || 'embedded',
        output_dir: ($('cfgOutputDir').value || '').trim(),
        archive_dir: ($('cfgArchiveDir').value || '').trim(),
        allow_ip_prefixes: ($('cfgAllowPrefixes').value || '').trim(),
        default_cfg: parseFloat($('cfgDefaultCfg').value || '5.0'),
        default_hires_denoise: parseFloat($('cfgDefaultDenoise').value || '0.45'),
      };
      const res = await reqJson('/api/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      cachedConfig = res.config;
      closeSettingsModal();
      notify('配置已保存并生效！', 'ok');
      $('btnRefreshMeta')?.click();
    } catch (err) {
      notify(`保存失败：${err.message}`, 'error');
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function openCharModal() {
    $('charKeyInput').value = '';
    $('charCnInput').value = '';
    $('charStrInput').value = '0.85';
    $('charTrigInput').value = '';
    $('charLookInput').value = '';
    if ($('charOutfitInput')) $('charOutfitInput').value = '';
    $('charBodySelect').value = 'standard';
    $('charModal').hidden = false;
    if (!cachedModels.loras.length) {
      try {
        const models = await reqJson('/api/comfy/models');
        cachedModels.loras = models.loras || [];
      } catch (_) {}
    }
    populateSelect(
      $('charLoraSelect'),
      cachedModels.loras,
      '',
      { value: '', label: '不使用 LoRA（纯底模）' },
    );
  }

  function closeCharModal() {
    $('charModal').hidden = true;
  }

  async function saveChar() {
    const btn = $('btnSaveCharModal');
    if (btn) btn.disabled = true;
    try {
      const payload = {
        key: ($('charKeyInput').value || '').trim(),
        cn: ($('charCnInput').value || '').trim(),
        lora: $('charLoraSelect').value || '',
        str: parseFloat($('charStrInput').value || '0.85'),
        trig: ($('charTrigInput').value || '').trim(),
        look: ($('charLookInput').value || '').trim(),
        outfit: ($('charOutfitInput')?.value || '').trim(),
        body: $('charBodySelect').value || 'standard',
      };
      await reqJson('/api/presets/char', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      closeCharModal();
      notify(`已保存角色「${payload.cn || payload.key}」`, 'ok');
      $('btnRefreshMeta')?.click();
    } catch (err) {
      notify(`保存角色失败：${err.message}`, 'error');
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function openDir(which) {
    try {
      await reqJson('/api/system/open_dir', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ which }),
      });
    } catch (err) {
      notify(`打开目录失败：${err.message}`, 'error');
    }
  }

  function bindSetupEvents() {
    $('btnOpenSettings')?.addEventListener('click', () => openSettingsModal(false));
    $('btnCloseSettings')?.addEventListener('click', closeSettingsModal);
    $('btnCancelSettings')?.addEventListener('click', closeSettingsModal);
    $('settingsBackdrop')?.addEventListener('click', closeSettingsModal);
    $('btnProbeComfy')?.addEventListener('click', () => probeModels(true));
    $('btnSaveSettings')?.addEventListener('click', saveSettings);
    $('btnOpenOutDir')?.addEventListener('click', () => openDir('output'));
    $('btnOpenPresetsDir')?.addEventListener('click', () => openDir('presets'));

    $('btnAddChar')?.addEventListener('click', openCharModal);
    $('btnCloseCharModal')?.addEventListener('click', closeCharModal);
    $('btnCancelCharModal')?.addEventListener('click', closeCharModal);
    $('charModalBackdrop')?.addEventListener('click', closeCharModal);
    $('btnSaveCharModal')?.addEventListener('click', saveChar);

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        if ($('settingsModal') && !$('settingsModal').hidden) closeSettingsModal();
        if ($('charModal') && !$('charModal').hidden) closeCharModal();
      }
    });
  }

  async function initSetup() {
    bindSetupEvents();
    try {
      const res = await reqJson('/api/config');
      cachedConfig = res.config || {};
      if (!cachedConfig.setup_completed) {
        openSettingsModal(true);
      }
    } catch (_) {}
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initSetup);
  } else {
    initSetup();
  }
})();
